"""Same FastAPI background-task mechanism used by native document uploads."""
from typing import Literal
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from .profile_models import StrictModel
from .review_registry import ReviewConflict, ReviewNotFound
from .chunks import DocumentNotFound, DocumentNotReady
from .job_registry import JobRegistry
from .job_service import JobService


class JobRequest(StrictModel):
    operation: Literal["match","extract","auto"]


def create_job_routes(get_extraction_service, extract_batch, get_job_service=None):
    router = APIRouter()
    service = None

    def get_service():
        nonlocal service
        if get_job_service is not None:
            return get_job_service()
        if service is None:
            extraction = get_extraction_service()
            service = JobService(extraction,JobRegistry(extraction.reviews.registry),extract_batch)
        return service

    async def invoke(method,*args,**kwargs):
        try:
            return await getattr(get_service(),method)(*args,**kwargs)
        except (ReviewNotFound,DocumentNotFound) as exc:
            raise HTTPException(404,str(exc)) from exc
        except (ReviewConflict,DocumentNotReady) as exc:
            raise HTTPException(409,str(exc)) from exc

    @router.post("/reviews/{review_id}/jobs",status_code=202)
    async def start(review_id:str,request:JobRequest,background_tasks:BackgroundTasks):
        job = await invoke("start",review_id,request.operation)
        background_tasks.add_task(get_service().execute,review_id,job["job_id"])
        return job

    @router.get("/reviews/{review_id}/jobs")
    async def jobs(review_id:str,limit:int=Query(20,ge=1,le=100)):
        return await invoke("call","list",review_id,limit)

    @router.get("/reviews/{review_id}/jobs/{job_id}")
    async def detail(review_id:str,job_id:str):
        return await invoke("call","detail",review_id,job_id)

    @router.post("/reviews/{review_id}/jobs/{job_id}/cancel")
    async def cancel(review_id:str,job_id:str):
        return await invoke("call","cancel",review_id,job_id)

    @router.post("/reviews/{review_id}/jobs/{job_id}/abandon")
    async def abandon(review_id:str,job_id:str):
        return await invoke("call","cancel",review_id,job_id,abandon=True)

    return router
