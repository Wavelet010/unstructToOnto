import asyncio
import json
from unittest.mock import AsyncMock
import pytest
from fastapi import HTTPException
from test_ontology import rag, client_for, upload, SECOND
from test_reviews import two_chunks, profile_ref, ok
from test_profiles import config, save
from test_extraction import mock_model,SOURCE
from unstruct_to_onto.runtime import get_runtime
from unstruct_to_onto.native_upload import validate_upload_plan,reserve_upload_plan
from unstruct_to_onto.upload_service import UploadPlan
from unstruct_to_onto.review_registry import ReviewConflict

TRACK="upload_test"


def setup(client,rag,data,operation="match"):
    data["c1"]["content"]=SOURCE
    data["c2"]["content"]=SOURCE
    v=upload(client)["version"]
    p=save(client,config(v))
    plan={"scope":[{"ontology_id":"devices","version":v}],
        "review":{"ontology_ids":["devices"],"mode":"fixed","fixed_profile":profile_ref(p)},
        "operation":operation}
    status=rag.doc_status.get_by_id.return_value
    status["track_id"]=TRACK
    rag.aget_docs_by_track_id=AsyncMock(return_value={"d1":object()})
    return plan,status


def reserve(rag,plan):
    parsed=asyncio.run(validate_upload_plan(rag,json.dumps(plan)))
    return asyncio.run(reserve_upload_plan(rag,TRACK,"a.txt",parsed))


def execute(rag):
    return asyncio.run(get_runtime(rag).uploads().execute(TRACK,timeout=2,poll_interval=0))


def detail(client):
    return ok(client.get("/ontology/uploads/"+TRACK))


def test_native_intent_match_and_idempotency(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        plan,status=setup(client,rag,data)
        assert reserve(rag,plan)["state"]=="queued"
        # Native pipeline can return early. Wait for actual processed status.
        rag.aget_docs_by_track_id.side_effect=[{},{"d1":object()},{"d1":object()}]
        status["status"]="processing"
        calls=0
        async def get(doc_id):
            nonlocal calls
            calls+=1
            if calls>=2:status["status"]="processed"
            return status
        rag.doc_status.get_by_id.side_effect=get
        execute(rag)
        result=detail(client)
        assert result["state"]=="linked",result
        assert result["job"]["state"]=="awaiting_review",result
        assert result["job"]["progress"]["matched"]==2
        assert not llm.called
        sessions=ok(client.get("/ontology/documents/d1/reviews"))
        assert len(sessions)==1 and sessions[0]["review_id"]==result["review_id"]
        assert result["plan"]["scope"]==plan["scope"]
        execute(rag)
        assert len(ok(client.get("/ontology/documents/d1/reviews")))==1
        assert client.post("/ontology/uploads/"+TRACK+"/retry").status_code==409
        listing=ok(client.get("/ontology/uploads"))
        assert listing["total"]==1 and listing["items"][0]["track_id"]==TRACK
        assert get_runtime(rag).index() is get_runtime(rag).reviews().ontology_index


def test_auto_handoff_and_current_export(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        plan,_=setup(client,rag,data,"auto")
        reserve(rag,plan)
        execute(rag)
        result=detail(client)
        assert result["state"]=="linked",result
        assert result["job"]["state"]=="completed",result
        assert llm.await_count==2
        assert ok(client.post("/ontology/reviews/"+result["review_id"]+"/fusion",json={}))["complete"]


@pytest.mark.parametrize("failure",["version","duplicate","failed","wrong_mode"])
def test_stale_or_failed_native_upload_never_links(two_chunks,failure):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        plan,status=setup(client,rag,data,"auto")
        reserve(rag,plan)
        if failure=="version":
            response=client.post("/ontology/schemas",data={"ontology_id":"devices","expected_version":plan["scope"][0]["version"]},
                files={"file":("device.ttl",SECOND,"text/turtle")})
            assert response.status_code==200
        elif failure=="duplicate":status["metadata"]["is_duplicate"]=True
        elif failure=="failed":status["status"]="failed"
        else:status["metadata"]["skip_kg"]=False
        execute(rag)
        assert detail(client)["state"]=="failed"
        assert not ok(client.get("/ontology/documents/d1/reviews"))
        assert not llm.called


def test_validate_before_native_write(two_chunks):
    rag,data=two_chunks
    with client_for(rag) as client:
        plan,_=setup(client,rag,data)
        for invalid,code in [("bad",422),(json.dumps({**plan,"scope":[]}),422),
            (json.dumps({**plan,"scope":[{"ontology_id":"devices","version":"0"*64}]}),409)]:
            with pytest.raises(HTTPException) as error:
                asyncio.run(validate_upload_plan(rag,invalid))
            assert error.value.status_code==code
        assert asyncio.run(validate_upload_plan(rag,None)) is None
        assert ok(client.get("/ontology/uploads"))["total"]==0


def test_claim_fencing_and_atomic_rollback(two_chunks,monkeypatch):
    rag,data=two_chunks
    with client_for(rag) as client:
        plan,status=setup(client,rag,data)
        reserve(rag,plan)
        service=get_runtime(rag).uploads()
        reg=service.registry
        old,_=reg.claim(TRACK)
        reg.reset(TRACK)
        current,_=reg.claim(TRACK)
        snap=(status["updated_at"],status["content_hash"],tuple(status["chunks_list"]))
        assert reg.link(TRACK,old,"d1",snap) is None
        assert reg.owns(TRACK,current)
        original=reg.jobs._create
        def fail(*args):
            raise RuntimeError("test atomic rollback")
        monkeypatch.setattr(reg.jobs,"_create",fail)
        with pytest.raises(RuntimeError):
            reg.link(TRACK,current,"d1",snap)
        assert not ok(client.get("/ontology/documents/d1/reviews"))
        assert reg.detail(TRACK)["state"]=="waiting"
        monkeypatch.setattr(reg.jobs,"_create",original)
        # Explicit retry fences the old token and dispatches real M7 job.
        assert client.post("/ontology/uploads/"+TRACK+"/retry").status_code==202
        assert detail(client)["state"]=="linked"
        assert reg.link(TRACK,current,"d1",snap) is None
        assert len(ok(client.get("/ontology/documents/d1/reviews")))==1


def test_timeout_and_retry_never_selects_other_track(two_chunks):
    rag,data=two_chunks
    with client_for(rag) as client:
        plan,status=setup(client,rag,data)
        reserve(rag,plan)
        status["track_id"]="different"
        asyncio.run(get_runtime(rag).uploads().execute(TRACK,timeout=0.02,poll_interval=0.001))
        assert detail(client)["state"]=="failed"
        assert not ok(client.get("/ontology/documents/d1/reviews"))
        status["track_id"]=TRACK
        assert client.post("/ontology/uploads/"+TRACK+"/retry").status_code==202
        assert detail(client)["state"]=="linked"
