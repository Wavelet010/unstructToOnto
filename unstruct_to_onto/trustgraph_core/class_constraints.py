# Derived verbatim from TrustGraph (Apache-2.0), pinned commit 62dc5b9a62d55253205c8dffc9fdf2e3ca75d9b3.
# See THIRD_PARTY_NOTICES.md and licenses/TrustGraph-LICENSE. Do not edit generated code.
from typing import Set


class ClassConstraints:
    def _get_ancestor_classes(self, class_id: str) -> Set[str]:
        ancestors = set()
        current = class_id
        while current:
            cls_def = self.ontology_subset.classes.get(current)
            if not cls_def:
                break
            parent = cls_def.get("subclass_of") if isinstance(cls_def, dict) else getattr(cls_def, "subclass_of", None)
            if not parent or parent in ancestors:
                break
            ancestors.add(parent)
            current = parent
        return ancestors

    def _matches_class_constraint(self, actual_type: str, expected_type: str) -> bool:
        if actual_type == expected_type:
            return True
        return expected_type in self._get_ancestor_classes(actual_type)

