"""Convert existing M2 candidates into validated M3 selections; no new retrieval algorithm."""
from copy import deepcopy
from .profile_models import OntologySelection, ProfileConfig
from .profile_validation import (SchemaConstraints, by_uri, validate_selection,
                                 validate_examples, selected_schema, InvalidProfile)


def auto_selections(ontology_result, schemas):
    """Keep original candidate scores intact; derive only usable class-level permissions."""
    choices = []
    for subset in ontology_result["subsets"]:
        oid = subset["ontology_id"]
        schema = schemas[oid]
        checker = SchemaConstraints(schema)
        classes = sorted(d["uri"] for d in subset["classes"].values())
        if not classes:
            continue
        attrs = list(subset["datatype_properties"].values())
        relations = list(subset["object_properties"].values())
        choices.append(OntologySelection(
            ontology_id=oid, version=schema["version"],
            classes=[{"uri": uri, "attributes": sorted(
                d["uri"] for d in attrs if checker.accepts(uri, d["domain_uris"]))}
                for uri in classes],
            relations=sorted(d["uri"] for d in relations
                if any(checker.accepts(uri, d["domain_uris"]) for uri in classes)
                and any(checker.accepts(uri, d["range_uris"]) for uri in classes)),
        ))
    if choices:
        validate_selection(choices, schemas)
    return choices


def merge_selections(base, extra):
    """Union only the two already-authorized selections; no implicit full ontology."""
    combined = {}
    for sel in [*base, *extra]:
        group = combined.setdefault(sel.ontology_id, {"version": sel.version,
                                                       "classes": {}, "relations": set()})
        if group["version"] != sel.version:
            raise InvalidProfile("Conflicting ontology versions")
        for c in sel.classes:
            group["classes"].setdefault(c.uri, set()).update(c.attributes)
        group["relations"].update(sel.relations)
    return [OntologySelection(ontology_id=oid, version=group["version"],
            classes=[{"uri": uri, "attributes": sorted(attrs)}
                     for uri, attrs in sorted(group["classes"].items())],
            relations=sorted(group["relations"]))
            for oid, group in sorted(combined.items())]


def freeze_assignment(selections, schemas, profile=None, *, origin, expanded=False):
    """Freeze exact permissions, definitions and compatible examples for M5."""
    scopes = validate_selection(selections, schemas)
    if not selections:
        raise InvalidProfile("Final extraction scope is empty")
    base = ProfileConfig.model_validate(profile["config"]) if profile else None
    examples = []
    excluded = []
    for example in base.examples if base else []:
        try:
            validate_examples([example], scopes)
        except InvalidProfile as exc:
            excluded.append({"id": example.id, "reason": str(exc)})
        else:
            examples.append(example.model_dump(mode="json"))
    # Reuse M3 preview helper; its ancestor context is not an extraction allowlist.
    config = (base.model_copy(update={"ontologies": selections}) if base else
              ProfileConfig(name="Custom selection", description="Reviewed ontology scope",
                            ontologies=selections))
    return {
        "origin": origin, "expanded": expanded,
        "profile": ({"profile_id": profile["profile_id"], "version": profile["version"]}
                    if profile else None),
        "selections": [s.model_dump(mode="json") for s in selections],
        "selected_schema": selected_schema(config, schemas),
        "extraction_instruction": base.extraction_instruction if base else "",
        "exclusion_instruction": base.exclusion_instruction if base else "",
        "examples": examples, "excluded_examples": excluded,
        "scope_policy": base.scope_policy if base else "strict",
    }


def proposal(ontology_result, profile_result, profiles, schemas, config):
    automatic = auto_selections(ontology_result, schemas)
    chosen = None
    if config["mode"] == "fixed":
        ref = config["fixed_profile"]
        chosen = next((p for p in profiles if p["profile_id"] == ref["profile_id"]
                       and p["version"] == ref["version"]), None)
        if not chosen:
            raise InvalidProfile("Fixed profile is no longer eligible")
    elif config["mode"] in ("hybrid", "profile"):
        winner = next((c for c in profile_result["candidates"] if c["above_threshold"]), None)
        if winner:
            chosen = next(p for p in profiles if p["profile_id"] == winner["profile_id"]
                          and p["version"] == winner["version"])
    if chosen:
        cfg = ProfileConfig.model_validate(chosen["config"])
        expanded = cfg.scope_policy == "expand"
        selections = merge_selections(cfg.ontologies, automatic) if expanded else cfg.ontologies
        return freeze_assignment(selections, schemas, chosen, origin="automatic_profile", expanded=expanded)
    if config["mode"] in ("hybrid", "ontology") and automatic:
        return freeze_assignment(automatic, schemas, origin="automatic_ontology")
    return None
