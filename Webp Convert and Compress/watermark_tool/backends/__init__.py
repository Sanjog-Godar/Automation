"""Removal backend registry."""

from __future__ import annotations

from typing import Any, Dict

from .base import BackendContext, InpaintBackend
from .alpha import AlphaBackend
from .classical import NSBackend, TeleaBackend
from .lama import LamaBackend
from .sd import StableDiffusionBackend

BACKEND_NAMES = ("lama", "alpha", "telea", "ns", "sd")


def create_backend(name: str, **kwargs: Any) -> InpaintBackend:
    """Create a backend by name. Heavy models load lazily on first use."""
    key = name.lower()
    if key == "lama":
        return LamaBackend(**kwargs)
    if key == "alpha":
        return AlphaBackend(**kwargs)
    if key == "telea":
        return TeleaBackend(**kwargs)
    if key == "ns":
        return NSBackend(**kwargs)
    if key == "sd":
        return StableDiffusionBackend(**kwargs)
    raise ValueError(f"Unknown backend '{name}'. Choose one of: {', '.join(BACKEND_NAMES)}")


__all__ = [
    "BACKEND_NAMES",
    "AlphaBackend",
    "BackendContext",
    "InpaintBackend",
    "LamaBackend",
    "NSBackend",
    "StableDiffusionBackend",
    "TeleaBackend",
    "create_backend",
]
