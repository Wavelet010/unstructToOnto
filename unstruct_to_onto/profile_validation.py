"""Validate profile allowlists and examples against M2 immutable schemas."""
from decimal import Decimal
from types import SimpleNamespace
from rdflib import Literal, URIRef
from rdflib.namespace import XSD, RDF
from .trustgraph_core.class_constraints import ClassConstraints


class InvalidProfile(ValueError):
    pass


def unique(values, label):
    if len(values) != len(set(values)):
        raise InvalidProfile("Duplicate " + label)


class SchemaConstraints(ClassConstraints):
    def __init__(self, schema):
        self.ontology_subset = SimpleNamespace(classes={
            d["uri"]: {"subclass_of": next(iter(d["parent_uris"]), None)}
            for d in schema["classes"].values()
        })

    def accepts(self, actual, required):
        return all(self._matches_class_constraint(actual, expected) for expected in required)


def by_uri(schema, group):
    return {d["uri"]: d for d in schema[group].values()}


def validate_literal(value, definition):
    # Reuse RDFLib datatype conversions rather than a separate XSD parser.
    # Match the JSON scalar kind for common datatypes; units are separate fields.
    for uri in definition["range_uris"]:
        if uri == str(RDF.langString):
            raise InvalidProfile("Language-tagged literal examples are not supported yet")
        if uri == str(XSD.boolean) and not isinstance(value, bool):
            raise InvalidProfile("Boolean attribute requires a JSON boolean")
        if uri == str(XSD.string) and not isinstance(value, str):
            raise InvalidProfile("String attribute requires a JSON string")
        if uri in {str(XSD.decimal), str(XSD.double), str(XSD.float)} and (
                isinstance(value, bool) or not isinstance(value, (int, float))):
            raise InvalidProfile("Numeric attribute requires a JSON number")
        if isinstance(value, bool) and uri != str(XSD.boolean):
            raise InvalidProfile("Unexpected boolean attribute")
        # RDFLib validates the lexical form when supplied as text. Python
        # numeric objects may leave Literal.ill_typed unset even for known XSD types.
        if uri == str(XSD.decimal):
            lexical = format(Decimal(str(value)), "f")
        elif isinstance(value, bool):
            lexical = "true" if value else "false"
        else:
            lexical = str(value)
        literal = Literal(lexical, datatype=URIRef(uri), normalize=False)
        if literal.ill_typed is True:
            raise InvalidProfile(f"Attribute value violates datatype {uri}")
        if literal.ill_typed is None and uri != str(RDF.langString):
            raise InvalidProfile(f"Unsupported datatype for example validation: {uri}")


def evidence_in(text, quote):
    if not quote.strip() or quote not in text:
        raise InvalidProfile("Example evidence must occur verbatim in example text")


def validate_selection(selections, schemas):
    unique([x.ontology_id for x in selections], "ontology selection")
    scopes = {}
    for selection in selections:
        schema = schemas.get(selection.ontology_id)
        if schema is None or schema["version"] != selection.version:
            raise InvalidProfile("Selection is outside authorized ontology versions")
        if not schema["matchable"]:
            raise InvalidProfile(f"Ontology {selection.ontology_id} is not matchable")
        classes, attrs, rels = (by_uri(schema, group) for group in
                                ("classes", "datatype_properties", "object_properties"))
        constraints = SchemaConstraints(schema)
        allowed = {}
        unique([c.uri for c in selection.classes], "class URI")
        unique(selection.relations, "relation URI")
        for c in selection.classes:
            if c.uri not in classes:
                raise InvalidProfile(f"Unknown class URI {c.uri}")
            unique(c.attributes, "attribute URI")
            for uri in c.attributes:
                if uri not in attrs or not constraints.accepts(c.uri, attrs[uri]["domain_uris"]):
                    raise InvalidProfile(f"Attribute {uri} is not valid for class {c.uri}")
            allowed[c.uri] = set(c.attributes)
        for uri in selection.relations:
            if uri not in rels:
                raise InvalidProfile(f"Unknown relation URI {uri}")
            prop = rels[uri]
            if not any(constraints.accepts(c, prop["domain_uris"]) for c in allowed):
                raise InvalidProfile(f"Relation {uri} has no selected domain class")
            if not any(constraints.accepts(c, prop["range_uris"]) for c in allowed):
                raise InvalidProfile(f"Relation {uri} has no selected range class")
        scopes[selection.ontology_id] = (allowed, attrs, rels, set(selection.relations), constraints)

    return scopes


def validate_profile(config, schemas):
    unique([x.id for x in config.examples], "example ID")
    unique(config.keywords, "keyword")
    scopes = validate_selection(config.ontologies, schemas)
    validate_examples(config.examples, scopes)
    return scopes


def validate_examples(examples, scopes):
    for example in examples:
        entities = {}
        for entity in example.result.entities:
            if entity.id in entities:
                raise InvalidProfile("Duplicate example entity ID")
            if entity.ontology_id not in scopes:
                raise InvalidProfile("Example entity is outside profile ontology scope")
            allowed, attrs, _, _, _ = scopes[entity.ontology_id]
            if entity.class_uri not in allowed:
                raise InvalidProfile("Example entity class is outside profile selection")
            evidence_in(example.text, entity.evidence)
            for attribute in entity.attributes:
                if attribute.uri not in allowed[entity.class_uri]:
                    raise InvalidProfile("Example attribute is outside profile selection")
                validate_literal(attribute.value, attrs[attribute.uri])
                evidence_in(example.text, attribute.evidence)
            entities[entity.id] = entity
        functional = {}
        for relation in example.result.relations:
            if relation.ontology_id not in scopes or relation.source not in entities or relation.target not in entities:
                raise InvalidProfile("Example relation references unknown ontology or entity")
            source, target = entities[relation.source], entities[relation.target]
            if source.ontology_id != relation.ontology_id or target.ontology_id != relation.ontology_id:
                raise InvalidProfile("Cross-ontology example relations are not supported")
            _, _, rels, allowed, constraints = scopes[relation.ontology_id]
            if relation.uri not in allowed:
                raise InvalidProfile("Example relation is outside profile selection")
            prop = rels[relation.uri]
            if not constraints.accepts(source.class_uri, prop["domain_uris"]) or not constraints.accepts(target.class_uri, prop["range_uris"]):
                raise InvalidProfile("Example relation violates domain/range")
            if prop["functional"]:
                key = (relation.ontology_id, relation.uri, relation.source)
                if key in functional and functional[key] != relation.target:
                    raise InvalidProfile("Example violates functional object property")
                functional[key] = relation.target
            evidence_in(example.text, relation.evidence)
    return scopes


def selected_schema(config, schemas):
    """Exact allowlist with full definitions; ancestors remain context only."""
    result = []
    for sel in config.ontologies:
        schema = schemas[sel.ontology_id]
        groups = {name: by_uri(schema, name) for name in ("classes", "datatype_properties", "object_properties")}
        selected = {c.uri for c in sel.classes}
        ancestors = set()
        checker = SchemaConstraints(schema)
        for uri in selected:
            ancestors.update(checker._get_ancestor_classes(uri))
        result.append({
            "ontology_id": sel.ontology_id, "version": sel.version,
            "classes": [{**groups["classes"][c.uri], "allowed_attributes": [
                groups["datatype_properties"][uri] for uri in c.attributes]} for c in sel.classes],
            "relations": [groups["object_properties"][uri] for uri in sel.relations],
            "ancestor_context": [groups["classes"][uri] for uri in sorted(ancestors - selected)],
        })
    return result
