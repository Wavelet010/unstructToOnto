"""LightRAG-EDP candidate JSON v2 exchange adapter; no new LLM or storage."""
from .review_registry import fingerprint
from .trustgraph_core.parser import OntologyParser

FORMAT = "LIGHTRAG_ONTOLOGY_CANDIDATES_JSON"


def local(uri):
    return OntologyParser.local_name(uri)


def exchange_local(uri):
    name = local(uri)
    return name.rsplit(":", 1)[-1] if name.lower().startswith("urn:") else name


def export_property_key(uri, class_uri, definition=None):
    """Prefer the receiver's declared key; otherwise remove known URI/class prefixes."""
    definition = definition or {}
    if definition.get("property_key"):
        return definition["property_key"]
    key = exchange_local(uri)
    owners = {exchange_local(owner) for owner in [class_uri, *definition.get("domain_uris", [])]}
    # Longer class names first: e.g. Event_Detail before Event. Never
    # split unrelated underscores or change the case of the business key.
    for owner in sorted(owners, key=lambda name: (-len(name), name)):
        prefix = owner + "_"
        if owner and len(key) > len(prefix) and key[:len(prefix)].casefold() == prefix.casefold():
            return key[len(prefix):]
    return key


def property_definitions(schemas):
    return {(schema["ontology_id"], schema["version"], definition["uri"]): definition
            for schema in schemas for definition in schema["datatype_properties"].values()}


def unique(items):
    return list(dict.fromkeys(items))


def evidence_row(row, document_id, order):
    # Only fields needed by the exchange protocol; no internal cache metadata.
    embedding = row.get("embedding_text") or row.get("chunk_text") or ""
    return {
        "chunkId": row["chunk_id"], "content": row["content"],
        "embeddingText": embedding if isinstance(embedding, str) else "",
        "filePath": row.get("file_path") or "",
        "fullDocId": row.get("full_doc_id") or document_id,
        "chunkOrderIndex": order,
        "rawAttributes": {k: row[k] for k in ("heading", "heading_breadcrumb",
                          "parsed_source_span", "source_segments", "chunking_strategy",
                          "chunk_order_index") if k in row},
    }


def to_lightrag_candidates(result, chunks, workspace, created_at, schemas=()):
    """Keep one scalar assertion per value/evidence and one relation per source claim.

    The receiver keys properties by business property key, not URI. Keep full
    property IRIs, units, offsets and provenance in rawAttributes. Never invent
    confidence or use a class definition as an extracted description.
    """
    definitions = property_definitions(schemas)
    chunk_map = {c["chunkId"]: c for c in chunks}
    source_map = {s["attempt_id"]: s for s in result["sources"]}
    schema_warnings = result.get("schema_warnings", {})

    def refs(evidence):
        ids = unique(e["chunk_id"] for e in evidence)
        # Missing source evidence is a broken export invariant, not an empty quote.
        paths = unique(chunk_map[c]["filePath"] for c in ids if chunk_map[c]["filePath"])
        return {"sourceChunkIds": ids, "filePaths": paths}

    def provenance(ev):
        source = source_map.get(ev.get("attempt_id"), {})
        return {"evidence": ev, "model": source.get("model"),
                "profile": source.get("profile"), "promptHash": source.get("prompt_hash"),
                "extractedAt": source.get("finished_at")}

    entities, relations = [], []
    for entity in result["entities"]:
        cls = local(entity["class_uri"])
        all_evidence = list(entity["evidence"])
        assertions = []

        def add_assertion(ev, properties, raw):
            # Same original fact and same provenance -> stable assertion ID.
            raw = {**raw, **provenance(ev)}
            claim = {
                "sourceAssertionId": "entity-claim-" + fingerprint([entity["id"], properties, raw]),
                "ontologyClass": cls, "ontologyClassUri": entity["class_uri"],
                "description": ev["quote"], "properties": properties,
                "evidenceQuote": ev["quote"], "confidence": None,
                **refs([ev]), "schemaConforms": False if raw.get("datatypeFallback") else (None if schema_warnings.get(entity["ontology_id"]) else True),
                "rawAttributes": {**raw, "schemaWarnings": schema_warnings.get(entity["ontology_id"], [])},
            }
            assertions.append(claim)

        # Preserve all names and their actual evidence. The old receiver accepts
        # extra assertion metadata but does not automatically promote aliases.
        names = entity.get("names") or [{"name": entity["name"], "evidence": entity["evidence"]}]
        for name in names:
            for ev in name["evidence"]:
                add_assertion(ev, {}, {"entityName": name["name"]})
                all_evidence.append(ev)
        for attr in entity["attributes"]:
            definition = definitions.get((entity["ontology_id"], entity["ontology_version"], attr["uri"]))
            key = export_property_key(attr["uri"], entity["class_uri"], definition)
            for value in attr["values"]:
                for ev in value["evidence"]:
                    add_assertion(ev, {key: value["value"]},
                                  {"propertyUri": attr["uri"], "datatypeUri": value.get("datatype_uri", attr.get("datatype_uri")),
                                   **({"datatypeFallback": value["datatype_fallback"],
                                       "declaredDatatypeUris": value["declared_datatype_uris"]}
                                      if value.get("datatype_fallback") else {}),
                                   "unit": value.get("unit"), "multipleValues": attr["multiple_values"]})
                    all_evidence.append(ev)
        # Keep order and remove exact duplicate assertions only.
        assertions = list({a["sourceAssertionId"]: a for a in assertions}.values())
        entities.append({
            "sourceEntityId": entity["id"], "name": entity["name"],
            "sourceType": cls.lower(), "ontologyClassUri": entity["class_uri"],
            "description": next((ev["quote"] for ev in entity["evidence"]), ""),
            **refs(all_evidence), "assertions": assertions,
            "rawAttributes": {
                "producer": "unstructToOnto", "ontologyId": entity["ontology_id"],
                "ontologyVersion": entity["ontology_version"], "names": names,
                "identity": entity["identity"], "identityStatus": entity["identity_status"],
                "mentions": entity["mentions"], "complete": result["complete"],
            },
        })
    for relation in result["relations"]:
        for ev in relation["evidence"]:
            # Keep separate source claims instead of presenting the first quote
            # as if it applied verbatim to all source chunks.
            relations.append({
                "sourceRelationId": "relation-claim-" + fingerprint([relation["id"], ev]),
                "sourceEntityId": relation["source"], "targetEntityId": relation["target"],
                "predicate": local(relation["uri"]), "predicateUri": relation["uri"],
                "keywords": [local(relation["uri"])], "description": ev["quote"],
                "properties": {}, "evidenceQuote": ev["quote"], "confidence": None,
                **refs([ev]), "directionStatus": "SCHEMA_ALIGNED",
                "schemaConforms": None if schema_warnings.get(relation["ontology_id"]) else True, "schemaViolations": [],
                "assertionKind": "ONTOLOGY_RELATION_CANDIDATE",
                "rawAttributes": {"producer": "unstructToOnto", "relationId": relation["id"],
                                  "ontologyId": relation["ontology_id"],
                                  "ontologyVersion": relation["ontology_version"],
                                  "functional": relation["functional"],
                                  "conflicted": relation["conflicted"], "schemaWarnings": schema_warnings.get(relation["ontology_id"], []), **provenance(ev)},
            })
    # Deterministic snapshot time: the most recent included attempt, or review
    # creation for empty/skip-only snapshots. Wall-clock export time would make
    # identical re-downloads fail the receiver's snapshot idempotency check.
    timestamps = [s.get("finished_at") or s.get("created_at") for s in result["sources"]]
    snapshot_time = max([created_at, *[t for t in timestamps if t]])
    export = {
        "schemaVersion": "2.0",
        "source": {"system": "lightrag-edp", "workspace": workspace or "default",
                   "exportedAt": snapshot_time, "format": FORMAT},
        "ontology": None, "entities": entities, "relations": relations,
        "evidence": chunks,
        # Extension for local consumers. The legacy importer ignores unknown
        # top-level fields; per-fact rawAttributes survive its model validation.
        "rawAttributes": {"producer": "unstructToOnto", "nativeSnapshotId": result["snapshot_id"],
                          "reviewId": result["review_id"], "documentId": result["document_id"],
                          "complete": result["complete"], "coverage": result["coverage"],
                          "conflicts": result["conflicts"],
                          "disambiguationCandidates": result["disambiguation_candidates"],
                          "extractionDiagnostics": result.get("extraction_diagnostics", []),
                          "schemaWarnings": schema_warnings,
                          "contributions": result["contributions"],
                          **({"selectedClasses":result["selected_classes"]} if "selected_classes" in result else {})},
    }
    export["source"]["snapshotId"] = fingerprint(export)
    return export
