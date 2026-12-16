"""LightRAG 2.0 business property keys and Unicode download names."""
from datetime import date
import json
from urllib.parse import unquote

import pytest

from test_ontology import PREFIX, rag, client_for, upload
from test_reviews import two_chunks, start, url, ok
from test_extraction import mock_model, encode
from test_document_graph_sources import queue
from test_profiles import URI
from lightrag_import_contract import ImportPayload
from unstruct_to_onto.lightrag_export import export_property_key
from unstruct_to_onto.fusion_routes import document_export_filename
from unstruct_to_onto.runtime import get_runtime


@pytest.mark.parametrize(("uri", "class_uri", "definition", "expected"), [
    ("urn:ontology:property:eventId", URI+"Device", {}, "eventId"),
    (URI+"Device_event_tactical_content", URI+"Device", {}, "event_tactical_content"),
    ("urn:ontology:property:device_eventId", "urn:ontology:class:Device", {}, "eventId"),
    (URI+"Parent_fieldName", URI+"Device", {"domain_uris":[URI+"Parent"]}, "fieldName"),
    (URI+"real_key_with_underscores", URI+"Device", {}, "real_key_with_underscores"),
    (URI+"Device_fieldName", URI+"Device", {"property_key":"actualField"}, "actualField"),
    (URI+"Device_fieldName", URI+"Device", {"property_key":"Device_fieldName"}, "Device_fieldName"),
])
def test_export_property_key(uri, class_uri, definition, expected):
    assert export_property_key(uri, class_uri, definition) == expected


def filename(response):
    assert response.status_code == 200, response.text
    return unquote(response.headers["content-disposition"].split("filename*=UTF-8''", 1)[1])


def test_export_names_all_paths_and_full_uri_preservation(two_chunks):
    rag, data = two_chunks
    rag.doc_status.get_by_id.return_value["file_path"] = r"folder\2026.01-月报.docx"
    data["c1"]["content"] = "设备A，编号123，温度31。"
    ttl = PREFIX + b"""
        @prefix onto: <http://platform.local/ontology/runtime#> .
        ex:Device a owl:Class .
        <urn:ontology:property:eventid> a owl:DatatypeProperty ; rdfs:domain ex:Device ; rdfs:range xsd:string .
        ex:Device_eventid a owl:DatatypeProperty ; rdfs:domain ex:Device ; rdfs:range xsd:string .
        <urn:ontology:property:Device_eventname> a owl:DatatypeProperty ; rdfs:domain ex:Device ; rdfs:range xsd:string .
        ex:Device_other a owl:DatatypeProperty ; rdfs:domain ex:Device ; rdfs:range xsd:string ; onto:propertyKey "actualKey" .
        ex:event_tactical_content a owl:DatatypeProperty ; rdfs:domain ex:Device ; rdfs:range xsd:string .
    """
    ttl += 'ex:Device_other rdfs:label "Temperature"@en, "实际温度"@zh-CN .'.encode()
    cases = [
        ("urn:ontology:property:eventid", "eventid", "123", "编号123"),
        (URI+"Device_eventid", "eventid", "123", "编号123"),
        ("urn:ontology:property:Device_eventname", "eventname", "设备A", "设备A"),
        (URI+"Device_other", "actualKey", "31", "温度31"),
        (URI+"event_tactical_content", "event_tactical_content", "31", "温度31"),
    ]
    rows = [{"type":"entity","ontology_id":"devices","id":"d","entity":"设备A","entity_type":URI+"Device","evidence":"设备A"}]
    rows += [{"type":"attribute","ontology_id":"devices","entity_id":"d","entity":"设备A",
              "entity_type":URI+"Device","attribute":uri,"value":value,"evidence":evidence}
             for uri,key,value,evidence in cases]
    rows += [{"type":"end"}]
    llm = mock_model(rag, encode(rows))
    with client_for(rag) as client:
        schema = upload(client, raw=ttl)
        # Simulate a document extracted under the previous schema metadata.
        registry = get_runtime(rag).registry()
        schema["schema_semantics"] = "ontology-platform-v2"
        schema["datatype_properties"]["Device_other"].pop("property_key")
        with registry._connect() as db:
            db.execute("UPDATE ontology_versions SET schema_json=? WHERE ontology_id=? AND version=?",
                       (json.dumps(schema), "devices", schema["version"]))
        session = start(client, mode="full")
        queue(client, session, "c1")
        out = ok(client.get(url(session, "/chunk-progress")))["c1"]
        assert out["state"] == "succeeded", out
        before = llm.await_count
    # A service restart after upgrade reparses the stored TTL without touching
    # existing extraction attempts, and applies the new key at export time.
    del rag._ontology_runtime
    with client_for(rag) as client:
        body = {"allow_partial":True}
        single = client.post(url(session, "/export"), json=body)
        assert filename(single) == "2026.01-月报.json"
        native = client.post(url(session, "/export?format=native"), json=body)
        assert filename(native) == "2026.01-月报.json"
        assert {a["uri"] for e in native.json()["entities"] for a in e["attributes"]} == {c[0] for c in cases}
        assert filename(client.post(url(session, "/export?format=ttl"), json=body)) == "2026.01-月报.ttl"
        glob = client.post("/ontology/graph-sources/global/export?export_date=2026-12-16")
        assert filename(glob) == "lightrag20261216.json"
        assert filename(client.post("/ontology/graph-sources/global/export")) == f"lightrag{date.today():%Y%m%d}.json"
        assert client.post("/ontology/graph-sources/global/export?export_date=bad").status_code == 422
        for response in (single, glob):
            payload = response.json()
            assert payload["schemaVersion"] == "2.0"
            ImportPayload.model_validate(payload)
            assertions = [a for e in payload["entities"] for a in e["assertions"] if a["properties"]]
            assert len(assertions) == len(cases)
            assert len({a["sourceAssertionId"] for a in assertions}) == len(cases)
            assert {(a["rawAttributes"]["propertyUri"], next(iter(a["properties"])), next(iter(a["properties"].values())), a["evidenceQuote"])
                    for a in assertions} == {(uri,key,value,evidence) for uri,key,value,evidence in cases}
        result=ok(client.post(url(session,"/fusion"),json=body))
        assert all("property_key" not in a for e in result["entities"] for a in e["attributes"])
        graphs = [
            ok(client.post(url(session,"/graph"),json={**body,"expected_snapshot_id":result["snapshot_id"]})),
            ok(client.post(url(session,"/graph-latest"))),
            ok(client.post("/ontology/graph-sources/global/graph")),
        ]
        for graph in graphs:
            attrs = [a for n in graph["nodes"] for a in n["properties"]["attributes"]]
            assert len(attrs) == len(cases)
            assert {(a["uri"],a["property_key"], v["value"],e["quote"])
                    for a in attrs for v in a["values"] for e in v["evidence"]} == set(cases)
            assert next(a for a in attrs if a["property_key"]=="actualKey")["display_name"]=="实际温度"
        assert llm.await_count == before


def test_filename_sanitization():
    assert document_export_filename({"file_path":"folder/a:bad?.docx"}, "d1", "json") == "a_bad_.json"
    assert document_export_filename({"file_path":"unknown_source"}, "d1", "json") == "d1.json"
