"""Versioned, authenticated discovery for a dedicated remote WebUI deployment."""
import os
from fastapi import APIRouter, Request


def create_integration_routes(rag):
    router = APIRouter()

    @router.get("/integration")
    async def integration(request: Request):
        return {"protocolVersion": "1",
                "apiPrefix": request.scope.get("root_path") or "",
                "projectKey": os.environ.get("UNSTRUCT_TO_ONTO_PROJECT_KEY", ""),
                "workspace": getattr(rag, "workspace", "default"),
                "schemaVersion": "2.0"}

    return router
