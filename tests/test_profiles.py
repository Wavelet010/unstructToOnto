from copy import deepcopy
from pathlib import Path
import json
import pytest
from test_ontology import TTL, SECOND, PLATFORM_TTL, rag, client_for, upload

URI = "https://example.org/device#"


def config(version, name="Device inspection"):
    text = "Device D-001 located in Z-001, temperature 31.5."
    return {
        "name": name, "description": "Device inspection and temperature measurements",
        "matching_instruction": "Equipment inspection reports",
        "keywords": ["inspection"], "exclusion_instruction": "Do not extract plans",
        "extraction_instruction": "Preserve the original measurement and its evidence.",
        "scope_policy": "strict",
        "ontologies": [{"ontology_id": "devices", "version": version,
            "classes": [{"uri": URI + "Device", "attributes": [URI + "temperature"]},
                        {"uri": URI + "Zone", "attributes": []}],
            "relations": [URI + "locatedIn"]}],
        "examples": [
            {"id": "positive1", "text": text, "kind": "positive",
             "result": {"entities": [
                {"id": "d", "ontology_id": "devices", "class_uri": URI+"Device",
                 "name": "D-001", "evidence": "Device D-001",
                 "attributes": [{"uri": URI+"temperature", "value": 31.5, "unit": "℃",
                                 "evidence": "temperature 31.5"}]},
                {"id": "z", "ontology_id": "devices", "class_uri": URI+"Zone",
                 "name": "Z-001", "evidence": "Z-001", "attributes": []}],
                "relations": [{"ontology_id": "devices", "uri": URI+"locatedIn",
                               "source": "d", "target": "z", "evidence": "D-001 located in Z-001"}]}},
            {"id": "negative1", "kind": "negative", "text": "Device inspection planned.",
             "result": {"entities": [], "relations": []}, "explanation": "Not observed"}
        ]
    }


def save(client, cfg, profile_id="inspection", expected=None, status=200):
    response = client.put("/ontology/profiles/"+profile_id, json={
        "config": cfg, "expected_version": expected})
    assert response.status_code == status, response.text
    return response.json()


def test_profile_lifecycle(rag):
    with client_for(rag) as client:
        ontology = upload(client)
        original = config(ontology["version"])
        one = save(client, original)
        assert one["eligible"]
        assert save(client, original)["version"] == one["version"]
        changed = deepcopy(original)
        changed["extraction_instruction"] = "Only completed measurements"
        save(client, changed, status=409)
        two = save(client, changed, expected=one["version"])
        assert two["version"] != one["version"]
        versions = client.get("/ontology/profiles/inspection/versions").json()
        assert len(versions) == 2
        old = client.get("/ontology/profiles/inspection", params={"version": one["version"]}).json()
        assert old["config"]["extraction_instruction"] == original["extraction_instruction"]
        assert not old["active"]
        assert client.post("/ontology/profiles/inspection/copy", json={
            "target_id": "inspection-copy", "name": "Copy"}).status_code == 200
        assert client.post("/ontology/profiles/inspection/copy", json={
            "target_id": "inspection-copy"}).status_code == 409
        assert client.delete("/ontology/profiles/inspection", params={
            "expected_version": one["version"]}).status_code == 409
        assert client.delete("/ontology/profiles/inspection", params={
            "expected_version": two["version"]}).status_code == 204
        assert client.get("/ontology/profiles/inspection").status_code == 404
        assert client.get("/ontology/profiles/inspection", params={"version": one["version"]}).status_code == 200
        assert save(client, original)["version"] == one["version"]


def test_preview_and_persistence(rag):
    with client_for(rag) as client:
        cfg = config(upload(client)["version"])
        view = save(client, cfg)
        preview = client.get("/ontology/profiles/inspection/preview").json()
        scope = preview["selected_schema"][0]
        assert scope["classes"][0]["allowed_attributes"][0]["uri"] == URI+"temperature"
        assert scope["relations"][0]["uri"] == URI+"locatedIn"
        assert len(preview["config"]["examples"]) == 2
        assert not rag.embedding_func.calls
    with client_for(rag) as client:
        assert client.get("/ontology/profiles/inspection").json()["version"] == view["version"]


@pytest.mark.parametrize("fault", ["class", "attribute", "domain", "direction", "reference",
                                  "evidence", "datatype", "negative", "duplicate", "unselected"])
def test_invalid_config_or_example(rag, fault):
    with client_for(rag) as client:
        cfg = config(upload(client)["version"])
        scope = cfg["ontologies"][0]
        result = cfg["examples"][0]["result"]
        if fault == "class":
            scope["classes"][0]["uri"] = URI+"Missing"
        elif fault == "attribute":
            scope["classes"][0]["attributes"] = [URI+"Missing"]
        elif fault == "domain":
            scope["classes"][1]["attributes"] = [URI+"temperature"]
        elif fault == "direction":
            result["relations"][0]["source"], result["relations"][0]["target"] = "z", "d"
        elif fault == "reference":
            result["relations"][0]["source"] = "missing"
        elif fault == "evidence":
            result["entities"][0]["attributes"][0]["evidence"] = "fabricated"
        elif fault == "datatype":
            result["entities"][0]["attributes"][0]["value"] = "not a number"
        elif fault == "negative":
            cfg["examples"][0]["kind"] = "negative"
        elif fault == "duplicate":
            scope["classes"].append(deepcopy(scope["classes"][0]))
        elif fault == "unselected":
            scope["classes"][0]["attributes"] = []
        error = save(client, cfg, status=422)
        expected = {
            "class": "Unknown class", "attribute": "not valid for class",
            "domain": "not valid for class", "direction": "violates domain/range",
            "reference": "unknown ontology or entity", "evidence": "occur verbatim",
            "datatype": "Numeric attribute", "negative": "Negative example",
            "duplicate": "Duplicate class URI", "unselected": "outside profile selection",
        }[fault]
        assert expected in str(error), error
        assert client.get("/ontology/profiles").json() == []


def test_schema_update_preserves_history_but_excludes_stale_profile(rag):
    with client_for(rag) as client:
        ontology = upload(client)
        cfg = config(ontology["version"])
        view = save(client, cfg)
        response = client.post("/ontology/schemas", data={
            "ontology_id": "devices", "expected_version": ontology["version"]},
            files={"file": ("new.ttl", SECOND, "text/turtle")})
        assert response.status_code == 200
        profile = client.get("/ontology/profiles/inspection").json()
        assert not profile["scope_current"] and not profile["eligible"]
        assert client.get("/ontology/profiles/inspection/preview").status_code == 200
        save(client, cfg, expected=view["version"], status=409)
        matches = client.post("/ontology/profiles/match", json={
            "text": "inspection", "ontology_ids": ["devices"]}).json()
        assert matches["eligible_count"] == 0
        assert matches["selection_status"] == "no_match"


def test_profile_rank_uses_real_faiss_and_shared_ontology_cache(rag):
    pytest.importorskip("faiss")
    with client_for(rag) as client:
        version = upload(client)["version"]
        first = config(version)
        save(client, first)
        second = config(version, "Unrelated")
        second["examples"] = []
        save(client, second, profile_id="other")
        m2 = client.post("/ontology/documents/d1/chunks/c1/match", json={
            "ontology_ids": ["devices"]})
        assert m2.status_code == 200, m2.text
        before = len(rag.embedding_func.calls)
        response = client.post("/ontology/profiles/match", json={
            "text": "device observation", "ontology_ids": ["devices"], "threshold": 0.5})
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["eligible_count"] == 2
        a, b = data["candidates"]
        assert a["profile_id"] == "inspection"
        assert a["score"] == pytest.approx(0.8)
        assert a["example_hits"] == [{"example_id": "positive1", "score": 1.0}]
        assert b["components"]["examples"] is None
        assert b["effective_weights"]["description"] == pytest.approx(2/3)
        assert b["effective_weights"]["ontology"] == pytest.approx(1/3)
        assert data["selection_status"] == "candidates_available"
        calls = rag.embedding_func.calls[before:]
        assert [context for context, _ in calls] == ["document", "query"]
        assert len(calls[0][1]) == 3
        assert all("temperature 31.5" not in t or t == first["examples"][0]["text"] for t in calls[0][1])
        again = client.post("/ontology/profiles/match", json={
            "text": "device observation", "ontology_ids": ["devices"], "threshold": 0.99})
        assert again.status_code == 200
        assert again.json()["selection_status"] == "no_match"
        assert len(rag.embedding_func.calls) == before + 3


def test_scope_authorization_and_embedding_retry(rag):
    pytest.importorskip("faiss")
    with client_for(rag) as client:
        version = upload(client)["version"]
        upload(client, "other", SECOND)
        save(client, config(version))
        request = {"text": "inspection", "ontology_ids": ["other"]}
        assert client.post("/ontology/profiles/match", json=request).json()["eligible_count"] == 0
        request["ontology_ids"] = ["devices"]
        rag.embedding_func.fail = True
        assert client.post("/ontology/profiles/match", json=request).status_code == 503
        rag.embedding_func.fail = False
        assert client.post("/ontology/profiles/match", json=request).status_code == 200


def test_chinese_delivered_example_is_valid(rag):
    root = Path(__file__).resolve().parents[1]
    with client_for(rag) as client:
        version = upload(client, raw=(root / "examples/device.ttl").read_bytes())["version"]
        cfg = json.loads((root / "examples/inspection-profile.json").read_text(encoding="utf-8"))["config"]
        cfg["ontologies"][0]["version"] = version
        result = save(client, cfg)
        assert result["eligible"]


def test_inherited_domain_and_multiontology_scope(rag):
    with client_for(rag) as client:
        version = upload(client, raw=PLATFORM_TTL)["version"]
        other = upload(client, "other", SECOND)["version"]
        cfg = config(version)
        cfg["ontologies"][0]["classes"][0]["uri"] = URI+"Camera"
        cfg["examples"][0]["result"]["entities"][0]["class_uri"] = URI+"Camera"
        cfg["ontologies"].append({"ontology_id": "other", "version": other,
            "classes": [{"uri": "https://example.org/other#Device", "attributes": []}], "relations": []})
        save(client, cfg)
        preview = client.get("/ontology/profiles/inspection/preview").json()
        assert [a["uri"] for a in preview["selected_schema"][0]["ancestor_context"]] == [
            URI+"Device", URI+"Sensor"]


def test_ontology_platform_shared_property_is_valid_for_each_direct_domain(rag):
    with client_for(rag) as client:
        version = upload(client, raw=PLATFORM_TTL)["version"]
        cfg = config(version)
        cfg["ontologies"][0]["classes"][1]["attributes"] = [URI+"temperature"]
        cfg["examples"][0]["result"]["entities"][1]["attributes"] = [{
            "uri": URI+"temperature", "value": 31.5,
            "evidence": "temperature 31.5",
        }]
        saved = save(client, cfg)
        assert saved["eligible"]
        assert client.post("/ontology/profiles/match", json={
            "text": "camera", "ontology_ids": ["devices"]}).json()["eligible_count"] == 1


def test_datatype_lexical_validation():
    from unstruct_to_onto.profile_validation import validate_literal, InvalidProfile
    from rdflib.namespace import XSD
    for value, dtype in [(31.5, XSD.decimal), (1e-9, XSD.decimal), (3, XSD.integer),
                         (True, XSD.boolean), ("D-001", XSD.string), ("2026-12-01", XSD.date)]:
        validate_literal(value, {"range_uris": [str(dtype)]})
    for value, dtype in [("abc", XSD.decimal), (True, XSD.decimal), (1.25, XSD.integer),
                         (1, XSD.boolean), ("2026-13-01", XSD.date), (42, XSD.string)]:
        with pytest.raises(InvalidProfile):
            validate_literal(value, {"range_uris": [str(dtype)]})


def test_draft_validation_does_not_publish(rag):
    with client_for(rag) as client:
        version=upload(client)["version"]
        cfg=config(version)
        result=client.post("/ontology/profiles/validate",json=cfg)
        assert result.status_code==200,result.text
        assert result.json()["name"]==cfg["name"]
        assert client.get("/ontology/profiles").json()==[]
        bad=deepcopy(cfg)
        bad["examples"][0]["result"]["entities"][0]["evidence"]="not in source"
        assert client.post("/ontology/profiles/validate",json=bad).status_code==422
        bad=deepcopy(cfg)
        bad["ontologies"][0]["version"]="0"*64
        assert client.post("/ontology/profiles/validate",json=bad).status_code==409
        assert client.get("/ontology/profiles").json()==[]


def test_migrate_draft_reports_diff_and_keeps_valid_uris(rag):
    with client_for(rag) as client:
        v1=upload(client)["version"]
        cfg=config(v1)
        v2=upload(client,ttl=TTL+b'\nex:Device rdfs:comment "Updated description" .',expected=v1)["version"]
        res=client.post("/ontology/profiles/migrate-draft",json=cfg)
        assert res.status_code==200,res.text
        body=res.json()
        assert body["config"]["ontologies"][0]["version"]==v2
        assert body["report"]["upgraded"][0]["old_version"]==v1
        assert body["report"]["upgraded"][0]["new_version"]==v2
        assert client.get("/ontology/profiles").json()==[]


def test_more_than_128_eligible_presets_are_ranked(rag):
    pytest.importorskip("faiss")
    with client_for(rag) as client:
        v=upload(client)["version"]
        cfg=config(v)
        cfg["examples"]=[]
        for i in range(129):
            save(client,cfg,profile_id=f"preset-{i:03d}")
        from test_reviews import start, url, items, ok
        # The default rag fixture has one prepared chunk.
        status=rag.doc_status.get_by_id.return_value
        cid=status["chunks_list"][0]
        s=start(client,mode="profile_default",profile_top_k=3)
        result=ok(client.post(url(s,"/match"),json={"chunks":items((cid,0))}))[0]
        assert result["candidates"]["profiles"]["eligible_count"]==129
        assert len(result["candidates"]["profiles"]["candidates"])==3
