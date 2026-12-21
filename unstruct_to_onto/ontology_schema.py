"""TTL ingress and explicit compatibility checks for the upstream parser."""
from dataclasses import fields
from urllib.parse import quote
from rdflib import Graph, RDF, RDFS, OWL, URIRef, Literal
from .trustgraph_core.parser import OntologyParser, OntologyElement, ParsedOntology, to_jsonld


class InvalidOntology(ValueError):
    pass


SCHEMA_SEMANTICS = "ontology-platform-v3"
PLATFORM_PROPERTY_KEY = URIRef("http://platform.local/ontology/runtime#propertyKey")


def parse_ttl(ontology_id: str, raw: bytes):
    if not raw or len(raw) > 8 * 1024 * 1024:
        raise InvalidOntology("TTL must be nonempty and at most 8 MiB")
    try:
        text = raw.decode("utf-8-sig")
        # Stable base for relative IRIs; an explicit @base in TTL overrides it.
        base = "https://unstruct.invalid/ontology/" + quote(ontology_id, safe="") + "/"
        jsonld = to_jsonld(f"@base <{base}> .\n" + text, "turtle")
        graph = Graph()
        # JSON-LD comes from our local Turtle conversion; no external context.
        graph.parse(data=jsonld, format="json-ld")
        parsed = OntologyParser.parse_jsonld(ontology_id, jsonld)
    except Exception as exc:
        raise InvalidOntology("Invalid UTF-8 Turtle or unsupported RDF syntax") from exc

    categories = ((OWL.Class, parsed.classes),
                  (OWL.ObjectProperty, parsed.object_properties),
                  (OWL.DatatypeProperty, parsed.datatype_properties))
    declared = set()
    names = {}
    issues = set()
    warnings = set()
    for kind, elements in categories:
        for node in graph.subjects(RDF.type, kind):
            if not isinstance(node, URIRef):
                issues.add("Anonymous class/property declarations are unsupported")
                continue
            key = OntologyParser.local_name(node)
            if not key or (key in names and names[key] != (str(node), str(kind))):
                issues.add("Ambiguous local name: " + key)
            names[key] = (str(node), str(kind))
            declared.add(node)
            if key not in elements or elements[key].uri != str(node):
                issues.add("Parser did not preserve URI: " + str(node))

    if not parsed.classes:
        issues.add("No explicit owl:Class declarations")
    for node in set(graph.subjects(RDF.type, RDFS.Class)) - set(graph.subjects(RDF.type, OWL.Class)):
        issues.add("rdfs:Class without owl:Class: " + str(node))
    classes = set(graph.subjects(RDF.type, OWL.Class))
    obj_props = set(graph.subjects(RDF.type, OWL.ObjectProperty))
    for node in declared:
        for predicate in (RDFS.subClassOf, RDFS.domain, RDFS.range,
                          OWL.inverseOf, OWL.equivalentClass):
            values = set(graph.objects(node, predicate))
            # ontology-platform deliberately exports one shared property IRI with
            # several direct rdfs:domain triples and permits several parentTypes.
            # Its runtime treats those lists as alternatives/full inheritance,
            # so preserve every URI instead of forcing TG's scalar fields here.
            if any(not isinstance(v, URIRef) for v in values):
                target = warnings if node in classes and predicate in (RDFS.subClassOf, OWL.equivalentClass) else issues
                target.add(f"Unsupported anonymous {OntologyParser.local_name(predicate)} on {node}")
            if predicate == OWL.inverseOf and len(values) > 1:
                issues.add(f"Unsupported multiple inverseOf on {node}")
            if predicate in (RDFS.subClassOf, RDFS.domain) or (predicate == RDFS.range and node in obj_props):
                for value in {v for v in values if isinstance(v, URIRef)} - classes:
                    issues.add(f"Unresolved class reference {value} on {node}")
            if predicate == OWL.equivalentClass:
                for value in {v for v in values if isinstance(v, URIRef)} - classes:
                    issues.add(f"Unresolved class reference {value} on {node}")
            if predicate == OWL.inverseOf:
                for value in values - obj_props:
                    issues.add(f"Unresolved inverse property {value} on {node}")
    for pred in (OWL.imports, OWL.disjointWith, OWL.disjointUnionOf,
                 OWL.unionOf, OWL.intersectionOf, OWL.complementOf, RDFS.subPropertyOf,
                 OWL.equivalentProperty, OWL.propertyChainAxiom, OWL.oneOf,
                 OWL.hasKey, OWL.propertyDisjointWith, OWL.onDatatype, OWL.withRestrictions):
        if any(graph.triples((None, pred, None))):
            warnings.add("Unsupported axiom: " + OntologyParser.local_name(pred))
    if any(graph.subjects(RDF.type, OWL.Restriction)):
        warnings.add("OWL restrictions require a separate constraint implementation")
    # Upstream exposes functional object properties but not other property characteristics.
    for kind in (OWL.TransitiveProperty, OWL.SymmetricProperty, OWL.InverseFunctionalProperty,
                 OWL.AsymmetricProperty, OWL.ReflexiveProperty, OWL.IrreflexiveProperty):
        if any(graph.subjects(RDF.type, kind)):
            warnings.add("Unsupported property characteristic: " + OntologyParser.local_name(kind))
    if any(n not in obj_props for n in graph.subjects(RDF.type, OWL.FunctionalProperty)):
        warnings.add("Functional datatype/undeclared property is not preserved by upstream")
    parent_graph = {node: {p for p in graph.objects(node, RDFS.subClassOf)
                           if isinstance(p, URIRef) and p in classes}
                    for node in classes}
    visiting, visited = set(), set()
    def check_cycle(node):
        if node in visiting:
            issues.add("Cyclic class hierarchy: " + str(node))
            return
        if node in visited:
            return
        visiting.add(node)
        for parent in parent_graph[node]:
            check_cycle(parent)
        visiting.remove(node)
        visited.add(node)
    for node in classes:
        check_cycle(node)

    # Datatype local names alone are insufficient for a typed export. Retain the
    # exact RDF range URI as additional metadata without changing TG's range field.
    full_refs = {}
    for node in declared:
        full_refs[str(node)] = {
            key: [str(v) for v in sorted(graph.objects(node, pred), key=str) if isinstance(v, URIRef)]
            for key, pred in (("parent_uris", RDFS.subClassOf), ("domain_uris", RDFS.domain),
                              ("range_uris", RDFS.range), ("inverse_uris", OWL.inverseOf),
                              ("equivalent_uris", OWL.equivalentClass))
        }
    # Receiver uses this exact business key, which can differ from the IRI
    # local name. Keep it out of model instructions and retain the original IRI.
    for node in graph.subjects(RDF.type, OWL.DatatypeProperty):
        if str(node) not in full_refs:
            continue
        keys = {str(value) for value in graph.objects(node, PLATFORM_PROPERTY_KEY)
                if isinstance(value, Literal) and str(value).strip()}
        if len(keys) == 1:
            full_refs[str(node)]["property_key"] = next(iter(keys))
        elif len(keys) > 1:
            warnings.add("Conflicting onto:propertyKey annotations on " + str(node))
    # Preserve explicit extraction guidance and units alongside the existing TG
    # definitions. Do not treat arbitrary application metadata as model instructions.
    annotation_names = {"unit", "units", "unitlabel", "unitofmeasure", "measurementunit",
                        "extractionprompt", "extractioninstruction", "extractioninstructions",
                        "extractionhint", "extractionguidance", "prompt"}
    for node in declared:
        annotations = {}
        for predicate, value in graph.predicate_objects(node):
            local = OntologyParser.local_name(predicate)
            name = "".join(c for c in local.lower() if c.isalnum())
            if name in annotation_names and isinstance(value, (Literal, URIRef)) and str(value).strip():
                annotations.setdefault(local, set()).add(str(value))
        if annotations:
            full_refs[str(node)]["prompt_annotations"] = {
                key: sorted(values) for key, values in sorted(annotations.items())}
    schema = {
        "ontology_id": ontology_id, "namespace": parsed.namespace,
        "classes": {}, "object_properties": {}, "datatype_properties": {},
        "issues": sorted(issues | warnings), "warnings": sorted(warnings), "matchable": not issues,
        "schema_semantics": SCHEMA_SEMANTICS,
    }
    for name in ("classes", "object_properties", "datatype_properties"):
        schema[name] = {
            key: {**el.to_dict(), **full_refs.get(el.uri, {})}
            for key, el in sorted(getattr(parsed, name).items())
        }
    return parsed, schema


def restore_parsed_ontology(schema):
    """Restore the exact upstream dataclasses from the immutable stored schema."""
    values = {}
    for group, kind in (("classes", "class"), ("object_properties", "objectProperty"),
                        ("datatype_properties", "datatypeProperty")):
        values[group] = {
            key: OntologyElement(element_id=key, element_type=kind, **{
                field.name: definition[field.name] for field in fields(OntologyElement)
                if field.name not in ("element_id", "element_type") and field.name in definition
            })
            for key, definition in schema[group].items()
        }
    return ParsedOntology(ontology_id=schema["ontology_id"], namespace=schema["namespace"], **values)
