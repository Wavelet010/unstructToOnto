"""Small hooks for the original native multipart upload; no file I/O here."""
from fastapi import HTTPException
from pydantic import ValidationError
from .runtime import get_runtime
from .upload_service import UploadPlan
from .review_registry import ReviewConflict
from .ontology_registry import OntologyNotFound
from .profile_validation import InvalidProfile


async def validate_upload_plan(rag, raw):
    if raw is None:
        return None
    if len(raw.encode("utf-8"))>65536:
        raise HTTPException(422,"Ontology upload plan exceeds 64 KiB")
    try:
        plan=UploadPlan.model_validate_json(raw)
        await get_runtime(rag).uploads().call("validate",plan)
        return plan
    except (ValidationError,InvalidProfile) as exc:
        raise HTTPException(422,str(exc)) from exc
    except (ReviewConflict,OntologyNotFound) as exc:
        raise HTTPException(409,str(exc)) from exc


async def reserve_upload_plan(rag, track_id, filename, plan):
    try:
        return await get_runtime(rag).uploads().call("reserve",track_id,filename,plan)
    except (ReviewConflict,OntologyNotFound) as exc:
        raise HTTPException(409,str(exc)) from exc
    except InvalidProfile as exc:
        raise HTTPException(422,str(exc)) from exc


async def complete_upload_plan(rag,track_id):
    await get_runtime(rag).uploads().execute(track_id)
