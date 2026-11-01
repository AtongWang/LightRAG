"""Original uploads remain available and sizes refer to bytes, not parsed text."""

from datetime import datetime, timezone
from hashlib import md5
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import test_ontology_integrity
from fastapi import FastAPI

from lightrag.projects import ProjectManager
from lightrag.utils import compute_mdhash_id

rag = test_ontology_integrity.rag


@pytest.mark.asyncio
async def test_delete_recovered_original_does_not_delete_same_named_global_file(
    rag, tmp_path, monkeypatch
):
    with patch("sys.argv", ["lightrag-server"]):
        from lightrag.api.routers.document_routes import (
            DocumentManager,
            background_delete_documents,
        )
    manager = DocumentManager(str(tmp_path / "inputs"), workspace="")
    original = manager.input_dir / "__enqueued__" / "project-a" / "doc-a" / "same.pdf"
    original.parent.mkdir(parents=True)
    original.write_bytes(b"project document")
    unrelated = manager.input_dir / "same.pdf"
    unrelated.write_bytes(b"unrelated global file")
    await rag.doc_status.upsert(
        {"doc-a": {"file_path": "same.pdf", "metadata": {"project_id": "project-a"}}}
    )
    monkeypatch.setattr(
        rag,
        "adelete_by_doc_id",
        AsyncMock(return_value=SimpleNamespace(status="success", file_path="same.pdf")),
    )
    await background_delete_documents(rag, manager, ["doc-a"], delete_file=True)
    assert not original.exists()
    assert unrelated.read_bytes() == b"unrelated global file"


with patch("sys.argv", ["lightrag-server"]):
    from lightrag.api.routers.document_files import (
        document_file_size,
        document_storage_path,
    )


def test_recovered_original_is_project_scoped_and_uses_real_bytes(tmp_path):
    file = tmp_path / "__enqueued__" / "project-a" / "doc-a" / "sample.pdf"
    file.parent.mkdir(parents=True)
    file.write_bytes(b"original PDF bytes")
    data = {
        "file_path": "sample.pdf",
        "content_length": 99999,
        "metadata": {"project_id": "project-a"},
    }
    assert Path(document_storage_path(tmp_path, "doc-a", data)) == file.relative_to(
        tmp_path
    )
    assert document_file_size(tmp_path, "doc-a", data) == len(b"original PDF bytes")
    assert (
        document_file_size(
            tmp_path, "doc-b", {**data, "metadata": {"project_id": "project-b"}}
        )
        is None
    )


@pytest.mark.asyncio
async def test_multimodal_original_survives_temp_cleanup_and_is_previewable(
    rag, tmp_path, monkeypatch
):
    with patch("sys.argv", ["lightrag-server"]):
        from lightrag.api.routers.document_routes import (
            DocumentManager,
            create_document_routes,
        )
        from lightrag.api.routers.multimodal_routes import create_multimodal_routes
    manager = DocumentManager(str(tmp_path / "inputs"), workspace="")
    app = FastAPI()
    app.include_router(create_document_routes(rag, manager))
    app.include_router(create_multimodal_routes(rag, input_dir=manager.input_dir))
    captured = []

    async def insert(file_paths, track_id, metadata, **kwargs):
        captured.append(file_paths)
        content = Path(file_paths).read_bytes()
        doc_id = compute_mdhash_id(
            f"{md5(content).hexdigest()}:{metadata['project_id']}:{metadata['original_filename']}",
            prefix="doc-",
        )
        now = datetime.now(timezone.utc).isoformat()
        await rag.doc_status.upsert(
            {
                doc_id: {
                    "status": "preprocessed",
                    "content_summary": "正文",
                    "content_length": 2,
                    "created_at": now,
                    "updated_at": now,
                    "file_path": metadata["original_filename"],
                    "track_id": track_id,
                    "metadata": metadata,
                }
            }
        )
        return track_id

    monkeypatch.setattr(rag, "ainsert_multimodal", insert)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        for name in ["A", "B"]:
            project = await ProjectManager(rag.project_metadata).create(name)
            payload = b"%PDF-1.7 original " + name.encode()
            response = await client.post(
                "/multimodal/documents/upload",
                params={"project_id": project.project_id},
                files={"file": ("same.pdf", payload, "application/pdf")},
            )
            assert response.status_code == 200, response.text
            assert not Path(captured[-1]).exists()
            listing = await client.post(
                "/documents/paginated", json={"project_id": project.project_id}
            )
            doc = listing.json()["documents"][0]
            assert doc["file_size"] == len(payload) and doc["content_length"] == 2
            for endpoint in ["preview", "download"]:
                result = await client.get(f"/documents/{endpoint}/{doc['id']}")
                assert result.status_code == 200 and result.content == payload
            view = await client.get(f"/documents/view/{doc['id']}")
            assert view.status_code == 200 and view.json()["content_type"] == "pdf"
