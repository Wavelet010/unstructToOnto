# Derived verbatim from TrustGraph (Apache-2.0), pinned commit 62dc5b9a62d55253205c8dffc9fdf2e3ca75d9b3.
# See THIRD_PARTY_NOTICES.md and licenses/TrustGraph-LICENSE. Do not edit generated code.
import json
import logging
import re
from typing import Dict, Any
from types import SimpleNamespace as OntologySubset

logger = logging.getLogger(__name__)


class ExtractionCore:
    def parse_jsonl(self, text):
        """
        Parse JSONL response, returning list of valid objects.

        Invalid lines (malformed JSON, empty lines) are skipped with warnings.
        This provides truncation resilience - partial output yields partial results.
        """
        results = []

        # Strip markdown code fences if present
        text = text.strip()
        if text.startswith('```'):
            # Remove opening fence (possibly with language hint)
            text = re.sub(r'^```(?:json|jsonl)?\s*\n?', '', text)
        if text.endswith('```'):
            text = text[:-3]

        for line_num, line in enumerate(text.strip().split('\n'), 1):
            line = line.strip()

            # Skip empty lines
            if not line:
                continue

            # Skip any remaining fence markers
            if line.startswith('```'):
                continue

            try:
                obj = json.loads(line)
                results.append(obj)
            except json.JSONDecodeError as e:
                # Log warning but continue - this provides truncation resilience
                logger.warning(f"JSONL parse error on line {line_num}: {e}")

        return results

    def build_extraction_variables(self, chunk: str, ontology_subset: OntologySubset) -> Dict[str, Any]:
        """Build variables for ontology-based extraction prompt template.

        Args:
            chunk: Text chunk to extract from
            ontology_subset: Relevant ontology elements

        Returns:
            Dict with template variables: text, classes, object_properties, datatype_properties
        """
        return {
            "text": chunk,
            "classes": ontology_subset.classes,
            "object_properties": ontology_subset.object_properties,
            "datatype_properties": ontology_subset.datatype_properties
        }

