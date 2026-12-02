"""Versioned upload intent and atomic handoff to the existing review/job services."""
import asyncio
import json
import logging
import time
import uuid
from typing import Literal
from pydantic import Field, model_validator
from starlette.concurrency import run_in_threadpool
from .profile_models import StrictModel, Identifier, Version
from .review_models import ReviewCreate
from .review_registry import ReviewConflict, ReviewNotFound, canonical
from .chunks import prepared_snapshot, source_revision, DocumentNotReady
from .profile_validation import InvalidProfile

logger = logging.getLogger(__name__)


class ScopeRef(StrictModel):
    ontology_id: Identifier
    version: Version


class UploadPlan(StrictModel):
    review: ReviewCreate
    scope: list[ScopeRef] = Field(min_length=1,max_length=32)
    operation: Literal["match","auto"] = "match"

    @model_validator(mode="after")
    def validate_scope(self):
        ids = [x.ontology_id for x in self.scope]
        if len(ids)!=len(set(ids)) or set(ids)!=set(self.review.ontology_ids):
            raise ValueError("Upload scope must exactly match review ontology IDs")
        return self


class UploadRegistry:
    def __init__(self, jobs):
        self.jobs = jobs
        self.reviews = jobs.reviews
        self.ontologies = jobs.ontologies
        with self.ontologies._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS ontology_uploads (
                    track_id TEXT PRIMARY KEY, filename TEXT NOT NULL, plan_json TEXT NOT NULL,
                    state TEXT NOT NULL, claim_token TEXT, document_id TEXT, review_id TEXT, job_id TEXT,
                    error TEXT, created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                );
                CREATE INDEX IF NOT EXISTS ontology_uploads_doc ON ontology_uploads(document_id);
            """)

    def _row(self, db, track_id):
        row = db.execute("SELECT * FROM ontology_uploads WHERE track_id=?",(track_id,)).fetchone()
        if not row:
            raise ReviewNotFound("Ontology upload not found")
        return row

    def _view(self,db,row):
        view = dict(row)
        view["plan"] = json.loads(view.pop("plan_json"))
        view.pop("claim_token")
        if view["job_id"]:
            view["job"] = self.jobs.view(self.jobs._row(db,view["review_id"],view["job_id"]))
        return view

    def _validate(self, db, plan):
        scope = sorted((s.model_dump(mode="json") for s in plan.scope),key=lambda s:s["ontology_id"])
        schemas, _ = self.reviews.profiles._eligible_snapshot(db,[s["ontology_id"] for s in scope])
        if scope != [{"ontology_id":s["ontology_id"],"version":s["version"]} for s in schemas]:
            raise ReviewConflict("Upload ontology versions changed; select again")
        if any(not s["matchable"] for s in schemas):
            raise InvalidProfile("Upload contains incompatible ontology")
        config = plan.review.model_dump(mode="json")
        config["ontology_ids"] = [s["ontology_id"] for s in scope]
        if config["fixed_profile"]:
            self.reviews._active_profile(db,{"scope":scope},config["fixed_profile"])
        return schemas,config

    def validate(self, plan):
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            self._validate(db,plan)

    def reserve(self, track_id, filename, plan):
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._validate(db,plan)
            db.execute("INSERT INTO ontology_uploads(track_id,filename,plan_json,state) VALUES (?,?,?,'queued')",
                       (track_id,filename,canonical(plan.model_dump(mode="json"))))
            return self._view(db,self._row(db,track_id))

    def detail(self,track_id):
        with self.ontologies._connect() as db:
            return self._view(db,self._row(db,track_id))

    def list(self,offset=0,limit=20):
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            rows=db.execute("SELECT * FROM ontology_uploads ORDER BY rowid DESC LIMIT ? OFFSET ?",(limit,offset)).fetchall()
            total=db.execute("SELECT count(*) FROM ontology_uploads").fetchone()[0]
            return {"items":[self._view(db,r) for r in rows],"total":total}

    def claim(self,track_id):
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=self._row(db,track_id)
            if row["state"]!="queued":
                return None
            token=uuid.uuid4().hex
            db.execute("UPDATE ontology_uploads SET state='waiting',claim_token=?,error=NULL,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE track_id=?",(token,track_id))
            return token,UploadPlan.model_validate_json(row["plan_json"])

    def reset(self,track_id):
        """Explicitly fence a stranded waiting worker; never restart a linked job."""
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=self._row(db,track_id)
            if row["state"]=="linked":
                raise ReviewConflict("Upload already linked; use document job controls")
            db.execute("UPDATE ontology_uploads SET state='queued',claim_token=NULL,error=NULL,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE track_id=?",(track_id,))
            return self._view(db,self._row(db,track_id))

    def fail(self,track_id,token,error):
        with self.ontologies._connect() as db:
            db.execute("UPDATE ontology_uploads SET state='failed',error=?,claim_token=NULL,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE track_id=? AND claim_token=? AND state='waiting'",
                       (error[:2000],track_id,token))

    def owns(self,track_id,token):
        with self.ontologies._connect() as db:
            row=self._row(db,track_id)
            return row["state"]=="waiting" and row["claim_token"]==token

    def link(self,track_id,token,doc_id,snapshot):
        # Review, initial job and upload pointers commit atomically. No duplicate
        # review on retry, no unlinked job after a partial commit.
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=self._row(db,track_id)
            if row["state"]!="waiting" or row["claim_token"]!=token:
                return None
            plan=UploadPlan.model_validate_json(row["plan_json"])
            schemas,config=self._validate(db,plan)
            if not snapshot[2]:
                raise InvalidProfile("Document has no prepared chunks")
            session=self.reviews._create(db,doc_id,source_revision(snapshot),snapshot[2],schemas,config)
            job=self.jobs._create(db,session["review_id"],plan.operation)
            db.execute("""UPDATE ontology_uploads SET state='linked',document_id=?,review_id=?,job_id=?,
                        claim_token=NULL,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE track_id=?""",
                        (doc_id,session["review_id"],job["job_id"],track_id))
            return job


class UploadService:
    def __init__(self,rag,jobs,registry):
        self.rag=rag
        self.jobs=jobs
        self.registry=registry

    async def call(self,method,*args):
        return await run_in_threadpool(lambda:getattr(self.registry,method)(*args))

    async def execute(self,track_id,*,timeout=3600,poll_interval=2):
        claimed=await self.call("claim",track_id)
        if claimed is None:
            return
        token,_=claimed
        try:
            deadline=time.monotonic()+timeout
            while time.monotonic()<deadline and await self.call("owns",track_id,token):
                docs=await self.rag.aget_docs_by_track_id(track_id)
                if len(docs)>1:
                    raise ReviewConflict("Upload track unexpectedly identifies multiple documents")
                if docs:
                    doc_id=next(iter(docs))
                    status=await self.rag.doc_status.get_by_id(doc_id)
                    if status and status.get("track_id")==track_id:
                        metadata=status.get("metadata") or {}
                        if status.get("status")=="failed" or metadata.get("is_duplicate"):
                            raise DocumentNotReady("Native document processing failed or duplicate")
                        if status.get("status")=="processed":
                            if metadata.get("skip_kg") is not True:
                                raise DocumentNotReady("Native upload was not prepared in ontology mode")
                            # Read all actual chunks once before linking; status may
                            # become visible before native storage flush completes.
                            try:
                                _,snapshot=await prepared_snapshot(self.rag,doc_id)
                                from .chunks import read_prepared_chunk_ids
                                for offset in range(0,len(snapshot[2]),100):
                                    await read_prepared_chunk_ids(self.rag,doc_id,list(snapshot[2][offset:offset+100]),expected_snapshot=snapshot)
                            except DocumentNotReady:
                                await asyncio.sleep(poll_interval)
                                continue
                            latest, current = await prepared_snapshot(self.rag,doc_id)
                            if current != snapshot or latest.get("track_id") != track_id:
                                await asyncio.sleep(poll_interval)
                                continue
                            job=await self.call("link",track_id,token,doc_id,snapshot)
                            if job:
                                await self.jobs.execute(job["review_id"],job["job_id"])
                            return
                await asyncio.sleep(poll_interval)
            await self.call("fail",track_id,token,"Native preparation timed out; inspect document status and retry handoff")
        except asyncio.CancelledError:
            await asyncio.shield(self.call("fail",track_id,token,"Server interrupted handoff"))
            raise
        except Exception as exc:
            logger.warning("Ontology upload handoff failed: %s",type(exc).__name__)
            await self.call("fail",track_id,token,str(exc) if isinstance(exc,(ReviewConflict,DocumentNotReady,InvalidProfile)) else type(exc).__name__)
