"""Regenerate isolated upstream definitions; no algorithm changes."""
import argparse
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "upstream" / "trustgraph"
PIN = "62dc5b9a62d55253205c8dffc9fdf2e3ca75d9b3"
HEADER = (
    "# Derived verbatim from TrustGraph (Apache-2.0), pinned commit " + PIN + ".\n"
    "# See THIRD_PARTY_NOTICES.md and licenses/TrustGraph-LICENSE. Do not edit generated code.\n"
)


def section(text, begin, end):
    return text[text.index(begin):text.index(end, text.index(begin))]


def generate():
    src = (SOURCE / "trustgraph-flow/trustgraph/ontology/service.py").read_text(encoding="utf-8")
    cli = (SOURCE / "trustgraph-cli/trustgraph/cli/put_ontology.py").read_text(encoding="utf-8")
    vector = (SOURCE / "trustgraph-flow/trustgraph/extract/kg/ontology/vector_store.py").read_text(encoding="utf-8")
    converter = (SOURCE / "trustgraph-flow/trustgraph/extract/kg/ontology/triple_converter.py").read_text(encoding="utf-8")
    extract_dir = SOURCE / "trustgraph-flow/trustgraph/extract/kg/ontology"
    manager = (SOURCE / "trustgraph-flow/trustgraph/template/prompt_manager.py").read_text(encoding="utf-8")
    extract = (extract_dir / "extract.py").read_text(encoding="utf-8")
    base = SOURCE / "trustgraph-base/trustgraph"
    primitive = (base / "schema/core/primitives.py").read_text(encoding="utf-8")
    namespaces = (base / "provenance/namespaces.py").read_text(encoding="utf-8")
    provenance = (base / "provenance/triples.py").read_text(encoding="utf-8")
    return {
        "rdf_primitives.py": HEADER + section(primitive, "from dataclasses import dataclass, field", "@dataclass\nclass Field:").rstrip() + "\n",
        "provenance_namespaces.py": HEADER + namespaces.rstrip() + "\n",
        "triple_converter.py": HEADER + "import logging\nfrom typing import List, Optional, Set\nfrom types import SimpleNamespace as OntologySubset\nfrom .rdf_primitives import Triple, Term, IRI, LITERAL\nfrom .provenance_namespaces import RDF_TYPE, RDFS_LABEL as RDF_LABEL\nfrom .simplified_parser import Entity, Relationship, Attribute, ExtractionResult\nfrom .entity_normalizer import EntityRegistry\n\nlogger = logging.getLogger(__name__)\n\n\n" + converter[converter.index("class TripleConverter:"):].rstrip() + "\n",
        "provenance_core.py": HEADER + "from typing import List, Optional\nfrom .rdf_primitives import Triple, Term, IRI, LITERAL\nfrom .provenance_namespaces import *\n\n"
        + section(provenance, "def _iri(", "def _append_token_triples(")
        + section(provenance, "def document_triples(", "def derived_entity_triples("),
        "simplified_parser.py": HEADER + (extract_dir / "simplified_parser.py").read_text(encoding="utf-8").rstrip() + "\n",
        "entity_normalizer.py": HEADER + (extract_dir / "entity_normalizer.py").read_text(encoding="utf-8").rstrip() + "\n",
        "extraction_core.py": HEADER + (
            "import json\nimport logging\nimport re\nfrom typing import Dict, Any\n"
            "from types import SimpleNamespace as OntologySubset\n\n"
            "logger = logging.getLogger(__name__)\n\n\nclass ExtractionCore:\n"
        ) + section(manager, "    def parse_jsonl(", "    def render(")
        + section(extract, "    def build_extraction_variables(", "    def parse_and_validate_triples("),
        "class_constraints.py": HEADER + "from typing import Set\n\n\nclass ClassConstraints:\n"
        + section(converter, "    def _get_ancestor_classes(", "    def convert_all("),
        "vector_store.py": HEADER + vector.rstrip() + "\n",
        "service_core.py": HEADER + (
            "import json\nimport logging\nimport numpy as np\n\n"
            "logger = logging.getLogger(__name__)\n\n\nclass ServiceCore:\n"
        ) + section(src, "    async def _embed_ontology(", "    async def on_message(")
        + section(src, "    def _resolve_dependencies(", "    @staticmethod\n    def add_args("),
        "parser.py": HEADER + (
            "from dataclasses import dataclass, field\nfrom typing import Dict\n"
            "import rdflib\nfrom rdflib import RDF, RDFS, OWL\nfrom rdflib import Graph\n\n"
        ) + section(cli, "def to_jsonld(", "def fetch_ohi_artifact(")
        + section(src, "@dataclass\nclass OntologyElement:", "class Processor(FlowProcessor):"),
    }


def main():
    global SOURCE
    arg = argparse.ArgumentParser()
    arg.add_argument("--check", action="store_true")
    arg.add_argument("--source", type=Path, default=SOURCE)
    options = arg.parse_args()
    SOURCE = options.source.resolve()
    if subprocess.check_output(["git", "-C", str(SOURCE), "rev-parse", "HEAD"], text=True).strip() != PIN:
        raise SystemExit("Wrong TrustGraph source version")
    target = ROOT / "unstruct_to_onto" / "trustgraph_core"
    for name, data in generate().items():
        path = target / name
        if options.check:
            if path.read_bytes() != data.encode("utf-8"):
                raise SystemExit(f"Generated file drift: {path}")
        else:
            path.write_bytes(data.encode("utf-8"))


if __name__ == "__main__":
    main()
