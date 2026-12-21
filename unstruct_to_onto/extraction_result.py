"""Evidence-aware adapter around the original TrustGraph mixed JSONL parser."""
import json
import math
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from pydantic import ValidationError
from .profile_models import OntologySelection, ExampleEntity, ExampleAttribute, ExampleRelation
from .profile_validation import validate_selection, validate_examples, validate_literal, temporal_string_fallback, InvalidProfile
from .trustgraph_core.extraction_core import ExtractionCore
from .trustgraph_core.simplified_parser import parse_extraction_response
from .trustgraph_core.entity_normalizer import normalize_entity_name
from .extraction_prompt import source_text, schema_ids, ExtractionInputError


class InvalidExtraction(ValueError):
    def __init__(self, message, diagnostics=None):
        super().__init__(message)
        self.diagnostics = diagnostics


CORE = ExtractionCore()
FIELDS = {
    "entity": {"type","ontology_id","id","entity","entity_type","evidence"},
    "attribute": {"type","ontology_id","entity_id","entity","entity_type","attribute","value","evidence"},
    "relationship": {"type","ontology_id","subject_id","subject","subject_type","relation","object_id","object","object_type","evidence"},
}


def parse_complete_jsonl(raw, issues):
    """Recover complete JSON records, including arrays and pretty-printed JSON."""
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 4 * 1024 * 1024:
        raise InvalidExtraction("Model response is empty, not text, or too large")
    text = raw.strip()
    text = re.sub(r"(?m)^\s*```(?:jsonl|json)?\s*$", "", text)
    decoder = json.JSONDecoder()
    records = []
    ended = False

    def append(number, item):
        nonlocal ended
        if not isinstance(item, dict):
            issues.append({"line": number, "reason": "Fact is not a JSON object", "record": item})
            return
        if item == {"type": "end"}:
            ended = True
            return
        if ended:
            issues.append({"line": number, "reason": "Content after end marker", "record": item})
            return
        kind = item.get("type")
        if not isinstance(kind, str) or kind not in FIELDS:
            issues.append({"line": number, "reason": "Unknown fact type", "record": item})
            return
        required = FIELDS[kind]
        evidence = item.get("evidence")
        valid_evidence = ((isinstance(evidence, str) and bool(evidence.strip())) or
                          (isinstance(evidence, list) and bool(evidence) and
                           all(isinstance(v, str) and v.strip() for v in evidence)))
        if not required <= item.keys() or not valid_evidence or any(
                not isinstance(item[k], str) or not item[k].strip()
                for k in required - {"value", "evidence"}):
            issues.append({"line": number, "reason": "Missing or invalid fact fields", "record": item})
            return
        if kind == "attribute" and (type(item["value"]) not in (str, int, float, bool)
                or (type(item["value"]) is float and not math.isfinite(item["value"]))):
            issues.append({"line": number, "reason": "Attribute requires a finite scalar", "record": item})
            return
        records.append((number, {k: v for k, v in item.items()
                                 if k in required or (kind == "attribute" and k == "unit")}))

    # A syntactically complete array/envelope is itself a termination signal.
    # Do not silently interpret an unrelated empty object as an empty result.
    try:
        whole = json.loads(text)
    except (ValueError, RecursionError):
        whole = None
    if isinstance(whole, list):
        for number, item in enumerate(whole, 1):
            append(number, item)
        ended = True
    elif isinstance(whole, dict) and "type" not in whole and whole and set(whole) <= {
            "entities", "attributes", "relations", "relationships"} and all(
            isinstance(v, list) for v in whole.values()):
        for key, items in whole.items():
            kind = {"entities": "entity", "attributes": "attribute",
                    "relations": "relationship", "relationships": "relationship"}[key]
            for number, item in enumerate(items, 1):
                append(number, {"type": kind, **item} if isinstance(item, dict) else item)
        ended = True
    else:
        pos = 0
        number = 1
        while pos < len(text):
            if text[pos].isspace():
                number += int(text[pos] == "\n")
                pos += 1
                continue
            try:
                item, end = decoder.raw_decode(text, pos)
            except (ValueError, RecursionError):
                end = text.find("\n", pos)
                if end < 0:
                    end = len(text)
                issues.append({"line": number, "reason": "Malformed JSONL record",
                               "record": text[pos:end][:2000]})
            else:
                append(number, item)
            number += text.count("\n", pos, end)
            pos = end
    if not ended:
        issues.append({"reason": "Missing end marker; response may be truncated"})
    return records


def safe_diagnostics(issues):
    # Bound persisted diagnostics and avoid non-JSON values (e.g. NaN).
    return [{"line": x.get("line"), "reason": x["reason"][:1000],
             "record": str(x.get("record", ""))[:2000]} for x in issues[:256]]


def normalized_key(value):
    return re.sub(r"[\s_-]+", "", unicodedata.normalize("NFKC", value)).casefold()


def resolve_id(value, definitions, ids, field):
    known = {d["uri"]: d for d in definitions}
    for uri in known:
        if value == uri or value == ids[uri]:
            return uri
    # Never reinterpret a known, but disallowed, identifier.
    if value not in ids and value not in ids.values():
        key = normalized_key(value)
        matches = [uri for uri, d in known.items() if key and key in
                   {normalized_key(v) for v in [ids[uri], *[l["value"] for l in d.get("labels", []) if l.get("value")]]}]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise InvalidExtraction(f"Ambiguous schema identifier in {field}: {value!r}")
    raise InvalidExtraction(f"Unknown schema identifier in {field}: {value!r}")


def normalize_literal(value, definition):
    """Convert only unambiguous lexical variants, then use the existing validator."""
    ranges = definition.get("range_uris") or []
    if len(ranges) == 1 and ranges[0].startswith("http://www.w3.org/2001/XMLSchema#"):
        kind = ranges[0].split("#")[-1]
        text = unicodedata.normalize("NFKC", str(value)).strip()
        # Unambiguous thousands grouping only (never interpret a decimal comma).
        if re.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?", text):
            text = text.replace(",", "")
        try:
            if kind == "string" and type(value) in (int, float):
                value = str(value)
            elif kind == "boolean" and isinstance(value, str):
                value = {"true": True, "false": False, "1": True, "0": False,
                         "是": True, "否": False}.get(text.casefold(), value)
            elif kind in ("decimal", "double", "float") and isinstance(value, str):
                if re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", text):
                    number = Decimal(text)
                    candidate = float(number)
                    if math.isfinite(candidate) and Decimal(str(candidate)) == number:
                        value = candidate
            elif kind in ("integer", "int", "long", "short", "byte", "nonNegativeInteger",
                          "positiveInteger", "nonPositiveInteger", "negativeInteger",
                          "unsignedInt", "unsignedLong", "unsignedShort", "unsignedByte"):
                if isinstance(value, str) and re.fullmatch(r"[+-]?\d+", text):
                    value = int(text)
            elif kind in ("date", "dateTime") and isinstance(value, str):
                match = re.fullmatch(r"(\d{4})(?:年|[-/])\s*(\d{1,2})(?:月|[-/])\s*(\d{1,2})日?(?:[ T]*\s*(\d{1,2})(?:[时点]|:)\s*(\d{1,2})分?(?:(?:\s*|:)(\d{1,2})秒?)?)?", text)
                if match:
                    from datetime import date, datetime
                    y, m, d, h, minute, sec = match.groups()
                    if kind == "date" and h is None:
                        value = date(int(y), int(m), int(d)).isoformat()
                    elif kind == "dateTime" and h is not None:
                        value = datetime(int(y), int(m), int(d), int(h), int(minute), int(sec or 0)).isoformat()
        except (ValueError, OverflowError, InvalidOperation):
            pass
    if not temporal_string_fallback(value, definition):
        validate_literal(value, definition)
    return value


def split_numeric_unit(value, unit, definition):
    """Recover explicit units without scaling or guessing an approximate value."""
    ranges = definition.get("range_uris") or []
    numeric = {"decimal", "float", "double", "integer", "int", "long", "short",
               "byte", "nonNegativeInteger", "positiveInteger", "unsignedInt",
               "unsignedLong", "unsignedShort", "unsignedByte", "negativeInteger",
               "nonPositiveInteger"}
    if isinstance(value, str) and len(ranges) == 1 and ranges[0].split("#")[-1] in numeric:
        match = re.fullmatch(r"\s*([+-]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(\S.*?)\s*", value)
        if match:
            number, suffix = match.groups()
            known = {"℃", "°C", "°F", "K", "%", "mm", "cm", "m", "km", "mg", "g",
                     "kg", "t", "s", "ms", "min", "h", "L", "mL", "V", "A", "W",
                     "kW", "Pa", "kPa", "MPa", "元", "个", "台", "件", "米", "秒", "分钟", "小时"}
            for key, values in definition.get("prompt_annotations", {}).items():
                if "unit" in key.lower():
                    known.update(values)
            if suffix in known or (unit and suffix == unit):
                if unit and unicodedata.normalize("NFKC", unit) != unicodedata.normalize("NFKC", suffix):
                    raise InvalidExtraction("Conflicting explicit attribute units")
                return number, unit or suffix
    return value, unit


def frozen_schemas(assignment):
    # Reconstitute the shape accepted by the M3 validator using the frozen
    # definitions only. Ancestors are needed for inheritance, never permissions.
    schemas = {}
    for s in assignment["selected_schema"]:
        schemas[s["ontology_id"]] = {"ontology_id":s["ontology_id"], "version":s["version"], "matchable":True,
            "classes":{c["uri"]:c for c in [*s["classes"], *s["ancestor_context"]]},
            "datatype_properties":{a["uri"]:a for c in s["classes"] for a in c["allowed_attributes"]},
            "object_properties":{r["uri"]:r for r in s["relations"]}}
    return schemas


def locate(text, quote, parsed_span=None, source_segments=None):
    def find_all(haystack, needle):
        cursor = 0
        while needle:
            pos = haystack.find(needle, cursor)
            if pos < 0:
                break
            yield pos
            cursor = pos + 1
    offsets = [{"start": p, "end": p + len(quote)} for p in find_all(text, quote)]
    if not offsets:
        # Only normalize formatting, not content or case. Return actual source
        # characters and offsets; do not store the model's reconstructed quote.
        def folded(value):
            chars, positions = [], []
            for i, char in enumerate(value):
                for normalized in unicodedata.normalize("NFKC", char):
                    if not normalized.isspace():
                        chars.append(normalized)
                        positions.append(i)
            return "".join(chars), positions
        source, positions = folded(text)
        needle, _ = folded(quote)
        candidates = []
        for p in find_all(source, needle):
            a, b = positions[p], positions[p + len(needle) - 1] + 1
            if folded(text[a:b])[0] == needle:
                candidates.append({"start": a, "end": b})
        # Different source spellings must not share a false common quote.
        spellings = {text[x["start"]:x["end"]] for x in candidates}
        if len(spellings) == 1:
            quote = next(iter(spellings))
            offsets = candidates
    if not offsets:
        raise InvalidExtraction("Evidence must be locatable in source")
    # Bound the number of stored offsets without rejecting a grounded fact.
    total_matches = len(offsets)
    offsets = offsets[:256] if source_segments is None else offsets
    native=None
    if source_segments is not None:
        from .manual_chunks import evidence_native_spans
        native=evidence_native_spans(source_segments,offsets)
        if not native:
            raise InvalidExtraction("Evidence crosses an artificial join; quote a continuous original source slice")
        offsets=[n["span"] for n in native]
    evidence = {"quote":quote, "spans":offsets, "ambiguous":len(offsets)>1,
                "offset_basis":"parsed_chunk_content_unicode_codepoints"}
    if (isinstance(parsed_span,dict) and parsed_span.get("basis")=="native_parsed_document_unicode_codepoints"
        and type(parsed_span.get("start")) is int and type(parsed_span.get("end")) is int
        and parsed_span["start"]>=0 and parsed_span["end"]-parsed_span["start"]==len(text)):
        base=parsed_span["start"]
        evidence["document_spans"]=[{"start":base+s["start"],"end":base+s["end"]} for s in offsets]
        evidence["document_offset_basis"]=parsed_span["basis"]
    if total_matches > 256 and source_segments is None:
        evidence["total_matches"] = total_matches
        evidence["ambiguous"] = True
    if native is not None:
        evidence["native_source_spans"]=native
    return evidence


def locate_parts(text, quotes, parsed_span=None, source_segments=None):
    """Represent disjoint quotes as individually verified source intervals.

    Keep the first quote/spans for legacy readers; fragments retain every
    verified quote. A synthetic join is split only at proven native boundaries.
    """
    parts = []
    for quote in quotes if isinstance(quotes, list) else [quotes]:
        try:
            parts.append(locate(text, quote, parsed_span, source_segments))
        except InvalidExtraction:
            if source_segments is None or quote not in text:
                raise
            start = text.find(quote)
            if text.find(quote, start + 1) != -1:
                raise InvalidExtraction("Ambiguous artificial join evidence; supply separate quotes")
            end = start + len(quote)
            pieces = [text[max(start,m["chunk_start"]):min(end,m["chunk_end"])]
                      for m in source_segments if max(start,m["chunk_start"]) < min(end,m["chunk_end"])]
            if len(pieces) < 2:
                raise
            parts.extend(locate(text, q, parsed_span, source_segments) for q in pieces if q.strip())
    if not parts:
        raise InvalidExtraction("Evidence must be locatable in source")
    return parts[0] if len(parts) == 1 else {**parts[0], "fragments": parts}


def parse_result(raw, chunk, assignment):
    text = source_text(chunk)
    issues = []
    rows = parse_complete_jsonl(raw, issues)
    scopes = validate_selection([OntologySelection.model_validate(s) for s in assignment["selections"]],
                                frozen_schemas(assignment))
    groups = {s["ontology_id"]: s for s in assignment["selected_schema"]}
    ids = schema_ids(assignment)
    entities, relations = {}, []
    def proof(quote):
        return locate_parts(text, quote, chunk.get("parsed_source_span"), chunk.get("source_segments"))

    # Normalize and ground entity declarations before identifying actual type
    # collisions. Same local ID and canonical type can carry several names.
    signatures = {}
    aliases = {}
    for _, row in rows:
        if row["type"] != "entity" or row["ontology_id"] not in groups:
            continue
        oid = row["ontology_id"]
        try:
            cls = resolve_id(row["entity_type"], groups[oid]["classes"], ids[oid], "entity_type")
            proof(row["evidence"])
        except InvalidExtraction:
            continue
        signatures.setdefault(row["id"], set()).add((oid, cls))
    ambiguous = {eid for eid, variants in signatures.items() if len(variants) > 1}

    def check(es, rs):
        # Reuse the preset validator for each fact, not the entire response.
        # Functional relations are checked individually; the existing fusion
        # conflict mechanism retains competing statements with evidence.
        validate_examples([SimpleNamespace(text=text, result=SimpleNamespace(entities=es, relations=rs))], scopes,
                          allow_temporal_strings=True)

    def endpoint(eid, oid, cls):
        e = entities.get(eid)
        if e is None or (e.ontology_id, e.class_uri) != (oid, cls):
            raise InvalidExtraction("Unknown or inconsistent entity reference")
        return e

    locations = {}
    for kind in ("entity", "attribute", "relationship"):
        for number, row in rows:
            if row["type"] != kind:
                continue
            try:
                oid = row["ontology_id"]
                if oid not in groups:
                    raise InvalidExtraction(f"Unknown ontology_id: {oid!r}")
                group, names = groups[oid], ids[oid]
                item = dict(row)
                for field in ("entity_type", "subject_type", "object_type"):
                    if field in item:
                        item[field] = resolve_id(item[field], group["classes"], names, field)
                ev = proof(row["evidence"])
                item["evidence"] = ev["quote"]
                if kind == "entity":
                    if row["id"] in ambiguous:
                        raise InvalidExtraction("Conflicting duplicate entity ID")
                    if row["id"] in entities:
                        aliases.setdefault(row["id"], []).append({"name": row["entity"], "evidence": ev})
                        continue
                    parsed = parse_extraction_response([item])
                    if not parsed or not parsed.entities:
                        raise InvalidExtraction("TrustGraph parser rejected entity")
                    e = parsed.entities[0]
                    # Runtime facts are already validated for required fields,
                    # schema membership and source grounding. Do not impose the
                    # preset editor's name/evidence length or local ID syntax.
                    obj = ExampleEntity.model_construct(id=row["id"], ontology_id=oid, class_uri=e.type,
                                        name=e.entity, evidence=ev["quote"], attributes=[])
                    check([obj], [])
                    entities[obj.id] = obj
                    locations[obj.id] = (ev, [])
                elif kind == "attribute":
                    entity = endpoint(row["entity_id"], oid, item["entity_type"])
                    definition = next(c for c in group["classes"] if c["uri"] == entity.class_uri)
                    item["attribute"] = resolve_id(item["attribute"], definition["allowed_attributes"], names, "attribute")
                    prop = next(a for a in definition["allowed_attributes"] if a["uri"] == item["attribute"])
                    item["entity"] = entity.name
                    if row.get("unit") is not None and not isinstance(row["unit"], str):
                        raise InvalidExtraction("Attribute unit must be text")
                    item["value"], item["unit"] = split_numeric_unit(item["value"], row.get("unit"), prop)
                    item["value"] = normalize_literal(item["value"], prop)
                    parsed = parse_extraction_response([item])
                    if not parsed or not parsed.attributes:
                        raise InvalidExtraction("TrustGraph parser rejected attribute")
                    unit = item.get("unit")
                    if unit is not None and not isinstance(unit, str):
                        raise InvalidExtraction("Attribute unit must be text")
                    obj = ExampleAttribute.model_construct(uri=parsed.attributes[0].attribute, value=item["value"],
                                           unit=unit, evidence=ev["quote"])
                    check([entity.model_copy(update={"attributes": [obj]})], [])
                    entity.attributes.append(obj)
                    locations[entity.id][1].append(ev)
                else:
                    subject = endpoint(row["subject_id"], oid, item["subject_type"])
                    target = endpoint(row["object_id"], oid, item["object_type"])
                    item["relation"] = resolve_id(item["relation"], group["relations"], names, "relation")
                    item["subject"], item["object"] = subject.name, target.name
                    parsed = parse_extraction_response([item])
                    if not parsed or not parsed.relationships:
                        raise InvalidExtraction("TrustGraph parser rejected relationship")
                    obj = ExampleRelation.model_construct(ontology_id=oid, uri=parsed.relationships[0].relation,
                                          source=subject.id, target=target.id, evidence=ev["quote"])
                    es = [subject] if subject.id == target.id else [subject, target]
                    check([e.model_copy(update={"attributes": []}) for e in es], [obj])
                    relations.append({**obj.model_dump(mode="json"), "evidence": ev})
            except (InvalidExtraction, InvalidProfile, ValidationError, ExtractionInputError, ValueError) as exc:
                issues.append({"line": number, "reason": str(exc), "record": row})
    if not entities and issues:
        raise InvalidExtraction("No valid facts recovered: " + "; ".join(x["reason"][:250] for x in issues[:5]),
                                {"rejected_or_incomplete": len(issues), "records": safe_diagnostics(issues)})
    result = {"entities": [], "relations": relations}
    for entity in entities.values():
        item = entity.model_dump(mode="json")
        item["normalized_name_hint"] = normalize_entity_name(entity.name)
        item["evidence"], spans = locations[entity.id]
        if entity.id in aliases:
            item["aliases"] = aliases[entity.id]
        for attribute, ev in zip(item["attributes"], spans):
            attribute["evidence"] = ev
            cls = next(c for c in groups[entity.ontology_id]["classes"] if c["uri"] == entity.class_uri)
            definition = next(a for a in cls["allowed_attributes"] if a["uri"] == attribute["uri"])
            if temporal_string_fallback(attribute["value"], definition):
                attribute.update(datatype_uri="http://www.w3.org/2001/XMLSchema#string",
                                 declared_datatype_uris=definition["range_uris"],
                                 datatype_fallback="unparseable_temporal_string")
        result["entities"].append(item)
    if issues:
        result["complete"] = False
        result["diagnostics"] = {"rejected_or_incomplete": len(issues), "records": safe_diagnostics(issues)}
    return result
