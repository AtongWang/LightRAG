"""Resolve original documents and byte sizes without confusing parsed text length."""

from pathlib import Path


def document_storage_path(input_dir: Path, doc_id: str, data: dict) -> str:
    metadata = data.get("metadata") or {}
    if metadata.get("storage_file_path"):
        return metadata["storage_file_path"]
    filename = data.get("file_path") or ""
    archived = (
        Path("__enqueued__")
        / (metadata.get("project_id") or "__global__")
        / doc_id
        / Path(filename).name
    )
    if (input_dir / archived).is_file():
        return str(archived)
    if metadata.get("project_id") and Path(filename).parent == Path("."):
        return str(Path(metadata["project_id"]) / filename)
    return filename


def document_file_size(input_dir: Path, doc_id: str, data: dict) -> int | None:
    relative = Path(document_storage_path(input_dir, doc_id, data))
    for candidate in (input_dir / relative, input_dir / "__enqueued__" / relative):
        if candidate.is_file() and candidate.resolve().is_relative_to(
            input_dir.resolve()
        ):
            return candidate.stat().st_size
    size = (data.get("metadata") or {}).get("file_size")
    return (
        size
        if isinstance(size, int) and not isinstance(size, bool) and size >= 0
        else None
    )
