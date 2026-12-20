"""Alpha-inversion backend for semi-transparent watermarks."""

from __future__ import annotations

import logging
from typing import Optional

import numpy as np

from .base import BackendContext, InpaintBackend
from .lama import LamaBackend
from ..errors import BackendError
from ..masking import as_binary_mask, dilate_mask

logger = logging.getLogger(__name__)


class AlphaBackend(InpaintBackend):
    """Undo alpha blending, then inpaint only clipped residual artefacts with LaMa.

    The model is ``I = (1 - alpha) * J + alpha * W``. With an alpha matte and a
    watermark colour ``W`` (both estimated by the ``diff`` detector), the
    original is recovered as ``J = (I - alpha * W) / (1 - alpha)``. Pixels where
    that result leaves [0, 1] (clipping artefacts) are residuals; only those
    are passed to LaMa.
    """

    name = "alpha"
    description = "Inverse alpha blending + LaMa on residual clipping artefacts"
    needs_alpha = True

    def __init__(
        self,
        device: str = "auto",
        impl: str = "auto",
        residual_inpaint: bool = True,
        residual_dilate_px: int = 2,
        clip_tolerance: float = 1.0 / 255.0,
    ) -> None:
        self.device = device
        self.impl = impl
        self.residual_inpaint = bool(residual_inpaint)
        self.residual_dilate_px = max(0, int(residual_dilate_px))
        self.clip_tolerance = max(0.0, float(clip_tolerance))
        self._lama: Optional[LamaBackend] = None

    def _prepare_watermark(self, watermark: object, alpha: np.ndarray, shape: tuple) -> np.ndarray:
        wm = np.asarray(watermark, dtype=np.float32)
        if wm.ndim == 1 and wm.size == 3:
            wm = wm.reshape((1, 1, 3))
        elif wm.ndim == 0:
            wm = wm.reshape((1, 1, 1))
        if wm.ndim == 3 and wm.shape[2] == 1:
            wm = np.repeat(wm, 3, axis=2)
        if wm.ndim != 3 or wm.shape[2] != 3:
            raise BackendError(f"Watermark colour must be (3,), (H, W, 3) or scalar, got {wm.shape}.")
        if wm.shape[:2] not in ((1, 1), shape):
            raise BackendError(f"Watermark map {wm.shape[:2]} does not match the tile {shape}.")
        if float(wm.max(initial=0.0)) > 1.5:
            wm = wm / 255.0
        if wm.shape[:2] == (1, 1):
            wm = np.broadcast_to(wm, (shape[0], shape[1], 3))
        return np.asarray(wm, dtype=np.float32)

    def inpaint(
        self,
        image_rgb: np.ndarray,
        mask: np.ndarray,
        context: Optional[BackendContext] = None,
    ) -> np.ndarray:
        binary = self._check_inputs(image_rgb, mask)
        if context is None or context.alpha is None or context.watermark is None:
            raise BackendError(
                "The 'alpha' backend needs an estimated alpha matte and watermark colour. "
                "Use --detector diff (multi-image mode), which estimates both. Manual, text "
                "and Florence masks only give a binary mask."
            )
        if not binary.any():
            return image_rgb.copy()
        height, width = image_rgb.shape[:2]
        alpha = np.asarray(context.alpha, dtype=np.float32)
        if alpha.ndim == 3:
            alpha = alpha[..., 0]
        if alpha.shape != (height, width):
            raise BackendError(f"Alpha map shape {alpha.shape} does not match the tile {(height, width)}.")
        alpha = np.clip(alpha, 0.0, 0.98)
        watermark = self._prepare_watermark(context.watermark, alpha, (height, width))

        original = image_rgb.astype(np.float32) / 255.0
        a3 = alpha[..., None]
        denominator = np.maximum(1.0 - a3, 1e-4)
        raw = (original - a3 * watermark) / denominator
        recovered = np.clip(raw, 0.0, 1.0)

        out = image_rgb.copy()
        recovered_u8 = np.clip(np.rint(recovered * 255.0), 0, 255).astype(np.uint8)
        out[binary] = recovered_u8[binary]

        clipped = ((raw < -self.clip_tolerance) | (raw > 1.0 + self.clip_tolerance)).any(axis=2)
        residual = binary & clipped
        if residual.any() and self.residual_inpaint:
            residual = dilate_mask(residual, self.residual_dilate_px) & binary
            if not residual.any():
                residual = binary & clipped
            logger.info("Alpha backend: inpainting %d residual pixel(s) with LaMa.", int(residual.sum()))
            if self._lama is None:
                self._lama = LamaBackend(impl=self.impl, device=self.device)
            inpainted = self._lama.inpaint(out, residual, context)
            out[residual] = inpainted[residual]
        return out
