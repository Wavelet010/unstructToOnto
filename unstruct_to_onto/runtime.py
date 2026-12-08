"""One lazy workspace runtime shared by native upload and ontology API routes."""
from pathlib import Path
from functools import cached_property


class Runtime:
    def __init__(self, rag):
        self.rag = rag

    @cached_property
    def _registry(self):
        from .ontology_registry import OntologyRegistry
        return OntologyRegistry(Path(self.rag.working_dir)/(self.rag.workspace or "")/"ontology-registry.sqlite3")

    @cached_property
    def _index(self):
        from .ontology_index import OntologyIndex
        return OntologyIndex(self.rag.embedding_func)

    @cached_property
    def _profiles(self):
        from .profile_registry import ProfileRegistry
        return ProfileRegistry(self.registry())

    @cached_property
    def _profile_index(self):
        from .profile_index import ProfileIndex
        return ProfileIndex(self.index())

    @cached_property
    def _reviews(self):
        from .review_registry import ReviewRegistry
        from .review_service import ReviewService
        return ReviewService(self.rag,ReviewRegistry(self.profiles()),self.index(),self.profile_index())

    @cached_property
    def _extraction(self):
        from .extraction_registry import ExtractionRegistry
        from .extraction_service import ExtractionService
        review = self.reviews()
        return ExtractionService(self.rag,review,ExtractionRegistry(review.registry))

    @cached_property
    def _jobs(self):
        from .job_registry import JobRegistry
        from .job_service import JobService
        from .extraction_routes import ExtractBatch
        e = self.extraction()
        return JobService(e,JobRegistry(e.reviews.registry),ExtractBatch)

    @cached_property
    def _uploads(self):
        from .upload_service import UploadService, UploadRegistry
        return UploadService(self.rag,self.jobs(),UploadRegistry(self.jobs().registry))

    def registry(self): return self._registry
    def index(self): return self._index
    def profiles(self): return self._profiles
    def profile_index(self): return self._profile_index
    def reviews(self): return self._reviews
    def extraction(self): return self._extraction
    def jobs(self): return self._jobs
    def uploads(self): return self._uploads


def get_runtime(rag):
    runtime = getattr(rag,"_ontology_runtime",None)
    if runtime is None:
        runtime = Runtime(rag)
        rag._ontology_runtime = runtime
    return runtime
