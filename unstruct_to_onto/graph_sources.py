"""Document graph catalog and workspace-wide projection of existing fusion results.

Only the newest usable review of each current document participates. No new graph
store or cross-document identity inference. Reuse M6's result/export validation.
"""
import asyncio
import json
from starlette.concurrency import run_in_threadpool
from .chunks import DocumentNotFound, DocumentNotReady
from .fusion_models import FusionRequest, IdentityRule
from .fusion_service import FusionService
from .graph_projection import project_graph
from .review_registry import ReviewConflict, ReviewNotFound, fingerprint
from .lightrag_export import FORMAT

ALL = "__all_documents__"


def document_name(status, document_id):
    path = (status.get("file_path") or "").replace("\\", "/").rstrip("/")
    return path.rsplit("/", 1)[-1] if path and path not in ("unknown_source", "UNKNOWN_FILE_SOURCE", "-") else document_id


async def purge_missing_document(rag, doc_id, *, track_id=None):
    """Native delete/clear hook; never purge on a storage exception or live document."""
    from .runtime import get_runtime
    if await rag.doc_status.get_by_id(doc_id) is None:
        return await get_runtime(rag).reviews().call("delete_document_data", doc_id, track_id=track_id)


async def reconcile_deleted_documents(rag):
    from .runtime import get_runtime
    service = get_runtime(rag).reviews()
    ids = await service.call("document_ids")
    statuses = {}
    for offset in range(0,len(ids),100):
        page = ids[offset:offset+100]
        # Bounded concurrent native reads; a failed storage read aborts rather
        # than treating an unavailable database as deleted documents.
        values = await asyncio.gather(*(rag.doc_status.get_by_id(doc_id) for doc_id in page))
        for doc_id, status in zip(page, values):
            if status is None:
                await purge_missing_document(rag, doc_id)
            else:
                statuses[doc_id] = status
    return statuses


async def graph_sources(extraction):
    reviews = extraction.reviews
    statuses = await reconcile_deleted_documents(reviews.rag)
    candidates = await extraction.call("completed_reviews", None)
    result, seen = [], set()
    for source in candidates:
        doc_id = source["document_id"]
        if doc_id in seen:
            continue
        status = statuses.get(doc_id)
        if status is None:
            continue
        try:
            await reviews.load(source["review_id"], [])
        except (DocumentNotFound, DocumentNotReady, ReviewNotFound, ReviewConflict):
            continue
        seen.add(doc_id)
        result.append({**source, "document_name": document_name(status, doc_id), "file_path": status.get("file_path")})
    return result


def _namespace_chunks(value, mapping):
    """Remap protocol references (not arbitrary text/property values or native spans)."""
    if isinstance(value, list):
        return [_namespace_chunks(v, mapping) for v in value]
    if not isinstance(value, dict):
        return value
    out = {}
    for key, val in value.items():
        if key in ("chunkId", "chunk_id") and isinstance(val, str):
            out[key] = mapping.get(val, val)
        elif key == "sourceChunkIds" and isinstance(val, list):
            out[key] = [mapping.get(v, v) for v in val]
        elif key == "properties":
            # User ontology property local names may coincide with protocol keys.
            out[key] = val
        else:
            out[key] = _namespace_chunks(val, mapping)
    return out


def merge_exports(documents, workspace):
    """Concatenate v2 payloads while making evidence IDs globally unique."""
    result = {"schemaVersion":"2.0", "source":{"system":"lightrag-edp", "workspace":workspace or "default",
              "format":FORMAT, "exportedAt":max((data["source"]["exportedAt"] for _,data in documents), default="1970-01-01T00:00:00.000Z")},
              "ontology":None,"entities":[],"relations":[],"evidence":[],
              "rawAttributes":{"producer":"unstructToOnto","scope":"all_documents","documents":[],"complete":True}}
    for source, data in documents:
        mapping = {row["chunkId"]:"doc-chunk-"+fingerprint([source["document_id"],row["chunkId"]]) for row in data["evidence"]}
        local = _namespace_chunks(data, mapping)
        for row, original in zip(local["evidence"],data["evidence"]):
            row["rawAttributes"] = {**row.get("rawAttributes",{}), "documentName":source["document_name"],
                                    "originalChunkId":original["chunkId"]}
        for key in ("entities","relations"):
            for row in local[key]:
                row["rawAttributes"] = {**row.get("rawAttributes",{}), "documentId":source["document_id"], "documentName":source["document_name"]}
                for assertion in row.get("assertions", []):
                    assertion["rawAttributes"] = {**assertion.get("rawAttributes",{}),"documentId":source["document_id"],"documentName":source["document_name"]}
        for key in ("entities","relations","evidence"):
            result[key].extend(local[key])
        result["rawAttributes"]["documents"].append({"documentId":source["document_id"], "documentName":source["document_name"],
            "snapshotId":data["source"]["snapshotId"], **local["rawAttributes"]})
        result["rawAttributes"]["complete"] &= local["rawAttributes"]["complete"]
    result["source"]["snapshotId"] = fingerprint(result)
    return result


def merge_graphs(documents):
    result = {"review_id":ALL,"document_id":ALL,"directed":True,"multi":True,"read_only":True,
              "nodes":[],"edges":[],"is_truncated":False,"coverage":{},"complete":True,"self_loop_count":0,"documents":[]}
    for source, graph in documents:
        for key in ("nodes","edges"):
            for row in graph[key]:
                row["properties"].update(document_id=source["document_id"], document_name=source["document_name"])
            result[key].extend(graph[key])
        for key, value in graph["coverage"].items():
            result["coverage"][key] = result["coverage"].get(key,0)+value
        result["complete"] &= graph["complete"]
        result["self_loop_count"] += graph["self_loop_count"]
        result["documents"].append({"document_id":source["document_id"],"document_name":source["document_name"],"snapshot_id":graph["snapshot_id"]})
    result["snapshot_id"] = fingerprint(result["documents"])
    return result


async def build_global(extraction, *, export=False):
    sources = await graph_sources(extraction)
    documents = []
    for source in sources:
        rid = source["review_id"]
        saved = await extraction.call("get_identity_rules", [(s["ontology_id"],s["version"]) for s in source["scope"]])
        req = FusionRequest(identity_rules=[IdentityRule.model_validate(r) for r in saved], allow_partial=True)
        result = await FusionService(extraction).build(rid,req,"json" if export else "preview")
        documents.append((source, json.loads(result) if export else await run_in_threadpool(project_graph,result)))
    if await graph_sources(extraction) != sources:
        raise ReviewConflict("Graph sources changed during global snapshot; refresh and retry")
    if export:
        return await run_in_threadpool(merge_exports,documents,getattr(extraction.reviews.rag,"workspace","default"))
    return await run_in_threadpool(merge_graphs,documents)
