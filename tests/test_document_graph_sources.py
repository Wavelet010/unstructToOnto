"""Regressions for document-wide extraction, current graph sources and native cascade."""
import asyncio
from copy import deepcopy
from test_ontology import rag, client_for, upload
from test_reviews import two_chunks, start, action, url, ok
from test_profiles import URI
from test_extraction import mock_model, extract, encode
from test_fusion import TTL_KEYS, A, B, records
from test_jobs import job
from unstruct_to_onto.graph_sources import purge_missing_document, merge_exports
from unstruct_to_onto.runtime import get_runtime


def setup_doc(client, rag, data):
    data['c1']['content']=A
    data['c2']['content']=B
    upload(client,raw=TTL_KEYS)
    return start(client,mode='full')


def queue(client,s,cid,rev=0):
    return ok(client.post(url(s,'/extract-queue'),json={'chunks':[{'chunk_id':cid,'expected_revision':rev}]}),202)


def test_bulk_missing_then_failed_does_not_repeat_success(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s=setup_doc(client,rag,data)
        llm.return_value='invalid response'
        queue(client,s,'c1')
        progress=ok(client.get(url(s,'/chunk-progress')))
        assert progress['c1']['state']=='failed' and 'c2' not in progress
        llm.return_value=encode(records('东门摄像机 D-001',32.5))
        missing=job(client,s,'extract_missing')
        assert missing['state']=='completed' and missing['progress']['targeted']==1
        assert llm.await_count==2
        progress=ok(client.get(url(s,'/chunk-progress')))
        assert progress['c1']['state']=='failed' and progress['c2']['state']=='succeeded'
        llm.return_value=encode(records('摄像机 D-001',31.5))
        retry=job(client,s,'retry_failed')
        assert retry['state']=='completed' and retry['progress']['extracted']==1
        assert llm.await_count==3
        assert job(client,s,'retry_failed')['progress']['targeted']==0
        assert job(client,s,'extract_missing')['progress']['targeted']==0
        assert llm.await_count==3


def test_extract_scope_override_and_pending_partial_export(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s=setup_doc(client,rag,data)
        llm.return_value=encode(records('摄像机 D-001',31.5))
        queue(client,s,'c1')
        # Never-reviewed c2 must not cause partial export's source check to fail.
        graph=ok(client.post('/ontology/graph-sources/global/graph'))
        assert graph['nodes'] and not graph['complete']
        exported=ok(client.post('/ontology/graph-sources/global/export'))
        assert exported['schemaVersion']=='2.0' and exported['entities']
        r=ok(client.get(url(s,'/chunks')))['chunks'][0]['review']
        ver=s['scope'][0]['version']
        selections=[{'ontology_id':'devices','version':ver,'classes':[{'uri':URI+'Device','attributes':[]}], 'relations':[]}]
        action(client,s,'c1',r['revision'],'custom',status=422,selections=selections)
        changed=action(client,s,'c1',r['revision'],'custom',extraction_override=True,selections=selections)
        assert changed['state']=='draft' and changed['assignment']['selections']==selections
        assert ok(client.get(url(s,'/chunks')))['chunks'][1]['review']['revision']==0
        assert ok(client.get('/ontology/graph-sources'))==[]


def test_global_two_documents_and_native_deletion(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    status1=rag.doc_status.get_by_id.return_value
    status2={**status1,'file_path':r'folder\second.txt','chunks_list':['c3'],'chunks_count':1}
    statuses={'d1':status1,'d2':status2}
    rag.doc_status.get_by_id.side_effect=lambda doc_id: statuses.get(doc_id)
    data['c3']={'full_doc_id':'d2','content':A,'chunk_order_index':0,'file_path':'second.txt'}
    with client_for(rag) as client:
        s=setup_doc(client,rag,data)
        data['c1']['file_path']='folder/a.txt'
        t=ok(client.post('/ontology/documents/d2/reviews',json={'ontology_ids':['devices'],'mode':'full'}))
        llm.return_value=encode(records('摄像机 D-001',31.5))
        queue(client,s,'c1');queue(client,t,'c3')
        sources=ok(client.get('/ontology/graph-sources'))
        assert {r['document_name'] for r in sources}=={'a.txt','second.txt'}
        graph=ok(client.post('/ontology/graph-sources/global/graph'))
        assert len(graph['nodes'])==4 and len(graph['edges'])==2
        assert {n['properties']['document_name'] for n in graph['nodes']}=={'a.txt','second.txt'}
        export=ok(client.post('/ontology/graph-sources/global/export'))
        ids={row['sourceEntityId'] for row in export['entities']}
        chunks={row['chunkId'] for row in export['evidence']}
        assert len(ids)==4 and len(chunks)==2
        from lightrag_import_contract import ImportPayload
        ImportPayload.model_validate(export)
        assert all(r['sourceEntityId'] in ids and r['targetEntityId'] in ids for r in export['relations'])
        assert all(set(r['sourceChunkIds'])<=chunks for r in export['entities']+export['relations'])
        assert all(set(a['sourceChunkIds'])<=chunks for r in export['entities'] for a in r['assertions'])
        assert export==ok(client.post('/ontology/graph-sources/global/export'))
        # Graph-source management retains review and native doc, destroys facts.
        ok(client.delete('/ontology/graph-sources/d2'))
        assert ok(client.get(url(t)))['review_id']==t['review_id']
        assert ok(client.get(url(t,'/chunk-progress')))=={}
        assert statuses['d2']
        # Native successful deletion removes review, attempts and layout/job rows.
        job(client,s,'extract_missing')
        statuses.pop('d1')
        asyncio.run(purge_missing_document(rag,'d1'))
        ok(client.get(url(s)),404)
        assert ok(client.get('/ontology/graph-sources'))==[]
        registry=get_runtime(rag).reviews().registry
        with registry.ontologies._connect() as db:
            for table in ('review_sessions','review_chunks','extraction_attempts','review_jobs','review_chunk_derivations','review_layout_edits'):
                assert not db.execute(f'SELECT 1 FROM {table} WHERE review_id=?',(s['review_id'],)).fetchone()
        assert ok(client.get('/ontology/schemas'))


def test_global_evidence_namespace_handles_same_chunk_id():
    base={'schemaVersion':'2.0','source':{'exportedAt':'2026-01-01','snapshotId':'x'},'ontology':None,
          'entities':[{'sourceEntityId':'a','sourceChunkIds':['same'],'assertions':[{'sourceChunkIds':['same'],'properties':{'chunk_id':'same'},'rawAttributes':{'evidence':{'chunk_id':'same'}}}]}],
          'relations':[],'evidence':[{'chunkId':'same','rawAttributes':{}}],'rawAttributes':{'complete':True}}
    result=merge_exports([({'document_id':'d1','document_name':'one'},deepcopy(base)),({'document_id':'d2','document_name':'two'},deepcopy(base))],'workspace')
    assert len({r['chunkId'] for r in result['evidence']})==2
    for entity,ev in zip(result['entities'],result['evidence']):
        a=entity['assertions'][0]
        assert a['sourceChunkIds']==[ev['chunkId']]
        assert a['rawAttributes']['evidence']['chunk_id']==ev['chunkId']
        assert a['properties']=={'chunk_id':'same'}


def test_catalog_uses_latest_usable_review_and_rejects_active_graph_delete(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s=setup_doc(client,rag,data)
        llm.return_value=encode(records('摄像机 D-001',31.5))
        queue(client,s,'c1')
        newer=start(client,mode='full')
        assert ok(client.get('/ontology/graph-sources'))[0]['review_id']==s['review_id']
        queue(client,newer,'c1')
        sources=ok(client.get('/ontology/graph-sources'))
        assert len(sources)==1 and sources[0]['review_id']==newer['review_id']
        registry=get_runtime(rag).jobs().registry
        task=registry.create(newer['review_id'],'extract_missing')
        ok(client.delete('/ontology/graph-sources/d1'),409)
        registry.cancel(newer['review_id'],task['job_id'],abandon=True)
        ok(client.delete('/ontology/graph-sources/d1'))
        assert ok(client.get('/ontology/graph-sources'))==[]
        assert ok(client.get(url(s))) and ok(client.get(url(newer)))


def test_source_scan_does_not_limit_to_100(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        s=setup_doc(client,rag,data)
        llm.return_value=encode(records('摄像机 D-001',31.5))
        queue(client,s,'c1')
        # A long run of empty reviews must not hide an older usable source.
        for _ in range(205):
            start(client,mode='full')
        assert ok(client.get('/ontology/graph-sources'))[0]['review_id']==s['review_id']


def test_bulk_missing_across_page_and_batches(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    with client_for(rag) as client:
        data.clear()
        for i in range(13):
            data[f'c{i}']={'full_doc_id':'d1','content':A,'chunk_order_index':i}
        rag.doc_status.get_by_id.return_value.update(chunks_list=list(data),chunks_count=len(data))
        upload(client,raw=TTL_KEYS)
        s=start(client,mode='full')
        llm.return_value=encode(records('摄像机 D-001',31.5))
        result=job(client,s,'extract_missing')
        assert result['state']=='completed' and result['progress']['targeted']==13
        assert result['progress']['extracted']==13 and llm.await_count==13
        assert len(ok(client.get(url(s,'/chunk-progress'))))==13


def test_delete_document_fences_queued_extraction(two_chunks):
    from unstruct_to_onto.extraction_routes import ExtractBatch
    rag,data=two_chunks
    mock_model(rag)
    with client_for(rag) as client:
        s=setup_doc(client,rag,data)
        ext=get_runtime(rag).extraction()
        context=asyncio.run(ext.prepare_queue(s['review_id'],ExtractBatch(chunks=[{'chunk_id':'c1','expected_revision':0}])))
        rag.doc_status.get_by_id.return_value=None
        asyncio.run(purge_missing_document(rag,'d1'))
        result=asyncio.run(ext.execute_prepared(s['review_id'],context))
        assert result[0]['state']=='stale'
        ok(client.get(url(s)),404)
        assert ok(client.get('/ontology/graph-sources'))==[]

def test_global_graph_same_resolved_identity_keeps_each_documents_values(two_chunks):
    rag,data=two_chunks
    llm=mock_model(rag)
    status1=rag.doc_status.get_by_id.return_value
    status2={**status1,"file_path":"second.txt","chunks_list":["c3"],"chunks_count":1}
    statuses={"d1":status1,"d2":status2}
    rag.doc_status.get_by_id.side_effect=lambda doc_id: statuses.get(doc_id)
    data["c3"]={"full_doc_id":"d2","content":B,"chunk_order_index":0,"file_path":"second.txt"}
    with client_for(rag) as client:
        s=setup_doc(client,rag,data)
        t=ok(client.post("/ontology/documents/d2/reviews",json={"ontology_ids":["devices"],"mode":"full"}))
        v=s["scope"][0]["version"]
        rules=[{"ontology_id":"devices","version":v,"class_uri":URI+cls,"key_attributes":[URI+key]}
               for cls,key in (("Device","deviceId"),("Zone","zoneId"))]
        ok(client.put("/ontology/fusion/identity-rules",json={"ontology_id":"devices","version":v,"rules":rules}))
        llm.return_value=encode(records("摄像机 D-001",31.5))
        queue(client,s,"c1")
        llm.return_value=encode(records("东门摄像机 D-001",32.5))
        queue(client,t,"c3")
        single=[ok(client.post(url(session,"/graph-latest"))) for session in (s,t)]
        # Fused IDs are review-scoped even for identical identity values.
        assert {n["id"] for n in single[0]["nodes"]}.isdisjoint(n["id"] for n in single[1]["nodes"])
        assert all(n["properties"]["identity_status"]=="resolved" for graph in single for n in graph["nodes"])
        global_graph=ok(client.post("/ontology/graph-sources/global/graph"))
        nodes={n["id"]:n for n in global_graph["nodes"]}
        assert len(nodes)==len(global_graph["nodes"])==4
        assert len({e["id"] for e in global_graph["edges"]})==2
        devices=[n["properties"] for n in nodes.values() if n["properties"]["class_uri"]==URI+"Device"]
        assert devices[0]["identity"]==devices[1]["identity"]
        assert {d["document_name"]:next(a["values"][0]["value"] for a in d["attributes"] if a["property_key"]=="temperature")
                for d in devices}=={"a.txt":31.5,"second.txt":32.5}
        for edge in global_graph["edges"]:
            assert {nodes[edge[k]]["properties"]["document_id"] for k in ("source","target")}=={edge["properties"]["document_id"]}
        assert global_graph==ok(client.post("/ontology/graph-sources/global/graph"))
