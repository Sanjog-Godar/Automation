"""Fast OpenCV inpainting backends. These are for scratches and thin marks only."""

from __future__ import annotations

import logging
from typing import Optional

import cv2
import numpy as np

from .base import BackendContext, InpaintBackend

logger = logging.getLogger(__name__)


class _OpenCVInpaintBackend(InpaintBackend):
    flag: int = cv2.INPAINT_TELEA
    label: str = "Telea"

    def __init__(self, radius: int = 3) -> None:
        self.radius = max(1, int(radius))
        self._warned = False

    def inpaint(
        self,
        image_rgb: np.ndarray,
        mask: np.ndarray,
        context: Optional[BackendContext] = None,
    ) -> np.ndarray:
        binary = self._check_inputs(image_rgb, mask)
        if not binary.any():
            return image_rgb.copy()
        if not self._warned:
            logger.warning(
                "%s is a fast fallback for scratches and thin marks only. It smears large "
                "semi-transparent text; use the LaMa or alpha backend for that.",
                self.label,
            )
            self._warned = True
        bgr = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2BGR)
        filled_bgr = cv2.inpaint(bgr, binary.astype(np.uint8) * 255, self.radius, self.flag)
        filled = cv2.cvtColor(filled_bgr, cv2.COLOR_BGR2RGB)
        out = image_rgb.copy()
        out[binary] = filled[binary]
        return out


class TeleaBackend(_OpenCVInpaintBackend):
    """Fast Marching Method (Telea 2004), for scratches only."""

    name = "telea"
    description = "OpenCV Telea fast fallback (scratches and thin marks only)"
    flag = cv2.INPAINT_TELEA
    label = "Telea"


class NSBackend(_OpenCVInpaintBackend):
    """Navier-Stokes inpainting, for scratches only."""

    name = "ns"
    description = "OpenCV Navier-Stokes fast fallback (scratches and thin marks only)"
    flag = cv2.INPAINT_NS
    label = "Navier-Stokes"
