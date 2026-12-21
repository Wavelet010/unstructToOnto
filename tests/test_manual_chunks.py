"""Manual layout integration: real registry/API, native storage spies."""
from copy import deepcopy
import pytest
from test_reviews import two_chunks,start,action,url,ok,items,profile_ref
from test_ontology import rag,client_for,upload
from test_profiles import config,save
from test_extraction import SOURCE,mock_model,extract
from test_jobs import job
from unstruct_to_onto.extraction_result import locate,InvalidExtraction

BASIS="native_parsed_document_unicode_codepoints"


def preview(client,s,ids,layout=0,status=200):
    return ok(client.post(url(s,"/chunk-edits/preview"),
              json={"chunks":items(*ids),"expected_layout_revision":layout}),status)


def apply(client,s,ids,p,cuts=(),layout=0,status=200):
    return ok(client.post(url(s,"/chunk-edits"),json={"chunks":items(*ids),
              "expected_layout_revision":layout,"preview_hash":p["preview_hash"],"cuts":list(cuts)}),status)


def page(client,s):
    return ok(client.get(url(s,"/chunks")))


def status(client,s):
    return ok(client.get(url(s,"/extraction-status")))


def test_split_preserves_native_and_unaffected_success(two_chunks):
    rag,data=two_chunks
    data["c1"]["content"]="前导摘要😀。重要事件。"
    data["c2"]["content"]=SOURCE
    data["c1"]["parsed_source_span"]={"start":100,"end":100+len(data["c1"]["content"]),"basis":BASIS}
    original=deepcopy(data)
    llm=mock_model(rag)
    with client_for(rag) as client:
        v=upload(client)["version"]
        p=save(client,config(v))
        s=start(client)
        action(client,s,"c1",0,"skip")
        action(client,s,"c2",0,"profile",profile=profile_ref(p))
        action(client,s,"c2",1,"confirm")
        old=extract(client,s,("c2",2))[0]
        assert old["state"]=="succeeded"
        prev=preview(client,s,[("c1",1)])
        cut=prev["text"].index("重要")
        edited=apply(client,s,[("c1",1)],prev,[cut])
        a,b=edited["new_chunk_ids"]
        assert edited["retired_chunk_ids"]==["c1"] and edited["layout_revision"]==1
        rows=page(client,s)
        assert rows["layout_revision"]==1 and rows["total"]==3
        assert [r["chunk"]["chunk_id"] for r in rows["chunks"]]==[a,b,"c2"]
        assert "".join(r["chunk"]["content"] for r in rows["chunks"][:2])==original["c1"]["content"]
        assert rows["chunks"][1]["chunk"]["parsed_source_span"]["start"]==100+cut
        assert rows["chunks"][0]["review"]["state"]=="pending"
        assert status(client,s)["remaining"]==2 and status(client,s)["current_complete"]==1
        assert data==original and rag.doc_status.get_by_id.return_value["chunks_list"]==["c1","c2"]
        ok(client.post(url(s,"/fusion"),json={}),409)
        action(client,s,a,0,"skip")
        action(client,s,b,0,"skip")
        fused=ok(client.post(url(s,"/fusion"),json={}))
        assert fused["coverage"]=={"total_chunks":3,"extracted_chunks":1,"skipped_chunks":2}
        assert llm.await_count==1
        assert old["attempt_id"] in [x["attempt_id"] for x in fused["sources"]]
        assert ok(client.get(url(s,"/chunk-edits")))[0]["retired_chunk_ids"]==["c1"]
    with client_for(rag) as client:
        assert page(client,s)["chunks"][0]["chunk"]["chunk_id"]==a
        data["c1"]["content"]="changed source"
        ok(client.get(url(s,"/chunks")),409)


def test_merge_verified_overlap_and_evidence(two_chunks):
    rag,data=two_chunks
    source="设备 D-001 位于 Z-001，温度31.5℃。"
    cut=source.index("Z-001")
    data["c1"]["content"]=source[:cut+5]
    data["c2"]["content"]=source[cut:]
    for cid,start_offset in [("c1",0),("c2",cut)]:
        data[cid]["parsed_source_span"]={"start":start_offset,"end":start_offset+len(data[cid]["content"]),"basis":BASIS}
    llm=mock_model(rag)
    with client_for(rag) as client:
        v=upload(client)["version"]
        p=save(client,config(v))
        s=start(client)
        prev=preview(client,s,[("c1",0),("c2",0)])
        assert prev["text"]==source
        edited=apply(client,s,[("c1",0),("c2",0)],prev)
        cid=edited["new_chunk_ids"][0]
        row=page(client,s)["chunks"][0]["chunk"]
        assert row["content"]==source and row["parsed_source_span"]["end"]==len(source)
        action(client,s,cid,0,"profile",profile=profile_ref(p))
        action(client,s,cid,1,"confirm")
        out=extract(client,s,(cid,2))[0]
        assert out["state"]=="succeeded",out
        ev=out["result"]["relations"][0]["evidence"]
        assert ev["native_source_spans"] and ev["document_spans"]
        fused=ok(client.post(url(s,"/fusion"),json={}))
        assert fused["relations"][0]["evidence"][0]["native_source_spans"]
        assert llm.await_count==1
        ok(client.get(url(s,"/chunks/c1/final")),404)


def test_unverified_merge_rejects_synthetic_evidence_and_split_again(two_chunks):
    rag,data=two_chunks
    data["c1"]["content"]="甲😀"
    data["c2"]["content"]="乙"
    with client_for(rag) as client:
        upload(client);s=start(client)
        prev=preview(client,s,[("c1",0),("c2",0)])
        assert prev["text"]=="甲😀\n乙"
        edit=apply(client,s,[("c1",0),("c2",0)],prev)
        cid=edit["new_chunk_ids"][0]
        row=page(client,s)["chunks"][0]["chunk"]
        assert "parsed_source_span" not in row
        with pytest.raises(InvalidExtraction,match="artificial"):
            locate(row["content"],"😀\n乙",source_segments=row["source_segments"])
        ev=locate(row["content"],"乙",source_segments=row["source_segments"])
        assert ev["native_source_spans"][0]["native_spans"][0]["native_chunk_id"]=="c2"
        prev=preview(client,s,[(cid,0)],1)
        edit2=apply(client,s,[(cid,0)],prev,[2],1)
        assert edit2["layout_revision"]==2
        assert [r["chunk"]["content"] for r in page(client,s)["chunks"]]==["甲😀","乙"]


def test_reject_stale_locked_nonadjacent_and_bad_cuts(two_chunks):
    rag,data=two_chunks
    with client_for(rag) as client:
        upload(client);s=start(client)
        prev=preview(client,s,[("c1",0)])
        apply(client,s,[("c1",0)],prev,[0],status=422)
        apply(client,s,[("c1",0)],prev,[3,2],status=422)
        apply(client,s,[("c1",0)],prev,[],status=422)
        action(client,s,"c1",0,"skip")
        apply(client,s,[("c1",0)],prev,[3],status=409)
        action(client,s,"c1",1,"lock")
        preview(client,s,[("c1",2)])
        preview(client,s,[("c2",0),("c1",2)],status=422)
        assert page(client,s)["total"]==2 and not ok(client.get(url(s,"/chunk-edits")))


def test_unchanged_selected_chunk_retained(two_chunks):
    rag,data=two_chunks
    data["c1"]["content"]="甲乙"
    data["c2"]["content"]="丙丁"
    with client_for(rag) as client:
        upload(client);s=start(client)
        action(client,s,"c2",0,"skip")
        prev=preview(client,s,[("c1",0),("c2",1)])
        edit=apply(client,s,[("c1",0),("c2",1)],prev,[1,2])
        assert edit["retained_chunk_ids"]==["c2"]
        assert edit["retired_chunk_ids"]==["c1"]
        assert page(client,s)["chunks"][-1]["review"]["state"]=="skipped"
        assert status(client,s)["skipped"]==1


def test_old_facts_retired_and_history_visible(two_chunks):
    rag,data=two_chunks
    data["c1"]["content"]=SOURCE
    llm=mock_model(rag)
    with client_for(rag) as client:
        v=upload(client)["version"];p=save(client,config(v));s=start(client)
        action(client,s,"c1",0,"profile",profile=profile_ref(p))
        action(client,s,"c1",1,"confirm")
        action(client,s,"c2",0,"skip")
        old=extract(client,s,("c1",2))[0]
        prev=preview(client,s,[("c1",2)])
        edit=apply(client,s,[("c1",2)],prev,[5])
        assert status(client,s)["confirmed"]==0
        # Explicitly skipped c2 is complete; neither replacement chunk has results.
        assert status(client,s)["current_complete"]==1
        assert status(client,s)["current_missing"]==2
        assert ok(client.get(url(s,"/chunks/c1/extraction-history")))[0]["attempt_id"]==old["attempt_id"]
        for cid in edit["new_chunk_ids"]:
            action(client,s,cid,0,"skip")
        fused=ok(client.post(url(s,"/fusion"),json={}))
        assert not fused["entities"] and not fused["relations"]
        assert llm.await_count==1


def test_document_job_reuses_overlay(two_chunks):
    pytest.importorskip("faiss")
    rag,data=two_chunks
    data["c1"]["content"]=SOURCE
    data["c2"]["content"]="Other text"
    mock_model(rag)
    with client_for(rag) as client:
        v=upload(client)["version"];p=save(client,config(v));s=start(client,mode="fixed",fixed_profile=profile_ref(p))
        prev=preview(client,s,[("c1",0),("c2",0)])
        edit=apply(client,s,[("c1",0),("c2",0)],prev)
        result=job(client,s,"auto")
        assert result["state"]=="completed",result
        assert result["progress"]["total"]==1
        assert ok(client.post(url(s,"/fusion"),json={}))["coverage"]["total_chunks"]==1


def test_active_job_and_running_attempt_fence_edit(two_chunks):
    from unstruct_to_onto.runtime import get_runtime
    rag,data=two_chunks
    data["c1"]["content"]=SOURCE
    mock_model(rag)
    with client_for(rag) as client:
        v=upload(client)["version"];p=save(client,config(v));s=start(client)
        action(client,s,"c1",0,"profile",profile=profile_ref(p))
        action(client,s,"c1",1,"confirm")
        action(client,s,"c2",0,"skip")
        prev=preview(client,s,[("c1",2)])
        rt=get_runtime(rag)
        jobs=rt.jobs().registry
        active=jobs.create(s["review_id"],"extract")
        apply(client,s,[("c1",2)],prev,[5],status=409)
        jobs.cancel(s["review_id"],active["job_id"],abandon=True)
        er=rt.extraction().registry
        record=page(client,s)["chunks"][0]["review"]
        reserved=er.begin(s["review_id"],[(record,{"execution_key":"test-reservation"})],force=True)[0][0]
        assert reserved["state"]=="running"
        apply(client,s,[("c1",2)],prev,[5],status=409)
        er.abandon(s["review_id"],reserved["attempt_id"])
        result=apply(client,s,[("c1",2)],prev,[5])
        assert result["layout_revision"]==1
        assert er.finish(s["review_id"],reserved["attempt_id"],"succeeded",result={})["state"]=="abandoned"


def test_stale_preview_and_stale_layout_rejected(two_chunks):
    rag,data=two_chunks
    with client_for(rag) as client:
        upload(client);s=start(client)
        prev=preview(client,s,[("c1",0)])
        data["c1"]["content"]="Changed observation"
        apply(client,s,[("c1",0)],prev,[3],status=409)
        prev=preview(client,s,[("c1",0)])
        result=apply(client,s,[("c1",0)],prev,[3])
        assert result["layout_revision"]==1
        preview(client,s,[("c2",0)],0,status=409)
        assert page(client,s)["total"]==3


def test_limits_and_generated_text(two_chunks):
    from types import SimpleNamespace
    rag,data=two_chunks
    rag.tokenizer=SimpleNamespace(encode=lambda text:list(text))
    rag.embedding_token_limit=10
    data["c1"]["content"]="123456789012"
    data["c2"]["content"]="generated"
    data["c2"]["sidecar"]={"type":"drawing"}
    with client_for(rag) as client:
        upload(client);s=start(client)
        preview(client,s,[("c2",0)],status=422)
        prev=preview(client,s,[("c1",0)])
        edited=apply(client,s,[("c1",0)],prev,[1])
        rows=page(client,s)["chunks"]
        assert [r["chunk"]["tokens"] for r in rows[:2]]==[1,11]
        assert edited["total"]==3


def test_old_export_snapshot_cannot_be_downloaded_after_edit(two_chunks):
    rag,data=two_chunks
    data["c1"]["content"]=SOURCE
    llm=mock_model(rag)
    with client_for(rag) as client:
        v=upload(client)["version"];p=save(client,config(v));s=start(client)
        action(client,s,"c1",0,"profile",profile=profile_ref(p))
        action(client,s,"c1",1,"confirm")
        action(client,s,"c2",0,"skip")
        extract(client,s,("c1",2))
        old=ok(client.post(url(s,"/fusion"),json={}))
        prev=preview(client,s,[("c1",2)])
        edit=apply(client,s,[("c1",2)],prev,[5])
        for cid in edit["new_chunk_ids"]:
            action(client,s,cid,0,"skip")
        ok(client.post(url(s,"/fusion"),json={"expected_snapshot_id":old["snapshot_id"]}),409)
        current=ok(client.post(url(s,"/fusion"),json={}))
        assert current["snapshot_id"]!=old["snapshot_id"] and not current["entities"]
        assert llm.await_count==1


def test_multi_evidence_recovers_verified_join(two_chunks):
    from unstruct_to_onto.extraction_result import locate_parts
    rag,data=two_chunks
    data["c1"]["content"]="甲😀"
    data["c2"]["content"]="乙"
    with client_for(rag) as client:
        upload(client);s=start(client)
        prev=preview(client,s,[("c1",0),("c2",0)])
        apply(client,s,[("c1",0),("c2",0)],prev)
        row=page(client,s)["chunks"][0]["chunk"]
        evidence=locate_parts(row["content"],"😀\n乙",source_segments=row["source_segments"])
        assert [x["quote"] for x in evidence["fragments"]]==["😀","乙"]
