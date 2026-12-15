"""RDF projection of merged facts using upstream TrustGraph conversion and RDFLib."""
from decimal import Decimal
from types import SimpleNamespace
from rdflib import Graph, Literal, Namespace, URIRef, RDF, RDFS, XSD
from .review_registry import canonical, fingerprint
from .profile_validation import SchemaConstraints, by_uri, validate_literal
from .trustgraph_core.triple_converter import TripleConverter
from .trustgraph_core.simplified_parser import Entity, Relationship, Attribute
from .trustgraph_core.rdf_primitives import IRI, LITERAL
from .trustgraph_core.provenance_core import document_triples
from .trustgraph_core import provenance_namespaces as P

PROV = Namespace(P.PROV)
TG = Namespace(P.TG)
U = Namespace("urn:unstruct:vocab:")


def urn(kind, value):
    return URIRef("urn:unstruct:"+kind+":"+fingerprint(value))


class ResolvedRegistry:
    """Use the M6 identity decision, not the original name-based URI generator."""
    def __init__(self,entities):
        self.types = {e["id"]:e["class_uri"] for e in entities}

    def get_or_create_uri(self,name,entity_type):
        if self.types.get(name)!=entity_type:
            raise ValueError("Unknown resolved entity or class")
        return name


class PlatformTripleConverter(TripleConverter):
    """Keep TG conversion while applying ontology-platform list constraints."""
    def __init__(self, ontology_subset, ontology_id, checker):
        super().__init__(ontology_subset, ontology_id)
        self.platform_checker = checker

    def _matches_class_constraint(self, actual_type, expected_type):
        expected = expected_type if isinstance(expected_type, (list, tuple, set)) else [expected_type]
        return self.platform_checker.accepts(actual_type, expected)


def converter(schema, registry):
    classes = {uri:{**d,"subclass_of":list(d.get("parent_uris") or [])}
               for uri,d in by_uri(schema,"classes").items()}
    attrs = {uri:{**d,"domain":list(d.get("domain_uris") or [])}
             for uri,d in by_uri(schema,"datatype_properties").items()}
    rels = {uri:{**d,"domain":list(d.get("domain_uris") or []),
                       "range":list(d.get("range_uris") or [])}
            for uri,d in by_uri(schema,"object_properties").items()}
    obj = PlatformTripleConverter(
        SimpleNamespace(classes=classes,datatype_properties=attrs,object_properties=rels),
        schema["ontology_id"], SchemaConstraints(schema))
    obj.entity_registry = registry
    return obj


def rdf_term(term):
    if term.type == IRI:
        return URIRef(term.iri)
    if term.type == LITERAL:
        return Literal(term.value,datatype=URIRef(term.datatype) if term.datatype else None,
                       lang=term.language or None,normalize=False)
    raise ValueError("Unexpected upstream RDF term type")


def triple_tuple(triple):
    if triple is None:
        raise ValueError("Upstream converter rejected validated fact")
    return tuple(rdf_term(t) for t in (triple.s,triple.p,triple.o))


def typed_literal(value, definition):
    validate_literal(value,definition)
    uri = next(iter(definition["range_uris"]),None)
    if uri is None:
        return Literal(value)
    if uri == str(XSD.decimal):
        lexical = format(Decimal(str(value)),"f")
    elif isinstance(value,bool):
        lexical = "true" if value else "false"
    else:
        lexical = str(value)
    return Literal(lexical,datatype=URIRef(uri),normalize=False)


def to_turtle(result,schemas):
    g = Graph()
    g.bind("prov",PROV)
    g.bind("tg",TG)
    g.bind("uo",U)
    g.bind("rdf",RDF)
    g.bind("rdfs",RDFS)
    entities = {e["id"]:e for e in result["entities"]}
    registry = ResolvedRegistry(entities.values())
    converters = {s["ontology_id"]:converter(s,registry) for s in schemas}
    attrs = {s["ontology_id"]:by_uri(s,"datatype_properties") for s in schemas}
    doc = urn("document",[result["document_id"],result["source_revision"]])
    for t in document_triples(str(doc),title=result["document_id"]):
        g.add(triple_tuple(t))
    snapshot = URIRef("urn:unstruct:snapshot:"+result["snapshot_id"])
    g.add((snapshot,RDF.type,PROV.Entity))
    g.add((snapshot,PROV.wasDerivedFrom,doc))
    g.add((snapshot,U.reviewId,Literal(result["review_id"])))
    g.add((snapshot,U.identityRules,Literal(canonical(result["identity_rules"]))))
    g.add((snapshot,U.coverage,Literal(canonical(result["coverage"]))))
    g.add((snapshot,U.complete,Literal(result["complete"])))
    if result.get("extraction_diagnostics"):
        g.add((snapshot,U.extractionDiagnostics,Literal(canonical(result["extraction_diagnostics"]))))
    g.add((snapshot,U.conflicts,Literal(canonical(result["conflicts"]))))
    g.add((snapshot,U.disambiguationCandidates,Literal(canonical(result["disambiguation_candidates"]))))
    for ref in result["ontology_scope"]:
        g.add((snapshot,U.ontologyVersion,Literal(canonical(ref))))
    attempts = {}
    for source in result["sources"]:
        aid = source["attempt_id"]
        chunk = urn("chunk",[str(doc),source["chunk_id"],source["source_fingerprint"]])
        activity = urn("extraction",aid)
        attempts[aid] = (chunk,activity)
        g.add((chunk,RDF.type,URIRef(P.TG_CHUNK_TYPE)))
        g.add((chunk,RDF.type,PROV.Entity))
        g.add((chunk,PROV.wasDerivedFrom,doc))
        g.add((chunk,U.chunkId,Literal(source["chunk_id"])))
        g.add((chunk,U.sourceFingerprint,Literal(source["source_fingerprint"])))
        g.add((chunk,U.sourceMetadata,Literal(canonical(source["source"]))))
        g.add((activity,RDF.type,PROV.Activity))
        g.add((activity,PROV.used,chunk))
        g.add((activity,U.attemptId,Literal(aid)))
        g.add((activity,U.reviewRevision,Literal(source["review_revision"])))
        g.add((activity,U.promptHash,Literal(source["prompt_hash"])))
        if source["finished_at"]:
            g.add((activity,PROV.endedAtTime,Literal(source["finished_at"],datatype=XSD.dateTime)))
        if (source["model"] or {}).get("model"):
            g.add((activity,URIRef(P.TG_LLM_MODEL),Literal(source["model"]["model"])))
        if source["profile"]:
            g.add((activity,U.profileVersion,Literal(canonical(source["profile"]))))
    for entry in result["contributions"]:
        g.add((snapshot,U.contribution,Literal(canonical(entry))))

    def fact(triple,evidence,kind,identity,unit=None,*,assert_direct=True):
        # Standard RDF reification keeps normal Turtle parsers compatible.
        # Include the unit in statement identity: 1 m and 1 km must not collapse.
        if assert_direct:
            g.add(triple)
        node = urn("statement",[result["snapshot_id"],kind,identity])
        g.add((node,RDF.type,RDF.Statement))
        g.add((node,U.asserted,Literal(assert_direct)))
        for p,o in zip((RDF.subject,RDF.predicate,RDF.object),triple):
            g.add((node,p,o))
        g.add((snapshot,U.fact,node))
        if unit is not None:
            g.add((node,U.unit,Literal(unit)))
        for ev in evidence:
            chunk,activity = attempts[ev["attempt_id"]]
            ev_uri = urn("evidence",[str(node),ev])
            g.add((node,U.evidence,ev_uri))
            g.add((ev_uri,RDF.type,PROV.Entity))
            g.add((ev_uri,PROV.wasDerivedFrom,chunk))
            g.add((ev_uri,PROV.wasGeneratedBy,activity))
            g.add((ev_uri,URIRef(P.TG_SOURCE_TEXT),Literal(ev["quote"])))
            g.add((ev_uri,U.offsetBasis,Literal(ev["offset_basis"])))
            g.add((ev_uri,U.ambiguous,Literal(ev["ambiguous"])))
            for span in ev["spans"]:
                span_uri = urn("span",[str(ev_uri),span])
                g.add((ev_uri,U.span,span_uri))
                g.add((span_uri,URIRef(P.TG_SOURCE_CHAR_OFFSET),Literal(span["start"])))
                g.add((span_uri,URIRef(P.TG_SOURCE_CHAR_LENGTH),Literal(span["end"]-span["start"])))
            if "native_source_spans" in ev:
                g.add((ev_uri,U.nativeSourceSpans,Literal(canonical(ev["native_source_spans"]))))
            if "document_spans" in ev:
                g.add((ev_uri,U.documentOffsetBasis,Literal(ev["document_offset_basis"])))
                for span in ev["document_spans"]:
                    span_uri=urn("document-span",[str(ev_uri),span])
                    g.add((ev_uri,U.documentSpan,span_uri))
                    g.add((span_uri,URIRef(P.TG_SOURCE_CHAR_OFFSET),Literal(span["start"])))
                    g.add((span_uri,URIRef(P.TG_SOURCE_CHAR_LENGTH),Literal(span["end"]-span["start"])))
        return node

    for entity in entities.values():
        eid,cls,oid = entity["id"],entity["class_uri"],entity["ontology_id"]
        conv = converters[oid]
        # Original converter generates type+label; its registry receives a
        # resolved ID in place of a name. Replace only the label object.
        type_triple,label_triple = map(triple_tuple,conv.convert_entity(Entity(eid,cls)))
        fact(type_triple,entity["evidence"],"entity",[eid,cls])
        g.add((URIRef(eid),U.ontologyId,Literal(oid)))
        g.add((URIRef(eid),U.identityStatus,Literal(entity["identity_status"])))
        for name in entity["names"]:
            fact((label_triple[0],label_triple[1],Literal(name["name"])),name["evidence"],"name",[eid,name["name"]])
        for attribute in entity["attributes"]:
            uri = attribute["uri"]
            for value in attribute["values"]:
                fallback = value.get("datatype_fallback")
                if fallback:
                    # Retain the candidate statement and its evidence without asserting
                    # a triple that contradicts the ontology's declared date range.
                    triple = (URIRef(eid), URIRef(uri), Literal(value["value"],datatype=XSD.string))
                else:
                    base = triple_tuple(conv.convert_attribute(Attribute(eid,cls,uri,str(value["value"]))))
                    triple = (base[0],base[1],typed_literal(value["value"],attrs[oid][uri]))
                node = fact(triple,value["evidence"],"attribute",[eid,uri,type(value["value"]).__name__,value["value"],value["unit"]],value["unit"],
                            assert_direct=not fallback)
                if fallback:
                    g.add((node,U.datatypeFallback,Literal(fallback)))
                    for declared in value["declared_datatype_uris"]:
                        g.add((node,U.declaredDatatype,URIRef(declared)))
    for relation in result["relations"]:
        source,target = entities[relation["source"]],entities[relation["target"]]
        conv = converters[relation["ontology_id"]]
        triple = triple_tuple(conv.convert_relationship(Relationship(source["id"],source["class_uri"],
                                     relation["uri"],target["id"],target["class_uri"])))
        # A functional property with multiple different targets would imply
        # owl:sameAs if both candidate triples were directly asserted in OWL.
        # Preserve both statements and evidence without making that assertion.
        fact(triple,relation["evidence"],"relation",relation["id"],
             assert_direct=not relation["conflicted"])
    return g.serialize(format="turtle")
