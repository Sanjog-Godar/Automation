"""Watermark removal tool: pluggable detectors, removal backends and a Tkinter GUI."""

from __future__ import annotations

__version__ = "2.0.0"

from .errors import (  # noqa: E402
    BackendError,
    DetectionError,
    MaskCapExceeded,
    MissingDependencyError,
    NoMaskError,
    WatermarkToolError,
)
from .pipeline import (  # noqa: E402
    BatchFailure,
    BatchItem,
    BatchReport,
    PipelineConfig,
    ProcessResult,
    WatermarkPipeline,
)

__all__ = [
    "__version__",
    "BackendError",
    "BatchFailure",
    "BatchItem",
    "BatchReport",
    "DetectionError",
    "MaskCapExceeded",
    "MissingDependencyError",
    "NoMaskError",
    "PipelineConfig",
    "ProcessResult",
    "WatermarkPipeline",
    "WatermarkToolError",
]
