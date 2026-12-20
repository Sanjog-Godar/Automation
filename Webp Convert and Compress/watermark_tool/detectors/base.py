"""Detector interfaces and shared result types."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np

PathLike = Union[str, Path]


@dataclass
class DetectionContext:
    """Extra information a detector may need for one image."""

    image_path: Optional[PathLike] = None
    image_paths: Sequence[PathLike] = ()
    allow_interactive: bool = False


@dataclass
class DetectionResult:
    """A binary mask plus optional alpha/watermark estimates."""

    mask: np.ndarray
    source: str = "auto"
    labels: List[str] = field(default_factory=list)
    alpha: Optional[np.ndarray] = None
    watermark: Optional[np.ndarray] = None
    details: Dict[str, Any] = field(default_factory=dict)

    def binary_mask(self) -> np.ndarray:
        from ..masking import as_binary_mask

        return as_binary_mask(self.mask)


class Detector(ABC):
    """Base class for mask detectors."""

    name: ClassVar[str] = "base"
    supports_residual_check: ClassVar[bool] = False

    @abstractmethod
    def detect(self, image_rgb: np.ndarray, context: Optional[DetectionContext] = None) -> DetectionResult:
        """Return a mask for ``image_rgb`` (H, W, 3), uint8 RGB."""
        raise NotImplementedError


def polygon_mask(shape: Tuple[int, int], polygons: Sequence[np.ndarray]) -> np.ndarray:
    """Rasterise a list of polygons or boxes into one boolean mask."""
    import cv2

    mask = np.zeros(shape[:2], dtype=np.uint8)
    for poly in polygons:
        pts = np.asarray(poly, dtype=np.float32)
        if pts.ndim != 2 or pts.shape[1] != 2 or len(pts) < 3:
            continue
        pts = np.round(pts).astype(np.int32).reshape((-1, 1, 2))
        cv2.fillPoly(mask, [pts], 255)
    return mask > 0


def boxes_mask(shape: Tuple[int, int], boxes: Sequence[Sequence[float]]) -> np.ndarray:
    """Rasterise axis-aligned boxes ``[x1, y1, x2, y2]`` into one boolean mask."""
    import cv2

    mask = np.zeros(shape[:2], dtype=np.uint8)
    height, width = shape[:2]
    for box in boxes:
        if len(box) < 4:
            continue
        x1, y1, x2, y2 = [float(v) for v in box[:4]]
        xa, xb = sorted((x1, x2))
        ya, yb = sorted((y1, y2))
        xa, xb = int(np.clip(round(xa), 0, width)), int(np.clip(round(xb), 0, width))
        ya, yb = int(np.clip(round(ya), 0, height)), int(np.clip(round(yb), 0, height))
        if xb > xa and yb > ya:
            cv2.rectangle(mask, (xa, ya), (xb - 1, yb - 1), 255, thickness=-1)
    return mask > 0
