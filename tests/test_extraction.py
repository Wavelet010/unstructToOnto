import json
from copy import deepcopy
from unittest.mock import AsyncMock
import pytest
from test_ontology import rag, client_for, upload, SECOND
from test_profiles import config, save, URI
from test_reviews import two_chunks, start, action, url, items, profile_ref, ok

SOURCE = "设备 D-001 位于 Z-001，温度31.5℃。"


def rows():
    return [
        {"type":"entity","ontology_id":"devices","id":"d1","entity":"D-001","entity_type":URI+"Device","evidence":"设备 D-001"},
        {"type":"entity","ontology_id":"devices","id":"z1","entity":"Z-001","entity_type":URI+"Zone","evidence":"位于 Z-001"},
        {"type":"attribute","ontology_id":"devices","entity_id":"d1","entity":"D-001","entity_type":URI+"Device",
         "attribute":URI+"temperature","value":31.5,"unit":"℃","evidence":"温度31.5℃"},
        {"type":"relationship","ontology_id":"devices","subject_id":"d1","subject":"D-001","subject_type":URI+"Device",
         "relation":URI+"locatedIn","object_id":"z1","object":"Z-001","object_type":URI+"Zone",
         "evidence":"D-001 位于 Z-001"},
        {"type":"end"},
    ]


def encode(records):
    return "\n".join(json.dumps(x, ensure_ascii=False) for x in records)


def setup(client, rag, data, *, ready=True):
    data["c1"]["content"] = SOURCE
    data["c2"]["content"] = "其他记录"
    version = upload(client)["version"]
    p = save(client, config(version))
    s = start(client)
    action(client,s,"c1",0,"profile",profile=profile_ref(p))
    action(client,s,"c1",1,"confirm")
    if ready:
        action(client,s,"c2",0,"skip")
    return s,p,version


def mock_model(rag, raw=None):
    llm = AsyncMock(return_value=encode(rows()) if raw is None else raw)
    rag.role_llm_funcs = {"extract":llm}
    rag.llm_model_name = "test-extract"
    return llm


def extract(client,s,*pairs,force=False,status=200):
    return ok(client.post(url(s,"/extract"),json={"chunks":items(*pairs),"force":force}),status)


def test_prompt_preview_and_real_adapter_result(two_chunks):
    rag,data = two_chunks
    llm = mock_model(rag)
    with client_for(rag) as client:
        s,p,v = setup(client,rag,data)
        preview = ok(client.get(url(s,"/chunks/c1/prompt")))
        payload = json.loads(preview["user_prompt"].split("\n",1)[1])
        assert payload["current_source"] == SOURCE
        assert "Device" in payload["ontology_scope"][0]["classes"]
        assert "datatype_properties" not in payload["ontology_scope"][0]
        assert payload["ontology_scope"][0]["classes"]["Device"]["allowed_attributes"][0]["id"] == "temperature"
        assert payload["extraction_instruction"] == p["config"]["extraction_instruction"]
        assert {e["kind"] for e in payload["examples_not_evidence"]} == {"positive","negative"}
        assert not llm.called
        out = extract(client,s,("c1",2),("c2",1))
        success,skipped = out
        assert success["state"] == "succeeded",success
        assert skipped["state"] == "skipped" and skipped["result"] is None
        assert llm.await_count == 1
        assert llm.call_args.args[0] == preview["user_prompt"]
        assert llm.call_args.kwargs["system_prompt"] == preview["system_prompt"]
        assert success["prompt_hash"] == preview["prompt_hash"]
        assert not rag.embedding_func.calls
        result = success["result"]
        d,z = result["entities"]
        assert d["class_uri"] == URI+"Device"
        assert d["attributes"][0]["value"] == 31.5
        assert d["attributes"][0]["unit"] == "℃"
        assert result["relations"][0]["source"] == d["id"]
        assert result["relations"][0]["target"] == z["id"]
        for e in [d["evidence"],d["attributes"][0]["evidence"],z["evidence"],result["relations"][0]["evidence"]]:
            for span in e["spans"]:
                assert SOURCE[span["start"]:span["end"]] == e["quote"]
        assert success["source"]["sidecar"] == data["c1"]["sidecar"]
        current = ok(client.get(url(s,"/extractions")))["chunks"]
        assert current[0]["current"]["attempt_id"] == success["attempt_id"]
        again = extract(client,s,("c1",2))[0]
        assert again["attempt_id"] == success["attempt_id"] and llm.await_count == 1
        retry = extract(client,s,("c1",2),force=True)[0]
        assert retry["attempt_id"] != success["attempt_id"] and llm.await_count == 2
        assert len(ok(client.get(url(s,"/chunks/c1/extraction-history")))) == 2
    with client_for(rag) as client:
        assert ok(client.get(url(s,"/extractions")))["chunks"][0]["current"]["attempt_id"] == retry["attempt_id"]


def test_formal_gate_and_model_failure_retry(two_chunks):
    rag,data = two_chunks
    llm = mock_model(rag)
    with client_for(rag) as client:
        s,p,v = setup(client,rag,data,ready=False)
        assert not ok(client.get(url(s,"/extraction-status")))["ready"]
        extract(client,s,("c1",2),status=409)
        assert not llm.called
        action(client,s,"c2",0,"skip")
        llm.side_effect = RuntimeError("private provider error")
        failed = extract(client,s,("c1",2))[0]
        assert failed["state"] == "failed" and failed["result"] is None
        assert "private provider error" not in failed["error"]
        llm.side_effect = None
        succeeded = extract(client,s,("c1",2))[0]
        assert succeeded["state"] == "succeeded"
        assert len(ok(client.get(url(s,"/chunks/c1/extraction-history")))) == 2


@pytest.mark.parametrize("fault",["truncated","bad_line","empty","unknown","fabricated","wrong_type",
                                    "bad_value","wrong_relation","unknown_endpoint","example_only","parent_only","extra_field"])
def test_invalid_response_never_becomes_empty_success(two_chunks,fault):
    rag,data = two_chunks
    response = rows()
    if fault == "truncated":
        raw = encode(response[:-1])
    elif fault == "bad_line":
        raw = encode(response[:-1])+"\n{broken\n"+encode(response[-1:])
    elif fault == "empty":
        raw = ""
    else:
        if fault == "unknown": response[2]["attribute"] = URI+"unknown"
        elif fault == "fabricated": response[2]["evidence"] = "温度99℃"
        elif fault == "wrong_type": response[0]["entity_type"] = URI+"Zone"
        elif fault == "bad_value": response[2]["value"] = "31.5"
        elif fault == "wrong_relation":
            r=response[3]
            for a,b in [("subject","object"),("subject_id","object_id"),("subject_type","object_type")]:
                r[a],r[b]=r[b],r[a]
        elif fault == "unknown_endpoint": response[3]["object_id"]="missing"
        elif fault == "example_only": response[0]["evidence"]="Device D-001"
        elif fault == "parent_only": response[0]["entity_type"]=URI+"Parent"
        elif fault == "extra_field": response[0]["made_up"]="test"
        raw = encode(response)
    mock_model(rag,raw)
    with client_for(rag) as client:
        s,_,_ = setup(client,rag,data)
        out = extract(client,s,("c1",2))[0]
        assert out["state"]=="failed",out
        assert out["result"] is None
        assert ok(client.get(url(s,"/extractions")))["chunks"][0]["current"] is None


def test_explicit_empty_and_isolated_profile_trial(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag,'{"type":"end"}')
    with client_for(rag) as client:
        s,p,_=setup(client,rag,data)
        test=ok(client.post("/ontology/profiles/inspection/trial",json={"text":SOURCE,"version":p["version"],"preview_only":True}))
        assert test["trial"] and not llm.called
        llm.return_value=encode(rows())
        trial=ok(client.post("/ontology/profiles/inspection/trial",json={"text":SOURCE,"version":p["version"]}))
        assert trial["result"]["entities"][0]["name"]=="D-001"
        assert not ok(client.get(url(s,"/chunks/c1/extraction-history")))
        llm.return_value='{"type":"end"}'
        out=extract(client,s,("c1",2))[0]
        assert out["state"]=="succeeded" and out["result"]=={"entities":[],"relations":[]}


def test_source_mutation_during_model_is_stale(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,_,_=setup(client,rag,data)
        async def mutate(*args,**kwargs):
            data["c1"]["content"]="different source"
            return encode(rows())
        llm.side_effect=mutate
        out=extract(client,s,("c1",2))[0]
        assert out["state"]=="stale" and out["result"] is None


def test_revision_change_and_local_reextract(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,p,v=setup(client,rag,data)
        old=extract(client,s,("c1",2),("c2",1))
        action(client,s,"c1",2,"lock")
        assert ok(client.get(url(s,"/extractions")))["chunks"][0]["current"]["attempt_id"]==old[0]["attempt_id"]
        action(client,s,"c1",3,"unlock")
        scope=[{"ontology_id":"devices","version":v,"classes":[{"uri":URI+"Device","attributes":[]}],"relations":[]}]
        action(client,s,"c1",4,"custom",selections=scope)
        action(client,s,"c1",5,"confirm")
        current=ok(client.get(url(s,"/extractions")))["chunks"]
        assert current[0]["current"] is None
        assert current[1]["current"]["attempt_id"]==old[1]["attempt_id"]
        llm.return_value=encode([rows()[0],{"type":"end"}])
        new=extract(client,s,("c1",6))[0]
        assert new["state"]=="succeeded"
        assert new["result"]["entities"][0]["attributes"]==[]
        assert ok(client.get(url(s,"/extractions")))["chunks"][1]["current"]["attempt_id"]==old[1]["attempt_id"]


def test_ontology_change_before_publish(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,_,version=setup(client,rag,data)
        from unstruct_to_onto.ontology_registry import OntologyRegistry
        from pathlib import Path
        async def mutate(*args,**kwargs):
            registry=OntologyRegistry(Path(rag.working_dir)/rag.workspace/"ontology-registry.sqlite3")
            registry.put("devices",SECOND,version)
            return encode(rows())
        llm.side_effect=mutate
        out=extract(client,s,("c1",2))[0]
        assert out["state"]=="stale" and out["result"] is None


def test_token_budget_and_generated_source_rejected(two_chunks,monkeypatch):
    rag,data=two_chunks
    llm=mock_model(rag)
    class Tokenizer:
        def encode(self,text): return list(text)
    rag.tokenizer=Tokenizer()
    monkeypatch.setenv("MAX_EXTRACT_INPUT_TOKENS","10")
    with client_for(rag) as client:
        s,_,_=setup(client,rag,data)
        extract(client,s,("c1",2),status=422)
        assert not llm.called
        assert not ok(client.get(url(s,"/chunks/c1/extraction-history")))
        # A separate review of a generated multimodal chunk cannot be used as raw evidence.
        data["c1"]["sidecar"]={"type":"image","id":"image1"}
        fresh=start(client)
        p=ok(client.get("/ontology/profiles/inspection"))
        action(client,fresh,"c1",0,"profile",profile=profile_ref(p))
        action(client,fresh,"c1",1,"confirm")
        action(client,fresh,"c2",0,"skip")
        extract(client,fresh,("c1",2),status=422)
        assert not llm.called


def test_ambiguous_evidence_and_normalization_no_identity_merge():
    from unstruct_to_onto.extraction_result import locate
    from unstruct_to_onto.trustgraph_core.entity_normalizer import normalize_entity_name
    evidence=locate("设备A、设备A","设备A")
    assert evidence["ambiguous"] and evidence["spans"]==[{"start":0,"end":3},{"start":4,"end":7}]
    assert normalize_entity_name("A/B")==normalize_entity_name("AB")


def test_model_switch_cache_does_not_return_noncurrent_success(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,_,_=setup(client,rag,data)
        first=extract(client,s,("c1",2))[0]
        assert first["state"]=="succeeded"
        rag.llm_model_name="other-model"
        second=extract(client,s,("c1",2))[0]
        assert second["state"]=="succeeded" and second["attempt_id"]!=first["attempt_id"]
        rag.llm_model_name="test-extract"
        third=extract(client,s,("c1",2))[0]
        assert third["state"]=="succeeded" and third["attempt_id"]!=first["attempt_id"]
        assert ok(client.get(url(s,"/extractions")))["chunks"][0]["current"]["attempt_id"]==third["attempt_id"]
        assert llm.await_count==3


def test_progress_and_failed_forced_retry_retains_current(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,_,_=setup(client,rag,data)
        initial=ok(client.get(url(s,"/extraction-status")))
        assert initial["ready"] and initial["current_complete"]==0
        first=extract(client,s,("c1",2),("c2",1))
        progress=ok(client.get(url(s,"/extraction-status")))
        assert progress["current_complete"]==2 and progress["current_missing"]==0
        llm.return_value="bad response"
        failed=extract(client,s,("c1",2),force=True)[0]
        assert failed["state"]=="failed"
        progress=ok(client.get(url(s,"/extraction-status")))
        assert progress["current_complete"]==2 and progress["latest_failed"]==1
        assert ok(client.get(url(s,"/extractions")))["chunks"][0]["current"]["attempt_id"]==first[0]["attempt_id"]


def test_abandoned_attempt_cannot_publish_and_review_revision_cas(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,_,_=setup(client,rag,data)
        from pathlib import Path
        from unstruct_to_onto.ontology_registry import OntologyRegistry
        from unstruct_to_onto.profile_registry import ProfileRegistry
        from unstruct_to_onto.review_registry import ReviewRegistry
        from unstruct_to_onto.extraction_registry import ExtractionRegistry
        path=Path(rag.working_dir)/rag.workspace/"ontology-registry.sqlite3"
        registry=ExtractionRegistry(ReviewRegistry(ProfileRegistry(OntologyRegistry(path))))
        # Simulate explicit release of an in-flight reservation, without creating a second LLM client.
        async def abandon(*args,**kwargs):
            attempt=registry.history(s["review_id"],"c1")[0]
            assert attempt["state"]=="running"
            registry.abandon(s["review_id"],attempt["attempt_id"])
            return encode(rows())
        llm.side_effect=abandon
        out=extract(client,s,("c1",2))[0]
        assert out["state"]=="abandoned" and out["result"] is None
        async def revise(*args,**kwargs):
            with registry.ontologies._connect() as db:
                db.execute("BEGIN IMMEDIATE")
                session=registry.reviews._session(db,s["review_id"])
                record=registry.reviews._record(db,session,"c1")
            record["locked"]=True
            registry.reviews.save(s["review_id"],[(record["revision"],record,False)])
            return encode(rows())
        llm.side_effect=revise
        out=extract(client,s,("c1",2))[0]
        assert out["state"]=="stale" and out["result"] is None
        llm.side_effect=None
        assert extract(client,s,("c1",3))[0]["state"]=="succeeded"


def test_reset_does_not_resurrect_old_facts(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,p,v=setup(client,rag,data)
        old=extract(client,s,("c1",2))[0]
        action(client,s,"c1",2,"reset")
        assert ok(client.get(url(s,"/extractions")))["chunks"][0]["current"] is None
        action(client,s,"c1",3,"profile",profile=profile_ref(p))
        action(client,s,"c1",4,"confirm")
        assert ok(client.get(url(s,"/extractions")))["chunks"][0]["current"] is None
        ok(client.post(url(s,"/fusion"),json={}),409)
        current=extract(client,s,("c1",5))[0]
        assert current["attempt_id"]!=old["attempt_id"] and llm.await_count==2
        assert len(ok(client.get(url(s,"/chunks/c1/extraction-history"))))==2
        action(client,s,"c1",5,"lock")
        assert ok(client.get(url(s,"/extractions")))["chunks"][0]["current"]["attempt_id"]==current["attempt_id"]


def test_document_evidence_mapping(two_chunks):
    from unstruct_to_onto.extraction_result import locate
    rag,data=two_chunks
    mock_model(rag)
    with client_for(rag) as client:
        data["c1"]["parsed_source_span"]={"start":100,"end":100+len(SOURCE),
            "basis":"native_parsed_document_unicode_codepoints"}
        s,p,v=setup(client,rag,data)
        out=extract(client,s,("c1",2))[0]
        assert out["state"]=="succeeded",out
        ev=out["result"]["entities"][0]["evidence"]
        assert ev["document_offset_basis"]=="native_parsed_document_unicode_codepoints"
        assert ev["document_spans"]==[{"start":100+x["start"],"end":100+x["end"]} for x in ev["spans"]]
        assert out["source"]["parsed_source_span"]["start"]==100
        assert "document_spans" not in locate(SOURCE,"D-001",{"start":100,"end":101,"basis":"native_parsed_document_unicode_codepoints"})
        assert "document_spans" not in locate(SOURCE,"D-001")


def test_partial_extract_and_document_summaries(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,_,_=setup(client,rag,data,ready=False)
        out=ok(client.post(url(s,"/extract"),json={"chunks":items(("c1",2)),"force":False,"allow_partial":True}))[0]
        assert out["state"]=="succeeded",out
        assert llm.await_count==1
        ok(client.post(url(s,"/fusion"),json={}),409)
        summaries=ok(client.post("/ontology/documents/summaries",json={"document_ids":["d1","missing-doc"]}))
        assert summaries["missing-doc"] is None
        assert summaries["d1"]["review_id"]==s["review_id"]
        assert summaries["d1"]["ready"] is False
        assert summaries["d1"]["current_complete"]==1 and summaries["d1"]["total"]==2


def test_profile_draft_trial_does_not_publish_version(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        v=upload(client)["version"]
        cfg=config(v)
        preview=ok(client.post("/ontology/profiles/trial-draft",json={"config":cfg,"text":SOURCE,"preview_only":True}))
        assert preview["trial"] and preview["draft"] and not llm.called
        out=ok(client.post("/ontology/profiles/trial-draft",json={"config":cfg,"text":SOURCE,"preview_only":False}))
        assert out["result"]["entities"][0]["name"]=="D-001"
        assert ok(client.get("/ontology/profiles"))==[]


def test_semantic_short_ids_end_to_end(two_chunks):
    rag, data = two_chunks
    short = rows()
    for row in short:
        for field in ("entity_type", "subject_type", "object_type", "attribute", "relation"):
            if field in row:
                row[field] = row[field].removeprefix(URI)
    llm = mock_model(rag, encode(short))
    with client_for(rag) as client:
        s, _, _ = setup(client, rag, data)
        preview = ok(client.get(url(s, "/chunks/c1/prompt")))
        payload = json.loads(preview["user_prompt"].split("\n", 1)[1])
        scope = payload["ontology_scope"][0]
        assert "version" not in scope
        assert scope["classes"]["Device"]["labels"] == ["device"]
        assert scope["classes"]["Device"]["allowed_attributes"][0]["datatypes"] == ["xsd:decimal"]
        assert scope["object_properties"]["locatedIn"]["domain"] == ["Device"]
        assert scope["object_properties"]["locatedIn"]["range"] == ["Zone"]
        for example in payload["examples_not_evidence"]:
            for line in example["expected_jsonl"].splitlines():
                fact = json.loads(line)
                for field in ("entity_type", "subject_type", "object_type", "attribute", "relation"):
                    if field in fact:
                        assert not fact[field].startswith(URI)
        result = extract(client, s, ("c1", 2))[0]
        assert result["state"] == "succeeded", result
        assert result["result"]["entities"][0]["class_uri"] == URI + "Device"
        assert result["result"]["entities"][0]["attributes"][0]["uri"] == URI + "temperature"
        assert result["result"]["relations"][0]["uri"] == URI + "locatedIn"
        assert result["result"]["entities"][0]["attributes"][0]["evidence"]["quote"] == "温度31.5℃"
        short[2]["attribute"] = "unknown"
        llm.return_value = encode(short)
        failed = extract(client, s, ("c1", 2), force=True)[0]
        assert failed["state"] == "failed"
        assert "Unknown schema identifier" in failed["error"]


def test_compact_schema_collision_and_scoped_round_trip():
    from unstruct_to_onto.extraction_prompt import schema_ids, map_fact_ids, compact_scope
    a, b = "https://a.example/#Device", "https://b.example/#Device"
    reserved = "https://a.example/#Device_2"
    c = {"uri": a, "labels": [{"value": "设备", "lang": "zh"}], "comment": "设备定义",
         "parent_uris": [b], "allowed_attributes": []}
    scope = {"ontology_id": "a", "classes": [c, {"uri": reserved, "allowed_attributes": []}],
             "ancestor_context": [{"uri": b}], "relations": []}
    other = {"ontology_id": "b", "classes": [{"uri": b, "allowed_attributes": []}],
             "ancestor_context": [], "relations": []}
    assignment = {"selected_schema": [scope, other]}
    ids = schema_ids(assignment)
    assert len(set(ids["a"].values())) == 3
    assert ids["a"][reserved] == "Device_2"
    assert ids["b"][b] == "Device"
    assert ids["a"][a] != ids["a"][b]
    view = compact_scope(scope, ids["a"])
    assert view["classes"][ids["a"][a]]["parents"] == [ids["a"][b]]
    assert view["classes"][ids["a"][a]]["comment"] == "设备定义"
    facts = [{"type": "entity", "ontology_id": "a", "entity_type": a, "entity": "Device",
              "evidence": a}, {"type": "entity", "ontology_id": "b", "entity_type": b}]
    compact = map_fact_ids(facts, assignment, compact=True)
    assert compact[0]["evidence"] == a and compact[0]["entity"] == "Device"
    assert map_fact_ids(compact, assignment) == facts


def test_compact_prompt_fits_budget_that_redundant_schema_exceeds(monkeypatch):
    from unstruct_to_onto.extraction_prompt import compile_prompt
    from unstruct_to_onto.review_registry import canonical
    from unstruct_to_onto.trustgraph_core.extraction_core import ExtractionCore
    from types import SimpleNamespace
    ns = "https://example.org/archive/catalogue/ontology#"
    attr = {"uri": ns+"identifier", "labels": [{"value": "编号", "lang": "zh"}],
            "comment": "馆藏对象的唯一登记编号", "domain_uris": [],
            "range_uris": ["http://www.w3.org/2001/XMLSchema#string"],
            "parent_uris": [], "equivalent_uris": [], "inverse_uris": [],
            "domain": "", "range": "string", "functional": False, "subclass_of": "", "inverse_of": ""}
    classes = [{"uri": ns+f"Record{i}", "labels": [{"value": f"记录{i}", "lang": "zh"}],
                "comment": "档案记录", "allowed_attributes": [attr], "parent_uris": [],
                "equivalent_uris": [], "domain_uris": [], "range_uris": [], "inverse_uris": [],
                "domain": "", "range": "", "functional": False, "subclass_of": "", "inverse_of": ""}
               for i in range(30)]
    scope = {"ontology_id": "archive", "version": "v1", "classes": classes,
             "relations": [], "ancestor_context": []}
    assignment = {"selected_schema": [scope], "examples": []}
    chunk = {"content": "馆藏档案登记。"}
    # A deterministic character-counting tokenizer tests the budget gate itself,
    # not the actual Qwen token count. The old full schema alone exceeds the budget.
    class Tokenizer:
        def encode(self, text):
            return list(text)
    old = ExtractionCore().build_extraction_variables(chunk["content"], SimpleNamespace(
        classes={c["uri"]: c for c in classes}, object_properties={},
        datatype_properties={attr["uri"]: attr}))
    monkeypatch.setenv("MAX_EXTRACT_INPUT_TOKENS", "0")
    preview = compile_prompt(chunk, assignment, tokenizer=Tokenizer())
    assert preview["input_tokens"] < len(canonical(old))
    monkeypatch.setenv("MAX_EXTRACT_INPUT_TOKENS", str(preview["input_tokens"]))
    assert compile_prompt(chunk, assignment, tokenizer=Tokenizer())["input_tokens"] == preview["input_tokens"]
    payload = json.loads(preview["user_prompt"].split("\n", 1)[1])
    assert len(payload["ontology_scope"][0]["classes"]) == 30
    assert all(c["allowed_attributes"][0]["comment"] == attr["comment"]
               for c in payload["ontology_scope"][0]["classes"].values())


def test_exact_labels_resolve_only_within_selected_class():
    from unstruct_to_onto.extraction_prompt import map_fact_ids, ExtractionInputError
    ns = "https://example.org/archive#"
    def term(name, label):
        return {"uri": ns + name, "labels": [{"value": label, "lang": "zh"}]}
    a = term("Record", "档案")
    a["allowed_attributes"] = [term("archiveDate", "日期"), term("identifier", "编号")]
    b = term("Object", "对象")
    b["allowed_attributes"] = [term("objectDate", "日期")]
    relation = term("references", "引用")
    scope = {"ontology_id": "archive", "classes": [a, b], "relations": [relation],
             "ancestor_context": []}
    assignment = {"selected_schema": [scope]}
    fact = {"type": "attribute", "ontology_id": "archive", "entity_type": "档案",
            "attribute": "日期", "value": "2026-01-28", "evidence": "日期"}
    result = map_fact_ids([fact], assignment)[0]
    assert result["entity_type"] == ns + "Record"
    assert result["attribute"] == ns + "archiveDate"
    assert result["evidence"] == "日期"
    result = map_fact_ids([dict(fact, entity_type="对象")], assignment)[0]
    assert result["attribute"] == ns + "objectDate"
    rel = {"type": "relationship", "ontology_id": "archive",
           "subject_type": "档案", "object_type": "对象", "relation": "引用"}
    assert map_fact_ids([rel], assignment)[0]["relation"] == ns + "references"
    with pytest.raises(ExtractionInputError, match="objectDate.*class=Record"):
        map_fact_ids([dict(fact, attribute="objectDate")], assignment)
    with pytest.raises(ExtractionInputError, match="madeUp.*class=Record"):
        map_fact_ids([dict(fact, attribute="madeUp")], assignment)
    a["allowed_attributes"].append(term("anotherDate", "日期"))
    with pytest.raises(ExtractionInputError, match="Ambiguous schema identifier in attribute"):
        map_fact_ids([fact], assignment)
    assert map_fact_ids([dict(fact, attribute="archiveDate")], assignment)[0]["attribute"] == ns+"archiveDate"


def test_model_display_labels_round_trip(two_chunks):
    rag, data = two_chunks
    # Existing fixture labels are 'device' and 'zone'; exact display labels
    # are accepted even when different from the case-sensitive semantic ID.
    output = rows()
    for row in output:
        for key in ("entity_type", "subject_type", "object_type"):
            if key in row:
                row[key] = row[key].removeprefix(URI).lower()
    mock_model(rag, encode(output))
    with client_for(rag) as client:
        s, _, _ = setup(client, rag, data)
        result = extract(client, s, ("c1", 2))[0]
        assert result["state"] == "succeeded", result
        assert result["result"]["entities"][0]["class_uri"] == URI + "Device"


def test_qwen3_extraction_nonthinking_prompt_and_request(two_chunks, monkeypatch):
    rag, data = two_chunks
    from unstruct_to_onto.extraction_service import ExtractionService
    monkeypatch.setenv("EXTRACT_DISABLE_THINKING", "true")
    monkeypatch.setattr(ExtractionService, "ollama_think_supported", staticmethod(lambda: True))
    rag.get_llm_role_config = lambda role: {"binding": "ollama", "model": "qwen3:8b", "timeout": 1800}
    llm = mock_model(rag)
    with client_for(rag) as client:
        s, _, _ = setup(client, rag, data)
        preview = ok(client.get(url(s, "/chunks/c1/prompt")))
        assert preview["system_prompt"].endswith("/no_think\n")
        assert preview["model"]["thinking"] == "off"
        out = extract(client, s, ("c1", 2))[0]
        assert out["state"] == "succeeded", out
        assert llm.call_args.kwargs["think"] is False
        assert llm.call_args.kwargs["system_prompt"] == preview["system_prompt"]
        assert out["prompt_hash"] == preview["prompt_hash"]
        monkeypatch.setenv("EXTRACT_DISABLE_THINKING", "false")
        preview = ok(client.get(url(s, "/chunks/c1/prompt")))
        assert "/no_think" not in preview["system_prompt"]
        assert "thinking" not in preview["model"]


def test_qwen3_older_ollama_sdk_uses_prompt_switch(two_chunks, monkeypatch):
    rag, data = two_chunks
    from unstruct_to_onto.extraction_service import ExtractionService
    monkeypatch.setenv("EXTRACT_DISABLE_THINKING", "true")
    monkeypatch.setattr(ExtractionService, "ollama_think_supported", staticmethod(lambda: False))
    rag.get_llm_role_config = lambda role: {"binding": "ollama", "model": "qwen3:8b", "timeout": 1800}
    llm = mock_model(rag)
    with client_for(rag) as client:
        s, _, _ = setup(client, rag, data)
        out = extract(client, s, ("c1", 2))[0]
        assert out["state"] == "succeeded", out
        assert "/no_think" in llm.call_args.kwargs["system_prompt"]
        assert "think" not in llm.call_args.kwargs


def test_read_timeout_reports_role_budget_and_allows_retry(two_chunks):
    import httpx
    rag, data = two_chunks
    rag.get_llm_role_config = lambda role: {"binding": "ollama", "model": "qwen3:8b", "timeout": 1800}
    llm = mock_model(rag)
    with client_for(rag) as client:
        s, _, _ = setup(client, rag, data)
        llm.side_effect = httpx.ReadTimeout("private endpoint")
        failed = extract(client, s, ("c1", 2))[0]
        assert failed["state"] == "failed" and failed["result"] is None
        assert "ReadTimeout" in failed["error"] and "1800s" in failed["error"]
        assert "private endpoint" not in failed["error"]
        assert llm.await_count == 1
        llm.side_effect = None
        assert extract(client, s, ("c1", 2))[0]["state"] == "succeeded"
