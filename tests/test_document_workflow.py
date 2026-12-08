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
