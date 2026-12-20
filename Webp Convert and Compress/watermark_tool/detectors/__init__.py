"""Mask detector registry."""

from __future__ import annotations

from typing import Any

from .base import DetectionContext, DetectionResult, Detector
from .diff import DiffDetector
from .florence import FlorenceDetector
from .manual import ManualDetector, draw_mask_interactive
from .text import TextDetector

DETECTOR_NAMES = ("manual", "text", "florence", "diff")


def create_detector(name: str, **kwargs: Any) -> Detector:
    """Create a detector by name. OCR and Florence models load lazily."""
    key = name.lower()
    if key == "manual":
        return ManualDetector(**kwargs)
    if key == "text":
        return TextDetector(**kwargs)
    if key == "florence":
        return FlorenceDetector(**kwargs)
    if key == "diff":
        return DiffDetector(**kwargs)
    raise ValueError(f"Unknown detector '{name}'. Choose one of: {', '.join(DETECTOR_NAMES)}")


__all__ = [
    "DETECTOR_NAMES",
    "DetectionContext",
    "DetectionResult",
    "Detector",
    "DiffDetector",
    "FlorenceDetector",
    "ManualDetector",
    "TextDetector",
    "create_detector",
    "draw_mask_interactive",
]
