"""Complete document snapshot, deterministic merge and serialization."""
from starlette.concurrency import run_in_threadpool
from .fusion import assemble
from .fusion_rdf import to_turtle
from .review_registry import ReviewConflict, canonical
from .extraction_registry import decision_key
from .review_service import chunk_fingerprint, expected_snapshot
from .chunks import read_prepared_chunk_ids, DocumentNotReady


class FusionService:
    def __init__(self, extraction):
        self.extraction = extraction
        self.reviews = extraction.reviews

    async def build(self, review_id, request, format="json"):
        session = await self.reviews.call("get",review_id)
        schemas,_ = await self.reviews.scope(session)
        records = []
        # Reuse M4 load for source ownership/fingerprint checks; read in bounded
        # pages to avoid loading all native text simultaneously.
        ids = session["chunk_ids"]
        for offset in range(0,len(ids),100):
            _,rows,page = await self.reviews.load(review_id,ids[offset:offset+100])
            # Keep compact immutable references only; do not retain M4 candidate
            # vectors/proposals/full schema and example snapshots for every chunk.
            records.extend({**{k:r[k] for k in ("chunk_id","revision","state","source_fingerprint")},
                            "decision_key":decision_key(r)} for r in page)
        attempts,manifest = await self.extraction.call("export_snapshot",review_id,records)
        result = await run_in_threadpool(assemble,session,attempts,manifest,request.identity_rules,schemas)
        if request.expected_snapshot_id is not None and request.expected_snapshot_id != result["snapshot_id"]:
            raise ReviewConflict("Fusion preview changed; refresh before downloading")
        if format == "preview":
            output = result
        elif format == "ttl":
            output = await run_in_threadpool(to_turtle,result,schemas)
        else:
            output = await run_in_threadpool(canonical,result)
        # Native storage and registry cannot share a database transaction.
        # Verify all source fingerprints again, then verify complete manifest in
        # a single fresh SQLite transaction, including new successful re-extracts.
        for offset in range(0,len(ids),100):
            rows = await read_prepared_chunk_ids(self.reviews.rag,session["document_id"],
                     ids[offset:offset+100],expected_snapshot=expected_snapshot(session))
            if any(chunk_fingerprint(row)!=record["source_fingerprint"]
                   for row,record in zip(rows,records[offset:offset+100])):
                raise DocumentNotReady("Source changed during export; retry")
        _,latest = await self.extraction.call("export_snapshot",review_id,records,manifest_only=True)
        if latest!=manifest:
            raise ReviewConflict("Extraction results changed during export; retry")
        return output
