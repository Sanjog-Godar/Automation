"""Error types used by the watermark removal tool."""

from __future__ import annotations


class WatermarkToolError(Exception):
    """Base class for all errors raised by this package."""


class MissingDependencyError(WatermarkToolError):
    """An optional dependency is needed for the requested feature."""

    def __init__(self, feature: str, packages: str, extra: str, detail: str = "") -> None:
        message = (
            f"{feature} needs optional packages: {packages}. "
            f"Install them with: pip install -e \".[{extra}]\""
        )
        if detail:
            message = f"{message} ({detail})"
        super().__init__(message)
        self.feature = feature
        self.packages = packages
        self.extra = extra


class MaskCapExceeded(WatermarkToolError):
    """An automatic mask covers more than the configured share of the image."""

    def __init__(self, fraction: float, limit: float) -> None:
        super().__init__(
            f"Automatic mask covers {fraction:.1%} of the image "
            f"(limit {limit:.0%}). Draw a manual mask or load a mask PNG."
        )
        self.fraction = fraction
        self.limit = limit


class NoMaskError(WatermarkToolError):
    """The detector returned an empty mask."""


class DetectionError(WatermarkToolError):
    """A detector could not produce a mask."""


class BackendError(WatermarkToolError):
    """A removal backend could not complete."""
