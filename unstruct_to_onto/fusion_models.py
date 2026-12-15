"""Explicit, version-bound identity rules; never guess identity from a label."""
from pydantic import Field
from .profile_models import StrictModel, Identifier, URI, Version


class IdentityRule(StrictModel):
    ontology_id: Identifier
    version: Version
    class_uri: URI
    key_attributes: list[URI] = Field(min_length=1,max_length=8)


class ExportClass(StrictModel):
    ontology_id: Identifier
    class_uri: URI


class FusionRequest(StrictModel):
    identity_rules: list[IdentityRule] = Field(default_factory=list,max_length=128)
    expected_snapshot_id: Version | None = None
    allow_partial: bool = False
    selected_classes: list[ExportClass] | None = None


class ScopeVersion(StrictModel):
    ontology_id: Identifier
    version: Version


class IdentityRulesQuery(StrictModel):
    scopes: list[ScopeVersion] = Field(min_length=1,max_length=32)


class IdentityRulesSave(StrictModel):
    ontology_id: Identifier
    version: Version
    rules: list[IdentityRule] = Field(default_factory=list,max_length=128)
