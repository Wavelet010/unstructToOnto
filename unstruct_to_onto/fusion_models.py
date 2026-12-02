"""Explicit, version-bound identity rules; never guess identity from a label."""
from pydantic import Field
from .profile_models import StrictModel, Identifier, URI, Version


class IdentityRule(StrictModel):
    ontology_id: Identifier
    version: Version
    class_uri: URI
    key_attributes: list[URI] = Field(min_length=1,max_length=8)


class FusionRequest(StrictModel):
    identity_rules: list[IdentityRule] = Field(default_factory=list,max_length=128)
    expected_snapshot_id: Version | None = None
