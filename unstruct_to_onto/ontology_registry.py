"""Versioned ontology metadata and original TTL; no document/chunk duplication."""
import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from .ontology_schema import SCHEMA_SEMANTICS, parse_ttl, InvalidOntology


class OntologyNotFound(LookupError):
    pass


class OntologyConflict(RuntimeError):
    pass


def validate_id(ontology_id):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", ontology_id):
        raise InvalidOntology("Ontology ID must be 1..80 safe ASCII characters")


class OntologyRegistry:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS ontology_versions (
                    ontology_id TEXT NOT NULL, version TEXT NOT NULL,
                    ttl BLOB NOT NULL, schema_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    PRIMARY KEY (ontology_id, version)
                );
                CREATE TABLE IF NOT EXISTS ontology_active (
                    ontology_id TEXT PRIMARY KEY, version TEXT NOT NULL,
                    FOREIGN KEY (ontology_id, version)
                    REFERENCES ontology_versions(ontology_id, version)
                );
            """)
            self._refresh_derived_schemas(db)

    @staticmethod
    def _refresh_derived_schemas(db):
        """Reparse stored TTL when compatibility semantics change."""
        rows = db.execute("SELECT ontology_id,version,ttl,schema_json FROM ontology_versions").fetchall()
        for row in rows:
            current = json.loads(row["schema_json"])
            if current.get("schema_semantics") == SCHEMA_SEMANTICS:
                continue
            _, schema = parse_ttl(row["ontology_id"], bytes(row["ttl"]))
            db.execute("UPDATE ontology_versions SET schema_json=? WHERE ontology_id=? AND version=?",
                       (json.dumps(schema, ensure_ascii=False), row["ontology_id"], row["version"]))

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def put(self, ontology_id, raw, expected_version=None):
        validate_id(ontology_id)
        _, schema = parse_ttl(ontology_id, raw)
        version = hashlib.sha256(raw).hexdigest()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT version FROM ontology_active WHERE ontology_id=?",
                                 (ontology_id,)).fetchone()
            old = current["version"] if current else None
            if old != version and old != expected_version:
                raise OntologyConflict("Active version changed; supply current expected_version")
            db.execute("""INSERT INTO ontology_versions(ontology_id,version,ttl,schema_json)
                          VALUES (?,?,?,?) ON CONFLICT(ontology_id,version) DO UPDATE SET
                          schema_json=excluded.schema_json""",
                       (ontology_id, version, raw, json.dumps(schema, ensure_ascii=False)))
            db.execute("INSERT INTO ontology_active VALUES (?,?) ON CONFLICT(ontology_id) DO UPDATE SET version=excluded.version",
                       (ontology_id, version))
        return self.get(ontology_id, version)

    def _record(self, db, ontology_id, version=None, *, include_ttl=False):
        fields = "v.ontology_id,v.version,v.schema_json,v.created_at" + (",v.ttl" if include_ttl else "")
        if version is None:
            row = db.execute(f"""SELECT {fields} FROM ontology_versions v JOIN ontology_active a
                               USING(ontology_id,version) WHERE v.ontology_id=?""", (ontology_id,)).fetchone()
        else:
            row = db.execute(f"SELECT {fields} FROM ontology_versions v WHERE ontology_id=? AND version=?",
                             (ontology_id, version)).fetchone()
        if row is None:
            raise OntologyNotFound(ontology_id)
        return row

    @staticmethod
    def _view(row):
        return {**json.loads(row["schema_json"]), "version": row["version"], "created_at": row["created_at"]}

    def get(self, ontology_id, version=None):
        with self._connect() as db:
            return self._view(self._record(db, ontology_id, version))

    def raw(self, ontology_id, version=None):
        with self._connect() as db:
            row = self._record(db, ontology_id, version, include_ttl=True)
            return bytes(row["ttl"])

    def list(self):
        with self._connect() as db:
            rows = db.execute("""SELECT v.ontology_id,v.version,v.schema_json,v.created_at FROM ontology_versions v JOIN ontology_active a
                                USING(ontology_id,version) ORDER BY ontology_id""").fetchall()
        return [self._summary(row) for row in rows]

    @classmethod
    def _summary(cls, row):
        data = cls._view(row)
        return {k: data[k] for k in ("ontology_id", "version", "created_at", "matchable", "issues")} | {
            name + "_count": len(data[name]) for name in ("classes", "object_properties", "datatype_properties")
        }

    def versions(self, ontology_id):
        with self._connect() as db:
            rows = db.execute("SELECT ontology_id,version,schema_json,created_at FROM ontology_versions WHERE ontology_id=? ORDER BY created_at DESC,version",
                              (ontology_id,)).fetchall()
        if not rows:
            raise OntologyNotFound(ontology_id)
        return [self._summary(row) for row in rows]

    def deactivate(self, ontology_id, expected_version):
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self._record(db, ontology_id)
            if current["version"] != expected_version:
                raise OntologyConflict("Active version changed")
            db.execute("DELETE FROM ontology_active WHERE ontology_id=?", (ontology_id,))

    def active_snapshot(self, ontology_ids):
        """Read immutable parsed schemas, not the original TTL blobs."""
        with self._connect() as db:
            db.execute("BEGIN")
            return self._active_snapshot(db, ontology_ids)

    def _active_snapshot(self, db, ontology_ids):
        """Reuse an existing transaction without loading TTL or profile data."""
        return [self._view(self._record(db, oid)) for oid in ontology_ids]

    def active_versions(self, ontology_ids):
        """Check for changes without reading stored schema or TTL content."""
        with self._connect() as db:
            db.execute("BEGIN")
            result = []
            for ontology_id in ontology_ids:
                row = db.execute("SELECT version FROM ontology_active WHERE ontology_id=?",
                                 (ontology_id,)).fetchone()
                if row is None:
                    raise OntologyNotFound(ontology_id)
                result.append(row["version"])
            return result
