"""Thin extension of the original authenticated LightRAG API."""
from fastapi import APIRouter, Depends, HTTPException, Query
from .chunks import DocumentNotFound, DocumentNotReady, list_prepared_chunks


def create_ontology_routes(rag, combined_auth):
    router = APIRouter(prefix="/ontology", tags=["ontology"],
                       dependencies=[Depends(combined_auth)])

    @router.get("/documents/{doc_id}/chunks")
    async def prepared_chunks(doc_id: str, offset: int = Query(0, ge=0),
                              limit: int = Query(100, ge=1, le=500)):
        try:
            return await list_prepared_chunks(rag, doc_id, offset, limit)
        except DocumentNotFound as exc:
            raise HTTPException(404, "Document not found") from exc
        except DocumentNotReady as exc:
            raise HTTPException(409, str(exc)) from exc

    from .ontology_routes import create_schema_routes
    router.include_router(create_schema_routes(rag))
    from .integration_routes import create_integration_routes
    router.include_router(create_integration_routes(rag))
    return router
