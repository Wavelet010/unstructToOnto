from test_reviews import two_chunks,start,action,url,ok,items,profile_ref
from test_ontology import rag,client_for,upload
from test_profiles import config,save,URI
from test_extraction import SOURCE,mock_model
import pytest

def test_full_mode_needs_no_embedding(two_chunks):
    rag,data=two_chunks
    data["c1"]["content"]=SOURCE
    model=mock_model(rag)
    with client_for(rag) as client:
        upload(client)
        s=start(client,mode="full",default_prompt="仅抽取原文事实")
        r=ok(client.post(url(s,"/match"),json={"chunks":items(("c1",0))}))[0]
        assert r["assignment"]["origin"]=="automatic_full"
        assert r["assignment"]["extraction_instruction"]=="仅抽取原文事实"
        assert not rag.embedding_func.calls
        action(client,s,"c1",1,"confirm")
        out=ok(client.post(url(s,"/extract"),json={"chunks":items(("c1",2)),"allow_partial":True}))[0]
        assert out["state"]=="succeeded",out
        assert model.await_count==1

def test_default_fallback_and_manual_preset(two_chunks):
    pytest.importorskip("faiss")
    rag,_=two_chunks
    with client_for(rag) as client:
        version=upload(client)["version"]
        profile=save(client,config(version))
        s=start(client,mode="profile_default",default_prompt="默认提示",profile_threshold=1)
        # No active profile version is eligible after deactivation in a new review.
        s2=start(client,mode="profile_default",default_prompt="默认提示",profile_threshold=0)
        r=ok(client.post(url(s2,"/match"),json={"chunks":items(("c1",0))}))[0]
        assert r["assignment"]["profile"]==profile_ref(profile)
        d=action(client,s2,"c1",1,"default")
        assert d["assignment"]["origin"]=="manual_default" and d["assignment"]["extraction_instruction"]=="默认提示"
        r=action(client,s2,"c1",2,"profile",profile=profile_ref(profile))
        assert r["assignment"]["profile"]==profile_ref(profile)

def test_no_profile_fallback_and_strategy_change(two_chunks):
    rag,_=two_chunks
    with client_for(rag) as client:
        upload(client)
        s=start(client,mode="profile_default",default_prompt="默认")
        r=ok(client.post(url(s,"/match"),json={"chunks":items(("c1",0))}))[0]
        assert r["assignment"]["origin"]=="automatic_default"
        assert not rag.embedding_func.calls
        body={"mode":"full","default_prompt":"新提示","expected_layout_revision":0,"expected_strategy_revision":0}
        updated=ok(client.put(url(s,"/strategy"),json=body))
        assert updated["strategy_revision"]==1
        ok(client.put(url(s,"/strategy"),json=body),409)
        page=ok(client.get(url(s,"/chunks")))
        assert page["chunks"][0]["review"]["revision"]==2
        assert page["chunks"][0]["review"]["state"]=="pending"
        assert page["chunks"][1]["review"]["revision"]==1
        r=ok(client.post(url(s,"/match"),json={"chunks":items(("c1",2))}))[0]
        assert r["assignment"]["extraction_instruction"]=="新提示"


def test_source_range_add_replace_remove(two_chunks,monkeypatch):
    import sys
    from types import ModuleType
    from unittest.mock import AsyncMock
    from copy import deepcopy
    rag,data=two_chunks
    source="甲😀乙。\n丙丁。"
    rag.full_docs=type("Full",(),{"get_by_id":AsyncMock(return_value={"content":source,"parse_format":"raw"})})()
    mod=ModuleType("lightrag.utils_pipeline")
    mod.strip_lightrag_doc_prefix=lambda text,fmt:text
    monkeypatch.setitem(sys.modules,"lightrag.utils_pipeline",mod)
    original=deepcopy(data)
    with client_for(rag) as client:
        upload(client);s=start(client,mode="full")
        src=ok(client.get(url(s,"/source")))
        body={"expected_layout_revision":0,"source_hash":src["source_hash"],"operation":"add","start":1,"end":3}
        added=ok(client.post(url(s,"/source-range"),json=body))
        cid=added["new_chunk_ids"][0]
        assert added["total"]==3
        page=ok(client.get(url(s,"/chunks")))
        assert page["chunks"][-1]["chunk"]["content"]=="😀乙"
        assert page["chunks"][-1]["chunk"]["parsed_source_span"]["start"]==1
        body.update(operation="replace",expected_layout_revision=1,chunk=items((cid,0))[0],start=5,end=8)
        changed=ok(client.post(url(s,"/source-range"),json=body))
        new=changed["new_chunk_ids"][0]
        assert ok(client.get(url(s,"/chunks")))["chunks"][-1]["chunk"]["content"]=="丙丁。"
        body.update(operation="remove",expected_layout_revision=2,chunk=items((new,0))[0])
        removed=ok(client.post(url(s,"/source-range"),json=body))
        assert removed["total"]==2 and data==original
        ok(client.post(url(s,"/source-range"),json=body),409)


def test_extract_queue_independent_chunks(two_chunks):
    rag,data=two_chunks
    data["c1"]["content"]=SOURCE
    data["c2"]["content"]=SOURCE
    llm=mock_model(rag)
    with client_for(rag) as client:
        upload(client);s=start(client,mode="full")
        # Pending full-mode chunks need no explicit match/confirm.
        queued=ok(client.post(url(s,"/extract-queue"),json={"chunks":items(("c1",0))}),202)
        assert queued[0]["phase"]=="queued"
        progress=ok(client.get(url(s,"/chunk-progress")))
        assert progress["c1"]["state"]=="succeeded" and "c2" not in progress
        queued=ok(client.post(url(s,"/extract-queue"),json={"chunks":items(("c2",0))}),202)
        assert queued[0]["chunk_id"]=="c2"
        assert llm.await_count==2 and not rag.embedding_func.calls
        assert ok(client.get(url(s,"/chunk-progress")))["c2"]["state"]=="succeeded"
