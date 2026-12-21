"""Deterministic projection of current M5 facts; no new extraction or graph storage."""
import re
import unicodedata
from collections import defaultdict
from copy import deepcopy
from .review_registry import canonical, fingerprint
from .profile_validation import SchemaConstraints, by_uri, unique, InvalidProfile
from .trustgraph_core.entity_normalizer import normalize_entity_name


def validate_identity_rules(rules, schemas):
    mapped = {s["ontology_id"]:s for s in schemas}
    result = {}
    for rule in rules:
        scope = (rule.ontology_id,rule.class_uri)
        if scope in result:
            raise InvalidProfile("Duplicate identity rule for class")
        schema = mapped.get(rule.ontology_id)
        if schema is None or schema["version"] != rule.version:
            raise InvalidProfile("Identity rule is outside review ontology versions")
        classes, attrs = by_uri(schema,"classes"), by_uri(schema,"datatype_properties")
        if rule.class_uri not in classes:
            raise InvalidProfile("Unknown identity class")
        unique(rule.key_attributes,"identity attribute")
        checker = SchemaConstraints(schema)
        for uri in rule.key_attributes:
            if uri not in attrs or not checker.accepts(rule.class_uri,attrs[uri]["domain_uris"]):
                raise InvalidProfile("Invalid identity attribute for class")
        result[scope] = sorted(rule.key_attributes)
    return result


def literal_key(attribute):
    # Exact JSON type, value, unit; no case-fold, numeric/unit conversion or fuzzy guessing.
    return canonical([type(attribute["value"]).__name__,attribute["value"],attribute.get("unit")])


def key_in_quote(value, quote):
    # Do not case-fold or remove identifier punctuation.
    text = unicodedata.normalize("NFKC", str(value)).strip()
    quote = unicodedata.normalize("NFKC", quote)
    # An ASCII identifier must not be merely a prefix/suffix of another
    # identifier, e.g. D-001 inside D-001-A or 1 inside 100.
    left = r"(?<![A-Za-z0-9_.-])" if re.match(r"[A-Za-z0-9_.-]",text) else ""
    right = r"(?![A-Za-z0-9_.-])" if re.search(r"[A-Za-z0-9_.-]$",text) else ""
    return bool(re.search(left+re.escape(text)+right,quote))


def identity(entity, rules):
    keys = rules.get((entity["ontology_id"],entity["class_uri"]))
    if not keys:
        return None,"no_identity_rule"
    values = []
    for uri in keys:
        def normalized_identity(a):
            value = a["value"]
            return unicodedata.normalize("NFKC", value).strip() if isinstance(value, str) else value
        candidates = {canonical([type(a["value"]).__name__,normalized_identity(a),a.get("unit")]):a
                      for a in entity["attributes"] if a["uri"]==uri}
        if len(candidates)!=1:
            return None,"missing_or_conflicting_identity"
        attribute = next(iter(candidates.values()))
        # Never treat an ungrounded inferred key as a trusted identifier.
        value = attribute["value"]
        if isinstance(value,bool) or (isinstance(value,str) and not value.strip()):
            return None,"unsupported_identity_value"
        if not key_in_quote(value,attribute["evidence"]["quote"]):
            return None,"identity_value_not_verbatim"
        values.append([uri,normalized_identity(attribute),attribute.get("unit")])
    return values,None


def evidence_ref(attempt, evidence):
    return {"document_id":attempt["document_id"],"chunk_id":attempt["chunk_id"],
            "attempt_id":attempt["attempt_id"],"review_revision":attempt["review_revision"],
            **deepcopy(evidence)}


def add_evidence(target, evidence):
    # Keep each original quote independently locatable. The composite
    # evidence group remains in the raw result and on each reference.
    if evidence.get("fragments"):
        base = {k:v for k,v in evidence.items() if k not in (
            "quote","spans","ambiguous","document_spans","document_offset_basis",
            "native_source_spans","total_matches")}
        for fragment in evidence["fragments"]:
            ref = {**base, **fragment}
            target.setdefault(fingerprint(ref), ref)
    else:
        target.setdefault(fingerprint(evidence),evidence)


def assemble(session, attempts, manifest, rules, schemas):
    allowed = validate_identity_rules(rules,schemas)
    schema_map = {s["ontology_id"]:s for s in schemas}
    versions = {s["ontology_id"]:s["version"] for s in session["scope"]}
    attr_defs = {oid:by_uri(s,"datatype_properties") for oid,s in schema_map.items()}
    rel_defs = {oid:by_uri(s,"object_properties") for oid,s in schema_map.items()}
    # Entity IDs are stable in this review for unchanged explicit identities;
    # local IDs use the chunk AND attempt, never a global name.
    def make_id(parts):
        return "urn:unstruct:instance:"+fingerprint([session["review_id"],*parts])
    entities, edges, sources = {}, {}, {}
    unresolved = []
    names = defaultdict(set)
    for attempt in attempts:
        if attempt is None or attempt["state"]!="succeeded":
            continue
        aid, cid = attempt["attempt_id"],attempt["chunk_id"]
        sources[aid] = {k:deepcopy(attempt.get(k)) for k in ("attempt_id","document_id","chunk_id","review_revision",
                       "source_revision","source_fingerprint","source","model","profile","prompt_hash","created_at","finished_at")}
        for entity in attempt["result"]["entities"]:
            values, reason = identity(entity,allowed)
            oid, cls = entity["ontology_id"],entity["class_uri"]
            scope = [oid,versions[oid],cls]
            eid = make_id(["identity",*scope,values]) if values is not None else make_id(["mention",*scope,cid,aid,entity["id"]])
            item = entities.setdefault(eid,{"id":eid,"ontology_id":oid,"ontology_version":versions[oid],
                "class_uri":cls,"name":entity["name"],"names":{},"identity":values,
                "identity_status":"resolved" if values is not None else reason,
                "evidence":{},"attributes":{},"mentions":[]})
            ref = evidence_ref(attempt,entity["evidence"])
            add_evidence(item["evidence"],ref)
            add_evidence(item["names"].setdefault(entity["name"],{}),ref)
            for alias in entity.get("aliases", []):
                ref = evidence_ref(attempt, alias["evidence"])
                add_evidence(item["evidence"],ref)
                add_evidence(item["names"].setdefault(alias["name"],{}),ref)
            item["mentions"].append({"chunk_id":cid,"attempt_id":aid,"local_id":entity["id"]})
            names[(oid,cls,normalize_entity_name(entity["name"]))].add(eid)
            for a in entity["attributes"]:
                definition = attr_defs[oid][a["uri"]]
                attr = item["attributes"].setdefault(a["uri"],{"uri":a["uri"],
                     "datatype_uri":next(iter(definition["range_uris"]),None),"values":{}})
                value = attr["values"].setdefault(literal_key(a),{"value":a["value"],"unit":a.get("unit"),"evidence":{}})
                if a.get("datatype_fallback"):
                    value.update({k:a[k] for k in ("datatype_uri","declared_datatype_uris","datatype_fallback")})
                add_evidence(value["evidence"],evidence_ref(attempt,a["evidence"]))
    # Map original local IDs to the chosen instance ID before merging directed relations.
    remap = {(m["attempt_id"],m["local_id"]):e["id"] for e in entities.values() for m in e["mentions"]}
    for attempt in attempts:
        if attempt is None or attempt["state"]!="succeeded":
            continue
        for r in attempt["result"]["relations"]:
            oid = r["ontology_id"]
            source = remap[(attempt["attempt_id"],r["source"])]
            target = remap[(attempt["attempt_id"],r["target"])]
            key = (oid,r["uri"],source,target)
            edge = edges.setdefault(key,{"id":"urn:unstruct:relation:"+fingerprint(key),
                "ontology_id":oid,"ontology_version":versions[oid],"uri":r["uri"],
                "source":source,"target":target,"functional":bool(rel_defs[oid][r["uri"]]["functional"]),"evidence":{}})
            add_evidence(edge["evidence"],evidence_ref(attempt,r["evidence"]))
    for (oid,cls,hint), ids in sorted(names.items()):
        if hint and len(ids)>1:
            members = [entities[eid] for eid in sorted(ids)]
            common = set.intersection(*(set(e["attributes"]) for e in members))
            shared = [uri for uri in sorted(common) if len(set.intersection(
                *(set(e["attributes"][uri]["values"]) for e in members))) > 0]
            unresolved.append({"ontology_id":oid,"class_uri":cls,"name_hint":hint,
                               "candidate_ids":sorted(ids),"reason":"similar_name_not_identity",
                               "shared_attribute_uris":shared,
                               "confidence_hint":"shared_attributes" if shared else "name_only"})
    conflicts = []
    for e in entities.values():
        e["evidence"] = list(e["evidence"].values())
        e["names"] = [{"name":name,"evidence":list(refs.values())} for name,refs in e["names"].items()]
        e["attributes"] = list(e["attributes"].values())
        for a in e["attributes"]:
            a["values"] = list(a["values"].values())
            for v in a["values"]:
                v["evidence"] = list(v["evidence"].values())
            # Multiple values are retained; not necessarily contradiction (e.g. time-series).
            a["multiple_values"] = len(a["values"])>1
            if a["multiple_values"]:
                conflicts.append({"kind":"multiple_attribute_values","entity_id":e["id"],"uri":a["uri"]})
    functional = defaultdict(list)
    for e in edges.values():
        e["evidence"] = list(e["evidence"].values())
        if e["functional"]:
            functional[(e["ontology_id"],e["source"],e["uri"])].append(e["id"])
    disputed = set()
    for (oid,source,uri), ids in functional.items():
        if len(ids)>1:
            conflicts.append({"kind":"functional_relation_conflict","ontology_id":oid,"entity_id":source,
                              "uri":uri,"relation_ids":ids})
            disputed.update(ids)
    for edge in edges.values():
        edge["conflicted"] = edge["id"] in disputed
    rule_data = sorted((r.model_dump(mode="json") for r in rules),key=lambda r:(r["ontology_id"],r["class_uri"]))
    for rule in rule_data:
        rule["key_attributes"] = sorted(rule["key_attributes"])
    return {"schema_version":"unstruct-fusion-v1","review_id":session["review_id"],
            "document_id":session["document_id"],"source_revision":session["source_revision"],
            "ontology_scope":session["scope"],"complete":not any(m.get("extraction_status") for m in manifest),
            **({"schema_warnings":{s["ontology_id"]:s["warnings"] for s in schemas if s.get("warnings")}}
               if any(s.get("warnings") for s in schemas) else {}),
            "snapshot_id":fingerprint([session["review_id"],manifest,rule_data]),
            "identity_rules":rule_data,
            "coverage":{"total_chunks":len(manifest),"extracted_chunks":sum(m["state"]=="confirmed" and m["attempt_id"] is not None for m in manifest),
                        "skipped_chunks":sum(m["state"]=="skipped" for m in manifest),
                        **({"partial_chunks":sum(m.get("extraction_status")=="partial" for m in manifest),
                            "missing_chunks":sum(m.get("extraction_status")=="missing" for m in manifest)}
                           if any(m.get("extraction_status") for m in manifest) else {})},
            "entities":list(entities.values()),"relations":list(edges.values()),
            "conflicts":conflicts,"disambiguation_candidates":unresolved,"sources":list(sources.values()),
            "contributions":manifest,
            **({"extraction_diagnostics":[{"chunk_id":a["chunk_id"],"attempt_id":a["attempt_id"],
                                         **a["result"]["diagnostics"]} for a in attempts
                                        if a and a.get("result") and a["result"].get("diagnostics")]}
               if any(a and a.get("result") and a["result"].get("diagnostics") for a in attempts) else {})}


def extracted_classes(result):
    counts = defaultdict(int)
    for entity in result["entities"]:
        counts[(entity["ontology_id"], entity["class_uri"])] += 1
    return [{"ontology_id": oid, "class_uri": uri, "count": count}
            for (oid, uri), count in sorted(counts.items())]


def select_result_classes(result, selection):
    """Filter actual facts, never fabricate instances or leave dangling edges."""
    if selection is None:
        return result
    available = {(e["ontology_id"], e["class_uri"]) for e in result["entities"]}
    selected = {(r.ontology_id, r.class_uri) for r in selection}
    if len(selected) != len(selection) or not selected <= available:
        raise InvalidProfile("Export selection must contain only classes with current extraction results")
    result["entities"] = [e for e in result["entities"] if (e["ontology_id"], e["class_uri"]) in selected]
    ids = {e["id"] for e in result["entities"]}
    result["relations"] = [r for r in result["relations"] if r["source"] in ids and r["target"] in ids]
    rel_ids = {r["id"] for r in result["relations"]}
    conflicts = []
    for c in result["conflicts"]:
        if c["entity_id"] not in ids:
            continue
        if "relation_ids" in c:
            c = {**c, "relation_ids": [r for r in c["relation_ids"] if r in rel_ids]}
            if len(c["relation_ids"]) < 2:
                continue
        conflicts.append(c)
    result["conflicts"] = conflicts
    disputed = {rid for c in conflicts for rid in c.get("relation_ids", [])}
    for r in result["relations"]:
        r["conflicted"] = r["id"] in disputed
    result["disambiguation_candidates"] = [c for c in result["disambiguation_candidates"]
                                           if (c["ontology_id"], c["class_uri"]) in selected]
    result["selected_classes"] = [{"ontology_id": oid, "class_uri": uri} for oid, uri in sorted(selected)]
    result["snapshot_id"] = fingerprint([result["snapshot_id"], result["selected_classes"]])
    return result
