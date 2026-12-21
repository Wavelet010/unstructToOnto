"""Versioned per-chunk attempts, no additional document or graph storage."""
import json
import uuid
from .review_registry import canonical, fingerprint, ReviewConflict, ReviewNotFound


def decision_key(record):
    # Lock/unlock is not a fact change; a different frozen assignment is.
    value = {"state":record["state"], "source_fingerprint":record["source_fingerprint"],
             "assignment":record["assignment"]}
    if record.get("decision_generation",0):
        value["generation"] = record["decision_generation"]
    return fingerprint(value)


class ExtractionRegistry:
    def __init__(self, reviews):
        self.reviews = reviews
        self.ontologies = reviews.ontologies
        with self.ontologies._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS extraction_attempts (
                    attempt_id TEXT PRIMARY KEY,
                    review_id TEXT NOT NULL,
                    chunk_id TEXT NOT NULL,
                    review_revision INTEGER NOT NULL,
                    decision_key TEXT NOT NULL,
                    state TEXT NOT NULL,
                    details_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    finished_at TEXT,
                    FOREIGN KEY(review_id,chunk_id) REFERENCES review_chunks(review_id,chunk_id)
                );
                CREATE INDEX IF NOT EXISTS extract_chunk_idx ON extraction_attempts(review_id,chunk_id,created_at);
                CREATE UNIQUE INDEX IF NOT EXISTS extract_running_idx ON extraction_attempts(review_id,chunk_id)
                    WHERE state='running';
                CREATE TABLE IF NOT EXISTS fusion_identity_rules (
                    ontology_id TEXT NOT NULL,
                    version TEXT NOT NULL,
                    rules_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    PRIMARY KEY(ontology_id, version)
                );
            """)

    def _view(self, row):
        result = dict(row)
        details = json.loads(result.pop("details_json"))
        return {**result, **details}

    def _attempt(self, db, review_id, attempt_id):
        row = db.execute("SELECT * FROM extraction_attempts WHERE review_id=? AND attempt_id=?",
                         (review_id, attempt_id)).fetchone()
        if row is None:
            raise ReviewNotFound("Extraction attempt not found")
        return row

    def _ready(self, db, session):
        # Read only readiness, not candidate/proposal blobs.
        counts = dict(db.execute("""SELECT json_extract(record_json,'$.state'),count(*)
            FROM review_chunks WHERE review_id=? AND chunk_id IN (SELECT value FROM json_each(?)) GROUP BY 1""", (session["review_id"],canonical(session["chunk_ids"]))).fetchall())
        total = len(session["chunk_ids"])
        confirmed, skipped = counts.get("confirmed",0), counts.get("skipped",0)
        return {"total":total,"confirmed":confirmed,"skipped":skipped,
                "remaining":total-confirmed-skipped,"ready":total > 0 and confirmed+skipped==total}

    def readiness(self, review_id):
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            session = self.reviews._session(db, review_id)
            self.reviews._current_scope(db, session)
            return self._ready(db, session)

    def progress(self, review_id):
        """Summary of recorded decisions and attempts, not an original-file scan."""
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            session = self.reviews._session(db,review_id)
            self.reviews._current_scope(db,session)
            summary = self._ready(db,session)
            records = db.execute("""SELECT chunk_id,json_extract(record_json,'$.state') AS state,
                json_extract(record_json,'$.source_fingerprint') AS source_fingerprint,
                json_extract(record_json,'$.assignment') AS assignment,
                coalesce(json_extract(record_json,'$.decision_generation'),0) AS decision_generation
                FROM review_chunks WHERE review_id=? AND chunk_id IN (SELECT value FROM json_each(?))""",(review_id,canonical(session["chunk_ids"]))).fetchall()
            keys = {}
            for r in records:
                if r["state"] in ("confirmed","skipped"):
                    record = dict(r)
                    record["assignment"] = json.loads(record["assignment"]) if record["assignment"] is not None else None
                    keys[record["chunk_id"]] = decision_key(record)
            latest, successful, partial = {}, set(), set()
            running = 0
            for r in db.execute("""SELECT chunk_id,decision_key,state, json_extract(details_json,'$.result.complete') AS result_complete FROM extraction_attempts
                WHERE review_id=? ORDER BY rowid""",(review_id,)):
                cid = r["chunk_id"]
                running += int(r["state"] == "running")
                if keys.get(cid) != r["decision_key"]:
                    continue
                latest[cid] = r["state"]
                if r["state"] in ("succeeded", "skipped"):
                    if r["result_complete"] == 0:
                        successful.discard(cid)
                        partial.add(cid)
                    else:
                        successful.add(cid)
                        partial.discard(cid)
            successful.update(r["chunk_id"] for r in records if r["state"]=="skipped")
            summary.update(current_complete=len(successful), current_missing=summary["total"]-len(successful),
                current_partial=len(partial),
                running_attempts=running,
                latest_failed=sum(s in ("failed","stale","abandoned") for s in latest.values()),
                result_scope="recorded_decisions; source revalidated when reading results")
            return summary

    def document_summaries(self, document_ids):
        """Compact per-document latest review & extraction summary without N+1 calls."""
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            has_jobs = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_jobs'"
            ).fetchone() is not None
            result = {}
            for doc_id in dict.fromkeys(document_ids):
                row = db.execute(
                    "SELECT review_id, session_json, created_at FROM review_sessions WHERE document_id=? ORDER BY created_at DESC, review_id LIMIT 1",
                    (doc_id,),
                ).fetchone()
                if row is None:
                    result[doc_id] = None
                    continue
                session = {**json.loads(row["session_json"]), "created_at": row["created_at"]}
                review_id = session["review_id"]
                scope_stale = False
                try:
                    self.reviews._current_scope(db, session)
                except ReviewConflict:
                    scope_stale = True
                historical_scope = any(
                    (current := db.execute("SELECT version FROM ontology_active WHERE ontology_id=?",
                                           (s["ontology_id"],)).fetchone()) is None or
                    current["version"] != s["version"] for s in session["scope"])
                summary = self._ready(db, session)
                records = db.execute(
                    """SELECT chunk_id,json_extract(record_json,'$.state') AS state,
                    json_extract(record_json,'$.source_fingerprint') AS source_fingerprint,
                    json_extract(record_json,'$.assignment') AS assignment,
                    coalesce(json_extract(record_json,'$.decision_generation'),0) AS decision_generation
                    FROM review_chunks WHERE review_id=? AND chunk_id IN (SELECT value FROM json_each(?))""",
                    (review_id, canonical(session["chunk_ids"])),
                ).fetchall()
                keys = {}
                for r in records:
                    if r["state"] in ("confirmed", "skipped"):
                        rec = dict(r)
                        rec["assignment"] = json.loads(rec["assignment"]) if rec["assignment"] is not None else None
                        keys[rec["chunk_id"]] = decision_key(rec)
                latest, successful, partial = {}, set(), set()
                running = 0
                for r in db.execute(
                    "SELECT chunk_id,decision_key,state, json_extract(details_json,'$.result.complete') AS result_complete FROM extraction_attempts WHERE review_id=? ORDER BY rowid",
                    (review_id,),
                ):
                    cid = r["chunk_id"]
                    running += int(r["state"] == "running")
                    if keys.get(cid) != r["decision_key"]:
                        continue
                    latest[cid] = r["state"]
                    if r["state"] in ("succeeded", "skipped"):
                        if r["result_complete"] == 0:
                            successful.discard(cid)
                            partial.add(cid)
                        else:
                            successful.add(cid)
                            partial.discard(cid)
                successful.update(r["chunk_id"] for r in records if r["state"]=="skipped")
                active_job = None
                if has_jobs:
                    jrow = db.execute(
                        "SELECT job_id, operation, state, phase FROM review_jobs WHERE review_id=? ORDER BY rowid DESC LIMIT 1",
                        (review_id,),
                    ).fetchone()
                    if jrow is not None and jrow["state"] in ("queued", "running", "cancel_requested"):
                        active_job = dict(jrow)
                result[doc_id] = {
                    "review_id": review_id,
                    "mode": session["config"].get("mode"),
                    "scope_stale": scope_stale, "historical_scope": historical_scope,
                    "active_job": active_job,
                    "current_complete": len(successful),
                    "current_partial": len(partial),
                    "current_missing": summary["total"] - len(successful),
                    "running_attempts": running,
                    "latest_failed": sum(s in ("failed", "stale", "abandoned") for s in latest.values()),
                    **summary,
                }
            return result

    def get_identity_rules(self, scopes):
        """Return saved default identity rules for the requested (ontology_id, version) pairs."""
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            out = []
            for oid, ver in dict.fromkeys(scopes):
                row = db.execute(
                    "SELECT rules_json FROM fusion_identity_rules WHERE ontology_id=? AND version=?",
                    (oid, ver),
                ).fetchone()
                if row:
                    out.extend(json.loads(row["rules_json"]))
            return out

    def save_identity_rules(self, ontology_id, version, rules):
        """Persist validated default identity rules for an immutable ontology version."""
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if rules:
                db.execute(
                    """INSERT INTO fusion_identity_rules(ontology_id, version, rules_json, updated_at)
                    VALUES (?,?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                    ON CONFLICT(ontology_id, version) DO UPDATE
                    SET rules_json=excluded.rules_json, updated_at=excluded.updated_at""",
                    (ontology_id, version, canonical(rules)),
                )
            else:
                db.execute(
                    "DELETE FROM fusion_identity_rules WHERE ontology_id=? AND version=?",
                    (ontology_id, version),
                )
            return rules

    def completed_reviews(self, limit=50):
        """List reviews with usable results; distinguish partial from complete."""
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            rows = db.execute(
                """SELECT review_id, document_id, session_json, created_at FROM review_sessions s
                WHERE EXISTS (SELECT 1 FROM extraction_attempts a WHERE a.review_id=s.review_id AND a.state='succeeded')
                ORDER BY created_at DESC, rowid DESC""",
            ).fetchall()
            completed = []
            for row in rows:
                if limit is not None and len(completed) >= limit:
                    break
                session = {**json.loads(row["session_json"]), "created_at": row["created_at"]}
                try:
                    self.reviews._current_scope(db, session)
                except ReviewConflict:
                    continue
                summary = self._ready(db, session)
                if summary["total"] == 0:
                    continue
                review_id = session["review_id"]
                records = db.execute(
                    """SELECT chunk_id,json_extract(record_json,'$.state') AS state,
                    json_extract(record_json,'$.source_fingerprint') AS source_fingerprint,
                    json_extract(record_json,'$.assignment') AS assignment,
                    coalesce(json_extract(record_json,'$.decision_generation'),0) AS decision_generation
                    FROM review_chunks WHERE review_id=? AND chunk_id IN (SELECT value FROM json_each(?))""",
                    (review_id, canonical(session["chunk_ids"])),
                ).fetchall()
                keys = {}
                for r in records:
                    if r["state"] in ("confirmed", "skipped"):
                        rec = dict(r)
                        rec["assignment"] = json.loads(rec["assignment"]) if rec["assignment"] is not None else None
                        keys[rec["chunk_id"]] = decision_key(rec)
                skipped = {r["chunk_id"] for r in records if r["state"] == "skipped"}
                successful = {}
                successful_ids = {}
                has_running = False
                for r in db.execute(
                    "SELECT chunk_id,attempt_id,decision_key,state, json_extract(details_json,'$.result.complete') AS result_complete FROM extraction_attempts WHERE review_id=? ORDER BY rowid",
                    (review_id,),
                ):
                    if r["state"] == "running":
                        has_running = True
                    if keys.get(r["chunk_id"]) == r["decision_key"] and r["state"] == "succeeded":
                        successful[r["chunk_id"]] = r["result_complete"] != 0
                        successful_ids[r["chunk_id"]] = r["attempt_id"]
                if not successful:
                    continue
                complete_count = sum(successful.values()) + len(skipped)
                partial_count = len(successful) - sum(successful.values())
                completed.append({
                    "review_id": review_id,
                    "document_id": session["document_id"],
                    "created_at": session["created_at"],
                    "mode": session["config"].get("mode"),
                    "total": summary["total"],
                    "complete": complete_count == summary["total"],
                    "current_complete": complete_count, "current_partial": partial_count,
                    "running": has_running, "scope": session["scope"],
                    "result_revision": fingerprint([session.get("layout_revision",0), session["source_revision"], keys, successful_ids]),
                })
            return completed

    def begin(self, review_id, prepared, force=False, allow_partial=False, independent=False):
        """Reserve all selected attempts atomically, using the reviewed revision."""
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            session = self.reviews._session(db, review_id)
            self.reviews._current_scope(db, session)
            if independent and db.execute("SELECT 1 FROM sqlite_master WHERE type=\'table\' AND name=\'review_jobs\'").fetchone() and db.execute("SELECT 1 FROM review_jobs WHERE review_id=? AND state IN (\'queued\',\'running\',\'cancel_requested\')",(review_id,)).fetchone():
                raise ReviewConflict("A document-wide job is active; finish it before submitting individual chunks")
            if not allow_partial and not self._ready(db, session)["ready"]:
                raise ReviewConflict("Confirm or skip all document chunks before formal extraction")
            results = []
            profile_cache = {}
            for record, details in prepared:
                cid = record["chunk_id"]
                old = self.reviews._record(db, session, cid)
                key = decision_key(record)
                if old["revision"] != record["revision"] or decision_key(old) != key:
                    raise ReviewConflict("Review changed before extraction")
                self.reviews._validate_record_profile(db,old,profile_cache)
                if db.execute("SELECT 1 FROM extraction_attempts WHERE review_id=? AND chunk_id=? AND state='running'",
                              (review_id,cid)).fetchone():
                    raise ReviewConflict("Chunk extraction already running; inspect or abandon the attempt")
                # Latest successful result for the same exact decision and prompt/model
                # may be reused. Failure of a forced retry does not remove history.
                if not force and not details.get("error"):
                    prior = db.execute("""SELECT * FROM extraction_attempts WHERE review_id=? AND chunk_id=?
                        AND decision_key=? AND state IN ('succeeded','skipped')
                        ORDER BY rowid DESC LIMIT 1""",
                        (review_id,cid,key)).fetchone()
                    if prior and json.loads(prior["details_json"])["execution_key"] == details["execution_key"] and (
                            json.loads(prior["details_json"]).get("result") or {}).get("complete", True):
                        results.append((self._view(prior),False))
                        continue
                attempt_id = uuid.uuid4().hex
                state = "failed" if details.get("error") else ("skipped" if record["state"] == "skipped" else "running")
                db.execute("""INSERT INTO extraction_attempts(attempt_id,review_id,chunk_id,review_revision,decision_key,state,details_json,finished_at)
                    VALUES (?,?,?,?,?,?,?,CASE WHEN ? IN ('skipped','failed') THEN strftime('%Y-%m-%dT%H:%M:%fZ','now') END)""",
                    (attempt_id,review_id,cid,record["revision"],key,state,canonical(details),state))
                results.append((self._view(self._attempt(db,review_id,attempt_id)),state=="running"))
            return results

    def mark_submitted(self,review_id,attempt_id):
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=self._attempt(db,review_id,attempt_id)
            if row["state"]!="running":
                return False
            details=json.loads(row["details_json"])
            details["phase"]="model_queue"
            db.execute("UPDATE extraction_attempts SET details_json=? WHERE attempt_id=?",
                       (canonical(details),attempt_id))
            return True

    def chunk_progress(self,review_id):
        """Compact current decision status; never fetch result blobs into the UI."""
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            session=self.reviews._session(db,review_id)
            self.reviews._current_scope(db,session)
            keys={}
            for r in db.execute("""SELECT chunk_id,record_json FROM review_chunks
                WHERE review_id=? AND chunk_id IN (SELECT value FROM json_each(?))""",
                (review_id,canonical(session["chunk_ids"]))):
                rec=json.loads(r["record_json"])
                if rec["state"] in ("confirmed","skipped"):
                    keys[r["chunk_id"]]=decision_key(rec)
            result={}
            for r in db.execute("""SELECT chunk_id,attempt_id,decision_key,state,
                json_extract(details_json,'$.phase') AS phase,
                json_extract(details_json,'$.error') AS error
                FROM extraction_attempts WHERE review_id=? ORDER BY rowid""",(review_id,)):
                if keys.get(r["chunk_id"])==r["decision_key"]:
                    result[r["chunk_id"]]={k:r[k] for k in ("attempt_id","state","phase","error")}
            return result

    def finish(self, review_id, attempt_id, state, *, result=None, error=None, diagnostics=None):
        with self.ontologies._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._attempt(db,review_id,attempt_id)
            if row["state"] != "running":
                return self._view(row)  # Abandoned attempt may never publish.
            details = json.loads(row["details_json"])
            if state == "succeeded":
                session = self.reviews._session(db,review_id)
                try:
                    self.reviews._current_scope(db,session)
                    old = self.reviews._record(db,session,row["chunk_id"])
                    if old["revision"] != row["review_revision"] or decision_key(old) != row["decision_key"]:
                        raise ReviewConflict("Review changed during extraction")
                except ReviewConflict as exc:
                    state,result,error = "stale",None,str(exc)
            if state == "succeeded" and details.get("reextract_mode") == "supplement":
                prior = db.execute("""SELECT * FROM extraction_attempts WHERE review_id=? AND chunk_id=?
                    AND decision_key=? AND state='succeeded' AND attempt_id<>?
                    ORDER BY rowid DESC LIMIT 1""",
                    (review_id,row["chunk_id"],row["decision_key"],attempt_id)).fetchone()
                if prior:
                    from .extraction_merge import merge_results
                    previous = self._view(prior)
                    result = merge_results(previous["result"],result,previous["attempt_id"])
                    details["supplemented_from"] = previous.get("supplemented_from", []) + [previous["attempt_id"]]
            details.update(result=result if state=="succeeded" else None, error=error,
                           phase="partial" if state=="succeeded" and result and not result.get("complete", True) else state)
            if diagnostics:
                details["diagnostics"] = diagnostics
            db.execute("""UPDATE extraction_attempts SET state=?,details_json=?,
                       finished_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE attempt_id=?""",
                       (state,canonical(details),attempt_id))
            return self._view(self._attempt(db,review_id,attempt_id))

    def abandon(self, review_id, attempt_id):
        # Explicitly release a reservation left after a process crash. This does
        # not cancel an in-flight provider call, but prevents it from publishing.
        return self.finish(review_id,attempt_id,"abandoned",error="Attempt abandoned by user")

    def history(self, review_id, chunk_id, offset=0, limit=50):
        with self.ontologies._connect() as db:
            session = self.reviews._session(db,review_id)
            # Retired chunks remain available as historical attempts, never current facts.
            if chunk_id not in session["chunk_ids"] and not db.execute("SELECT 1 FROM review_chunks WHERE review_id=? AND chunk_id=?",(review_id,chunk_id)).fetchone():
                raise ReviewNotFound(chunk_id)
            rows = db.execute("""SELECT * FROM extraction_attempts WHERE review_id=? AND chunk_id=?
                ORDER BY rowid DESC LIMIT ? OFFSET ?""",(review_id,chunk_id,limit,offset)).fetchall()
            return [self._view(row) for row in rows]

    def detail(self, review_id, attempt_id):
        with self.ontologies._connect() as db:
            return self._view(self._attempt(db,review_id,attempt_id))

    def _current_rows(self, db, session, records, *, manifest_only=False):
        results = []
        profile_cache = {}
        for record in records:
            cid = record["chunk_id"]
            latest = self.reviews._record(db,session,cid)
            key = record.get("decision_key") or decision_key(record)
            if latest["revision"] != record["revision"] or decision_key(latest) != key:
                raise ReviewConflict("Review changed during result read")
            if record["state"] not in ("confirmed","skipped"):
                results.append(None)
                continue
            self.reviews._validate_record_profile(db,latest,profile_cache)
            columns = "attempt_id,state,json_extract(details_json,'$.result.complete') AS result_complete" if manifest_only else "*"
            row = db.execute(f"""SELECT {columns} FROM extraction_attempts WHERE review_id=? AND chunk_id=? AND decision_key=?
                AND state IN ('succeeded','skipped') ORDER BY rowid DESC LIMIT 1""",
                (session["review_id"],cid,key)).fetchone()
            results.append((dict(row) if manifest_only else self._view(row)) if row else None)
        return results

    def current(self, review_id, records):
        """Only successes that match the current decision, never stale facts."""
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            session = self.reviews._session(db,review_id)
            self.reviews._current_scope(db,session)
            return self._current_rows(db,session,records)

    def export_snapshot(self, review_id, records, *, manifest_only=False, allow_partial=False):
        """One SQLite read transaction for the entire selected review, not page-wise snapshots."""
        with self.ontologies._connect() as db:
            db.execute("BEGIN")
            session = self.reviews._session(db,review_id)
            self.reviews._current_scope(db,session)
            if [r["chunk_id"] for r in records] != session["chunk_ids"]:
                raise ReviewConflict("Export requires every document chunk in source order")
            current = self._current_rows(db,session,records,manifest_only=manifest_only)
            missing = [r["chunk_id"] for r,a in zip(records,current)
                       if r["state"] not in ("confirmed","skipped") or
                       (r["state"] == "confirmed" and (a is None or a["state"] != "succeeded" or (not manifest_only and a["result"] is None))) or
                       (r["state"] == "skipped" and a is not None and a["state"] != "skipped")]
            partial = [r["chunk_id"] for r, a in zip(records, current) if a is not None and
                       (a.get("result_complete") == 0 if manifest_only else
                        (a.get("result") or {}).get("complete", True) is False)]
            if (missing or partial) and not allow_partial:
                raise ReviewConflict(f"Export requires complete extraction; missing {len(missing)}, partial {len(partial)}: {', '.join((missing + partial)[:10])}")
            # Explicitly skipped decisions need no model call or separate extraction attempt.
            running = db.execute("SELECT count(*) FROM extraction_attempts WHERE review_id=? AND state='running'",(review_id,)).fetchone()[0]
            if running and not allow_partial:
                raise ReviewConflict("Extraction is running; finish or abandon it before exporting")
            manifest = [{"chunk_id":r["chunk_id"],"review_revision":r["revision"],
                         "source_fingerprint":r["source_fingerprint"],"decision_key":r.get("decision_key") or decision_key(r),
                         "state":r["state"],"attempt_id":a["attempt_id"] if a else None}
                        for r,a in zip(records,current)]
            missing_set, partial_set = set(missing), set(partial)
            for entry in manifest:
                cid = entry["chunk_id"]
                if cid in missing_set:
                    entry["extraction_status"] = "missing"
                elif cid in partial_set:
                    entry["extraction_status"] = "partial"
            return current, manifest
