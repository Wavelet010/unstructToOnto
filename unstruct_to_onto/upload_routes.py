"""Authenticated upload handoff status and explicit retry."""
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from .review_registry import ReviewNotFound, ReviewConflict


def create_upload_routes(runtime):
    router=APIRouter(prefix="/uploads")

    async def call(method,*args):
        try:
            return await runtime.uploads().call(method,*args)
        except ReviewNotFound as exc:
            raise HTTPException(404,str(exc)) from exc
        except ReviewConflict as exc:
            raise HTTPException(409,str(exc)) from exc

    @router.get("")
    async def list_uploads(offset:int=Query(0,ge=0),limit:int=Query(20,ge=1,le=100)):
        return await call("list",offset,limit)

    @router.get("/{track_id}")
    async def detail(track_id:str):
        return await call("detail",track_id)

    @router.post("/{track_id}/retry",status_code=202)
    async def retry(track_id:str,background_tasks:BackgroundTasks):
        result=await call("reset",track_id)
        background_tasks.add_task(runtime.uploads().execute,track_id)
        return result

    return router
