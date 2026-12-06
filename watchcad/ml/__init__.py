"""Mechanical Intelligence Layer with replaceable, fail-closed adapters.

The layer is standard-library only.  Deterministic adapters read existing
calibration features and evidence; optional adapters require an explicit
configuration and transport.  Every result is advisory, capped, evidenced and
never a canonical spec mutation.
"""

from __future__ import annotations

from . import base, adapters, dataset, evaluation
from .base import (
    ACCURACY_STATUSES,
    INTELLIGENCE_SCHEMA_VERSION,
    MAX_CONFIDENCE,
    TASKS,
    Adapter,
    IntelligenceError,
    adapter_catalog,
    get_adapter,
    normalise_result,
    register_adapter,
)
from .adapters import (
    CalibratedDepthAdapter,
    CatalogueRecognitionAdapter,
    DeterministicDetectionAdapter,
    DeterministicSegmentationAdapter,
    GeometricEstimationAdapter,
    OptionalHTTPAdapter,
    OptionalLLMAdapter,
    PeriodicMotionAdapter,
    SimilarityAlignmentAdapter,
    StatisticalParameterAdapter,
    default_adapters,
    optional_adapters,
)
from .dataset import build_dataset, export_jsonl
from .evaluation import evaluate_predictions

__all__ = [
    "base", "adapters", "dataset", "evaluation",
    "INTELLIGENCE_SCHEMA_VERSION", "TASKS", "ACCURACY_STATUSES",
    "MAX_CONFIDENCE", "IntelligenceError", "Adapter",
    "register_adapter", "get_adapter", "adapter_catalog", "normalise_result",
    "DeterministicDetectionAdapter", "DeterministicSegmentationAdapter",
    "SimilarityAlignmentAdapter", "CalibratedDepthAdapter",
    "CatalogueRecognitionAdapter", "GeometricEstimationAdapter",
    "PeriodicMotionAdapter", "StatisticalParameterAdapter",
    "OptionalHTTPAdapter", "OptionalLLMAdapter",
    "default_adapters", "optional_adapters",
    "build_dataset", "export_jsonl", "evaluate_predictions",
]
