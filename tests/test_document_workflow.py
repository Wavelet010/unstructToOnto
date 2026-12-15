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


def test_native_rechunk_dispatch_and_source_offsets(two_chunks,monkeypatch):
    import sys
    from types import ModuleType,SimpleNamespace
    from unittest.mock import AsyncMock
    rag,_=two_chunks
    source="甲乙。丙丁。"
    rag.full_docs=SimpleNamespace(get_by_id=AsyncMock(return_value={"content":source,"parse_format":"raw"}))
    rag.tokenizer=SimpleNamespace(encode=lambda text:list(text))
    rag.embedding_token_limit=100
    pipeline=ModuleType("lightrag.utils_pipeline")
    pipeline.strip_lightrag_doc_prefix=lambda t,f:t
    monkeypatch.setitem(sys.modules,"lightrag.utils_pipeline",pipeline)
    chunker=ModuleType("lightrag.chunker")
    calls=[]
    def split(tok,text,size,**kwargs):
        calls.append(kwargs)
        assert text==source
        return [{"content":text[:3],"_source_span":{"start":0,"end":3}},
                {"content":text[3:],"_source_span":{"start":3,"end":6}}]
    async def semantic(*args,**kwargs):
        return split(*args,**kwargs)
    def structure(tok,text,size,**kwargs):
        calls.append(kwargs)
        # Native S omits heading text and may leave trailing source text.
        return [{"content":"乙。","heading":"甲"},{"content":"丙"}]
    chunker.chunking_by_fixed_token=chunker.chunking_by_recursive_character=chunker.chunking_by_paragraph_semantic=split
    chunker.chunking_by_structure=structure
    chunker.chunking_by_semantic_vector=semantic
    monkeypatch.setitem(sys.modules,"lightrag.chunker",chunker)
    utils=ModuleType("lightrag.utils")
    utils.enforce_chunk_token_limit_before_embedding=lambda chunks,*args:chunks
    monkeypatch.setitem(sys.modules,"lightrag.utils",utils)
    import unstruct_to_onto.hybrid_chunking as hybrid
    monkeypatch.setattr(hybrid,"chunking_by_hierarchical_event",split)
    with client_for(rag) as client:
        upload(client);s=start(client,mode="full")
        src=ok(client.get(url(s,"/source")))
        for layout,strategy in enumerate(("F","R","V","P","S","H")):
            edit=ok(client.post(url(s,"/rechunk"),json={"source_hash":src["source_hash"],
                "expected_layout_revision":layout,"strategy":strategy,"chunk_token_size":32,"overlap":0}))
            page=ok(client.get(url(s,"/chunks")))
            expected=["甲乙。","丙","丁。"] if strategy=="S" else ["甲乙。","丙丁。"]
            assert edit["total"]==len(expected)
            assert [r["chunk"]["content"] for r in page["chunks"]]==expected
            assert [r["chunk"]["parsed_source_span"]["start"] for r in page["chunks"]]==([0,3,4] if strategy=="S" else [0,3])
            assert ok(client.get(url(s)))["chunk_strategy"]["strategy"]==strategy
        assert len(calls)==6


def test_profile_below_threshold_uses_default_but_embedding_failure_is_not_no_match(two_chunks):
    pytest.importorskip("faiss")
    rag,_=two_chunks
    with client_for(rag) as client:
        v=upload(client)["version"]
        cfg=config(v,"Unrelated")
        cfg["description"]="Unrelated"
        cfg["matching_instruction"]=""
        cfg["keywords"]=[]
        cfg["examples"]=[]
        save(client,cfg)
        s=start(client,mode="profile_default",default_prompt="fallback",profile_threshold=0.9)
        r=ok(client.post(url(s,"/match"),json={"chunks":items(("c1",0))}))[0]
        assert r["assignment"]["origin"]=="automatic_default"
        assert r["assignment"]["extraction_instruction"]=="fallback"
        assert r["candidates"]["profiles"]["candidates"][0]["above_threshold"] is False
        rag.embedding_func.fail=True
        ok(client.post(url(s,"/match"),json={"chunks":items(("c2",0))}),503)
        assert ok(client.get(url(s,"/chunks")))["chunks"][1]["review"]["state"]=="pending"

def test_subset_mode_allows_manual_scope_not_profile(two_chunks):
    pytest.importorskip("faiss")
    rag,_=two_chunks
    with client_for(rag) as client:
        v=upload(client)["version"]
        p=save(client,config(v))
        s=start(client,mode="subset")
        r=ok(client.post(url(s,"/match"),json={"chunks":items(("c1",0))}))[0]
        assert r["assignment"]["origin"]=="automatic_ontology"
        assert not r["candidates"]["profiles"]["candidates"]
        action(client,s,"c1",1,"profile",status=422,profile=profile_ref(p))
        changed=action(client,s,"c1",1,"custom",selections=p["config"]["ontologies"])
        assert changed["assignment"]["origin"]=="manual_custom"


def test_subset_default_prompt_and_explicit_rematch(two_chunks):
    pytest.importorskip("faiss")
    rag,_=two_chunks
    with client_for(rag) as client:
        upload(client)
        s=start(client,mode="subset",default_prompt="仅抽取原文事实")
        r=ok(client.post(url(s,"/match"),json={"chunks":items(("c1",0))}))[0]
        assert r["assignment"]["extraction_instruction"]=="仅抽取原文事实"
        action(client,s,"c1",1,"confirm")
        r=ok(client.post(url(s,"/match"),json={"chunks":items(("c1",2)),"replace_existing":True}))[0]
        assert r["state"]=="draft" and r["revision"]==3


def test_manual_subset_switch_without_presets(two_chunks):
    pytest.importorskip("faiss")
    rag,_=two_chunks
    with client_for(rag) as client:
        upload(client)
        s=start(client,mode="profile_default",ontology_threshold=-1)
        r=ok(client.post(url(s,"/match"),json={"chunks":items(("c1",0))}))[0]
        assert r["assignment"]["origin"]=="automatic_default"
        r=action(client,s,"c1",1,"ontology")
        assert r["assignment"]["origin"]=="manual_ontology"
        assert r["assignment"]["selections"]


def test_whole_document_fixed_preset_uses_same_scope_without_embedding(two_chunks):
    from test_jobs import job
    rag,data=two_chunks
    data["c1"]["content"]=data["c2"]["content"]=SOURCE
    model=mock_model(rag)
    with client_for(rag) as client:
        v=upload(client)["version"]
        cfg=config(v)
        cfg["scope_policy"]="expand"
        profile=save(client,cfg)
        s=start(client,mode="full")
        updated=ok(client.put(url(s,"/strategy"),json={"mode":"full","fixed_profile":profile_ref(profile),
                      "expected_layout_revision":0,"expected_strategy_revision":0}))
        assert updated["config"]["fixed_profile"]==profile_ref(profile)
        matched=ok(client.post(url(s,"/match"),json={"chunks":items(("c1",1),("c2",1))}))
        assert matched[0]["assignment"]==matched[1]["assignment"]
        for r in matched:
            assert r["assignment"]["origin"]=="automatic_fixed"
            assert r["assignment"]["profile"]==profile_ref(profile)
            assert r["assignment"]["selections"]==cfg["ontologies"]
            assert r["assignment"]["extraction_instruction"]==cfg["extraction_instruction"]
            assert not r["assignment"]["expanded"]
        ok(client.post(url(s,"/batch-action"),json={"action":"confirm","chunks":items(("c1",2),("c2",2))}))
        done=job(client,s,"extract")
        assert done["state"]=="completed",done
        assert model.await_count==2 and not rag.embedding_func.calls
        changed=ok(client.put(url(s,"/strategy"),json={"mode":"full","fixed_profile":None,
                      "expected_layout_revision":0,"expected_strategy_revision":1}))
        assert changed["config"]["fixed_profile"] is None
        assert all(r["review"]["state"]=="pending" for r in ok(client.get(url(s,"/chunks")))["chunks"])


def test_whole_document_preset_direct_queue(two_chunks):
    rag,data=two_chunks
    data["c1"]["content"]=SOURCE
    model=mock_model(rag)
    with client_for(rag) as client:
        v=upload(client)["version"]
        profile=save(client,config(v))
        s=start(client,mode="full",fixed_profile=profile_ref(profile))
        out=ok(client.post(url(s,"/extract-queue"),json={"chunks":items(("c1",0))}),202)
        assert out[0]["profile"]==profile_ref(profile)
        assert model.await_count==1 and not rag.embedding_func.calls
