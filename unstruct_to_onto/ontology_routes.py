"""Authenticated schema CRUD and chunk-to-ontology matching."""
from pathlib import Path
from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from .ontology_registry import OntologyRegistry, OntologyNotFound, OntologyConflict
from .ontology_schema import InvalidOntology
from .chunks import DocumentNotFound, DocumentNotReady, list_prepared_chunks, _snapshot

MAX_TTL = 8 * 1024 * 1024


class MatchRequest(BaseModel):
    ontology_ids: list[str] = Field(min_length=1, max_length=32)
    top_k: int = Field(20, ge=1, le=200)
    threshold: float = Field(0.3, ge=-1, le=1)


def create_schema_routes(rag):
    router = APIRouter()
    registry = None
    index = None
    profiles = None
    profile_index = None

    def get_registry():
        nonlocal registry
        if registry is None:
            # Same workspace directory convention as LightRAG's JsonKVStorage.
            registry = OntologyRegistry(Path(rag.working_dir) / (rag.workspace or "") / "ontology-registry.sqlite3")
        return registry

    def get_index():
        nonlocal index
        if index is None:
            from .ontology_index import OntologyIndex
            index = OntologyIndex(rag.embedding_func)
        return index

    def get_profiles():
        nonlocal profiles
        if profiles is None:
            from .profile_registry import ProfileRegistry
            profiles = ProfileRegistry(get_registry())
        return profiles

    def get_profile_index():
        nonlocal profile_index
        if profile_index is None:
            from .profile_index import ProfileIndex
            profile_index = ProfileIndex(get_index())
        return profile_index

    async def registry_call(method, *args):
        try:
            return await run_in_threadpool(lambda: getattr(get_registry(), method)(*args))
        except InvalidOntology as exc:
            raise HTTPException(422, str(exc)) from exc
        except OntologyNotFound as exc:
            raise HTTPException(404, "Ontology or version not found") from exc
        except OntologyConflict as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.get("/schemas")
    async def list_schemas():
        return await registry_call("list")

    @router.post("/schemas")
    async def upload_schema(ontology_id: str = Form(...), file: UploadFile = File(...),
                            expected_version: str | None = Form(None)):
        try:
            if not (file.filename or "").lower().endswith(".ttl"):
                raise HTTPException(422, "Upload a .ttl file")
            raw = await file.read(MAX_TTL + 1)
            if len(raw) > MAX_TTL:
                raise HTTPException(413, "TTL exceeds 8 MiB")
            return await registry_call("put", ontology_id, raw, expected_version)
        finally:
            await file.close()

    @router.get("/schemas/{ontology_id}")
    async def get_schema(ontology_id: str, version: str | None = None):
        return await registry_call("get", ontology_id, version)

    @router.get("/schemas/{ontology_id}/versions")
    async def list_versions(ontology_id: str):
        return await registry_call("versions", ontology_id)

    @router.get("/schemas/{ontology_id}/ttl")
    async def download_ttl(ontology_id: str, version: str | None = None):
        raw = await registry_call("raw", ontology_id, version)
        return Response(content=raw, media_type="text/turtle",
                        headers={"Content-Disposition": "attachment; filename=ontology.ttl"})

    @router.delete("/schemas/{ontology_id}", status_code=204)
    async def deactivate_schema(ontology_id: str, expected_version: str = Query(...)):
        await registry_call("deactivate", ontology_id, expected_version)
        return Response(status_code=204)

    @router.post("/documents/{doc_id}/chunks/{chunk_id}/match")
    async def match_chunk(doc_id: str, chunk_id: str, request: MatchRequest):
        from .ontology_index import IncompatibleScope, IndexUnavailable
        try:
            # Use the original M1 bridge, preserving its revision and ownership checks.
            status = await rag.doc_status.get_by_id(doc_id)
            if status is None:
                raise DocumentNotFound(doc_id)
            ids = _snapshot(status)[2]
            if chunk_id not in ids:
                raise HTTPException(404, "Chunk not found in document")
            offset = ids.index(chunk_id)
            page = await list_prepared_chunks(rag, doc_id, offset=offset, limit=1)
            if not page["chunks"] or page["chunks"][0]["chunk_id"] != chunk_id:
                raise DocumentNotReady("Chunk changed during read; retry")
            chunk = page["chunks"][0]
            scope = sorted(set(request.ontology_ids))
            snapshot = await registry_call("active_snapshot", scope)
            # Match native text only; title metadata can be configured later.
            result = await get_index().match(snapshot, chunk["content"], request.top_k, request.threshold)
            latest = await list_prepared_chunks(rag, doc_id, offset=offset, limit=1)
            if (latest["source_revision"] != page["source_revision"] or not latest["chunks"]
                    or latest["chunks"][0] != chunk):
                raise DocumentNotReady("Chunk changed during matching; retry")
            try:
                current = await registry_call("active_versions", scope)
            except HTTPException as exc:
                if exc.status_code == 404:
                    raise HTTPException(409, "Ontology scope changed during matching; retry") from exc
                raise
            if current != [s["version"] for s in snapshot]:
                raise HTTPException(409, "Ontology scope changed during matching; retry")
            return {**result, "document_id": doc_id, "chunk_id": chunk_id,
                    "source_revision": page["source_revision"]}
        except DocumentNotFound as exc:
            raise HTTPException(404, "Document not found") from exc
        except DocumentNotReady as exc:
            raise HTTPException(409, str(exc)) from exc
        except IncompatibleScope as exc:
            raise HTTPException(422, str(exc)) from exc
        except IndexUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc

    from .profile_routes import create_profile_routes
    router.include_router(create_profile_routes(get_profiles, get_profile_index))
    from .review_routes import create_review_routes
    router.include_router(create_review_routes(rag, get_profiles, get_index, get_profile_index))
    return router
