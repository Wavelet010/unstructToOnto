"""Complete document snapshot, deterministic merge and serialization."""
from starlette.concurrency import run_in_threadpool
from .fusion import assemble, select_result_classes
from .fusion_rdf import to_turtle
from .graph_projection import project_graph
from .lightrag_export import evidence_row, to_lightrag_candidates
from .review_registry import ReviewConflict, canonical
from .extraction_registry import decision_key
from .review_service import chunk_fingerprint
from .chunks import DocumentNotReady


class FusionService:
    def __init__(self, extraction):
        self.extraction = extraction
        self.reviews = extraction.reviews

    async def build(self, review_id, request, format="json"):
        session = await self.reviews.call("get",review_id)
        schemas,_ = await self.reviews.scope(session)
        records = []
        evidence = []
        source_fingerprints = []
        # Reuse M4 load for source ownership/fingerprint checks; read in bounded
        # pages to avoid loading all native text simultaneously.
        ids = session["chunk_ids"]
        for offset in range(0,len(ids),100):
            _,rows,page = await self.reviews.load(review_id,ids[offset:offset+100])
            source_fingerprints.extend(chunk_fingerprint(row) for row in rows)
            if format == "json":
                evidence.extend(evidence_row(row, session["document_id"], offset+i)
                                for i, (row, record) in enumerate(zip(rows, page))
                                if record["state"] == "confirmed")
            # Keep compact immutable references only; do not retain M4 candidate
            # vectors/proposals/full schema and example snapshots for every chunk.
            records.extend({**{k:r[k] for k in ("chunk_id","revision","state","source_fingerprint")},
                            "decision_key":decision_key(r)} for r in page)
        attempts,manifest = await self.extraction.call("export_snapshot",review_id,records,allow_partial=request.allow_partial)
        result = await run_in_threadpool(assemble,session,attempts,manifest,request.identity_rules,schemas)
        result = select_result_classes(result, request.selected_classes)
        if request.expected_snapshot_id is not None and request.expected_snapshot_id != result["snapshot_id"]:
            raise ReviewConflict("Fusion preview changed; refresh before downloading")
        if format == "preview":
            output = result
        elif format == "graph":
            output = await run_in_threadpool(project_graph,result,schemas)
        elif format == "ttl":
            output = await run_in_threadpool(to_turtle,result,schemas)
        elif format == "json":
            included = {source["chunk_id"] for source in result["sources"]}
            candidates = await run_in_threadpool(
                to_lightrag_candidates, result, [row for row in evidence if row["chunkId"] in included],
                getattr(self.reviews.rag, "workspace", "default"), session["created_at"], schemas)
            output = await run_in_threadpool(canonical, candidates)
        elif format == "native":
            output = await run_in_threadpool(canonical,result)
        else:
            raise ValueError("Unsupported export format")
        # Native storage and registry cannot share a database transaction.
        # Verify all source fingerprints again, then verify complete manifest in
        # a single fresh SQLite transaction, including new successful re-extracts.
        for offset in range(0,len(ids),100):
            rows = await self.reviews.read_rows(session,ids[offset:offset+100])
            if any(chunk_fingerprint(row)!=expected
                   for row,expected in zip(rows,source_fingerprints[offset:offset+100])):
                raise DocumentNotReady("Source changed during export; retry")
        _,latest = await self.extraction.call("export_snapshot",review_id,records,manifest_only=True,allow_partial=request.allow_partial)
        if latest!=manifest:
            raise ReviewConflict("Extraction results changed during export; retry")
        return output
