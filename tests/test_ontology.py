from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from unstruct_to_onto.ontology_registry import OntologyRegistry, OntologyConflict, OntologyNotFound
from unstruct_to_onto.ontology_schema import parse_ttl, InvalidOntology, restore_parsed_ontology
from unstruct_to_onto.routes import create_ontology_routes

PREFIX = b"""@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix ex: <https://example.org/device#> .
"""
TTL = PREFIX + b"""ex:Device a owl:Class ; rdfs:label "device" .
ex:Zone a owl:Class ; rdfs:label "zone" .
ex:locatedIn a owl:ObjectProperty ; rdfs:domain ex:Device ; rdfs:range ex:Zone .
ex:temperature a owl:DatatypeProperty ; rdfs:domain ex:Device ; rdfs:range xsd:decimal .
"""
SECOND = TTL.replace(b"https://example.org/device#", b"https://example.org/other#")
PLATFORM_TTL = TTL + b"""
ex:temperature rdfs:domain ex:Zone .
ex:Camera a owl:Class ; rdfs:subClassOf ex:Device, ex:Zone .
ex:Sensor a owl:Class ; owl:equivalentClass ex:Camera .
"""


def test_parse_real_tg_parser():
    parsed, schema = parse_ttl("devices", TTL)
    assert parsed.total_elements == 4
    assert schema["matchable"], schema["issues"]
    assert schema["classes"]["Device"]["uri"] == "https://example.org/device#Device"
    assert schema["object_properties"]["locatedIn"]["range"] == "Zone"
    assert schema["datatype_properties"]["temperature"]["range_uris"] == ["http://www.w3.org/2001/XMLSchema#decimal"]


@pytest.mark.parametrize("extra,problem", [
    (b"<https://another.example/Device> a owl:Class .", "Ambiguous local name"),
    (b"ex:Device rdfs:subClassOf [ a owl:Restriction ; owl:onProperty ex:temperature ] .", "OWL restrictions"),
    (b"ex:locatedIn rdfs:range <https://external.example#Other> .", "Unresolved class reference"),
])
def test_unsupported_axioms_are_visible_and_block_matching(extra, problem):
    _, schema = parse_ttl("devices", TTL + extra)
    assert schema["matchable"] == (problem == "OWL restrictions")
    assert any(problem in issue for issue in schema["issues"])


def test_ontology_platform_shared_domains_multiple_parents_and_equivalence():
    from unstruct_to_onto.profile_validation import SchemaConstraints
    _, schema = parse_ttl("platform", PLATFORM_TTL)
    assert schema["matchable"], schema["issues"]
    assert schema["schema_semantics"] == "ontology-platform-v3"
    assert schema["datatype_properties"]["temperature"]["domain_uris"] == [
        "https://example.org/device#Device", "https://example.org/device#Zone"]
    assert schema["classes"]["Camera"]["parent_uris"] == [
        "https://example.org/device#Device", "https://example.org/device#Zone"]
    checker = SchemaConstraints(schema)
    domains = schema["datatype_properties"]["temperature"]["domain_uris"]
    assert checker.accepts("https://example.org/device#Device", domains)
    assert checker.accepts("https://example.org/device#Zone", domains)
    assert checker._matches_class_constraint("https://example.org/device#Camera",
                                             "https://example.org/device#Device")
    assert checker._matches_class_constraint("https://example.org/device#Camera",
                                             "https://example.org/device#Zone")
    assert checker._matches_class_constraint("https://example.org/device#Sensor",
                                             "https://example.org/device#Device")


def test_relative_base_and_explicit_base():
    raw = PREFIX + b"<Relative> a owl:Class ."
    _, schema = parse_ttl("test", raw)
    assert schema["classes"]["Relative"]["uri"] == "https://unstruct.invalid/ontology/test/Relative"
    _, schema = parse_ttl("test", PREFIX + b"@base <https://absolute.example/> . <Relative> a owl:Class .")
    assert schema["classes"]["Relative"]["uri"] == "https://absolute.example/Relative"


def test_version_storage_and_deactivation(tmp_path):
    path = tmp_path / "registry.sqlite3"
    registry = OntologyRegistry(path)
    old = registry.put("devices", TTL)
    assert old["version"] == sha256(TTL).hexdigest()
    assert registry.put("devices", TTL)["version"] == old["version"]
    with pytest.raises(OntologyConflict):
        registry.put("devices", SECOND)
    new = registry.put("devices", SECOND, old["version"])
    assert registry.raw("devices", old["version"]) == TTL
    assert registry.get("devices")["version"] == new["version"]
    assert len(registry.versions("devices")) == 2
    with pytest.raises(OntologyConflict):
        registry.deactivate("devices", old["version"])
    registry.deactivate("devices", new["version"])
    with pytest.raises(OntologyNotFound):
        registry.get("devices")
    reopened = OntologyRegistry(path)
    assert not reopened.list()
    assert reopened.raw("devices", new["version"]) == SECOND
    assert reopened.put("devices", TTL)["version"] == old["version"]


def test_registry_reparses_old_derived_schema(tmp_path):
    path = tmp_path / "registry.sqlite3"
    registry = OntologyRegistry(path)
    saved = registry.put("platform", PLATFORM_TTL + b"""
    ex:temperature <http://platform.local/ontology/runtime#propertyKey> "temperatureCelsius" .
    """)
    stale = dict(saved)
    stale["schema_semantics"] = "ontology-platform-v2"
    stale["datatype_properties"]["temperature"].pop("property_key")
    stale["matchable"] = False
    stale["issues"] = ["old scalar-domain parser"]
    with registry._connect() as db:
        db.execute("UPDATE ontology_versions SET schema_json=? WHERE ontology_id=? AND version=?",
                   (__import__("json").dumps(stale), "platform", saved["version"]))
    reopened = OntologyRegistry(path)
    refreshed = reopened.get("platform")
    assert refreshed["schema_semantics"] == "ontology-platform-v3"
    assert refreshed["matchable"] and refreshed["issues"] == []
    assert refreshed["version"] == saved["version"]
    assert refreshed["datatype_properties"]["temperature"]["property_key"] == "temperatureCelsius"


def test_invalid_upload_does_not_activate(tmp_path):
    registry = OntologyRegistry(tmp_path / "registry.sqlite3")
    for bad_id, raw in [("../bad", TTL), ("devices", b"not turtle"), ("devices", b"")]:
        with pytest.raises(InvalidOntology):
            registry.put(bad_id, raw)
    assert registry.list() == []


class ControlledEmbedding:
    """Deterministic vectors only; production uses rag.embedding_func."""
    embedding_dim = 3

    def __init__(self):
        self.calls = []
        self.fail = False

    async def __call__(self, texts, context):
        self.calls.append((context, list(texts)))
        if self.fail:
            return np.zeros((len(texts), 3), dtype=np.float32)
        return np.array([
            [1, 0, 0] if (context == "query" or t.startswith("Device"))
            else ([0, 1, 0] if t.startswith("Zone") else [-1, 0, 0])
            for t in texts
        ], dtype=np.float32)


@pytest.fixture
def rag(tmp_path):
    status = {"status": "processed", "metadata": {"skip_kg": True}, "chunks_list": ["c1"],
              "chunks_count": 1, "file_path": "a.txt", "updated_at": "v1", "content_hash": "hash"}
    return SimpleNamespace(working_dir=str(tmp_path), workspace="workspace",
        doc_status=SimpleNamespace(get_by_id=AsyncMock(return_value=status)),
        text_chunks=SimpleNamespace(get_by_ids=AsyncMock(return_value=[
            {"full_doc_id": "d1", "content": "device observation", "chunk_order_index": 0}])),
        embedding_func=ControlledEmbedding())


def client_for(rag):
    def deny():
        raise HTTPException(401)
    app = FastAPI()
    app.include_router(create_ontology_routes(rag, deny))
    client = TestClient(app)
    assert client.get("/ontology/schemas").status_code == 401
    app.dependency_overrides[deny] = lambda: None
    return client


def upload(client, ontology_id="devices", raw=TTL, *, ttl=None, expected=None):
    if ttl is not None:
        raw=ttl
    data={"ontology_id":ontology_id}
    if expected is not None:
        data["expected_version"]=expected
    response = client.post("/ontology/schemas", data=data,
                           files={"file": ("device.ttl", raw, "text/turtle")})
    assert response.status_code == 200, response.text
    return response.json()


def test_schema_api(rag):
    client = client_for(rag)
    view = upload(client)
    assert client.get("/ontology/schemas").json()[0]["classes_count"] == 2
    assert client.get("/ontology/schemas/devices/ttl").content == TTL
    assert client.get("/ontology/schemas/devices/versions").json()[0]["version"] == view["version"]
    assert client.post("/ontology/schemas", data={"ontology_id": "bad"},
                       files={"file": ("bad.ttl", b"bad", "text/turtle")}).status_code == 422
    assert client.delete("/ontology/schemas/devices", params={"expected_version": view["version"]}).status_code == 204
    assert client.get("/ontology/schemas/devices").status_code == 404
    assert client.get("/ontology/schemas/devices", params={"version": view["version"]}).status_code == 200


def test_match_real_faiss_and_scope_isolation(rag):
    pytest.importorskip("faiss")
    # Context manager keeps the same event loop for multiple requests.
    with client_for(rag) as client:
        upload(client)
        upload(client, "other", SECOND)
        url = "/ontology/documents/d1/chunks/c1/match"
        result = client.post(url, json={"ontology_ids": ["other", "devices"], "top_k": 8, "threshold": 0.9})
        assert result.status_code == 200, result.text
        data = result.json()
        assert data["similarity_metric"] == "cosine"
        assert len(data["candidates"]) == 8
        assert sum(c["above_threshold"] for c in data["candidates"]) == 2
        assert min(c["score"] for c in data["candidates"]) == pytest.approx(-1)
        assert {s["ontology_id"] for s in data["subsets"]} == {"devices", "other"}
        for subset in data["subsets"]:
            assert subset["object_properties"]["locatedIn"]["selection_reason"] == "dependency"
            assert subset["classes"]["Zone"]["selection_reason"] == "dependency"
        indexed = sum(context == "document" for context, _ in rag.embedding_func.calls)
        assert indexed == 2
        again = client.post(url, json={"ontology_ids": ["devices", "other"], "threshold": 0.9})
        assert again.status_code == 200
        assert sum(context == "document" for context, _ in rag.embedding_func.calls) == indexed
        only = client.post(url, json={"ontology_ids": ["devices"], "threshold": 0.9}).json()
        assert {c["ontology_id"] for c in only["candidates"]} == {"devices"}


def test_embedding_failure_not_cached(rag):
    pytest.importorskip("faiss")
    with client_for(rag) as client:
        upload(client)
        url = "/ontology/documents/d1/chunks/c1/match"
        rag.embedding_func.fail = True
        assert client.post(url, json={"ontology_ids": ["devices"]}).status_code == 503
        rag.embedding_func.fail = False
        assert client.post(url, json={"ontology_ids": ["devices"]}).status_code == 200


def test_low_score_no_implicit_full_scope(rag):
    pytest.importorskip("faiss")
    class LowQuery(ControlledEmbedding):
        async def __call__(self, texts, context):
            if context == "query":
                return np.array([[0, 0, 1]], dtype=np.float32)
            return await super().__call__(texts, context)
    rag.embedding_func = LowQuery()
    with client_for(rag) as client:
        upload(client)
        response = client.post("/ontology/documents/d1/chunks/c1/match",
                               json={"ontology_ids": ["devices"], "threshold": 0.9})
        assert response.status_code == 200, response.text
        assert response.json()["selection_status"] == "no_match"
        assert response.json()["subsets"] == []


def test_bad_scope_and_missing_chunk(rag):
    with client_for(rag) as client:
        upload(client, "complex", TTL + b"ex:Device rdfs:subClassOf ex:Zone, ex:Third . ex:Third a owl:Class .")
        assert client.post("/ontology/documents/d1/chunks/missing/match",
                           json={"ontology_ids": ["complex"]}).status_code == 404
        assert client.post("/ontology/documents/d1/chunks/c1/match",
                           json={"ontology_ids": ["unknown"]}).status_code == 404
        assert client.post("/ontology/documents/d1/chunks/c1/match",
                           json={"ontology_ids": ["complex"]}).status_code == 200


def test_restore_upstream_dataclasses_without_reparsing(tmp_path):
    registry = OntologyRegistry(tmp_path / "registry.sqlite3")
    expected, _ = parse_ttl("devices", TTL)
    view = registry.put("devices", TTL)
    snapshot = registry.active_snapshot(["devices"])
    assert snapshot == [view]
    assert registry.active_versions(["devices"]) == [view["version"]]
    actual = restore_parsed_ontology(snapshot[0])
    for group in ("classes", "object_properties", "datatype_properties"):
        assert getattr(actual, group) == getattr(expected, group)


def test_unready_document_rejected_before_lookup(rag):
    rag.doc_status.get_by_id.return_value["status"] = "processing"
    with client_for(rag) as client:
        response = client.post("/ontology/documents/d1/chunks/missing/match",
                               json={"ontology_ids": ["devices"]})
        assert response.status_code == 409


def test_registry_metadata_queries_do_not_load_original_ttl(tmp_path):
    from unstruct_to_onto.ontology_registry import OntologyRegistry
    reg=OntologyRegistry(tmp_path/"ontology.sqlite3")
    saved=reg.put("devices",TTL)
    with reg._connect() as db:
        row=reg._record(db,"devices")
        assert "ttl" not in row.keys()
        old=reg._record(db,"devices",saved["version"])
        assert "ttl" not in old.keys()
        assert reg._active_snapshot(db,["devices"])[0]["version"]==saved["version"]
    assert reg.raw("devices")==TTL
    assert reg.list()[0]["version"]==saved["version"]
    assert reg.versions("devices")[0]["version"]==saved["version"]


def test_prompt_annotations_survive_ttl_and_compact_view():
    from unstruct_to_onto.extraction_prompt import compact_scope, schema_ids
    _, schema = parse_ttl("devices", TTL + b"""
ex:Device ex:extractionPrompt "Extract only explicitly named devices." .
ex:temperature ex:unit "Celsius" ; rdfs:comment "Measured temperature" .
ex:temperature ex:internalId "not model guidance" .
""")
    c = dict(schema["classes"]["Device"],
             allowed_attributes=[schema["datatype_properties"]["temperature"]])
    scope = {"ontology_id": "devices", "classes": [c], "relations": [], "ancestor_context": []}
    view = compact_scope(scope, schema_ids({"selected_schema": [scope]})["devices"])
    device = view["classes"]["Device"]
    assert device["prompt_annotations"]["extractionPrompt"] == ["Extract only explicitly named devices."]
    attr = device["allowed_attributes"][0]
    assert attr["comment"] == "Measured temperature"
    assert attr["prompt_annotations"] == {"unit": ["Celsius"]}
    assert attr["datatypes"] == ["xsd:decimal"]


def test_unsupported_characteristics_warn_without_blocking_named_schema():
    _, schema = parse_ttl("devices", TTL + b"ex:locatedIn a owl:SymmetricProperty . ex:Device owl:disjointWith ex:Zone .")
    assert schema["matchable"] and schema["warnings"]
    assert schema["object_properties"]["locatedIn"]["domain_uris"]
