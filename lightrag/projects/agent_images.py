"""Project-local image drafts. Generated files never enter the evidence store."""

import base64
import hashlib
import json
import os
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

import httpx
from fastapi import HTTPException
from PIL import Image
from pydantic import BaseModel, Field

from lightrag.constants import GRAPH_FIELD_SEP
from lightrag.projects.agent import evidence_rows
from lightrag.utils import logger


class ImageRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000, pattern=r"\S")
    references: list[str] = Field(default_factory=list, max_length=3)
    parent: UUID | None = None


def directory(rag, project_id: str) -> Path:
    key = hashlib.sha256(project_id.encode()).hexdigest()
    return Path(rag.working_dir) / "agent_images" / key


def reference_path(folder: Path, asset: str) -> Path:
    return folder / "references" / hashlib.sha256(asset.encode()).hexdigest()[:32]


def read_record(folder: Path, draft: UUID, owner: str) -> dict:
    path = folder / f"{draft}.json"
    if path.is_file():
        info = json.loads(path.read_text(encoding="utf8"))
        # Older project-wide drafts have no owner.
        if info.get("owner", owner) == owner:
            return info
    raise HTTPException(404, "未找到创作记录")


async def archive_reference(folder: Path, asset: str, storage) -> Path | None:
    # Asset IDs are content-based. Share one immutable copy across this project's drafts.
    path = reference_path(folder, asset)
    if path.is_file():
        return path
    content = await storage.get_asset_content(asset) if storage else None
    if not content:
        return None
    image_type(content)
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_name(f"{uuid4().hex}.tmp")
    try:
        tmp.write_bytes(content)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


async def save_draft(
    folder: Path, owner: str, media: list, data: dict, prompt: str, storage
) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    draft_id = str(uuid4())
    refs = {
        m.asset_id: m.content_id
        for m in media
        if m.content_type == "image" and m.asset_id
    }
    described = {
        item["asset_id"]
        for rows in evidence_rows(data).values()
        for item in rows
        if item.get("asset_id") and (item.get("description") or item.get("content"))
    }
    prompt_assets = [asset for asset in refs if asset in described]
    for asset in prompt_assets:
        try:
            await archive_reference(folder, asset, storage)
        except (OSError, ValueError) as exc:
            logger.warning("Could not archive prompt image (%s)", type(exc).__name__)
    provenance = {
        "owner": owner,
        "assets": refs,
        "prompt_assets": prompt_assets,
        "draft_prompt": prompt,
        "sources": [
            item.get("chunk_id") or item.get("source_id")
            for rows in data.values()
            for item in rows
        ],
    }
    (folder / f"{draft_id}.json").write_text(json.dumps(provenance), encoding="utf8")
    return {"draft": draft_id, "assets": list(refs), "prompt_assets": prompt_assets}


def image_config() -> tuple[str, str, str]:
    key = os.getenv("IMAGE_API_KEY")
    url = os.getenv("IMAGE_BASE_URL")
    if not key and not url:
        config = Path("gpt-image-api.md")
        if config.is_file():
            lines = config.read_text(encoding="utf-8-sig").splitlines()
            key = next((s.strip() for s in lines if s.strip().startswith("sk-")), None)
            url = next(
                (s.strip() for s in lines if s.strip().startswith("https://")), None
            )
    if not key or not url or not url.startswith("https://"):
        raise HTTPException(503, "请配置图片服务密钥和 HTTPS 地址")
    return key, url.rstrip("/"), os.getenv("IMAGE_MODEL", "gpt-image-2.6")


def image_type(content: bytes) -> str:
    if not content or len(content) > 25 * 1024 * 1024:
        raise ValueError("Invalid image size")
    with Image.open(BytesIO(content)) as image:
        if image.format not in ("PNG", "JPEG", "WEBP"):
            raise ValueError("Unsupported image")
        image.verify()
        return image.format.lower()


async def render(prompt: str, images: list[bytes]) -> tuple[bytes, str]:
    key, url, model = image_config()
    fields = {"model": model, "prompt": prompt}
    headers = {"Authorization": f"Bearer {key}"}
    async with httpx.AsyncClient(headers=headers, timeout=240) as client:
        if images:
            files = []
            for i, content in enumerate(images):
                ext = image_type(content)
                name = "image[]" if len(images) > 1 else "image"
                files.append((name, (f"ref{i}.{ext}", content, f"image/{ext}")))
            response = await client.post(
                f"{url}/images/edits", data=fields, files=files
            )
        else:
            response = await client.post(f"{url}/images/generations", json=fields)
        response.raise_for_status()
        content = base64.b64decode(
            response.json()["data"][0]["b64_json"], validate=True
        )
        return content, model


async def generate(
    folder: Path,
    owner: str,
    draft: UUID,
    request: ImageRequest,
    chunk_ids: list[str],
    storage,
) -> dict:
    path = folder / f"{draft}.json"
    info = read_record(folder, draft, owner)
    allowed = set(chunk_ids)
    images = []
    for asset in request.references:
        source = info["assets"].get(asset)
        if not source or not set(source.split(GRAPH_FIELD_SEP)) <= allowed:
            raise HTTPException(403, "参考图不属于当前项目或已移除")
        try:
            archived = await archive_reference(folder, asset, storage)
        except (OSError, ValueError):
            raise HTTPException(422, "参考图无法保存，请检查格式及大小") from None
        if not archived:
            raise HTTPException(404, "参考图不可用")
        images.append(archived.read_bytes())
    if request.parent:
        read_record(folder, request.parent, owner)
        previous = folder / f"{request.parent}.image"
        if not previous.is_file():
            raise HTTPException(404, "项目中没有该作品")
        images.insert(0, previous.read_bytes())
    output = folder / f"{draft}.image"
    lock = folder / f"{draft}.pending"
    try:
        lock.touch(exist_ok=False)
    except FileExistsError:
        raise HTTPException(409, "正在生成，请勿重复提交")
    try:
        if output.exists():
            saved = read_record(folder, draft, owner)
            if any(
                saved.get(k) != v for k, v in request.model_dump(mode="json").items()
            ):
                raise HTTPException(409, "该草稿已生成作品，请刷新后继续创作")
        else:
            content, model = await render(request.prompt, images)
            info.update(
                request.model_dump(mode="json"),
                owner=owner,
                model=model,
                mime=f"image/{image_type(content)}",
            )
            metadata = path.with_suffix(".tmp")
            metadata.write_text(json.dumps(info, ensure_ascii=False), encoding="utf8")
            metadata.replace(path)
            lock.write_bytes(content)
            lock.replace(output)
        return {"image": str(draft)}
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Project image generation failed (%s)", type(exc).__name__)
        raise HTTPException(
            502, "生成失败，请检查模型及参考图支持情况。服务可能已计费，请勿重复提交。"
        ) from None
    finally:
        lock.unlink(missing_ok=True)
