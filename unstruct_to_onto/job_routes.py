"""Same FastAPI background-task mechanism used by native document uploads."""
from typing import Literal
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from .profile_models import StrictModel
from .review_registry import ReviewConflict, ReviewNotFound
from .chunks import DocumentNotFound, DocumentNotReady


class JobRequest(StrictModel):
    operation: Literal["match","extract","auto","retry_failed","extract_missing"]


def create_job_routes(runtime):
    router = APIRouter()
    get_service = runtime.jobs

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
