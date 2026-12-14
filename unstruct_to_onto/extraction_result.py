"""Evidence-aware adapter around the original TrustGraph mixed JSONL parser."""
from pydantic import ValidationError
from .profile_models import OntologySelection, ExtractionExample
from .profile_validation import validate_selection, validate_examples, InvalidProfile
from .trustgraph_core.extraction_core import ExtractionCore
from .trustgraph_core.simplified_parser import parse_extraction_response
from .trustgraph_core.entity_normalizer import normalize_entity_name
from .extraction_prompt import source_text, map_fact_ids, ExtractionInputError


class InvalidExtraction(ValueError):
    pass


CORE = ExtractionCore()
FIELDS = {
    "entity": {"type","ontology_id","id","entity","entity_type","evidence"},
    "attribute": {"type","ontology_id","entity_id","entity","entity_type","attribute","value","evidence"},
    "relationship": {"type","ontology_id","subject_id","subject","subject_type","relation","object_id","object","object_type","evidence"},
}


def parse_complete_jsonl(raw):
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 4 * 1024 * 1024:
        raise InvalidExtraction("Model response is empty, not text, or too large")
    lines = raw.strip().splitlines()
    if lines[0].strip() in ("```jsonl", "```json", "```"):
        if len(lines) < 2 or lines[-1].strip() != "```":
            raise InvalidExtraction("Unclosed model code fence")
        lines = lines[1:-1]
    nonempty = [line for line in lines if line.strip()]
    objects = CORE.parse_jsonl("\n".join(nonempty))
    # Original parser tolerates bad lines; do not publish a partial response.
    if len(objects) != len(nonempty) or not objects or objects[-1] != {"type":"end"}:
        raise InvalidExtraction("Incomplete or malformed JSONL; explicit end marker required")
    if len(objects) > 4097:
        raise InvalidExtraction("Too many output records")
    records = objects[:-1]
    for item in records:
        if not isinstance(item, dict) or not isinstance(item.get("type"), str) or item["type"] not in FIELDS:
            raise InvalidExtraction("Unknown fact type")
        required = FIELDS[item["type"]]
        optional = {"unit"} if item["type"] == "attribute" else set()
        if not required <= item.keys() or set(item) - required - optional:
            raise InvalidExtraction("Invalid fields for " + item["type"])
        for key in required - {"value"}:
            if not isinstance(item[key], str) or not item[key].strip():
                raise InvalidExtraction("Fact fields must be nonempty strings")
        if item["type"] == "attribute" and type(item["value"]) not in (str, int, float, bool):
            raise InvalidExtraction("Attribute must have a JSON scalar value")
    return records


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
    offsets = []
    cursor = 0
    while True:
        start = text.find(quote, cursor)
        if start < 0:
            break
        offsets.append({"start":start, "end":start+len(quote)})
        cursor = start + 1
        if len(offsets) > 256:
            raise InvalidExtraction("Evidence is too ambiguous; use a longer quote")
    if not offsets:
        raise InvalidExtraction("Evidence must be an exact source substring")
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
    if native is not None:
        evidence["native_source_spans"]=native
    return evidence


def parse_result(raw, chunk, assignment):
    text = source_text(chunk)
    rows = parse_complete_jsonl(raw)
    try:
        rows = map_fact_ids(rows, assignment)
    except ExtractionInputError as exc:
        raise InvalidExtraction(str(exc)) from exc
    parsed = parse_extraction_response(rows)
    if parsed is None or len(parsed.entities)+len(parsed.attributes)+len(parsed.relationships) != len(rows):
        raise InvalidExtraction("TrustGraph parser rejected one or more facts")
    # Keep upstream parser outputs (categorized dataclasses) and supplement raw
    # scalar type, explicit IDs and evidence; upstream Attribute.value is stringified.
    entities, relations = {}, []
    entity_rows = [r for r in rows if r["type"] == "entity"]
    attr_rows = [r for r in rows if r["type"] == "attribute"]
    rel_rows = [r for r in rows if r["type"] == "relationship"]
    for e, row in zip(parsed.entities, entity_rows):
        eid = row["id"]
        if eid in entities:
            raise InvalidExtraction("Duplicate entity ID")
        # Entity names may be normalized or composed from context in this
        # chunk. Evidence remains a real source quote, validated below; it
        # need not contain the exact spelling of the extracted name.
        entities[eid] = {"id":eid, "ontology_id":row["ontology_id"], "class_uri":e.type,
                         "name":e.entity, "evidence":row["evidence"], "attributes":[]}
    def endpoint(eid, oid, name, cls):
        entity = entities.get(eid)
        if entity is None or (entity["ontology_id"],entity["name"],entity["class_uri"]) != (oid,name,cls):
            raise InvalidExtraction("Unknown or inconsistent entity reference")
        return entity
    for a, row in zip(parsed.attributes, attr_rows):
        entity = endpoint(row["entity_id"], row["ontology_id"], a.entity, a.entity_type)
        entity["attributes"].append({"uri":a.attribute, "value":row["value"],
                                     "unit":row.get("unit"), "evidence":row["evidence"]})
    for r, row in zip(parsed.relationships, rel_rows):
        endpoint(row["subject_id"], row["ontology_id"], r.subject, r.subject_type)
        endpoint(row["object_id"], row["ontology_id"], r.object, r.object_type)
        relations.append({"ontology_id":row["ontology_id"], "uri":r.relation,
                          "source":row["subject_id"], "target":row["object_id"], "evidence":row["evidence"]})
    try:
        # Same actual type, allowlist, domain/range, evidence and functional-property
        # rules used to validate M3 examples. No alternate ontology validator.
        example = ExtractionExample.model_validate({"id":"runtime","kind":"positive" if entities else "negative",
                     "text":text,"result":{"entities":list(entities.values()),"relations":relations}})
        selections = [OntologySelection.model_validate(s) for s in assignment["selections"]]
        scopes = validate_selection(selections, frozen_schemas(assignment))
        validate_examples([example], scopes)
    except (ValidationError, InvalidProfile) as exc:
        raise InvalidExtraction("Fact validation failed: " + str(exc)) from exc
    result = example.result.model_dump(mode="json")
    for entity in result["entities"]:
        entity["normalized_name_hint"] = normalize_entity_name(entity["name"])
        entity["evidence"] = locate(text, entity["evidence"], chunk.get("parsed_source_span"), chunk.get("source_segments"))
        for a in entity["attributes"]:
            a["evidence"] = locate(text, a["evidence"], chunk.get("parsed_source_span"), chunk.get("source_segments"))
    for r in result["relations"]:
        r["evidence"] = locate(text, r["evidence"], chunk.get("parsed_source_span"), chunk.get("source_segments"))
    return result
