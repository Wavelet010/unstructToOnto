"""Lossless read-only projection of the M6 snapshot to LightRAG's graph payload.

No write to the native RAG graph store and no name-based edge coalescing.
"""
from collections import Counter


def local(uri):
    return uri.rsplit("#",1)[-1].rsplit("/",1)[-1] or uri


def project_graph(result):
    loops=Counter(r["source"] for r in result["relations"] if r["source"]==r["target"])
    nodes=[]
    for entity in result["entities"]:
        eid=entity["id"]
        name=entity["name"]
        nodes.append({"id":eid,"labels":[name+(f" ↻{loops[eid]}" if loops[eid] else "")],
            "properties":{"entity_id":name,"entity_type":entity["ontology_id"]+" · "+entity["class_uri"],
                "ontology_id":entity["ontology_id"],"ontology_version":entity["ontology_version"],
                "class_uri":entity["class_uri"],"identity_status":entity["identity_status"],
                "identity":entity["identity"],"names":entity["names"],"attributes":entity["attributes"],
                "mentions":entity["mentions"],"evidence":entity["evidence"],"self_loop_count":loops[eid]}})
    edges=[{"id":r["id"],"source":r["source"],"target":r["target"],"type":r["uri"],
            "properties":{"keywords":local(r["uri"]),"predicate_uri":r["uri"],"ontology_id":r["ontology_id"],
                "ontology_version":r["ontology_version"],"functional":r["functional"],"conflicted":r["conflicted"],
                "evidence":r["evidence"],"weight":1}}
           for r in result["relations"]]
    return {"snapshot_id":result["snapshot_id"],"review_id":result["review_id"],
            "document_id":result["document_id"],"directed":True,"multi":True,"read_only":True,
            "nodes":nodes,"edges":edges,"is_truncated":False,"coverage":result["coverage"],"complete":result.get("complete", True),
            "self_loop_count":sum(loops.values())}
