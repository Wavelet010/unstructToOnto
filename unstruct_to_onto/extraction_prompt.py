"""Render compact, semantic views of frozen M4 assignments for TrustGraph extraction."""
import os
import re
from pathlib import Path
from types import SimpleNamespace
from .review_registry import canonical, fingerprint
from .trustgraph_core.extraction_core import ExtractionCore


class ExtractionInputError(ValueError):
    pass


SYSTEM_PATH = Path(__file__).with_name("prompts") / "extraction_system.txt"
CORE = ExtractionCore()


def source_text(chunk):
    # Original LightRAG text_chunks content, not its embedding_text or generated
    # multimodal descriptions. A text chunk may contain parser markup or tables.
    sidecar = chunk.get("sidecar") or {}
    if isinstance(sidecar, dict) and sidecar.get("type") in ("image", "drawing", "table", "equation"):
        raise ExtractionInputError("Generated multimodal chunk is not original text; skip it or use a future modality-aware extractor")
    if not chunk["content"].strip():
        raise ExtractionInputError("Blank source chunk")
    # A character count is not a model context limit. Keep only a configurable
    # resource ceiling, with actual model input checked after rendering.
    max_chars = int(os.getenv("MAX_EXTRACT_SOURCE_CHARS", "256000"))
    if max_chars > 0 and len(chunk["content"]) > max_chars:
        raise ExtractionInputError(f"Source exceeds configured resource ceiling ({max_chars} characters)")
    return chunk["content"]


def schema_ids(assignment):
    """Deterministic per-ontology URI/semantic-ID maps; never use display labels as IDs."""
    maps = {}
    for scope in assignment["selected_schema"]:
        uris = set()
        definitions = [*scope["classes"], *scope["ancestor_context"], *scope["relations"]]
        definitions += [a for c in scope["classes"] for a in c["allowed_attributes"]]
        for d in definitions:
            uris.add(d["uri"])
            for field in ("parent_uris", "equivalent_uris", "domain_uris", "inverse_uris"):
                uris.update(d.get(field) or [])
        for r in scope["relations"]:
            uris.update(r.get("range_uris") or [])
        # Reserve all genuine local names before resolving collisions. This also
        # prevents a generated alias from shadowing an existing complete URI.
        bases = {uri: re.split(r"[/#:]", uri)[-1] or "term" for uri in uris}
        reserved = set(bases.values()) | uris
        counts = {}
        for base in bases.values():
            counts[base] = counts.get(base, 0) + 1
        forward = {}
        for uri in sorted(uris):
            base = bases[uri]
            alias = base
            if counts[base] != 1 or alias in uris:
                n = 2
                while f"{base}_{n}" in reserved:
                    n += 1
                alias = f"{base}_{n}"
                reserved.add(alias)
            forward[uri] = alias
        maps[scope["ontology_id"]] = forward
    return maps


def map_fact_ids(rows, assignment, *, compact=False):
    """Translate only schema references, never source names, literal values or evidence."""
    maps = schema_ids(assignment)
    reverse = {oid: {alias: uri for uri, alias in ids.items()} for oid, ids in maps.items()}
    converted = []
    for row in rows:
        item = dict(row)
        if item.get("type") == "end":
            converted.append(item)
            continue
        oid = item.get("ontology_id")
        if oid not in maps:
            raise ExtractionInputError("Unknown ontology_id in extraction fact")
        for field in ("entity_type", "subject_type", "object_type", "attribute", "relation"):
            if field not in item:
                continue
            value = item[field]
            if compact and value in maps[oid]:
                item[field] = maps[oid][value]
            elif not compact and value in reverse[oid]:
                item[field] = reverse[oid][value]
            elif not compact and value in maps[oid]:
                # Accept exact full URIs from earlier clients/models as well.
                pass
            else:
                raise ExtractionInputError("Unknown schema identifier in " + field)
        converted.append(item)
    return converted


def compact_scope(scope, ids):
    def refs(values):
        return [ids[v] for v in values or []]

    def semantic(d):
        result = {}
        # Keep all distinct nonempty label texts and their semantic description.
        labels = list(dict.fromkeys(
            label["value"] for label in d.get("labels", []) if label.get("value")))
        if labels:
            result["labels"] = labels
        if d.get("comment"):
            result["comment"] = d["comment"]
        for key in ("unit", "units", "extraction_prompt", "extraction_instruction", "prompt_annotations"):
            if d.get(key):
                result[key] = d[key]
        return result

    def attribute(d):
        result = {"id": ids[d["uri"]], **semantic(d)}
        ranges = d.get("range_uris") or []
        if ranges:
            prefix = "http://www.w3.org/2001/XMLSchema#"
            result["datatypes"] = ["xsd:" + v[len(prefix):] if v.startswith(prefix) else v for v in ranges]
        # The containing class is the exact frozen attribute allowlist, so no
        # second global datatype_properties table or repeated domain is needed.
        return result

    def cls(d, selected=False):
        result = semantic(d)
        for key, short in (("parent_uris", "parents"), ("equivalent_uris", "equivalents")):
            if d.get(key):
                result[short] = refs(d[key])
        if selected:
            result["allowed_attributes"] = [attribute(a) for a in d["allowed_attributes"]]
        return result

    def relation(d):
        result = semantic(d)
        # Empty constraints mean unrestricted endpoints, not missing metadata.
        result["domain"] = refs(d.get("domain_uris"))
        result["range"] = refs(d.get("range_uris"))
        if d.get("inverse_uris"):
            result["inverse"] = refs(d["inverse_uris"])
        if d.get("functional"):
            result["functional"] = True
        return result

    return {
        "ontology_id": scope["ontology_id"],
        "classes": {ids[c["uri"]]: cls(c, True) for c in scope["classes"]},
        "object_properties": {ids[r["uri"]]: relation(r) for r in scope["relations"]},
        "ancestor_context": {ids[c["uri"]]: cls(c) for c in scope["ancestor_context"]},
    }


def example_lines(example, assignment=None):
    entities = {e["id"]: e for e in example["result"]["entities"]}
    lines = []
    for e in entities.values():
        lines.append({"type":"entity", "ontology_id":e["ontology_id"], "id":e["id"],
                      "entity":e["name"], "entity_type":e["class_uri"], "evidence":e["evidence"]})
    for e in entities.values():
        for a in e["attributes"]:
            lines.append({"type":"attribute", "ontology_id":e["ontology_id"], "entity_id":e["id"],
                          "entity":e["name"], "entity_type":e["class_uri"], "attribute":a["uri"],
                          "value":a["value"], "unit":a["unit"], "evidence":a["evidence"]})
    for r in example["result"]["relations"]:
        s, o = entities[r["source"]], entities[r["target"]]
        lines.append({"type":"relationship", "ontology_id":r["ontology_id"],
                      "subject_id":s["id"], "subject":s["name"], "subject_type":s["class_uri"],
                      "relation":r["uri"], "object_id":o["id"], "object":o["name"],
                      "object_type":o["class_uri"], "evidence":r["evidence"]})
    lines.append({"type":"end"})
    if assignment is not None:
        lines = map_fact_ids(lines, assignment, compact=True)
    return {"example_id":example["id"], "kind":example["kind"], "text":example["text"],
            "expected_jsonl":"\n".join(canonical(row) for row in lines),
            "explanation":example["explanation"]}


def choose_examples(assignment, candidates):
    examples = assignment.get("examples", [])
    ref = assignment.get("profile")
    hits = {}
    for p in (candidates or {}).get("profiles", {}).get("candidates", []):
        if ref and p["profile_id"] == ref["profile_id"] and p["version"] == ref["version"]:
            hits = {hit["example_id"]:hit["score"] for hit in p["example_hits"]}
            break
    positive = sorted((e for e in examples if e["kind"] == "positive"),
                      key=lambda e: (-hits.get(e["id"], -2), e["id"]))
    negative = sorted((e for e in examples if e["kind"] == "negative"), key=lambda e:e["id"])
    return positive[:2] + negative[:1] if negative else positive[:3]


def compile_prompt(chunk, assignment, candidates=None, tokenizer=None, *, preview=False, context_budget=None):
    text = source_text(chunk)
    system = SYSTEM_PATH.read_text(encoding="utf-8")
    ids = schema_ids(assignment)
    groups = []
    for s in assignment["selected_schema"]:
        compact = compact_scope(s, ids[s["ontology_id"]])
        subset = SimpleNamespace(classes=compact["classes"],
                                 object_properties=compact["object_properties"],
                                 datatype_properties={})
        variables = CORE.build_extraction_variables(text, subset)
        variables.pop("text")
        variables.pop("datatype_properties")  # All attributes are already inline.
        groups.append({"ontology_id": s["ontology_id"], **variables,
                       "ancestor_context": compact["ancestor_context"]})
    payload = {"ontology_scope":groups,
               "extraction_instruction":assignment.get("extraction_instruction", ""),
               "exclusion_instruction":assignment.get("exclusion_instruction", ""),
               "heading_context_not_evidence":chunk.get("heading_breadcrumb") or "",
               "examples_not_evidence":[], "current_source":text}
    if "source_segments" in chunk:
        payload["artificial_join_offsets_not_evidence"]=[m["chunk_start"]-1 for m in chunk["source_segments"] if m["separator"]]
        if payload["artificial_join_offsets_not_evidence"]:
            payload["source_join_rule"]="Do not quote across an artificial join; evidence must be a continuous native source slice."
    def render():
        return "Use the following JSON input. CURRENT SOURCE is the current_source field.\n" + canonical(payload)
    configured = os.getenv("MAX_EXTRACT_INPUT_TOKENS")
    max_tokens = int(configured or "20480")
    if context_budget is not None and context_budget > 0:
        max_tokens = min(max_tokens, context_budget) if configured and max_tokens > 0 else context_budget
    def tokens(prompt):
        return len(tokenizer.encode(system)) + len(tokenizer.encode(prompt)) if tokenizer is not None else None
    user = render()
    size = tokens(user)
    over_budget = max_tokens > 0 and size is not None and size > max_tokens
    if over_budget and not preview:
        source_tokens = len(tokenizer.encode(text))
        raise ExtractionInputError(
            f"Frozen schema and source exceed extraction token budget: input {size}, limit {max_tokens}, "
            f"source {source_tokens}, schema/instructions/packaging approximately {max(0, size-source_tokens)} tokens; "
            "narrow scope, re-chunk or adjust model context/input budget")

    included, omitted = [], []
    selected = choose_examples(assignment, candidates)
    for example in selected:
        payload["examples_not_evidence"].append(example_lines(example, assignment))
        candidate = render()
        count = tokens(candidate)
        if max_tokens > 0 and count is not None and count > max_tokens:
            payload["examples_not_evidence"].pop()
            omitted.append({"id":example["id"], "reason":"token budget"})
        else:
            included.append(example["id"])
            user, size = candidate, count
    omitted.extend({"id":e["id"], "reason":"few-shot limit"} for e in assignment.get("examples", [])
                   if e["id"] not in included and all(x["id"] != e["id"] for x in omitted))
    return {"system_prompt":system, "user_prompt":user, "example_ids":included,
            "omitted_examples":omitted, "input_tokens":size, "max_input_tokens":max_tokens,
            "over_budget":over_budget,
            "prompt_hash":fingerprint({"system":system, "user":user})}
