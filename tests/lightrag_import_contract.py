"""Pinned receiver request models for offline compatibility tests.

Copied from Wavelet010/ontology-platform@21f1b4b8283aeab65a1eeb4c08abffda8c130ff0
ontology-platform/app/api/kg_imports.py, Source through ImportPayload.
No receiver runtime, database or network dependency.
"""
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field

class Source(BaseModel):
    system: Literal["lightrag-edp"]
    workspace: str = Field(min_length=1, max_length=128)
    snapshotId: str = Field(min_length=1, max_length=128)
    exportedAt: str = Field(min_length=1, max_length=128)
    format: Literal["LIGHTRAG_ONTOLOGY_CANDIDATES_JSON"]
    fileName: Optional[str] = Field(default=None, max_length=255)


class Entity(BaseModel):
    sourceEntityId: str = Field(min_length=1, max_length=512)
    name: str = Field(min_length=1, max_length=512)
    sourceType: str = Field(min_length=1, max_length=128)
    ontologyClassUri: Optional[str] = Field(default=None, min_length=1, max_length=2048)
    description: str = ""
    sourceChunkIds: List[str] = Field(default_factory=list)
    filePaths: List[str] = Field(default_factory=list)
    assertions: List[Dict[str, Any]] = Field(default_factory=list)
    rawAttributes: Dict[str, Any] = Field(default_factory=dict)


class Relation(BaseModel):
    sourceRelationId: str = Field(min_length=1, max_length=512)
    sourceEntityId: str = Field(min_length=1, max_length=512)
    targetEntityId: str = Field(min_length=1, max_length=512)
    predicate: str
    predicateUri: Optional[str] = None
    keywords: List[str] = Field(default_factory=list)
    description: str = ""
    properties: Dict[str, Any] = Field(default_factory=dict)
    evidenceQuote: str = ""
    confidence: Optional[float] = None
    sourceChunkIds: List[str] = Field(default_factory=list)
    filePaths: List[str] = Field(default_factory=list)
    directionStatus: Literal["UNVERIFIED", "SCHEMA_ALIGNED", "VERIFIED"] = "UNVERIFIED"
    schemaConforms: Optional[bool] = None
    schemaViolations: List[str] = Field(default_factory=list)
    assertionKind: Optional[str] = None
    rawAttributes: Dict[str, Any] = Field(default_factory=dict)


class Evidence(BaseModel):
    chunkId: str = Field(min_length=1, max_length=512)
    content: str
    embeddingText: str = ""
    filePath: str = ""
    fullDocId: Optional[str] = None
    chunkOrderIndex: Optional[int] = Field(default=None, ge=0)
    rawAttributes: Dict[str, Any] = Field(default_factory=dict)


class OntologySnapshot(BaseModel):
    schemaVersion: str = Field(min_length=1, max_length=64)
    prefixes: Dict[str, str]
    classes: List[Dict[str, Any]]
    relations: List[Dict[str, Any]]
    dataProperties: List[Dict[str, Any]]
    stats: Dict[str, Any]
    extractionGuidance: str
    profileId: str = Field(min_length=1, max_length=128)
    workspace: str = Field(min_length=1, max_length=128)
    importedAt: str = Field(min_length=1, max_length=128)
    files: Dict[str, Any]


class ImportPayload(BaseModel):
    schemaVersion: Literal["2.0"]
    source: Source
    ontology: Optional[OntologySnapshot]
    entities: List[Entity] = Field(max_items=10000)
    relations: List[Relation] = Field(max_items=20000)
    evidence: List[Evidence] = Field(max_items=50000)
