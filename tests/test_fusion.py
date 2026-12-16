import json
from pathlib import Path
import pytest
from rdflib import Graph, RDF, RDFS, XSD, URIRef, Literal, Namespace
from test_ontology import TTL, SECOND, PLATFORM_TTL, rag, client_for, upload
from test_reviews import two_chunks, start, action, url, ok
from test_profiles import URI
from test_extraction import mock_model, extract, encode
from unstruct_to_onto.fusion_rdf import ResolvedRegistry, converter
from unstruct_to_onto.ontology_schema import parse_ttl
from unstruct_to_onto.trustgraph_core.simplified_parser import Attribute

TTL_KEYS = TTL + b"""
ex:deviceId a owl:DatatypeProperty ; rdfs:domain ex:Device ; rdfs:range xsd:string .
ex:zoneId a owl:DatatypeProperty ; rdfs:domain ex:Zone ; rdfs:range xsd:string .
ex:locatedIn a owl:FunctionalProperty .
ex:observedIn a owl:ObjectProperty ; rdfs:domain ex:Device ; rdfs:range ex:Zone .
"""
A = "摄像机 D-001 位于 Z-001，温度31.5℃。"
B = "东门摄像机 D-001 位于 Z-001，温度32.5℃。"


def test_rdf_converter_accepts_each_ontology_platform_direct_domain():
    _, schema = parse_ttl("platform", PLATFORM_TTL)
    resolved = ResolvedRegistry([{"id": "urn:test:zone", "class_uri": URI+"Zone"}])
    triple = converter(schema, resolved).convert_attribute(Attribute(
        "urn:test:zone", URI+"Zone", URI+"temperature", "31.5"))
    assert triple is not None


def records(name, temp, zone="Z-001", *, key="D-001", extra=False):
    rows = [
        {"type":"entity","ontology_id":"devices","id":"d","entity":name,"entity_type":URI+"Device","evidence":name},
        {"type":"entity","ontology_id":"devices","id":"z","entity":zone,"entity_type":URI+"Zone","evidence":zone},
        {"type":"attribute","ontology_id":"devices","entity_id":"d","entity":name,"entity_type":URI+"Device",
         "attribute":URI+"temperature","value":temp,"unit":"℃","evidence":f"温度{temp}℃"},
        {"type":"attribute","ontology_id":"devices","entity_id":"z","entity":zone,"entity_type":URI+"Zone",
         "attribute":URI+"zoneId","value":zone,"evidence":zone},
        {"type":"relationship","ontology_id":"devices","subject_id":"d","subject":name,"subject_type":URI+"Device",
         "relation":URI+"locatedIn","object_id":"z","object":zone,"object_type":URI+"Zone","evidence":f"{name} 位于 {zone}"},
    ]
    if key is not None:
        rows.append({"type":"attribute","ontology_id":"devices","entity_id":"d","entity":name,"entity_type":URI+"Device",
                     "attribute":URI+"deviceId","value":key,"evidence":name})
    if extra:
        rows.append({**rows[4],"relation":URI+"observedIn"})
    return rows+[{"type":"end"}]


def prepare(client,rag,data,*,second=B,skip=False):
    data["c1"]["content"]=A
    data["c2"]["content"]=second
    v=upload(client,raw=TTL_KEYS)["version"]
    s=start(client)
    selections=[{"ontology_id":"devices","version":v,"classes":[
        {"uri":URI+"Device","attributes":[URI+"deviceId",URI+"temperature"]},
        {"uri":URI+"Zone","attributes":[URI+"zoneId"]}],"relations":[URI+"locatedIn",URI+"observedIn"]}]
    for cid in ("c1","c2"):
        if cid=="c2" and skip:
            action(client,s,cid,0,"skip")
        else:
            action(client,s,cid,0,"custom",selections=selections)
            action(client,s,cid,1,"confirm")
    rules=[{"ontology_id":"devices","version":v,"class_uri":URI+cls,"key_attributes":[URI+key]}
           for cls,key in [("Device","deviceId"),("Zone","zoneId")]]
    return s,v,rules


def preview(client,s,rules=(),status=200,**kwargs):
    return ok(client.post(url(s,"/fusion"),json={"identity_rules":list(rules),**kwargs}),status)


def run_two(client,s,llm,second=None):
    llm.return_value=encode(records("摄像机 D-001",31.5))
    assert extract(client,s,("c1",2))[0]["state"]=="succeeded"
    llm.return_value=encode(second or records("东门摄像机 D-001",32.5,extra=True))
    assert extract(client,s,("c2",2))[0]["state"]=="succeeded"


def test_cross_chunk_merge_export_and_provenance(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,v,rules=prepare(client,rag,data)
        run_two(client,s,llm)
        result=preview(client,s,rules)
        assert result["complete"] and result["coverage"]=={"total_chunks":2,"extracted_chunks":2,"skipped_chunks":0}
        assert len(result["entities"])==2 and len(result["relations"])==2
        device=next(e for e in result["entities"] if e["class_uri"]==URI+"Device")
        assert len(device["mentions"])==2 and len(device["names"])==2
        attrs={a["uri"]:a for a in device["attributes"]}
        assert len(attrs[URI+"deviceId"]["values"])==1
        assert len(attrs[URI+"deviceId"]["values"][0]["evidence"])==2
        assert {v["value"] for v in attrs[URI+"temperature"]["values"]}=={31.5,32.5}
        assert attrs[URI+"temperature"]["multiple_values"]
        assert any(c["kind"]=="multiple_attribute_values" for c in result["conflicts"])
        assert all(r["source"]==device["id"] for r in result["relations"])
        located=next(r for r in result["relations"] if r["uri"]==URI+"locatedIn")
        assert len(located["evidence"])==2
        for e in located["evidence"]:
            for span in e["spans"]:
                assert data[e["chunk_id"]]["content"][span["start"]:span["end"]]==e["quote"]
        body={"identity_rules":rules,"expected_snapshot_id":result["snapshot_id"]}
        response=client.post(url(s,"/export"),json=body)
        assert response.status_code==200,response.text
        exported = response.json()
        from lightrag_import_contract import ImportPayload
        validated = ImportPayload.model_validate(exported)
        assert len(validated.entities) == 2
        assert len(validated.relations) == 3
        assert len(validated.evidence) == 2
        assert "a.json" in response.headers["content-disposition"]
        assert exported["schemaVersion"] == "2.0"
        assert exported["source"]["system"] == "lightrag-edp"
        assert exported["source"]["format"] == "LIGHTRAG_ONTOLOGY_CANDIDATES_JSON"
        assert exported["ontology"] is None
        assert exported["rawAttributes"]["complete"]
        assert exported["rawAttributes"]["nativeSnapshotId"] == result["snapshot_id"]
        assert {x["sourceEntityId"] for x in exported["entities"]} == {x["id"] for x in result["entities"]}
        candidate = next(x for x in exported["entities"] if x["sourceEntityId"] == device["id"])
        assert candidate["sourceType"] == "device"
        assert candidate["ontologyClassUri"] == URI+"Device"
        claims = candidate["assertions"]
        assert {x["properties"]["temperature"] for x in claims if "temperature" in x["properties"]} == {31.5, 32.5}
        assert len([x for x in claims if "deviceId" in x["properties"]]) == 2
        assert all(x["confidence"] is None for x in claims)
        assert {x["chunkId"]: x["content"] for x in exported["evidence"]} == {"c1": A, "c2": B}
        assert len(exported["relations"]) == 3
        assert len({x["sourceRelationId"] for x in exported["relations"]}) == 3
        assert all(x["sourceEntityId"] == device["id"] for x in exported["relations"])
        ids = {x["sourceEntityId"] for x in exported["entities"]}
        chunks = {x["chunkId"]: x["content"] for x in exported["evidence"]}
        for x in [*exported["relations"], *claims]:
            assert set(x["sourceChunkIds"]) <= set(chunks)
            assert all(x["evidenceQuote"] in chunks[c] for c in x["sourceChunkIds"])
        assert all(x["targetEntityId"] in ids for x in exported["relations"])
        assert client.post(url(s,"/export"),json=body).json() == exported
        assert client.post(url(s,"/export?format=native"),json=body).json() == result
        assert "attachment" in response.headers["content-disposition"]
        ttl=client.post(url(s,"/export?format=ttl"),json=body)
        assert ttl.status_code==200,ttl.text
        graph=Graph().parse(data=ttl.text,format="turtle")
        subject=URIRef(device["id"])
        assert (subject,RDF.type,URIRef(URI+"Device")) in graph
        assert (subject,RDFS.label,Literal("东门摄像机 D-001")) in graph
        vals=list(graph.objects(subject,URIRef(URI+"temperature")))
        assert {str(x) for x in vals}=={"31.5","32.5"}
        assert all(x.datatype==XSD.decimal for x in vals)
        U=Namespace("urn:unstruct:vocab:")
        TG=Namespace("https://trustgraph.ai/ns/")
        PROV=Namespace("http://www.w3.org/ns/prov#")
        rel_statements=list(graph.subjects(RDF.predicate,URIRef(URI+"locatedIn")))
        assert len(rel_statements)==1
        evidence=list(graph.objects(rel_statements[0],U.evidence))
        assert len(evidence)==2
        assert len({graph.value(e,PROV.wasDerivedFrom) for e in evidence})==2
        assert all(list(graph.objects(e,TG.sourceText)) and list(graph.objects(e,U.span)) for e in evidence)
        assert llm.await_count==2 and not rag.embedding_func.calls


def test_default_no_merge_and_explicit_rule_validation(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,v,rules=prepare(client,rag,data,second=A)
        run_two(client,s,llm,records("摄像机 D-001",31.5))
        raw=preview(client,s)
        assert len(raw["entities"])==4
        assert len(raw["disambiguation_candidates"])==2
        assert all(e["identity_status"]=="no_identity_rule" for e in raw["entities"])
        assert len(preview(client,s,rules)["entities"])==2
        preview(client,s,[{**rules[0],"version":"0"*64}],422)
        preview(client,s,[{**rules[0],"key_attributes":[URI+"zoneId"]}],422)
        preview(client,s,[rules[0],rules[0]],422)


def test_missing_key_and_functional_relation_conflict(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,v,rules=prepare(client,rag,data,second=B.replace("Z-001","Z-002"))
        run_two(client,s,llm,records("东门摄像机 D-001",32.5,"Z-002"))
        merged=preview(client,s,rules)
        assert len(merged["entities"])==3
        assert any(c["kind"]=="functional_relation_conflict" for c in merged["conflicts"])
        assert all(r["conflicted"] for r in merged["relations"])
        ttl=client.post(url(s,"/export?format=ttl"),json={"identity_rules":rules})
        assert ttl.status_code==200
        graph=Graph().parse(data=ttl.text,format="turtle")
        predicate=URIRef(URI+"locatedIn")
        U=Namespace("urn:unstruct:vocab:")
        assert not list(graph.triples((None,predicate,None)))
        statements=list(graph.subjects(RDF.predicate,predicate))
        assert len(statements)==2
        assert all(graph.value(node,U.asserted)==Literal(False) for node in statements)
        assert all(list(graph.objects(node,U.evidence)) for node in statements)
        llm.return_value=encode(records("东门摄像机 D-001",32.5,"Z-002",key=None))
        assert extract(client,s,("c2",2),force=True)[0]["state"]=="succeeded"
        separated=preview(client,s,rules)
        assert len(separated["entities"])==4
        assert any(e["identity_status"]=="missing_or_conflicting_identity" for e in separated["entities"])


def test_reextract_replaces_contribution_and_preview_cas(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,v,rules=prepare(client,rag,data)
        run_two(client,s,llm)
        before=preview(client,s,rules)
        old=before["contributions"][1]["attempt_id"]
        llm.return_value='{"type":"end"}'
        assert extract(client,s,("c2",2),force=True)[0]["state"]=="succeeded"
        after=preview(client,s,rules)
        assert after["snapshot_id"]!=before["snapshot_id"]
        assert old not in {r["attempt_id"] for r in after["sources"]}
        device=next(e for e in after["entities"] if e["class_uri"]==URI+"Device")
        attr=next(a for a in device["attributes"] if a["uri"]==URI+"temperature")
        assert [v["value"] for v in attr["values"]]==[31.5]
        assert len(after["relations"])==1
        assert before["contributions"][0]==after["contributions"][0]
        assert client.post(url(s,"/export"),json={"identity_rules":rules,
            "expected_snapshot_id":before["snapshot_id"]}).status_code==409


def test_incomplete_export_blocked_skip_is_explicit(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,v,rules=prepare(client,rag,data,skip=True)
        preview(client,s,rules,409)
        llm.return_value=encode(records("摄像机 D-001",31.5))
        assert extract(client,s,("c1",2))[0]["state"]=="succeeded"
        done=preview(client,s,rules)
        assert done["coverage"]["skipped_chunks"]==1
        assert done["contributions"][1]["attempt_id"] is None
        assert len(done["entities"])==2
        action(client,s,"c2",1,"auto")
        preview(client,s,rules,409)


def test_source_changes_and_active_ontology_changes_block(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,v,rules=prepare(client,rag,data)
        run_two(client,s,llm)
        data["c2"]["content"]="changed"
        preview(client,s,rules,409)
        data["c2"]["content"]=B
        response=client.post("/ontology/schemas",data={"ontology_id":"devices","expected_version":v},
            files={"file":("new.ttl",SECOND,"text/turtle")})
        assert response.status_code==200
        assert preview(client,s,rules)["complete"]
        assert client.post(url(s,"/export"),json={"identity_rules":rules}).status_code==200


def test_change_during_export_detected(two_chunks,monkeypatch):
    rag,data=two_chunks
    llm=mock_model(rag)
    from unstruct_to_onto import fusion_service
    real=fusion_service.assemble
    with client_for(rag) as client:
        s,v,rules=prepare(client,rag,data)
        run_two(client,s,llm)
        def mutate(*args,**kwargs):
            result=real(*args,**kwargs)
            data["c2"]["content"]="changed during serialization"
            return result
        monkeypatch.setattr(fusion_service,"assemble",mutate)
        preview(client,s,rules,409)


def test_running_attempt_blocks_export(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    from unstruct_to_onto.ontology_registry import OntologyRegistry
    from unstruct_to_onto.profile_registry import ProfileRegistry
    from unstruct_to_onto.review_registry import ReviewRegistry
    from unstruct_to_onto.extraction_registry import ExtractionRegistry
    with client_for(rag) as client:
        s,v,rules=prepare(client,rag,data)
        run_two(client,s,llm)
        registry=ExtractionRegistry(ReviewRegistry(ProfileRegistry(OntologyRegistry(
            Path(rag.working_dir)/rag.workspace/"ontology-registry.sqlite3"))))
        record=registry.reviews.records(s["review_id"],["c1"])[0]
        old=registry.history(s["review_id"],"c1")[0]
        detail={k:old[k] for k in ["execution_key","document_id","source_fingerprint"]}
        attempt=registry.begin(s["review_id"],[(record,detail)],force=True)[0][0]
        preview(client,s,rules,409)
        registry.abandon(s["review_id"],attempt["attempt_id"])
        assert preview(client,s,rules)["complete"]


def test_rule_order_independent(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,v,rules=prepare(client,rag,data)
        run_two(client,s,llm)
        assert preview(client,s,rules)==preview(client,s,list(reversed(rules)))


def test_successful_attempt_changes_during_fusion(two_chunks,monkeypatch):
    rag,data=two_chunks
    llm=mock_model(rag)
    from unstruct_to_onto import fusion_service
    from unstruct_to_onto.ontology_registry import OntologyRegistry
    from unstruct_to_onto.profile_registry import ProfileRegistry
    from unstruct_to_onto.review_registry import ReviewRegistry
    from unstruct_to_onto.extraction_registry import ExtractionRegistry
    original=fusion_service.assemble
    with client_for(rag) as client:
        s,v,rules=prepare(client,rag,data)
        run_two(client,s,llm)
        registry=ExtractionRegistry(ReviewRegistry(ProfileRegistry(OntologyRegistry(
            Path(rag.working_dir)/rag.workspace/"ontology-registry.sqlite3"))))
        def change(*args,**kwargs):
            result=original(*args,**kwargs)
            record=registry.reviews.records(s["review_id"],["c1"])[0]
            old=registry.history(s["review_id"],"c1")[0]
            details={k:old[k] for k in ["execution_key","document_id","source_fingerprint"]}
            attempt=registry.begin(s["review_id"],[(record,details)],force=True)[0][0]
            registry.finish(s["review_id"],attempt["attempt_id"],"succeeded",result=old["result"])
            return result
        monkeypatch.setattr(fusion_service,"assemble",change)
        preview(client,s,rules,409)


def test_identity_tokens_and_composite_keys():
    from unstruct_to_onto.fusion import identity, key_in_quote
    assert key_in_quote("D-001","编号D-001，正常")
    assert not key_in_quote("D-001","编号D-001-A")
    assert not key_in_quote(1,"编号100")
    assert not key_in_quote("001","编号0001")
    rule={("devices",URI+"Device"):[URI+"deviceId",URI+"locationCode"]}
    entity={"ontology_id":"devices","class_uri":URI+"Device","attributes":[
        {"uri":URI+"deviceId","value":"D-001","evidence":{"quote":"编号D-001"}}]}
    assert identity(entity,rule)[1]=="missing_or_conflicting_identity"
    entity["attributes"].append({"uri":URI+"locationCode","value":"A-01","evidence":{"quote":"区域A-01"}})
    assert identity(entity,rule)[1] is None
    entity["attributes"].append({"uri":URI+"locationCode","value":"A-02","evidence":{"quote":"区域A-02"}})
    assert identity(entity,rule)[1]=="missing_or_conflicting_identity"


def test_graph_projection_api_preserves_predicates_and_evidence(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,v,rules=prepare(client,rag,data)
        run_two(client,s,llm)
        result=preview(client,s,rules)
        body={"identity_rules":rules,"expected_snapshot_id":result["snapshot_id"]}
        graph=ok(client.post(url(s,"/graph"),json=body))
        assert graph["directed"] and graph["multi"] and graph["read_only"]
        assert graph["snapshot_id"]==result["snapshot_id"] and not graph["is_truncated"]
        assert {n["id"] for n in graph["nodes"]}=={e["id"] for e in result["entities"]}
        assert len(graph["edges"])==2
        # Structured graph attributes preserve every extracted value, unit,
        # original URI and evidence, with additional display metadata only.
        for node in graph["nodes"]:
            entity=next(e for e in result["entities"] if e["id"]==node["id"])
            attrs=node["properties"]["attributes"]
            assert [{k:v for k,v in a.items() if k not in ("property_key","display_name")} for a in attrs]==entity["attributes"]
        device=next(n for n in graph["nodes"] if n["properties"]["class_uri"]==URI+"Device")
        temp=next(a for a in device["properties"]["attributes"] if a["property_key"]=="temperature")
        assert {v["value"] for v in temp["values"]}=={31.5,32.5}
        assert all(v["unit"]=="℃" and v["evidence"] for v in temp["values"])
        for edge in graph["edges"]:
            r=next(r for r in result["relations"] if r["id"]==edge["id"])
            assert (edge["source"],edge["type"],edge["target"])==(r["source"],r["uri"],r["target"])
            assert edge["properties"]["evidence"]==r["evidence"]
        assert client.post(url(s,"/graph"),json={"identity_rules":rules}).status_code==422
        llm.return_value='{"type":"end"}'
        assert extract(client,s,("c2",2),force=True)[0]["state"]=="succeeded"
        assert client.post(url(s,"/graph"),json=body).status_code==409


def test_graph_projection_preserves_self_loops_and_reverse_edges():
    from unstruct_to_onto.graph_projection import project_graph
    e={"id":"a","name":"A","ontology_id":"o","ontology_version":"v","class_uri":"urn:Class",
       "identity_status":"resolved","identity":[],"names":[],"attributes":[],"mentions":[],"evidence":[]}
    edges=[("r1","a","b","urn:p"),("r2","a","b","urn:q"),("r3","b","a","urn:p"),("r4","a","a","urn:p")]
    relations=[{"id":i,"source":s,"target":t,"uri":p,"ontology_id":"o","ontology_version":"v",
        "functional":False,"conflicted":False,"evidence":[]} for i,s,t,p in edges]
    graph=project_graph({"snapshot_id":"s","review_id":"r","document_id":"d","coverage":{},
        "entities":[e,{**e,"id":"b","name":"B"}],"relations":relations})
    assert [(r["id"],r["source"],r["target"],r["type"]) for r in graph["edges"]]==edges
    assert graph["self_loop_count"]==1
    assert graph["nodes"][0]["labels"]==["A ↻1"]


def test_persisted_identity_rules_and_graph_latest(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,v,rules=prepare(client,rag,data)
        run_two(client,s,llm)
        ok(client.put("/ontology/fusion/identity-rules",json={"ontology_id":"devices","version":v,"rules":rules}))
        queried=ok(client.post("/ontology/fusion/identity-rules/query",json={"scopes":[{"ontology_id":"devices","version":v}]}))
        assert queried==rules
        completed=ok(client.get("/ontology/completed-reviews"))
        assert len(completed)==1 and completed[0]["review_id"]==s["review_id"]
        graph=ok(client.post(url(s,"/graph-latest")))
        assert graph["directed"] and graph["multi"] and graph["read_only"]
        assert graph["review_id"]==s["review_id"]


def test_partial_export_explicit_and_provenance(two_chunks):
    rag, data = two_chunks
    llm = mock_model(rag)
    with client_for(rag) as client:
        s, _, rules = prepare(client, rag, data)
        llm.return_value = encode(records("摄像机 D-001", 31.5)[:-1])
        attempt = extract(client, s, ("c1", 2))[0]
        assert attempt["state"] == "succeeded" and not attempt["result"]["complete"]
        preview(client, s, rules, 409)
        result = preview(client, s, rules, allow_partial=True)
        assert not result["complete"]
        assert result["coverage"]["partial_chunks"] == 1
        assert result["coverage"]["missing_chunks"] == 1
        assert len(result["entities"]) == 2
        assert result["extraction_diagnostics"]
        body = {"identity_rules": rules, "allow_partial": True, "expected_snapshot_id": result["snapshot_id"]}
        exchange = ok(client.post(url(s, "/export"), json=body))
        from lightrag_import_contract import ImportPayload
        ImportPayload.model_validate(exchange)
        assert exchange["schemaVersion"] == "2.0"
        assert exchange["rawAttributes"]["complete"] is False
        assert exchange["rawAttributes"]["coverage"]["missing_chunks"] == 1
        assert exchange["rawAttributes"]["extractionDiagnostics"]
        assert [e["chunkId"] for e in exchange["evidence"]] == ["c1"]
        assert ok(client.post(url(s, "/export?format=native"), json=body)) == result
        ttl = client.post(url(s, "/export?format=ttl"), json=body)
        assert ttl.status_code == 200
        assert list(Graph().parse(data=ttl.text, format="turtle").objects(None, URIRef("urn:unstruct:vocab:complete"))) == [Literal(False)]
        llm.return_value = encode(records("摄像机 D-001", 31.5))
        retry = extract(client, s, ("c1", 2))[0]
        assert retry["attempt_id"] != attempt["attempt_id"] and retry["result"].get("complete", True)


def test_partial_review_available_in_graph_catalog(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,v,rules=prepare(client,rag,data)
        llm.return_value=encode(records("摄像机 D-001",31.5)[:-1])
        extract(client,s,("c1",2))
        reviews=ok(client.get("/ontology/completed-reviews"))
        assert reviews[0]["review_id"]==s["review_id"] and not reviews[0]["complete"]
        assert reviews[0]["current_partial"]==1
        graph=ok(client.post(url(s,"/graph-latest")))
        assert not graph["complete"] and graph["nodes"]


def test_skip_without_attempt_counts_as_complete_snapshot(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,v,rules=prepare(client,rag,data,skip=True)
        llm.return_value=encode(records("摄像机 D-001",31.5))
        extract(client,s,("c1",2))
        assert ok(client.get(url(s,"/extraction-status")))["current_complete"]==2
        assert ok(client.get("/ontology/completed-reviews"))[0]["complete"]
        assert preview(client,s,rules)["complete"]


def test_unparseable_date_retained_as_string_across_exports(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    text="3月7日10时45分"
    data["c1"]["content"]="设备 D-001 于"+text+"记录。"
    with client_for(rag) as client:
        v=upload(client,raw=TTL+b"ex:observedAt a owl:DatatypeProperty ; rdfs:domain ex:Device ; rdfs:range xsd:dateTime .")["version"]
        s=start(client)
        selection=[{"ontology_id":"devices","version":v,"classes":[{"uri":URI+"Device","attributes":[URI+"observedAt"]}],"relations":[]}]
        action(client,s,"c1",0,"custom",selections=selection)
        action(client,s,"c1",1,"confirm")
        action(client,s,"c2",0,"skip")
        entity={"type":"entity","ontology_id":"devices","id":"d","entity":"D-001","entity_type":"Device","evidence":"设备 D-001"}
        attr={"type":"attribute","ontology_id":"devices","entity_id":"d","entity":"D-001","entity_type":"Device","attribute":"observedAt","value":text,"evidence":text}
        llm.return_value=encode([entity,attr,{"type":"end"}])
        out=extract(client,s,("c1",2))[0]
        assert out["state"]=="succeeded",out
        assert out["result"].get("complete",True)
        value=out["result"]["entities"][0]["attributes"][0]
        assert value["value"]==text and value["datatype_uri"]==str(XSD.string)
        assert value["declared_datatype_uris"]==[str(XSD.dateTime)]
        merged=preview(client,s)
        body={"expected_snapshot_id":merged["snapshot_id"]}
        exchange=ok(client.post(url(s,"/export"),json=body))
        claim=next(a for e in exchange["entities"] for a in e["assertions"] if a["properties"])
        assert claim["properties"]["observedAt"]==text and claim["schemaConforms"] is False
        assert claim["rawAttributes"]["datatypeUri"]==str(XSD.string)
        ttl=client.post(url(s,"/export?format=ttl"),json=body)
        assert ttl.status_code==200,ttl.text
        g=Graph().parse(data=ttl.text,format="turtle")
        assert (None,RDF.object,Literal(text,datatype=XSD.string)) in g
        assert not list(g.triples((None,URIRef(URI+"observedAt"),None)))
        from unstruct_to_onto.extraction_result import normalize_literal
        definition={"range_uris":[str(XSD.dateTime)]}
        assert normalize_literal("2026年3月7日10时45分",definition)=="2026-03-07T10:45:00"


def test_export_class_choices_and_filter_use_current_results(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,v,rules=prepare(client,rag,data,skip=True)
        assert ok(client.get(url(s,"/extracted-classes")))==[]
        llm.return_value=encode(records("摄像机 D-001",31.5))
        extract(client,s,("c1",2))
        choices=ok(client.get(url(s,"/extracted-classes")))
        assert {(r["class_uri"],r["count"]) for r in choices}=={(URI+"Device",1),(URI+"Zone",1)}
        chosen=[{"ontology_id":"devices","class_uri":URI+"Device"}]
        result=preview(client,s,rules,selected_classes=chosen)
        assert len(result["entities"])==1 and result["relations"]==[]
        body={"identity_rules":rules,"selected_classes":chosen,"expected_snapshot_id":result["snapshot_id"]}
        exchange=ok(client.post(url(s,"/export"),json=body))
        assert len(exchange["entities"])==1 and exchange["relations"]==[]
        assert exchange["rawAttributes"]["selectedClasses"]==chosen
        ok(client.post(url(s,"/fusion"),json={"selected_classes":[{"ontology_id":"devices","class_uri":URI+"Missing"}]}),422)
        llm.return_value=encode([records("摄像机 D-001",31.5)[0],{"type":"end"}])
        extract(client,s,("c1",2),force=True)
        assert [x["class_uri"] for x in ok(client.get(url(s,"/extracted-classes")))]==[URI+"Device"]
        assert client.post(url(s,"/export"),json=body).status_code==409


@pytest.mark.parametrize("complete", [False, True])
def test_direct_full_export_without_preview_or_selection(two_chunks, complete):
    from lightrag_import_contract import ImportPayload
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s,v,rules=prepare(client,rag,data)
        llm.return_value=encode(records("摄像机 D-001",31.5))
        extract(client,s,("c1",2))
        if complete:
            llm.return_value=encode(records("东门摄像机 D-001",32.5,extra=True))
            extract(client,s,("c2",2))
        before=llm.await_count
        body={"identity_rules":[],"selected_classes":None,"allow_partial":True}
        response=client.post(url(s,"/export?format=json"),json=body)
        full=ok(response)
        ImportPayload.model_validate(full)
        assert full["schemaVersion"]=="2.0"
        assert full["source"]["format"]=="LIGHTRAG_ONTOLOGY_CANDIDATES_JSON"
        assert full["rawAttributes"]["complete"]==complete
        assert len(full["entities"])==(4 if complete else 2)
        assert {e["ontologyClassUri"] for e in full["entities"]}=={URI+"Device",URI+"Zone"}
        assert len(full["relations"])==(3 if complete else 1)
        assert {e["chunkId"] for e in full["evidence"]}==({"c1","c2"} if complete else {"c1"})
        assert "a.json" in response.headers["content-disposition"]
        selected=[{"ontology_id":"devices","class_uri":URI+"Device"}]
        filtered=ok(client.post(url(s,"/export"),json={"allow_partial":True,"selected_classes":selected}))
        assert len(filtered["entities"])==(2 if complete else 1) and not filtered["relations"]
        assert ok(client.post(url(s,"/export"),json=body))==full
        assert llm.await_count==before
