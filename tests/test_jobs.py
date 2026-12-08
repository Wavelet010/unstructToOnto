import pytest
from pathlib import Path
from test_ontology import rag,client_for,upload
from test_reviews import two_chunks,start,action,url,ok,profile_ref
from test_profiles import config,save
from test_extraction import mock_model,SOURCE,encode,rows
from unstruct_to_onto.ontology_registry import OntologyRegistry
from unstruct_to_onto.profile_registry import ProfileRegistry
from unstruct_to_onto.review_registry import ReviewRegistry,ReviewConflict
from unstruct_to_onto.job_registry import JobRegistry


def job(client,s,operation):
    response=client.post(url(s,"/jobs"),json={"operation":operation})
    assert response.status_code==202,response.text
    result=ok(client.get(url(s,"/jobs/"+response.json()["job_id"])))
    assert result["job_id"]==response.json()["job_id"]
    return result


def setup(client,rag,data):
    data["c1"]["content"]=SOURCE
    data["c2"]["content"]=SOURCE
    v=upload(client)["version"]
    p=save(client,config(v))
    s=start(client,mode="fixed",fixed_profile=profile_ref(p))
    return s,p


def test_auto_document_job_and_reuse(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,p=setup(client,rag,data)
        result=job(client,s,"auto")
        assert result["state"]=="completed",result
        assert result["progress"]["matched"]==2
        assert result["progress"]["auto_confirmed"]==2
        assert result["progress"]["extracted"]==2
        assert llm.await_count==2
        again=job(client,s,"extract")
        assert again["state"]=="completed",again
        assert again["progress"]["reused"]==2
        assert llm.await_count==2
        assert ok(client.post(url(s,"/fusion"),json={}))["complete"]


def test_manual_draft_never_auto_confirmed(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,p=setup(client,rag,data)
        action(client,s,"c1",0,"profile",profile=profile_ref(p))
        result=job(client,s,"match")
        assert result["state"]=="awaiting_review",result
        assert result["progress"]["matched"]==1
        result=job(client,s,"auto")
        assert result["state"]=="awaiting_review",result
        assert result["progress"]["auto_confirmed"]==1
        assert not llm.called
        page=ok(client.get(url(s,"/chunks")))["chunks"]
        assert page[0]["review"]["state"]=="draft"
        assert page[1]["review"]["state"]=="confirmed"
        action(client,s,"c1",1,"confirm")
        assert job(client,s,"extract")["state"]=="completed"


def test_failed_attempt_retry_and_blank_source(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag,"bad jsonl")
    with client_for(rag) as client:
        s,p=setup(client,rag,data)
        data["c2"]["content"]=" "
        result=job(client,s,"auto")
        assert result["state"]=="awaiting_review",result
        assert result["progress"]["remaining_review"]==1
        assert not llm.called
        action(client,s,"c2",0,"skip")
        result=job(client,s,"extract")
        assert result["state"]=="failed",result
        assert result["progress"]["failed"]==1
        llm.return_value=encode(rows())
        result=job(client,s,"extract")
        assert result["state"]=="completed",result
        assert result["progress"]["skipped"]==1


def test_job_registry_duplicate_cancel_and_abandon(two_chunks):
    rag,data=two_chunks
    with client_for(rag) as client:
        s,p=setup(client,rag,data)
        registry=JobRegistry(ReviewRegistry(ProfileRegistry(OntologyRegistry(
            Path(rag.working_dir)/rag.workspace/"ontology-registry.sqlite3"))))
        first=registry.create(s["review_id"],"match")
        with pytest.raises(ReviewConflict):
            registry.create(s["review_id"],"auto")
        claimed=registry.claim(s["review_id"],first["job_id"])
        assert claimed["state"]=="running"
        assert registry.claim(s["review_id"],first["job_id"]) is None
        assert registry.cancel(s["review_id"],first["job_id"])["state"]=="cancel_requested"
        assert registry.update(s["review_id"],first["job_id"],"matching",claimed["progress"])["state"]=="canceled"
        second=registry.create(s["review_id"],"extract")
        assert registry.cancel(s["review_id"],second["job_id"],abandon=True)["state"]=="abandoned"
        assert registry.claim(s["review_id"],second["job_id"]) is None
        assert len(registry.list(s["review_id"]))==2


def test_generated_drawing_is_never_auto_confirmed(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,p=setup(client,rag,data)
        data["c2"]["sidecar"]={"type":"drawing"}
        result=job(client,s,"auto")
        assert result["state"]=="awaiting_review",result
        assert result["progress"]["matched"]==1
        assert result["progress"]["auto_confirmed"]==1
        assert result["progress"]["remaining_review"]==1
        assert not llm.called


def test_extract_job_continues_past_single_chunk_failure(two_chunks):
    rag,data=two_chunks
    calls=0
    async def flaky(*args,**kwargs):
        nonlocal calls
        calls+=1
        return "bad jsonl" if calls==1 else encode(rows())
    rag.role_llm_funcs={"extract":flaky}
    rag.llm_model_name="test-extract"
    with client_for(rag) as client:
        s,_=setup(client,rag,data)
        result=job(client,s,"auto")
        assert result["state"]=="failed",result
        assert result["progress"]["failed"]==1
        assert result["progress"]["extracted"]==1
        assert len(result["progress"]["failed_chunks"])==1
        assert result["progress"]["failed_chunks"][0] in ("c1","c2")
        retry=job(client,s,"extract")
        assert retry["state"]=="completed",retry
        assert retry["progress"]["reused"]==1
        assert retry["progress"]["extracted"]==1
