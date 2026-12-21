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
def test_invalid_response_preserves_valid_facts(two_chunks,fault):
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
        if fault == "empty":
            assert out["state"] == "failed" and out["result"] is None
        else:
            assert out["state"] == "succeeded", out
            result = out["result"]
            assert result["entities"]
            if fault not in ("bad_value", "extra_field"):
                assert result["complete"] is False
                assert result["diagnostics"]["records"]
            else:
                assert result.get("complete", True)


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
        assert out["state"]=="succeeded" and out["result"] is not None


def test_token_budget_and_generated_source_rejected(two_chunks,monkeypatch):
    rag,data=two_chunks
    llm=mock_model(rag)
    class Tokenizer:
        def encode(self,text): return list(text)
    rag.tokenizer=Tokenizer()
    monkeypatch.setenv("MAX_EXTRACT_INPUT_TOKENS","10")
    with client_for(rag) as client:
        s,_,_=setup(client,rag,data)
        failed=extract(client,s,("c1",2))[0]
        assert failed["state"]=="failed" and "budget" in failed["error"]
        assert not llm.called
        assert ok(client.get(url(s,"/chunks/c1/extraction-history")))[0]["attempt_id"]==failed["attempt_id"]
        # A separate review of a generated multimodal chunk cannot be used as raw evidence.
        data["c1"]["sidecar"]={"type":"image","id":"image1"}
        fresh=start(client)
        p=ok(client.get("/ontology/profiles/inspection"))
        action(client,fresh,"c1",0,"profile",profile=profile_ref(p))
        action(client,fresh,"c1",1,"confirm")
        action(client,fresh,"c2",0,"skip")
        assert extract(client,fresh,("c1",2))[0]["state"]=="failed"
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
        assert initial["ready"] and initial["current_complete"]==1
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
        assert failed["state"] == "succeeded"
        assert not failed["result"]["complete"]
        assert "Unknown schema identifier" in failed["result"]["diagnostics"]["records"][0]["reason"]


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


@pytest.mark.parametrize("name,evidence", [
    ("设备D-001", "设备 D-001"),
    ("设备 D-001", "D-001 位于 Z-001"),
    ("D-001号设备", "设备 D-001"),
])
def test_entity_name_can_be_integrated_without_verbatim_evidence(two_chunks, name, evidence):
    rag, data = two_chunks
    response = rows()
    response[0]["entity"] = name
    response[0]["evidence"] = evidence
    response[2]["entity"] = name
    response[3]["subject"] = name
    assert name not in evidence
    mock_model(rag, encode(response))
    with client_for(rag) as client:
        s, _, _ = setup(client, rag, data)
        out = extract(client, s, ("c1", 2))[0]
        assert out["state"] == "succeeded", out
        entity = out["result"]["entities"][0]
        assert entity["name"] == name
        assert entity["evidence"]["quote"] == evidence
        assert entity["attributes"][0]["value"] == 31.5
        assert out["result"]["relations"][0]["source"] == entity["id"]
        for span in entity["evidence"]["spans"]:
            assert SOURCE[span["start"]:span["end"]] == evidence


def test_normalized_name_does_not_allow_fabricated_evidence(two_chunks):
    rag, data = two_chunks
    response = rows()
    response[0]["entity"] = "设备D-001"
    response[0]["evidence"] = "设备于今日发生告警"
    response[2]["entity"] = response[0]["entity"]
    response[3]["subject"] = response[0]["entity"]
    mock_model(rag, encode(response))
    with client_for(rag) as client:
        s, _, _ = setup(client, rag, data)
        out = extract(client, s, ("c1", 2))[0]
        assert out["state"] == "succeeded"
        assert not out["result"]["complete"]
        assert [e["id"] for e in out["result"]["entities"]] == ["z1"]
        assert not out["result"]["relations"]
        assert "evidence" in out["result"]["diagnostics"]["records"][0]["reason"].lower()


def test_alias_reference_normalized_value_and_evidence(two_chunks):
    rag, data = two_chunks
    response = rows()
    response[0]["entity"] = "设备D-001"
    response[0]["entity_type"] = "device"
    response[2]["attribute"] = "TEMPERATURE"
    response[2]["value"] = "31.5"
    response[2]["evidence"] = "温度 31.5℃"
    mock_model(rag, encode(response))
    with client_for(rag) as client:
        s, _, _ = setup(client, rag, data)
        result = extract(client, s, ("c1", 2))[0]["result"]
        assert result.get("complete", True)
        assert result["entities"][0]["attributes"][0]["value"] == 31.5
        assert result["entities"][0]["attributes"][0]["evidence"]["quote"] == "温度31.5℃"
        assert len(result["relations"]) == 1


def test_input_budget_preview_and_large_source(monkeypatch):
    from unstruct_to_onto.extraction_prompt import compile_prompt, source_text, ExtractionInputError
    monkeypatch.delenv("MAX_EXTRACT_SOURCE_CHARS", raising=False)
    assert len(source_text({"content":"a"*40000})) == 40000
    class Tokenizer:
        def encode(self, text):
            return list(text)
    chunk = {"content": "example"}
    assignment = {"selected_schema": [], "examples": []}
    monkeypatch.setenv("MAX_EXTRACT_INPUT_TOKENS", "10")
    preview = compile_prompt(chunk, assignment, tokenizer=Tokenizer(), preview=True)
    assert preview["over_budget"] and preview["input_tokens"] > 10
    with pytest.raises(ExtractionInputError, match="input .*limit 10"):
        compile_prompt(chunk, assignment, tokenizer=Tokenizer())


@pytest.mark.parametrize("datatype,value,expected", [
    ("date", "2026年1月28日", "2026-01-28"),
    ("dateTime", "2026年1月28日10时30分", "2026-01-28T10:30:00"),
    ("integer", "１２３", 123),
    ("boolean", "是", True),
])
def test_unambiguous_literal_normalization(datatype, value, expected):
    from unstruct_to_onto.extraction_result import normalize_literal
    assert normalize_literal(value, {"range_uris":["http://www.w3.org/2001/XMLSchema#"+datatype]}) == expected


def test_repeated_evidence_does_not_fail():
    from unstruct_to_onto.extraction_result import locate
    evidence = locate("甲" * 300, "甲")
    assert evidence["ambiguous"] and evidence["total_matches"] == 300
    assert len(evidence["spans"]) == 256


def test_prepare_error_isolated_within_batch(two_chunks, monkeypatch):
    from unstruct_to_onto.extraction_service import ExtractionService
    from unstruct_to_onto.extraction_prompt import ExtractionInputError
    rag,data=two_chunks
    llm=mock_model(rag)
    original=ExtractionService.prompt
    def prompt(self,chunk,*args,**kwargs):
        if chunk.get("chunk_id")=="c2":
            raise ExtractionInputError("test budget")
        return original(self,chunk,*args,**kwargs)
    with client_for(rag) as client:
        s,_,_=setup(client,rag,data)
        p=ok(client.get("/ontology/profiles/inspection"))
        action(client,s,"c2",1,"profile",profile=profile_ref(p))
        action(client,s,"c2",2,"confirm")
        monkeypatch.setattr(ExtractionService,"prompt",prompt)
        out=extract(client,s,("c1",2),("c2",3))
        assert [x["state"] for x in out]==["succeeded","failed"]
        assert "test budget" in out[1]["error"] and llm.await_count==1


@pytest.mark.parametrize("layout", ["array", "pretty", "envelope", "same_line"])
def test_model_json_layout_recovery(two_chunks, layout):
    rag,data=two_chunks
    response=rows()
    if layout=="array":
        raw=json.dumps(response[:-1],ensure_ascii=False)
    elif layout=="pretty":
        raw="\n".join(json.dumps(x,ensure_ascii=False,indent=2) for x in response)
    elif layout=="envelope":
        raw=json.dumps({"entities":response[:2],"attributes":[response[2]],"relations":[response[3]]},ensure_ascii=False)
    else:
        raw=" ".join(json.dumps(x,ensure_ascii=False) for x in response)
    mock_model(rag,raw)
    with client_for(rag) as client:
        s,_,_=setup(client,rag,data)
        result=extract(client,s,("c1",2))[0]["result"]
        assert result.get("complete",True) and len(result["entities"])==2 and len(result["relations"])==1


def test_duplicate_canonical_type_alias_and_multi_evidence(two_chunks):
    rag,data=two_chunks
    response=rows()
    response[0]["evidence"]=["设备 D-001","温度31.5℃"]
    response.insert(1,{**response[0],"entity":"设备D-001","entity_type":"device","evidence":"设备 D-001"})
    mock_model(rag,encode(response))
    with client_for(rag) as client:
        s,_,_=setup(client,rag,data)
        result=extract(client,s,("c1",2))[0]["result"]
        assert result.get("complete",True)
        entity=result["entities"][0]
        assert entity["aliases"][0]["name"]=="设备D-001"
        assert len(entity["evidence"]["fragments"])==2
        assert len(result["relations"])==1
        merged=ok(client.post(url(s,"/fusion"),json={}))
        device=next(e for e in merged["entities"] if e["class_uri"]==URI+"Device")
        assert {n["name"] for n in device["names"]}=={"D-001","设备D-001"}
        assert {e["quote"] for e in device["evidence"]}=={"设备 D-001","温度31.5℃"}


def test_literal_formats_and_explicit_unit():
    from unstruct_to_onto.extraction_result import normalize_literal, split_numeric_unit
    decimal={"range_uris":["http://www.w3.org/2001/XMLSchema#decimal"]}
    dt={"range_uris":["http://www.w3.org/2001/XMLSchema#dateTime"]}
    assert normalize_literal("1,000",decimal)==1000
    assert normalize_literal("2026/01/28 10:30",dt)=="2026-01-28T10:30:00"
    assert normalize_literal("2026年1月28日 10:30",dt)=="2026-01-28T10:30:00"
    assert split_numeric_unit("31.5℃",None,decimal)==("31.5","℃")


def test_supplement_and_replace_modes(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,_,_=setup(client,rag,data)
        first=extract(client,s,("c1",2))[0]
        llm.return_value=encode([rows()[0],rows()[-1]])
        def retry(mode):
            return ok(client.post(url(s,"/extract"),json={"chunks":items(("c1",2)),"reextract_mode":mode}))[0]
        second=retry("supplement")
        assert second["state"]=="succeeded"
        assert second["supplemented_from"]==[first["attempt_id"]]
        assert len(second["result"]["entities"])==2 and len(second["result"]["relations"])==1
        assert second["result"]["entities"][0]["attributes"]
        assert second["result"]["entities"][0]["evidence"]["origin_attempt_id"]==first["attempt_id"]
        third=retry("replace")
        assert len(third["result"]["entities"])==1 and third["result"]["relations"]==[]
