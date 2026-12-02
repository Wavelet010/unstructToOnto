"""Profile configuration, frozen schema preview, and ranking preview endpoints."""
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import Field
from starlette.concurrency import run_in_threadpool
from .ontology_registry import OntologyNotFound
from .ontology_schema import InvalidOntology
from .ontology_index import IncompatibleScope, IndexUnavailable
from .profile_models import StrictModel, Identifier, Version, ProfileWrite, ProfileCopy
from .profile_registry import ProfileRegistry, ProfileNotFound, ProfileConflict
from .profile_validation import InvalidProfile
from .profile_index import ProfileIndex


class ProfileMatchRequest(StrictModel):
    text: str = Field(min_length=1, max_length=32000)
    ontology_ids: list[Identifier] = Field(min_length=1, max_length=32)
    top_k: int = Field(10, ge=1, le=50)
    threshold: float = Field(0.3, ge=-1, le=1)


def create_profile_routes(get_registry, get_index):
    router = APIRouter(prefix="/profiles")
    registry = None
    index = None

    def profiles():
        nonlocal registry
        if registry is None:
            registry = ProfileRegistry(get_registry())
        return registry

    async def call(method, *args):
        try:
            return await run_in_threadpool(lambda: getattr(profiles(), method)(*args))
        except (InvalidProfile, InvalidOntology) as exc:
            raise HTTPException(422, str(exc)) from exc
        except (ProfileNotFound, OntologyNotFound) as exc:
            raise HTTPException(404, "Profile or ontology revision not found") from exc
        except ProfileConflict as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.get("")
    async def list_profiles():
        return await call("list")

    @router.post("/match")
    async def match_profiles(request: ProfileMatchRequest):
        nonlocal index
        scope = sorted(set(request.ontology_ids))
        schemas, active = await call("eligible_snapshot", scope)
        if index is None:
            index = ProfileIndex(get_index())
        try:
            result = await index.match(schemas, active, request.text, request.top_k, request.threshold)
        except IncompatibleScope as exc:
            raise HTTPException(422, str(exc)) from exc
        except IndexUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        try:
            current, current_profiles = await call("eligible_snapshot", scope)
        except HTTPException as exc:
            if exc.status_code == 404:
                raise HTTPException(409, "Scope changed during matching; retry") from exc
            raise
        if ([s["version"] for s in schemas] != [s["version"] for s in current]
                or [(p["profile_id"], p["version"]) for p in active] !=
                [(p["profile_id"], p["version"]) for p in current_profiles]):
            raise HTTPException(409, "Scope or profile changed during matching; retry")
        return result

    @router.put("/{profile_id}")
    async def put_profile(profile_id: Identifier, request: ProfileWrite):
        return await call("put", profile_id, request.config, request.expected_version)

    @router.get("/{profile_id}")
    async def get_profile(profile_id: Identifier, version: Version | None = None):
        return await call("get", profile_id, version)

    @router.get("/{profile_id}/versions")
    async def get_versions(profile_id: Identifier):
        return await call("versions", profile_id)

    @router.get("/{profile_id}/preview")
    async def preview(profile_id: Identifier, version: Version | None = None):
        return await call("preview", profile_id, version)

    @router.post("/{profile_id}/copy")
    async def copy_profile(profile_id: Identifier, request: ProfileCopy):
        return await call("copy", profile_id, request.target_id, request.name, request.version)

    @router.delete("/{profile_id}", status_code=204)
    async def deactivate(profile_id: Identifier, expected_version: Version = Query(...)):
        await call("deactivate", profile_id, expected_version)
        return Response(status_code=204)

    return router
