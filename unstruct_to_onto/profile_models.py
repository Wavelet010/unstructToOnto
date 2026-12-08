"""Versioned extraction profiles; not LightRAG parser profiles."""
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")]
Version = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
URI = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2048)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]
Evidence = Annotated[str, StringConstraints(min_length=1, max_length=16000)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class ClassSelection(StrictModel):
    uri: URI
    attributes: list[URI] = Field(default_factory=list, max_length=512)


class OntologySelection(StrictModel):
    ontology_id: Identifier
    version: Version
    classes: list[ClassSelection] = Field(min_length=1, max_length=512)
    relations: list[URI] = Field(default_factory=list, max_length=512)


class ExampleAttribute(StrictModel):
    uri: URI
    value: str | bool | int | float
    evidence: Evidence
    unit: str | None = Field(default=None, max_length=100)


class ExampleEntity(StrictModel):
    id: Identifier
    ontology_id: Identifier
    class_uri: URI
    name: Short
    evidence: Evidence
    attributes: list[ExampleAttribute] = Field(default_factory=list, max_length=512)


class ExampleRelation(StrictModel):
    ontology_id: Identifier
    uri: URI
    source: Identifier
    target: Identifier
    evidence: Evidence


class ExampleResult(StrictModel):
    entities: list[ExampleEntity] = Field(max_length=256)
    relations: list[ExampleRelation] = Field(max_length=512)


class ExtractionExample(StrictModel):
    id: Identifier
    kind: Literal["positive", "negative"] = "positive"
    text: str = Field(min_length=1, max_length=32000)
    result: ExampleResult
    explanation: str = Field(default="", max_length=4000)

    @model_validator(mode="after")
    def validate_kind(self):
        if not self.text.strip():
            raise ValueError("Example text is blank")
        if self.kind == "positive" and not self.result.entities:
            raise ValueError("Positive example requires entities")
        if self.kind == "negative" and (self.result.entities or self.result.relations):
            raise ValueError("Negative example must show an empty expected result")
        return self


class ProfileConfig(StrictModel):
    name: Short
    description: str = Field(min_length=1, max_length=8000)
    matching_instruction: str = Field(default="", max_length=8000)
    keywords: list[Short] = Field(default_factory=list, max_length=100)
    exclusion_instruction: str = Field(default="", max_length=8000)
    extraction_instruction: str = Field(default="", max_length=16000)
    scope_policy: Literal["strict", "expand"] = "strict"
    ontologies: list[OntologySelection] = Field(min_length=1, max_length=32)
    examples: list[ExtractionExample] = Field(default_factory=list, max_length=64)

    @model_validator(mode="after")
    def nonblank(self):
        if not self.description.strip():
            raise ValueError("Description is blank")
        return self


class ProfileWrite(StrictModel):
    config: ProfileConfig
    expected_version: Version | None = None


class ProfileCopy(StrictModel):
    target_id: Identifier
    name: Short | None = None
    version: Version | None = None
