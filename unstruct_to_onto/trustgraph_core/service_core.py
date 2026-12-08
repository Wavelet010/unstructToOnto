# Derived verbatim from TrustGraph (Apache-2.0), pinned commit 62dc5b9a62d55253205c8dffc9fdf2e3ca75d9b3.
# See THIRD_PARTY_NOTICES.md and licenses/TrustGraph-LICENSE. Do not edit generated code.
import json
import logging
import numpy as np

logger = logging.getLogger(__name__)


class ServiceCore:
    async def _embed_ontology(self, workspace, state, vector_store):
        ontology = state.ontology
        batch_size = 50
        embedded = 0

        elements = []

        for cid, cls in ontology.classes.items():
            text = self._element_text(cid, cls)
            elements.append((
                f"{ontology.ontology_id}:class:{cid}",
                text,
                {
                    "type": "class",
                    "ontology": ontology.ontology_id,
                    "element": cid,
                    "definition": cls.to_dict(),
                }
            ))

        for pid, prop in ontology.object_properties.items():
            text = self._element_text(pid, prop)
            elements.append((
                f"{ontology.ontology_id}:objectProperty:{pid}",
                text,
                {
                    "type": "objectProperty",
                    "ontology": ontology.ontology_id,
                    "element": pid,
                    "definition": prop.to_dict(),
                }
            ))

        for pid, prop in ontology.datatype_properties.items():
            text = self._element_text(pid, prop)
            elements.append((
                f"{ontology.ontology_id}:datatypeProperty:{pid}",
                text,
                {
                    "type": "datatypeProperty",
                    "ontology": ontology.ontology_id,
                    "element": pid,
                    "definition": prop.to_dict(),
                }
            ))

        for i in range(0, len(elements), batch_size):
            batch = elements[i:i + batch_size]
            texts = [t for _, t, _ in batch]

            try:
                embeddings_response = None
                for flow in self._active_flows():
                    client = flow("embeddings-request")
                    embeddings_response = await client.embed(texts)
                    break

                if embeddings_response is None:
                    raise RuntimeError("No active flow for embeddings")

                vectors = np.array(embeddings_response)
                ids = [eid for eid, _, _ in batch]
                metadata = [m for _, _, m in batch]
                vector_store.add_batch(ids, vectors, metadata)
                embedded += len(batch)
                state.elements_embedded = embedded

            except Exception as e:
                logger.error(
                    f"Failed to embed batch for "
                    f"'{ontology.ontology_id}': {e}",
                    exc_info=True
                )

        return embedded

    @staticmethod
    def _element_text(element_id, element):
        parts = [element_id.replace('-', ' ').replace('_', ' ')]

        for label in element.labels:
            if isinstance(label, dict):
                parts.append(label.get('value', ''))
            else:
                parts.append(str(label))

        if element.comment:
            parts.append(element.comment)

        if element.element_type == 'class' and element.subclass_of:
            parts.append(f"subclass of {element.subclass_of}")
        elif element.element_type in ('objectProperty', 'datatypeProperty'):
            if element.domain:
                parts.append(f"domain: {element.domain}")
            if element.range:
                parts.append(f"range: {element.range}")

        return ' '.join(filter(None, parts))

    def _resolve_dependencies(
        self, ontology_id, classes, object_properties,
        datatype_properties, ready_states,
    ):
        state = ready_states.get(ontology_id)
        if not state:
            return

        ont = state.ontology
        classes_to_add = set()

        # Add parent classes
        for cid in list(classes.keys()):
            cls = ont.classes.get(cid)
            if cls and cls.subclass_of and cls.subclass_of not in classes:
                classes_to_add.add(cls.subclass_of)

        # Add domain/range classes for selected properties
        for pid in list(object_properties.keys()):
            prop = ont.object_properties.get(pid)
            if prop:
                if prop.domain and prop.domain not in classes:
                    classes_to_add.add(prop.domain)
                if prop.range and prop.range not in classes:
                    classes_to_add.add(prop.range)

        for pid in list(datatype_properties.keys()):
            prop = ont.datatype_properties.get(pid)
            if prop and prop.domain and prop.domain not in classes:
                classes_to_add.add(prop.domain)

        # Add inverse properties
        for pid in list(object_properties.keys()):
            prop = ont.object_properties.get(pid)
            if prop and prop.inverse_of:
                inv = ont.object_properties.get(prop.inverse_of)
                if inv and prop.inverse_of not in object_properties:
                    object_properties[prop.inverse_of] = json.dumps(
                        inv.to_dict()
                    )

        # Add properties related to selected classes
        for cid in list(classes.keys()):
            for pid, prop in ont.object_properties.items():
                if pid not in object_properties:
                    if prop.domain == cid or prop.range == cid:
                        object_properties[pid] = json.dumps(
                            prop.to_dict()
                        )
                        if prop.domain and prop.domain not in classes:
                            classes_to_add.add(prop.domain)
                        if prop.range and prop.range not in classes:
                            classes_to_add.add(prop.range)

            for pid, prop in ont.datatype_properties.items():
                if pid not in datatype_properties:
                    if prop.domain == cid:
                        datatype_properties[pid] = json.dumps(
                            prop.to_dict()
                        )

        for cid in classes_to_add:
            cls = ont.classes.get(cid)
            if cls:
                classes[cid] = json.dumps(cls.to_dict())

