"""Shared fixtures and lightweight fake detectors/backends for tests."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from watermark_tool.backends.base import BackendContext, InpaintBackend
from watermark_tool.detectors.base import DetectionContext, DetectionResult, Detector
from watermark_tool.synthetic import SyntheticSample, make_synthetic_sample, write_synthetic_folder


class StaticDetector(Detector):
    """Return a fixed mask, optionally with a custom source label."""

    name = "static"

    def __init__(self, mask: np.ndarray, source: str = "auto", supports_residual: bool = False) -> None:
        self.mask = np.asarray(mask, dtype=bool)
        self.source = source
        self.supports_residual_check = supports_residual
        self.calls = 0

    def detect(self, image_rgb: np.ndarray, context: Optional[DetectionContext] = None) -> DetectionResult:
        self.calls += 1
        return DetectionResult(mask=self.mask.copy(), source=self.source)


class FillBackend(InpaintBackend):
    """Fill masked pixels with a fixed colour and optionally corrupt other pixels."""

    name = "fill"

    def __init__(self, color: tuple = (250, 10, 10), corrupt_outside: bool = False) -> None:
        self.color = np.asarray(color, dtype=np.uint8)
        self.corrupt_outside = corrupt_outside
        self.calls = 0
        self.mask_sums = []
        self.tile_shapes = []

    def inpaint(
        self,
        image_rgb: np.ndarray,
        mask: np.ndarray,
        context: Optional[BackendContext] = None,
    ) -> np.ndarray:
        self.calls += 1
        self.mask_sums.append(int(mask.sum()))
        self.tile_shapes.append(mask.shape)
        out = image_rgb.copy()
        if self.corrupt_outside:
            out[:] = 0
        out[mask] = self.color
        return out


class SliceBackend(InpaintBackend):
    """Set every masked pixel to a distinct value based on the pass index."""

    name = "slice"

    def __init__(self) -> None:
        self.calls = 0
        self.mask_sums = []

    def inpaint(
        self,
        image_rgb: np.ndarray,
        mask: np.ndarray,
        context: Optional[BackendContext] = None,
    ) -> np.ndarray:
        self.calls += 1
        self.mask_sums.append(int(mask.sum()))
        out = image_rgb.copy()
        pass_index = context.pass_index if context is not None else 0
        value = 77 if pass_index == 0 else 133
        out[mask] = (value, value, value)
        return out


@pytest.fixture(scope="session")
def sample() -> SyntheticSample:
    return make_synthetic_sample(
        height=240, width=360, seed=100, opacity=0.35,
        text="BASE", angle=25.0, spacing=(140, 80), font_size=28,
    )


@pytest.fixture(scope="session")
def diff_folder(tmp_path_factory: pytest.TempPathFactory):
    root = tmp_path_factory.mktemp("diff_case")
    folder, clean_path, first = write_synthetic_folder(
        root / "frames", count=16, height=240, width=360,
        seed=100, opacity=0.35, text="BASE", angle=25.0,
        spacing=(140, 80), font_size=28,
    )
    return folder, clean_path, first
