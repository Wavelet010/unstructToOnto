# Derived verbatim from TrustGraph (Apache-2.0), pinned commit 62dc5b9a62d55253205c8dffc9fdf2e3ca75d9b3.
# See THIRD_PARTY_NOTICES.md and licenses/TrustGraph-LICENSE. Do not edit generated code.
from dataclasses import dataclass, field
from typing import Dict
import rdflib
from rdflib import RDF, RDFS, OWL
from rdflib import Graph

def to_jsonld(data, fmt):
    if fmt == "json-ld":
        return data
    g = Graph()
    g.parse(data=data, format=fmt)
    return g.serialize(format="json-ld")


@dataclass
class OntologyElement:
    element_id: str
    element_type: str  # "class", "objectProperty", "datatypeProperty"
    uri: str
    labels: list = field(default_factory=list)
    comment: str = ""
    subclass_of: str = ""
    domain: str = ""
    range: str = ""
    inverse_of: str = ""
    functional: bool = False

    def to_dict(self):
        return {
            "uri": self.uri,
            "labels": self.labels,
            "comment": self.comment,
            "subclass_of": self.subclass_of,
            "domain": self.domain,
            "range": self.range,
            "inverse_of": self.inverse_of,
            "functional": self.functional,
        }


@dataclass
class ParsedOntology:
    ontology_id: str
    namespace: str
    classes: Dict[str, OntologyElement] = field(default_factory=dict)
    object_properties: Dict[str, OntologyElement] = field(
        default_factory=dict
    )
    datatype_properties: Dict[str, OntologyElement] = field(
        default_factory=dict
    )

    @property
    def total_elements(self):
        return (
            len(self.classes)
            + len(self.object_properties)
            + len(self.datatype_properties)
        )


@dataclass
class OntologyState:
    ontology: ParsedOntology
    state: str = "loading"  # "loading", "ready", "error"
    elements_embedded: int = 0
    error_message: str = ""


class OntologyParser:

    @staticmethod
    def local_name(uri):
        s = str(uri)
        if "#" in s:
            return s.split("#")[-1]
        return s.rsplit("/", 1)[-1]

    @staticmethod
    def parse_jsonld(ontology_id: str, jsonld_str: str) -> ParsedOntology:
        g = rdflib.Graph()
        g.parse(data=jsonld_str, format="json-ld")

        namespace = ""
        for ns_prefix, ns_uri in g.namespaces():
            if ns_prefix == "" or ns_prefix == "base":
                namespace = str(ns_uri)
                break
        if not namespace:
            for s in g.subjects():
                namespace = str(s).rsplit("#", 1)[0] + "#"
                break

        ontology = ParsedOntology(
            ontology_id=ontology_id,
            namespace=namespace,
        )

        for s in g.subjects(RDF.type, OWL.Class):
            element_id = OntologyParser.local_name(s)
            labels = [
                {"value": str(o), "lang": o.language or "en"}
                for o in g.objects(s, RDFS.label)
            ]
            comment = str(next(g.objects(s, RDFS.comment), ""))
            subclass_of = ""
            for parent in g.objects(s, RDFS.subClassOf):
                if isinstance(parent, rdflib.URIRef):
                    subclass_of = OntologyParser.local_name(parent)
                    break

            ontology.classes[element_id] = OntologyElement(
                element_id=element_id,
                element_type="class",
                uri=str(s),
                labels=labels,
                comment=comment,
                subclass_of=subclass_of,
            )

        for s in g.subjects(RDF.type, OWL.ObjectProperty):
            element_id = OntologyParser.local_name(s)
            labels = [
                {"value": str(o), "lang": o.language or "en"}
                for o in g.objects(s, RDFS.label)
            ]
            comment = str(next(g.objects(s, RDFS.comment), ""))
            domain = ""
            for d in g.objects(s, RDFS.domain):
                if isinstance(d, rdflib.URIRef):
                    domain = OntologyParser.local_name(d)
                    break
            range_val = ""
            for r in g.objects(s, RDFS.range):
                if isinstance(r, rdflib.URIRef):
                    range_val = OntologyParser.local_name(r)
                    break
            inverse_of = ""
            for inv in g.objects(s, OWL.inverseOf):
                if isinstance(inv, rdflib.URIRef):
                    inverse_of = OntologyParser.local_name(inv)
                    break
            functional = (s, RDF.type, OWL.FunctionalProperty) in g

            ontology.object_properties[element_id] = OntologyElement(
                element_id=element_id,
                element_type="objectProperty",
                uri=str(s),
                labels=labels,
                comment=comment,
                domain=domain,
                range=range_val,
                inverse_of=inverse_of,
                functional=functional,
            )

        for s in g.subjects(RDF.type, OWL.DatatypeProperty):
            element_id = OntologyParser.local_name(s)
            labels = [
                {"value": str(o), "lang": o.language or "en"}
                for o in g.objects(s, RDFS.label)
            ]
            comment = str(next(g.objects(s, RDFS.comment), ""))
            domain = ""
            for d in g.objects(s, RDFS.domain):
                if isinstance(d, rdflib.URIRef):
                    domain = OntologyParser.local_name(d)
                    break
            range_val = ""
            for r in g.objects(s, RDFS.range):
                range_val = OntologyParser.local_name(r)
                break

            ontology.datatype_properties[element_id] = OntologyElement(
                element_id=element_id,
                element_type="datatypeProperty",
                uri=str(s),
                labels=labels,
                comment=comment,
                domain=domain,
                range=range_val,
            )

        return ontology


