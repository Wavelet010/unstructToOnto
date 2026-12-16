"""M4 review requests. Candidate scores are never accepted from clients."""
from typing import Literal
from pydantic import Field, model_validator
from .profile_models import StrictModel, Identifier, Version, OntologySelection


class ProfileRef(StrictModel):
    profile_id: Identifier
    version: Version


class ReviewCreate(StrictModel):
    ontology_ids: list[Identifier] = Field(min_length=1, max_length=32)
    mode: Literal["hybrid", "ontology", "profile", "fixed", "full", "subset", "profile_default"] = "hybrid"
    fixed_profile: ProfileRef | None = None
    default_prompt: str = Field(default="", max_length=16000)
    ontology_top_k: int = Field(20, ge=1, le=200)
    ontology_threshold: float = Field(0.3, ge=-1, le=1)
    profile_top_k: int = Field(10, ge=1, le=50)
    profile_threshold: float = Field(0.3, ge=-1, le=1)
    use_heading_context: bool = False
    clone_from_review_id: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def check_mode(self):
        if self.mode == "fixed" and self.fixed_profile is None:
            raise ValueError("fixed mode requires exactly one fixed_profile")
        if self.fixed_profile is not None and self.mode not in ("fixed", "full"):
            raise ValueError("fixed_profile is only valid for whole-document extraction")
        return self


class ChunkRevision(StrictModel):
    chunk_id: str = Field(min_length=1, max_length=512)
    expected_revision: int = Field(ge=0)


class MatchBatch(StrictModel):
    chunks: list[ChunkRevision] = Field(min_length=1, max_length=20)
    replace_existing: bool = False


class ReviewAction(StrictModel):
    expected_revision: int = Field(ge=0)
    action: Literal["profile", "custom", "auto", "ontology", "recommended_profile", "default", "reset", "skip", "confirm", "lock", "unlock"]
    extraction_override: bool = False
    profile: ProfileRef | None = None
    selections: list[OntologySelection] | None = Field(default=None, min_length=1, max_length=32)

    @model_validator(mode="after")
    def check_action(self):
        if self.extraction_override and self.action not in ("profile", "custom", "default"):
            raise ValueError("Extraction override requires profile, custom or default scope")
        if self.action == "profile" and self.profile is None:
            raise ValueError("profile action requires profile reference")
        if self.action != "profile" and self.profile is not None:
            raise ValueError("profile reference is only valid for profile action")
        if self.action == "custom" and self.selections is None:
            raise ValueError("custom action requires selections")
        if self.action not in ("profile", "custom") and self.selections is not None:
            raise ValueError("selections are only valid for profile/custom actions")
        return self


class ApplyProfileBatch(StrictModel):
    chunks: list[ChunkRevision] = Field(min_length=1, max_length=100)
    profile: ProfileRef


class ReviewBatchAction(StrictModel):
    chunks: list[ChunkRevision] = Field(min_length=1, max_length=100)
    action: Literal["confirm", "skip"]


class ChunkEditPreview(StrictModel):
    expected_layout_revision: int = Field(ge=0)
    chunks: list[ChunkRevision] = Field(min_length=1,max_length=20)


class ChunkEdit(ChunkEditPreview):
    preview_hash: Version
    cuts: list[int] = Field(default_factory=list,max_length=31)


class StrategyUpdate(StrictModel):
    mode: Literal["full", "subset", "profile_default"]
    fixed_profile: ProfileRef | None = None
    default_prompt: str = Field(default="",max_length=16000)
    expected_layout_revision: int = Field(ge=0)
    expected_strategy_revision: int = Field(ge=0)
    ontology_threshold: float = Field(0.3,ge=-1,le=1)
    profile_threshold: float = Field(0.3,ge=-1,le=1)
    use_heading_context: bool = True

    @model_validator(mode="after")
    def check_fixed_profile(self):
        if self.fixed_profile is not None and self.mode != "full":
            raise ValueError("Select a fixed profile only for whole-document extraction")
        return self


class SourceRangeEdit(StrictModel):
    expected_layout_revision: int = Field(ge=0)
    source_hash: Version
    operation: Literal["add","replace","remove"]
    chunk: ChunkRevision | None = None
    start: int | None = Field(default=None,ge=0)
    end: int | None = Field(default=None,ge=0)

    @model_validator(mode="after")
    def check(self):
        if self.operation != "add" and self.chunk is None:
            raise ValueError("Select a chunk")
        if self.operation != "remove" and (self.start is None or self.end is None or self.start>=self.end):
            raise ValueError("Select a nonempty source range")
        return self


class RechunkRequest(StrictModel):
    expected_layout_revision: int = Field(ge=0)
    source_hash: Version
    strategy: Literal["F","R","V","P","S","H"]
    chunk_token_size: int = Field(1200,ge=32,le=32000)
    overlap: int = Field(0,ge=0,le=4096)

    @model_validator(mode="after")
    def check(self):
        if self.overlap>=self.chunk_token_size:
            raise ValueError("Overlap must be smaller than chunk size")
        return self
