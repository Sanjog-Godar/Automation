"""Backend interface for watermark removal."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import ClassVar, Optional

import numpy as np


@dataclass
class BackendContext:
    """Extra data passed to a backend for one tile."""

    alpha: Optional[np.ndarray] = None
    watermark: Optional[np.ndarray] = None
    tile_index: int = 0
    total_tiles: int = 1
    pass_index: int = 0
    image_path: Optional[str] = None


class InpaintBackend(ABC):
    """Base class for removal backends.

    ``inpaint`` receives an RGB uint8 crop and a boolean mask of the same
    shape. It returns an RGB uint8 crop. The pipeline only copies pixels inside
    the mask, so a backend cannot change unmasked pixels.
    """

    name: ClassVar[str] = "base"
    description: ClassVar[str] = ""
    needs_alpha: ClassVar[bool] = False

    @abstractmethod
    def inpaint(
        self,
        image_rgb: np.ndarray,
        mask: np.ndarray,
        context: Optional[BackendContext] = None,
    ) -> np.ndarray:
        raise NotImplementedError

    @staticmethod
    def _check_inputs(image_rgb: np.ndarray, mask: np.ndarray) -> np.ndarray:
        from ..masking import as_binary_mask

        if image_rgb.ndim != 3 or image_rgb.shape[2] != 3:
            raise ValueError("Backend needs an RGB image.")
        binary = as_binary_mask(mask)
        if binary.shape != image_rgb.shape[:2]:
            raise ValueError(f"Mask shape {binary.shape} does not match image {image_rgb.shape[:2]}")
        return binary
