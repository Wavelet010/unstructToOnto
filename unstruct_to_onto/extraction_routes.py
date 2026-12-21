"""Actual prompt preview, isolated preset trial, and formal extraction attempts."""
from fastapi import APIRouter, HTTPException, Query, BackgroundTasks
from pydantic import Field
from typing import Literal
from .profile_models import StrictModel, Identifier, Version, ProfileConfig
from .profile_validation import InvalidProfile
from .review_models import ChunkRevision
from .review_registry import ReviewConflict, ReviewNotFound
from .chunks import DocumentNotFound, DocumentNotReady
from .profile_registry import ProfileNotFound, ProfileConflict
from .ontology_registry import OntologyNotFound
from .ontology_index import IndexUnavailable, IncompatibleScope
from .extraction_prompt import ExtractionInputError
from .extraction_result import InvalidExtraction
from .extraction_service import ModelUnavailable


class ExtractBatch(StrictModel):
    chunks: list[ChunkRevision] = Field(min_length=1,max_length=8)
    force: bool = False
    allow_partial: bool = False
    reextract_mode: Literal["supplement", "replace"] | None = None


class DocumentSummaryRequest(StrictModel):
    document_ids: list[str] = Field(min_length=1,max_length=200)


class ProfileTrial(StrictModel):
    text: str = Field(min_length=1,max_length=32000)
    version: Version | None = None
    preview_only: bool = False


class ProfileDraftTrial(StrictModel):
    config: ProfileConfig
    text: str = Field(min_length=1,max_length=32000)
    preview_only: bool = False


def create_extraction_routes(runtime):
    router = APIRouter()
    get_service = runtime.extraction

    async def invoke(method,*args):
        try:
            return await getattr(get_service(),method)(*args)
        except (DocumentNotFound,ReviewNotFound,ProfileNotFound,OntologyNotFound) as exc:
            raise HTTPException(404,str(exc)) from exc
        except (DocumentNotReady,ReviewConflict,ProfileConflict) as exc:
            raise HTTPException(409,str(exc)) from exc
        except (ExtractionInputError,InvalidProfile,IncompatibleScope) as exc:
            raise HTTPException(422,str(exc)) from exc
        except InvalidExtraction as exc:
            raise HTTPException(502,str(exc)) from exc
        except (ModelUnavailable,IndexUnavailable) as exc:
            raise HTTPException(503,str(exc)) from exc

    @router.post("/profiles/trial-draft")
    async def trial_draft(request:ProfileDraftTrial):
        return await invoke("profile_draft_trial",request)

    @router.post("/profiles/{profile_id}/trial")
    async def trial(profile_id:Identifier,request:ProfileTrial):
        return await invoke("profile_trial",profile_id,request)

    @router.get("/reviews/{review_id}/chunks/{chunk_id}/prompt")
    async def prompt(review_id:str,chunk_id:str):
        return await invoke("chunk_prompt",review_id,chunk_id)

    @router.post("/reviews/{review_id}/extract")
    async def extract(review_id:str,request:ExtractBatch):
        return await invoke("run",review_id,request)

    @router.post("/reviews/{review_id}/extract-queue",status_code=202)
    async def enqueue(review_id:str,request:ExtractBatch,background_tasks:BackgroundTasks):
        context=await invoke("prepare_queue",review_id,request)
        background_tasks.add_task(get_service().execute_prepared,review_id,context)
        return [attempt for attempt,_ in context[-1]]

    @router.get("/reviews/{review_id}/chunk-progress")
    async def chunk_progress(review_id:str):
        return await invoke("call","chunk_progress",review_id)

    @router.get("/reviews/{review_id}/extraction-status")
    async def status(review_id:str):
        return await invoke("status",review_id)

    @router.get("/reviews/{review_id}/extractions")
    async def current(review_id:str,offset:int=Query(0,ge=0),limit:int=Query(20,ge=1,le=100)):
        return await invoke("current_page",review_id,offset,limit)

    @router.get("/reviews/{review_id}/chunks/{chunk_id}/extraction-history")
    async def history(review_id:str,chunk_id:str,offset:int=Query(0,ge=0),limit:int=Query(20,ge=1,le=100)):
        return await invoke("call","history",review_id,chunk_id,offset,limit)

    @router.get("/reviews/{review_id}/attempts/{attempt_id}")
    async def attempt(review_id:str,attempt_id:str):
        return await invoke("call","detail",review_id,attempt_id)

    @router.post("/reviews/{review_id}/attempts/{attempt_id}/abandon")
    async def abandon(review_id:str,attempt_id:str):
        return await invoke("call","abandon",review_id,attempt_id)

    @router.post("/documents/summaries")
    async def document_summaries(request:DocumentSummaryRequest):
        return await invoke("call","document_summaries",request.document_ids)

    from .fusion_routes import create_fusion_routes
    router.include_router(create_fusion_routes(get_service))
    from .job_routes import create_job_routes
    router.include_router(create_job_routes(runtime))
    from .upload_routes import create_upload_routes
    router.include_router(create_upload_routes(runtime))
    return router
