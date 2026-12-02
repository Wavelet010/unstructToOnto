"""Authenticated JSON preview and JSON/Turtle downloads."""
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from typing import Literal
from starlette.concurrency import run_in_threadpool
from .graph_projection import project_graph
from .fusion_models import FusionRequest
from .fusion_service import FusionService
from .profile_validation import InvalidProfile
from .review_registry import ReviewConflict, ReviewNotFound
from .chunks import DocumentNotFound, DocumentNotReady
from .ontology_registry import OntologyNotFound


def create_fusion_routes(get_extraction_service):
    router = APIRouter()

    async def build(review_id,request,format):
        try:
            return await FusionService(get_extraction_service()).build(review_id,request,format)
        except (ReviewNotFound,DocumentNotFound,OntologyNotFound) as exc:
            raise HTTPException(404,str(exc)) from exc
        except (ReviewConflict,DocumentNotReady) as exc:
            raise HTTPException(409,str(exc)) from exc
        except InvalidProfile as exc:
            raise HTTPException(422,str(exc)) from exc

    @router.post("/reviews/{review_id}/fusion")
    async def preview(review_id:str,request:FusionRequest):
        return await build(review_id,request,"preview")

    @router.post("/reviews/{review_id}/graph")
    async def graph(review_id:str,request:FusionRequest):
        if request.expected_snapshot_id is None:
            raise HTTPException(422,"Preview the fusion snapshot before opening the graph")
        result=await build(review_id,request,"preview")
        return await run_in_threadpool(project_graph,result)

    @router.post("/reviews/{review_id}/export")
    async def export(review_id:str,request:FusionRequest,format:Literal["json","ttl"]=Query("json")):
        content = await build(review_id,request,format)
        return Response(content,media_type="text/turtle" if format=="ttl" else "application/json",
                        headers={"Content-Disposition":f'attachment; filename="ontology-instances.{format}"'})

    return router
