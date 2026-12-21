"""Authenticated M4 review API; all model work goes through existing indexes."""
from fastapi import APIRouter, HTTPException, Query
from .chunks import DocumentNotFound, DocumentNotReady
from .ontology_index import IncompatibleScope, IndexUnavailable
from .ontology_registry import OntologyNotFound
from .profile_validation import InvalidProfile
from .profile_registry import ProfileNotFound, ProfileConflict
from .review_models import ReviewCreate, MatchBatch, ReviewAction, ApplyProfileBatch, ReviewBatchAction, ChunkEditPreview, ChunkEdit, StrategyUpdate, SourceRangeEdit, RechunkRequest
from .review_registry import ReviewConflict, ReviewNotFound


def create_review_routes(runtime):
    router = APIRouter()
    get_service = runtime.reviews

    async def invoke(method, *args):
        try:
            return await getattr(get_service(), method)(*args)
        except (DocumentNotFound, ReviewNotFound, OntologyNotFound, ProfileNotFound) as exc:
            raise HTTPException(404, str(exc)) from exc
        except (DocumentNotReady, ReviewConflict, ProfileConflict) as exc:
            raise HTTPException(409, str(exc)) from exc
        except (InvalidProfile, IncompatibleScope) as exc:
            raise HTTPException(422, str(exc)) from exc
        except IndexUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc

    @router.post("/documents/{doc_id}/reviews")
    async def create(doc_id: str, request: ReviewCreate):
        return await invoke("create", doc_id, request)

    @router.get("/documents/{doc_id}/reviews")
    async def list_reviews(doc_id: str):
        return await invoke("call", "list", doc_id)

    @router.get("/reviews/{review_id}")
    async def detail(review_id: str):
        return await invoke("call", "get", review_id)

    @router.get("/reviews/{review_id}/chunks")
    async def chunks(review_id: str, offset: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=100)):
        return await invoke("page", review_id, offset, limit)

    @router.put("/reviews/{review_id}/strategy")
    async def strategy(review_id:str,request:StrategyUpdate):
        return await invoke("call","update_strategy",review_id,request)

    @router.get("/reviews/{review_id}/source")
    async def source(review_id:str):
        return await invoke("document_source",review_id)

    @router.post("/reviews/{review_id}/source-range")
    async def source_range(review_id:str,request:SourceRangeEdit):
        return await invoke("edit_source_range",review_id,request)

    @router.post("/reviews/{review_id}/rechunk")
    async def rechunk(review_id:str,request:RechunkRequest):
        return await invoke("rechunk",review_id,request)

    @router.post("/reviews/{review_id}/chunk-edits/preview")
    async def preview_edit(review_id: str, request: ChunkEditPreview):
        return await invoke("preview_edit",review_id,request)

    @router.post("/reviews/{review_id}/chunk-edits")
    async def apply_edit(review_id: str, request: ChunkEdit):
        return await invoke("apply_edit",review_id,request)

    @router.get("/reviews/{review_id}/chunk-edits")
    async def edit_history(review_id: str, offset: int = Query(0,ge=0), limit: int = Query(50,ge=1,le=100)):
        return await invoke("call","layout_history",review_id,offset,limit)

    @router.post("/reviews/{review_id}/match")
    async def match(review_id: str, request: MatchBatch):
        return await invoke("match", review_id, request)

    @router.put("/reviews/{review_id}/chunks/{chunk_id}")
    async def action(review_id: str, chunk_id: str, request: ReviewAction):
        return await invoke("action", review_id, chunk_id, request)

    @router.post("/reviews/{review_id}/apply-profile")
    async def apply(review_id: str, request: ApplyProfileBatch):
        return await invoke("apply_profile", review_id, request)

    @router.post("/reviews/{review_id}/batch-action")
    async def batch_action(review_id: str, request: ReviewBatchAction):
        return await invoke("batch_action", review_id, request)

    @router.post("/reviews/{review_id}/confirm-auto")
    async def confirm_auto(review_id: str):
        return await invoke("confirm_auto", review_id)

    @router.get("/reviews/{review_id}/chunks/{chunk_id}/final")
    async def final(review_id: str, chunk_id: str):
        return await invoke("final", review_id, chunk_id)

    from .extraction_routes import create_extraction_routes
    router.include_router(create_extraction_routes(runtime))
    return router
