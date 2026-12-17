"""Authenticated JSON preview and JSON/Turtle downloads."""
from datetime import date
from pathlib import PurePath
import re
from urllib.parse import quote
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from typing import Literal
from starlette.concurrency import run_in_threadpool
from .fusion import validate_identity_rules, extracted_classes
from .fusion_models import FusionRequest, IdentityRule, IdentityRulesQuery, IdentityRulesSave
from .fusion_service import FusionService
from .profile_validation import InvalidProfile
from .review_registry import ReviewConflict, ReviewNotFound
from .chunks import DocumentNotFound, DocumentNotReady
from .ontology_registry import OntologyNotFound
from .graph_sources import graph_sources, build_global, document_name
from .review_registry import canonical


def document_export_filename(status, document_id, format):
    name = document_name(status, document_id)
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "_", PurePath(name).stem).strip(" .")
    return (stem or "document") + (".ttl" if format == "ttl" else ".json")


def download_headers(filename):
    # RFC 5987 supports Chinese/Unicode names without putting raw UTF-8 into
    # Starlette's Latin-1 header encoding; ASCII fallback for older clients.
    fallback = filename if filename.isascii() else "document" + PurePath(filename).suffix
    encoded = quote(filename, safe="")
    return {"Content-Disposition": f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{encoded}"}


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

    @router.get("/reviews/{review_id}/extracted-classes")
    async def classes(review_id:str):
        result = await build(review_id, FusionRequest(allow_partial=True), "preview")
        return extracted_classes(result)

    @router.post("/reviews/{review_id}/graph")
    async def graph(review_id:str,request:FusionRequest):
        if request.expected_snapshot_id is None:
            raise HTTPException(422,"Preview the fusion snapshot before opening the graph")
        return await build(review_id,request,"graph")

    @router.post("/reviews/{review_id}/export")
    async def export(review_id:str,request:FusionRequest,format:Literal["json","native","ttl"]=Query("json")):
        content = await build(review_id,request,format)
        svc = get_extraction_service()
        try:
            session = await svc.reviews.call("get", review_id)
            doc_id = session["document_id"]
            status = await svc.reviews.rag.doc_status.get_by_id(doc_id)
            if status is None:
                raise DocumentNotFound(doc_id)
        except (ReviewNotFound, DocumentNotFound) as exc:
            raise HTTPException(404, str(exc)) from exc
        filename = document_export_filename(status, doc_id, format)
        return Response(content,media_type="text/turtle" if format=="ttl" else "application/json",
                        headers=download_headers(filename))

    @router.post("/integration/reviews/{review_id}/export")
    async def integration_export(review_id: str, allow_partial: bool = Query(False)):
        """Reuse saved identity rules and the same version-checked 2.0 exporter."""
        svc = get_extraction_service()
        try:
            session = await svc.reviews.call("get", review_id)
            saved = await svc.call("get_identity_rules", [(s["ontology_id"], s["version"]) for s in session["scope"]])
        except ReviewNotFound as exc:
            raise HTTPException(404, str(exc)) from exc
        req = FusionRequest(identity_rules=[IdentityRule.model_validate(r) for r in saved],
                            allow_partial=allow_partial)
        return await export(review_id, req, "json")

    @router.post("/fusion/identity-rules/query")
    async def query_identity_rules(request:IdentityRulesQuery):
        svc = get_extraction_service()
        scopes = [(s.ontology_id, s.version) for s in request.scopes]
        return await svc.call("get_identity_rules", scopes)

    @router.put("/fusion/identity-rules")
    async def put_identity_rules(request:IdentityRulesSave):
        svc = get_extraction_service()
        try:
            schema = await run_in_threadpool(svc.reviews.registry.ontologies.get, request.ontology_id, request.version)
            for r in request.rules:
                if r.ontology_id != request.ontology_id or r.version != request.version:
                    raise InvalidProfile("Rule must match target ontology_id and version")
            validate_identity_rules(request.rules, [schema])
            dumped = [r.model_dump(mode="json") for r in request.rules]
            return await svc.call("save_identity_rules", request.ontology_id, request.version, dumped)
        except OntologyNotFound as exc:
            raise HTTPException(404, str(exc)) from exc
        except InvalidProfile as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/completed-reviews")
    async def list_completed_reviews(limit:int=Query(50,ge=1,le=100)):
        return (await graph_sources(get_extraction_service()))[:limit]

    @router.get("/graph-sources")
    async def sources():
        return await graph_sources(get_extraction_service())

    @router.delete("/graph-sources/{document_id}")
    async def delete_source(document_id:str):
        svc = get_extraction_service()
        try:
            return await svc.reviews.call("delete_document_data", document_id, graph_only=True)
        except ReviewConflict as exc:
            raise HTTPException(409,str(exc)) from exc

    async def global_snapshot(export=False):
        try:
            return await build_global(get_extraction_service(),export=export)
        except (ReviewNotFound,DocumentNotFound,OntologyNotFound,ReviewConflict,DocumentNotReady) as exc:
            raise HTTPException(409,str(exc)) from exc
        except InvalidProfile as exc:
            raise HTTPException(422,str(exc)) from exc

    @router.post("/graph-sources/global/graph")
    async def global_graph():
        return await global_snapshot()

    @router.post("/graph-sources/global/export")
    async def global_export(export_date: date | None = Query(None)):
        content = canonical(await global_snapshot(True))
        filename = f"lightrag{(export_date or date.today()):%Y%m%d}.json"
        return Response(content,media_type="application/json",headers=download_headers(filename))

    @router.post("/reviews/{review_id}/graph-latest")
    async def graph_latest(review_id:str):
        svc = get_extraction_service()
        try:
            session = await svc.reviews.call("get", review_id)
            saved = await svc.call("get_identity_rules", [(s["ontology_id"], s["version"]) for s in session["scope"]])
            req = FusionRequest(identity_rules=[IdentityRule.model_validate(r) for r in saved], allow_partial=True)
            return await FusionService(svc).build(review_id, req, "graph")
        except (ReviewNotFound,DocumentNotFound,OntologyNotFound) as exc:
            raise HTTPException(404,str(exc)) from exc
        except (ReviewConflict,DocumentNotReady) as exc:
            raise HTTPException(409,str(exc)) from exc
        except InvalidProfile as exc:
            raise HTTPException(422,str(exc)) from exc

    return router
