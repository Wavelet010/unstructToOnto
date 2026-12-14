from copy import deepcopy
import pytest
import numpy as np
from test_ontology import TTL, SECOND, rag, client_for, upload, ControlledEmbedding
from test_profiles import config, save, URI


@pytest.fixture
def two_chunks(rag):
    status = rag.doc_status.get_by_id.return_value
    status.update(chunks_list=["c1", "c2"], chunks_count=2)
    data = {
        "c1": {"full_doc_id": "d1", "content": "Device observation one", "chunk_order_index": 0,
               "heading": {"heading": "Inspection"}, "sidecar": {"block_ids": ["b1"]}},
        "c2": {"full_doc_id": "d1", "content": "Device observation two", "chunk_order_index": 1},
    }
    rag.text_chunks.get_by_ids.side_effect = lambda ids: [data.get(cid) for cid in ids]
    return rag, data


def ok(response, status=200):
    assert response.status_code == status, response.text
    return response.json()


def start(client, **params):
    return ok(client.post("/ontology/documents/d1/reviews", json={
        "ontology_ids": ["devices"], **params}))


def url(session, suffix=""):
    return "/ontology/reviews/" + session["review_id"] + suffix


def items(*pairs):
    return [{"chunk_id": cid, "expected_revision": rev} for cid, rev in pairs]


def action(client, session, cid, revision, name, status=200, **extra):
    return ok(client.put(url(session, "/chunks/" + cid), json={
        "expected_revision": revision, "action": name, **extra}), status)


def profile_ref(p):
    return {k: p[k] for k in ("profile_id", "version")}


def test_joint_match_review_lock_and_restart(two_chunks):
    pytest.importorskip("faiss")
    rag, data = two_chunks
    with client_for(rag) as client:
        version = upload(client)["version"]
        p = save(client, config(version))
        s = start(client)
        page = ok(client.get(url(s, "/chunks"), params={"offset": 1, "limit": 1}))
        assert page["total"] == 2 and page["chunks"][0]["review"]["revision"] == 0
        assert page["chunks"][0]["chunk"]["content"] == data["c2"]["content"]
        out = ok(client.post(url(s, "/match"), json={"chunks": items(("c1", 0), ("c2", 0))}))
        assert len(out) == 2
        assert len([call for call in rag.embedding_func.calls if call[0] == "query"]) == 1
        assert [call[1] for call in rag.embedding_func.calls if call[0] == "query"] == [[data["c1"]["content"], data["c2"]["content"]]]
        assert len([call for call in rag.embedding_func.calls if call[0] == "document"]) == 2
        first = out[0]
        assert first["state"] == "draft" and first["revision"] == 1
        assert first["candidates"]["ontology"]["candidates"][0]["score"] == pytest.approx(1)
        assert first["assignment"]["profile"] == profile_ref(p)
        assert first["assignment"]["selections"] == p["config"]["ontologies"]
        ok(client.get(url(s, "/chunks/c1/final")), 409)
        first = action(client, s, "c1", 1, "confirm")
        frozen = deepcopy(first["assignment"])
        first = action(client, s, "c1", 2, "lock")
        ok(client.post(url(s, "/match"), json={"chunks": items(("c1", 3))}), 409)
        # A stale revision must still fail; the historical lock no longer does.
        action(client, s, "c1", 2, "skip", 409)
        ok(client.post(url(s, "/apply-profile"), json={
            "chunks": items(("c2", 1), ("c1", 2)), "profile": profile_ref(p)}), 409)
        page = ok(client.get(url(s, "/chunks")))
        assert page["chunks"][1]["review"]["revision"] == 1
        assert page["chunks"][0]["chunk"]["sidecar"] == {"block_ids": ["b1"]}
    with client_for(rag) as client:
        final = ok(client.get(url(s, "/chunks/c1/final")))
        assert final["review"]["assignment"] == frozen and not final["review"]["locked"]
        action(client, s, "c1", 3, "unlock")
        updated = action(client, s, "c1", 4, "skip")
        assert updated["state"] == "skipped"
        ok(client.get(url(s, "/chunks/c1/final")))
        assert ok(client.get(url(s, "/chunks")))["chunks"][1]["review"]["revision"] == 1


def test_manual_profile_outside_topk_and_custom_edit(two_chunks):
    pytest.importorskip("faiss")
    rag, _ = two_chunks
    with client_for(rag) as client:
        version = upload(client)["version"]
        p = save(client, config(version))
        other = config(version, "Unrelated")
        other["examples"] = []
        q = save(client, other, profile_id="outside")
        s = start(client, profile_top_k=1)
        first = ok(client.post(url(s, "/match"), json={"chunks": items(("c1", 0))}))[0]
        assert [v["profile_id"] for v in first["candidates"]["profiles"]["candidates"]] == [p["profile_id"]]
        selected = action(client, s, "c1", 1, "profile", profile=profile_ref(q))
        assert selected["assignment"]["profile"] == profile_ref(q)
        assert selected["candidates"] == first["candidates"]
        ok(client.post(url(s, "/match"), json={"chunks": items(("c1", 2))}), 409)
        # Explicit override narrows scope and excludes incompatible positive example.
        narrow = [{"ontology_id": "devices", "version": version,
                   "classes": [{"uri": URI+"Device", "attributes": []}], "relations": []}]
        edited = action(client, s, "c1", 2, "profile", profile=profile_ref(p), selections=narrow)
        assert edited["assignment"]["selections"] == narrow
        assert [v["id"] for v in edited["assignment"]["examples"]] == ["negative1"]
        assert edited["assignment"]["excluded_examples"][0]["id"] == "positive1"
        wrong = deepcopy(narrow)
        wrong[0]["classes"][0]["uri"] = URI+"Missing"
        action(client, s, "c1", 3, "custom", 422, selections=wrong)
        action(client, s, "c1", 2, "skip", 409)
        reset = action(client, s, "c1", 3, "auto")
        assert reset["assignment"] == first["proposal"]
        assert reset["state"] == "draft"


def test_manual_batch_no_embedding_and_atomic_stale_revision(two_chunks):
    rag, _ = two_chunks
    with client_for(rag) as client:
        version = upload(client)["version"]
        p = save(client, config(version))
        s = start(client)
        out = ok(client.post(url(s, "/apply-profile"), json={
            "chunks": items(("c1", 0), ("c2", 0)), "profile": profile_ref(p)}))
        assert [x["revision"] for x in out] == [1, 1]
        assert not rag.embedding_func.calls
        ok(client.post(url(s, "/apply-profile"), json={
            "chunks": items(("c1", 1), ("c2", 0)), "profile": profile_ref(p)}), 409)
        assert [x["review"]["revision"] for x in ok(client.get(url(s, "/chunks")))["chunks"]] == [1, 1]
        action(client, s, "c1", 1, "confirm")
        assert ok(client.get(url(s, "/chunks/c1/final")))["review"]["state"] == "confirmed"
        assert ok(client.get(url(s, "/chunks")))["chunks"][1]["review"]["state"] == "draft"


def test_scope_version_and_document_content_invalidates(two_chunks):
    rag, data = two_chunks
    with client_for(rag) as client:
        version = upload(client)["version"]
        p = save(client, config(version))
        s = start(client)
        action(client, s, "c1", 0, "profile", profile=profile_ref(p))
        action(client, s, "c1", 1, "confirm")
        # Chunk content may change even if a storage status revision was not updated.
        data["c1"]["content"] = "changed"
        ok(client.get(url(s, "/chunks/c1/final")), 409)
        assert ok(client.get(url(s, "/chunks"), params={"offset":1,"limit":1}))["chunks"][0]["review"]["revision"] == 0
        data["c1"]["content"] = "Device observation one"
        rag.doc_status.get_by_id.return_value["updated_at"] = "v2"
        ok(client.get(url(s, "/chunks/c1/final")), 409)
        rag.doc_status.get_by_id.return_value["updated_at"] = "v1"
        ok(client.post("/ontology/schemas", data={"ontology_id":"devices","expected_version":version},
                       files={"file":("new.ttl",SECOND,"text/turtle")}))
        assert ok(client.get(url(s, "/chunks/c1/final")))["review"]["state"] == "confirmed"


def test_profile_version_change_does_not_rewrite_confirmed_snapshot(two_chunks):
    rag, _ = two_chunks
    with client_for(rag) as client:
        version = upload(client)["version"]
        cfg = config(version)
        p = save(client, cfg)
        s = start(client)
        ok(client.post(url(s, "/apply-profile"), json={"chunks":items(("c1",0),("c2",0)), "profile":profile_ref(p)}))
        action(client, s, "c1", 1, "confirm")
        changed = deepcopy(cfg)
        changed["extraction_instruction"] = "new rules"
        q = save(client, changed, expected=p["version"])
        assert ok(client.get(url(s, "/chunks/c1/final")))["review"]["assignment"]["profile"] == profile_ref(p)
        action(client, s, "c2", 1, "confirm", 409)
        action(client, s, "c2", 1, "profile", profile=profile_ref(q))
        confirmed = action(client, s, "c2", 2, "confirm")
        assert confirmed["assignment"]["extraction_instruction"] == "new rules"


def test_fixed_strict_and_expand_policy(two_chunks):
    pytest.importorskip("faiss")
    rag, _ = two_chunks
    with client_for(rag) as client:
        version = upload(client)["version"]
        cfg = config(version)
        cfg["ontologies"][0]["classes"] = [{"uri":URI+"Device","attributes":[]}]
        cfg["ontologies"][0]["relations"] = []
        cfg["examples"] = []
        p = save(client, cfg)
        s = start(client, mode="fixed", fixed_profile=profile_ref(p))
        first = ok(client.post(url(s, "/match"), json={"chunks":items(("c1",0))}))[0]
        assert first["assignment"]["selections"] == cfg["ontologies"]
        cfg["scope_policy"] = "expand"
        q = save(client, cfg, expected=p["version"])
        new = start(client, mode="fixed", fixed_profile=profile_ref(q))
        second = ok(client.post(url(new, "/match"), json={"chunks":items(("c1",0))}))[0]
        sel = second["assignment"]["selections"][0]
        assert {c["uri"] for c in sel["classes"]} == {URI+"Device",URI+"Zone"}
        assert sel["relations"] == [URI+"locatedIn"]
        assert second["assignment"]["expanded"]


def test_no_match_no_full_fallback(two_chunks):
    pytest.importorskip("faiss")
    rag, _ = two_chunks
    class Orthogonal(ControlledEmbedding):
        async def __call__(self, texts, context):
            if context == "query":
                return np.array([[0,0,1] for _ in texts], dtype=np.float32)
            return await super().__call__(texts, context)
    rag.embedding_func = Orthogonal()
    with client_for(rag) as client:
        version = upload(client)["version"]
        p = save(client, config(version))
        s = start(client, ontology_threshold=0.9, profile_threshold=0.9)
        first = ok(client.post(url(s, "/match"), json={"chunks":items(("c1",0))}))[0]
        assert first["state"] == "pending" and first["assignment"] is None
        action(client, s, "c1", 1, "confirm", 409)
        action(client, s, "c1", 1, "profile", profile=profile_ref(p))


def test_outside_review_scope_rejected(two_chunks):
    rag, _ = two_chunks
    with client_for(rag) as client:
        upload(client)
        other = upload(client, "other", SECOND)
        cfg = config(other["version"])
        cfg["examples"] = []
        cfg["ontologies"] = [{"ontology_id":"other","version":other["version"],
                              "classes":[{"uri":"https://example.org/other#Device","attributes":[]}],"relations":[]}]
        p = save(client, cfg)
        s = start(client)
        action(client, s, "c1", 0, "profile", 409, profile=profile_ref(p))
        action(client, s, "c1", 0, "custom", 422, selections=cfg["ontologies"])
        action(client, s, "unknown", 0, "skip", 404)


def test_match_failure_does_not_commit(two_chunks):
    pytest.importorskip("faiss")
    rag, _ = two_chunks
    with client_for(rag) as client:
        upload(client)
        s = start(client)
        rag.embedding_func.fail = True
        ok(client.post(url(s, "/match"), json={"chunks":items(("c1",0),("c2",0))}), 503)
        assert [x["review"]["revision"] for x in ok(client.get(url(s, "/chunks")))["chunks"]] == [0,0]
        rag.embedding_func.fail = False
        assert len(ok(client.post(url(s, "/match"), json={"chunks":items(("c1",0),("c2",0))}))) == 2


def test_switch_automatic_paths_without_another_model_call(two_chunks):
    pytest.importorskip("faiss")
    rag, _ = two_chunks
    with client_for(rag) as client:
        version = upload(client)["version"]
        p = save(client, config(version))
        s = start(client, mode="ontology")
        action(client, s, "c1", 0, "ontology", 409)
        action(client, s, "c1", 0, "recommended_profile", 409)
        original = ok(client.post(url(s, "/match"), json={"chunks":items(("c1",0))}))[0]
        assert original["assignment"]["origin"] == "automatic_ontology"
        calls = len(rag.embedding_func.calls)
        profile = action(client, s, "c1", 1, "recommended_profile")
        assert profile["assignment"]["profile"] == profile_ref(p)
        ontology = action(client, s, "c1", 2, "ontology")
        assert ontology["assignment"]["profile"] is None
        assert ontology["assignment"]["origin"] == "manual_ontology"
        assert ontology["candidates"] == original["candidates"]
        assert len(rag.embedding_func.calls) == calls
        ok(client.post(url(s, "/match"), json={"chunks":items(("c1",3))}), 409)
        restored = action(client, s, "c1", 3, "auto")
        assert restored["assignment"] == original["proposal"]


def test_strict_manual_scope_and_reset(two_chunks):
    rag,_=two_chunks
    with client_for(rag) as client:
        v=upload(client)["version"]
        full=config(v)
        narrow=deepcopy(full)
        narrow["ontologies"][0]["classes"]=[{"uri":URI+"Device","attributes":[]}]
        narrow["ontologies"][0]["relations"]=[]
        narrow["examples"]=[]
        p=save(client,narrow)
        s=start(client)
        action(client,s,"c1",0,"profile",422,profile=profile_ref(p),selections=full["ontologies"])
        extra_attr=deepcopy(narrow["ontologies"])
        extra_attr[0]["classes"][0]["attributes"]=[URI+"temperature"]
        action(client,s,"c1",0,"profile",422,profile=profile_ref(p),selections=extra_attr)
        a=action(client,s,"c1",0,"profile",profile=profile_ref(p))
        assert a["assignment"]["selections"]==narrow["ontologies"]
        action(client,s,"c1",1,"confirm")
        action(client,s,"c1",2,"lock")
        reset=action(client,s,"c1",3,"reset")
        assert reset["state"]=="pending" and reset["assignment"] is None
        assert reset["proposal"] is None and reset["candidates"] is None
        assert reset["revision"]==4


def test_strict_relation_and_other_ontology_bounds(two_chunks):
    rag,_=two_chunks
    with client_for(rag) as client:
        v=upload(client)["version"]
        other=upload(client,"other",SECOND)
        cfg=config(v)
        cfg["examples"]=[]
        cfg["ontologies"][0]["relations"]=[]
        p=save(client,cfg)
        s=start(client,ontology_ids=["devices","other"])
        relation=deepcopy(cfg["ontologies"])
        relation[0]["relations"]=[URI+"locatedIn"]
        action(client,s,"c1",0,"profile",422,profile=profile_ref(p),selections=relation)
        expanded=deepcopy(cfg["ontologies"])
        expanded.append({"ontology_id":"other","version":other["version"],"classes":[
            {"uri":"https://example.org/other#Device","attributes":[]}],"relations":[]})
        action(client,s,"c1",0,"profile",422,profile=profile_ref(p),selections=expanded)
        cfg["scope_policy"]="expand"
        q=save(client,cfg,expected=p["version"])
        edited=action(client,s,"c1",0,"profile",profile=profile_ref(q),selections=expanded)
        assert edited["assignment"]["selections"]==expanded


def test_reset_rematch(two_chunks):
    pytest.importorskip("faiss")
    rag,_=two_chunks
    with client_for(rag) as client:
        v=upload(client)["version"]
        p=save(client,config(v))
        s=start(client)
        action(client,s,"c1",0,"profile",profile=profile_ref(p))
        action(client,s,"c1",1,"reset")
        result=ok(client.post(url(s,"/match"),json={"chunks":items(("c1",2))}))[0]
        assert result["revision"]==3 and result["state"]=="draft"


def test_batch_action_and_confirm_auto(two_chunks):
    pytest.importorskip("faiss")
    rag,_=two_chunks
    with client_for(rag) as client:
        v=upload(client)["version"]
        p=save(client,config(v))
        s=start(client,mode="fixed",fixed_profile=profile_ref(p))
        ok(client.post(url(s,"/match"),json={"chunks":items(("c1",0),("c2",0))}))
        res=ok(client.post(url(s,"/confirm-auto")))
        assert res["confirmed"]==2 and res["total"]==2
        page=ok(client.get(url(s,"/chunks")))["chunks"]
        assert [c["review"]["state"] for c in page]==["confirmed","confirmed"]
        skipped=ok(client.post(url(s,"/batch-action"),json={"action":"skip","chunks":items(("c1",2),("c2",2))}))
        assert [c["state"] for c in skipped]==["skipped","skipped"]


def test_clone_review_and_heading_context_match(two_chunks):
    pytest.importorskip("faiss")
    rag,data=two_chunks
    data["c1"]["heading_breadcrumb"]="第一章 设备巡检"
    with client_for(rag) as client:
        v1=upload(client)["version"]
        p=save(client,config(v1))
        s1=start(client,mode="ontology",use_heading_context=True)
        matched=ok(client.post(url(s1,"/match"),json={"chunks":items(("c1",0))}))
        assert matched[0]["state"]=="draft"
        assert any("第一章 设备巡检" in text for _,texts in rag.embedding_func.calls for text in texts)
        action(client,s1,"c1",1,"confirm")
        action(client,s1,"c2",0,"skip")
        v2=upload(client,ttl=TTL+b'\nex:Device rdfs:comment "Updated description" .',expected=v1)["version"]
        s2=start(client,mode="ontology",clone_from_review_id=s1["review_id"])
        assert s2["scope"][0]["version"]==v2
        assert s2["clone_summary"]["skipped_cloned"]==1
        assert s2["clone_summary"]["draft_cloned"]==1


def test_blank_chunk_does_not_block_match(two_chunks):
    rag,data=two_chunks
    with client_for(rag) as client:
        upload(client)
        s=start(client,mode="full")
        data["c2"]["content"]="  "
        out=ok(client.post(url(s,"/match"),json={"chunks":items(("c1",0),("c2",0))}))
        assert [x["state"] for x in out]==["draft","skipped"]


def test_frozen_draft_can_confirm_after_ontology_and_profile_update(two_chunks):
    rag,data=two_chunks
    with client_for(rag) as client:
        v=upload(client)["version"]
        p=save(client,config(v))
        s=start(client)
        action(client,s,"c1",0,"profile",profile=profile_ref(p))
        new=ok(client.post("/ontology/schemas",data={"ontology_id":"devices","expected_version":v},
                           files={"file":("new.ttl",TTL+b"ex:Device rdfs:comment \"updated\" .","text/turtle")}))
        save(client,config(new["version"]),expected=p["version"])
        confirmed=action(client,s,"c1",1,"confirm")
        assert confirmed["assignment"]["profile"]==profile_ref(p)
