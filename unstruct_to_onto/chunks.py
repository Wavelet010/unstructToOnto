"""Read native LightRAG chunk records; never split or rewrite source text."""
from copy import deepcopy


class DocumentNotFound(LookupError):
    pass


class DocumentNotReady(RuntimeError):
    pass


def _snapshot(status):
    if status.get("status") != "processed":
        raise DocumentNotReady("Document is not processed")
    if (status.get("metadata") or {}).get("skip_kg") is not True:
        raise DocumentNotReady("Upload with skip_graph=true before ontology extraction")
    ids = status.get("chunks_list")
    if not isinstance(ids, list) or any(not isinstance(x, str) or not x for x in ids):
        raise DocumentNotReady("Invalid chunk list")
    if len(ids) != len(set(ids)) or status.get("chunks_count") != len(ids):
        raise DocumentNotReady("Inconsistent chunk count")
    return (status.get("updated_at"), status.get("content_hash"), tuple(ids))


async def prepared_snapshot(rag, doc_id):
    status = await rag.doc_status.get_by_id(doc_id)
    if status is None:
        raise DocumentNotFound(doc_id)
    return status, _snapshot(status)


def is_workbench_upload(status):
    return (status.get("track_id") or "").startswith("workbench_")


async def review_document_snapshot(rag, doc_id, *, source_revision_hint=None):
    status = await rag.doc_status.get_by_id(doc_id)
    if status is None:
        raise DocumentNotFound(doc_id)
    if is_workbench_upload(status) and (
        status.get("status") != "processed"
        or status.get("chunks_count") == 0
        or source_revision_hint == status["track_id"]
    ):
        # The same upload backs the review before and after its first parse.
        return status, (status["track_id"], None, ())
    return status, _snapshot(status)


def source_revision(snapshot):
    return {"updated_at": snapshot[0], "content_hash": snapshot[1]}


async def _read_rows(rag, doc_id, snapshot, requested):
    rows = await rag.text_chunks.get_by_ids(requested) if requested else []
    if len(rows) != len(requested):
        raise DocumentNotReady("Chunk storage returned an incomplete page")
    chunks = []
    for chunk_id, row in zip(requested, rows):
        if not row or row.get("full_doc_id") != doc_id or row.get("_id", chunk_id) != chunk_id:
            raise DocumentNotReady("Chunk missing or no longer belongs to this document")
        if not isinstance(row.get("content"), str):
            raise DocumentNotReady("Invalid chunk content")
        # Preserve native heading, sidecar, order, text and metadata fields.
        # Copy to avoid mutating shared storage objects; do not expose LLM cache IDs.
        item = deepcopy(row)
        item.pop("llm_cache_list", None)
        item["chunk_id"] = chunk_id
        chunks.append(item)
    latest = await rag.doc_status.get_by_id(doc_id)
    if latest is None or _snapshot(latest) != snapshot:
        raise DocumentNotReady("Document changed during read; retry")
    return chunks


async def read_prepared_chunk_ids(rag, doc_id, requested, *, expected_snapshot=None):
    """Use the same native storage and ownership checks for a noncontiguous batch."""
    status, snapshot = await prepared_snapshot(rag, doc_id)
    if expected_snapshot is not None and snapshot != expected_snapshot:
        raise DocumentNotReady("Document changed since review creation")
    if not set(requested).issubset(snapshot[2]):
        raise DocumentNotReady("Requested chunk is not in the document")
    return await _read_rows(rag, doc_id, snapshot, requested)


async def list_prepared_chunks(rag, doc_id: str, offset: int = 0, limit: int = 100):
    if offset < 0 or not 1 <= limit <= 500:
        raise ValueError("offset must be nonnegative and limit must be 1..500")
    status, snapshot = await prepared_snapshot(rag, doc_id)
    ids = snapshot[2]
    requested = list(ids[offset:offset + limit])
    chunks = await _read_rows(rag, doc_id, snapshot, requested)
    return {"document_id": doc_id, "file_path": status.get("file_path"),
            "source_revision": source_revision(snapshot),
            "total": len(ids), "offset": offset, "limit": limit, "chunks": chunks}
