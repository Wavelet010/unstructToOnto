"""Document-level jobs delegate all work to M4/M5 and their native model queues."""
import asyncio
import logging
from starlette.concurrency import run_in_threadpool
from .review_models import MatchBatch, ReviewAction
from .extraction_registry import decision_key
from .extraction_prompt import source_text, ExtractionInputError
from .review_registry import ReviewConflict, ReviewNotFound
from .profile_validation import InvalidProfile
from .chunks import DocumentNotReady, DocumentNotFound

logger = logging.getLogger(__name__)


class JobService:
    def __init__(self, extraction, registry, extract_batch):
        self.extraction = extraction
        self.reviews = extraction.reviews
        self.registry = registry
        self.extract_batch = extract_batch

    async def call(self, method, *args, **kwargs):
        return await run_in_threadpool(lambda: getattr(self.registry,method)(*args,**kwargs))

    async def start(self, review_id, operation):
        session,_,_ = await self.reviews.load(review_id,[])
        await self.reviews.scope(session)
        return await self.call("create",review_id,operation)

    async def execute(self, review_id, job_id):
        try:
            job = await self.call("claim",review_id,job_id)
        except ReviewNotFound:
            return  # Document was deleted before the worker started.
        if not job:
            return
        progress = job["progress"]
        phase = "starting"

        async def update(next_phase, terminal=None, error=None):
            nonlocal phase
            phase = next_phase
            try:
                value = await self.call("update",review_id,job_id,phase,progress,terminal=terminal,error=error)
            except ReviewNotFound:
                return False
            return value["state"]=="running"

        def items(records):
            return [{"chunk_id":r["chunk_id"],"expected_revision":r["revision"]} for r in records]

        def usable(row):
            try:
                source_text(row)
                return True
            except ExtractionInputError:
                return False

        try:
            session = await self.reviews.call("get",review_id)
            ids = session["chunk_ids"]
            if job["operation"] in ("retry_failed", "extract_missing"):
                # Freeze eligibility at job start. Never include a newly failed
                # chunk in the same retry, and never retry already successful blocks.
                statuses = await self.extraction.call("chunk_progress",review_id)
                failed_states = {"failed", "stale", "abandoned"}
                retry = job["operation"] == "retry_failed"
                progress.update(scanned=0, failed_chunks=[], remaining_review=0, targeted=0)
                for offset in range(0,len(ids),8):
                    if not await update("extracting"):
                        return
                    _,_,records = await self.reviews.load(review_id,ids[offset:offset+8])
                    selected=[]
                    for r in records:
                        status = statuses.get(r["chunk_id"])
                        wanted = (status is not None and (status["state"] in failed_states or status["phase"]=="partial")) if retry else status is None
                        if not wanted or r["state"] == "skipped":
                            continue
                        if r["state"] not in ("draft","confirmed") and not (r["state"]=="pending" and session["config"]["mode"]=="full"):
                            progress["remaining_review"] += 1
                            continue
                        selected.append(r)
                    progress["targeted"] += len(selected)

                    async def extract_one(r):
                        cid = r["chunk_id"]
                        # Isolate invalid assignments with single-chunk reservations,
                        # but process up to eight concurrently through M5's native queue.
                        try:
                            status = statuses.get(cid) or {}
                            request = self.extract_batch(chunks=items([r]), force=retry, allow_partial=True,
                                reextract_mode="supplement" if status.get("phase")=="partial" else None)
                            context = await self.extraction.prepare_queue(review_id,request,independent=False)
                            results = await self.extraction.execute_prepared(review_id,context)
                            return cid, results[0]["state"] == "succeeded" and (results[0].get("result") or {}).get("complete",True)
                        except (ReviewConflict,InvalidProfile,ExtractionInputError) as exc:
                            logger.warning("Bulk extraction skipped chunk %s: %s",cid,exc)
                            return cid, False

                    for cid, succeeded in await asyncio.gather(*(extract_one(r) for r in selected)):
                        if succeeded:
                            progress["extracted"] += 1
                        else:
                            progress["failed"] += 1
                            progress["failed_chunks"].append(cid)
                    progress["scanned"] = offset+len(records)
                if progress["failed"]:
                    await update("done","failed",f"{progress['failed']} chunk(s) failed")
                elif progress["remaining_review"]:
                    await update("review","awaiting_review")
                else:
                    await update("done","completed")
                return
            if job["operation"] in ("match","auto"):
                for offset in range(0,len(ids),20):
                    if not await update("matching"):
                        return
                    _,rows,records = await self.reviews.load(review_id,ids[offset:offset+20])
                    pending = [r for row,r in zip(rows,records) if (usable(row) or not row["content"].strip()) and
                        r["state"]=="pending" and not r["locked"] and r["candidates"] is None and r["assignment"] is None]
                    if pending:
                        changed = await self.reviews.match(review_id,MatchBatch(chunks=items(pending)))
                        progress["matched"] += len(changed)
                    progress["scanned"] = offset+len(records)
                    if not await update("matching"):
                        return
                if job["operation"]=="auto":
                    # Only confirm the unmodified automatic proposal. Manual
                    # drafts, no-match, blanks, and skipped decisions are never
                    # turned into accepted facts by the job.
                    progress["scanned"]=0
                    for offset in range(0,len(ids),20):
                        if not await update("confirming"):
                            return
                        _,rows,records = await self.reviews.load(review_id,ids[offset:offset+20])
                        for row,r in zip(rows,records):
                            if usable(row) and r["state"]=="draft" and not r["locked"] and r["assignment"] and (
                                r["assignment"]["origin"].startswith("automatic_") and r["assignment"]==r["proposal"]):
                                if not await update("confirming"):
                                    return
                                await self.reviews.action(review_id,r["chunk_id"],ReviewAction(
                                    expected_revision=r["revision"],action="confirm"))
                                progress["auto_confirmed"] += 1
                        progress["scanned"]=offset+len(records)
            readiness = await self.extraction.call("readiness",review_id)
            progress["remaining_review"] = readiness["remaining"]
            if not readiness["ready"]:
                await update("review","awaiting_review")
                return
            if job["operation"]=="match":
                await update("matching","completed")
                return
            progress["scanned"]=0
            progress["failed_chunks"]=[]
            # Existing M5 current reads only valid attempts. Already successful
            # blocks are not resubmitted even if the model changed; explicit
            # force-reextract remains the existing per-chunk operation.
            for offset in range(0,len(ids),8):
                if not await update("extracting"):
                    return
                _,_,records = await self.reviews.load(review_id,ids[offset:offset+8])
                current = await self.extraction.call("current",review_id,records)
                pending = [r for r,a in zip(records,current) if (a is None or
                    (a.get("result") or {}).get("complete", True) is False) and r["state"] in ("confirmed","skipped")]
                progress["reused"] += sum(a is not None and a["state"]=="succeeded" and
                    (a.get("result") or {}).get("complete", True) for a in current)
                progress["skipped"] += sum(a is not None and a["state"]=="skipped" for a in current)
                if pending:
                    results = await self.extraction.run(review_id,self.extract_batch(chunks=items(pending)))
                    progress["extracted"] += sum(a["state"]=="succeeded" and (a.get("result") or {}).get("complete", True) for a in results)
                    progress["skipped"] += sum(a["state"]=="skipped" for a in results)
                    failed = [a for a in results if a["state"] not in ("succeeded","skipped") or
                              (a.get("result") or {}).get("complete", True) is False]
                    progress["failed"] += len(failed)
                    if failed:
                        progress["failed_chunks"].extend(a["chunk_id"] for a in failed)
                progress["scanned"]=offset+len(records)
                if not await update("extracting"):
                    return
            if progress["failed"] > 0:
                await update("extracting","failed",f"{progress['failed']} chunk(s) failed; successful chunks were saved—inspect extraction history and retry the job")
                return
            # Use the same complete-snapshot check as M6, not merely a count.
            compact = []
            for offset in range(0,len(ids),100):
                if not await update("verifying"):
                    return
                _,_,records = await self.reviews.load(review_id,ids[offset:offset+100])
                compact.extend({**{k:r[k] for k in ("chunk_id","revision","state","source_fingerprint")},
                                "decision_key":decision_key(r)} for r in records)
            await self.extraction.call("export_snapshot",review_id,compact,manifest_only=True)
            await update("done","completed")
        except asyncio.CancelledError:
            await asyncio.shield(update(phase,"failed","Server interrupted job"))
            raise
        except ReviewNotFound:
            return  # Native document deletion fences this worker.
        except (ReviewConflict,InvalidProfile,DocumentNotReady,DocumentNotFound) as exc:
            await update(phase,"failed",str(exc)[:2000])
        except Exception as exc:
            logger.exception("Document job failed")
            await update(phase,"failed","Document job failed: "+type(exc).__name__)
