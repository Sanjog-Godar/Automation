"""Multi-image watermark estimation from median gradients (Dekel et al.).

The algorithm follows the core idea of Dekel et al., "On the Effectiveness of
Visible Watermarks" (CVPR 2017): when many images share one watermark, the
pixel-wise median of their gradients suppresses the different backgrounds and
keeps the common watermark imprint. Integrating that gradient field (Poisson
solve) gives an imprint estimate. From the imprint this module derives a
binary mask, an alpha matte and a watermark colour for the ``alpha`` backend.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .base import DetectionContext, DetectionResult, Detector
from ..errors import DetectionError
from ..io.image_io import find_images, load_image
from ..masking import dilate_mask

logger = logging.getLogger(__name__)


@dataclass
class DiffEstimate:
    """Result of multi-image estimation at the target resolution."""

    mask: np.ndarray
    alpha: np.ndarray
    watermark: np.ndarray
    details: Dict[str, Any]


def _dct_poisson(divergence: np.ndarray) -> np.ndarray:
    """Solve ``Laplacian(u) = divergence`` with Neumann boundaries via DCT."""
    height, width = divergence.shape
    p = np.arange(height, dtype=np.float64)[:, None]
    q = np.arange(width, dtype=np.float64)[None, :]
    eigen = -4.0 * (np.sin(np.pi * p / (2.0 * height)) ** 2 + np.sin(np.pi * q / (2.0 * width)) ** 2)
    eigen[0, 0] = 1.0
    spectrum = cv2.dct(divergence.astype(np.float32), flags=0)
    spectrum = spectrum / eigen.astype(np.float32)
    spectrum[0, 0] = 0.0
    return cv2.idct(spectrum.astype(np.float32), flags=cv2.DCT_INVERSE).astype(np.float32)


def _adjoint_divergence(gx: np.ndarray, gy: np.ndarray) -> np.ndarray:
    """Adjoint of the forward-difference gradient with zero-flux boundaries."""
    div = np.zeros_like(gx, dtype=np.float32)
    div[:, 0] = gx[:, 0]
    if gx.shape[1] > 1:
        div[:, 1:] = gx[:, 1:] - gx[:, :-1]
    div[0, :] += gy[0, :]
    if gy.shape[0] > 1:
        div[1:, :] += gy[1:, :] - gy[:-1, :]
    return div


def _median_gradients(
    images_u8: Sequence[np.ndarray],
    chunk_rows: int = 64,
    gradient_floor: float = 0.02,
) -> Tuple[np.ndarray, np.ndarray]:
    """Median of RGB forward-difference gradients over images, in row chunks.

    ``gradient_floor`` softly thresholds the median field to remove small
    background-gradient noise before integration.
    """
    first = images_u8[0]
    height, width = first.shape[:2]
    median_gx = np.zeros((height, width, 3), dtype=np.float32)
    median_gy = np.zeros((height, width, 3), dtype=np.float32)
    for y0 in range(0, height, chunk_rows):
        y1 = min(height, y0 + chunk_rows)
        strip0 = max(0, y0 - 1)
        strip1 = min(height, y1 + 1)
        gx_stack: List[np.ndarray] = []
        gy_stack: List[np.ndarray] = []
        for image in images_u8:
            strip = image[strip0:strip1].astype(np.float32) / 255.0
            row_start = y0 - strip0
            row_end = row_start + (y1 - y0)
            rows = strip[row_start:row_end]
            gx = np.zeros_like(rows)
            if width > 1:
                gx[:, :-1, :] = rows[:, 1:, :] - rows[:, :-1, :]
            gy = np.zeros_like(rows)
            next_start = row_start + 1
            available = strip1 - strip0 - next_start
            count = max(0, min(len(rows), available))
            if count > 0:
                gy[:count] = strip[next_start:next_start + count] - rows[:count]
            gx_stack.append(gx)
            gy_stack.append(gy)
        median_gx[y0:y1] = np.median(np.stack(gx_stack, axis=0), axis=0)
        median_gy[y0:y1] = np.median(np.stack(gy_stack, axis=0), axis=0)
    if gradient_floor > 0:
        median_gx = np.sign(median_gx) * np.maximum(np.abs(median_gx) - gradient_floor, 0.0)
        median_gy = np.sign(median_gy) * np.maximum(np.abs(median_gy) - gradient_floor, 0.0)
    return median_gx.astype(np.float32), median_gy.astype(np.float32)


def _resize_float(array: np.ndarray, width: int, height: int) -> np.ndarray:
    if array.shape[1] == width and array.shape[0] == height:
        return array.astype(np.float32, copy=True)
    interpolation = cv2.INTER_AREA if width < array.shape[1] else cv2.INTER_LINEAR
    return cv2.resize(array.astype(np.float32), (width, height), interpolation=interpolation)


class DiffDetector(Detector):
    """Estimate a repeated watermark from several images (gradient median)."""

    name = "diff"
    supports_residual_check = False

    def __init__(
        self,
        folder: Optional[str] = None,
        image_paths: Sequence[str] = (),
        recursive: bool = False,
        max_images: int = 24,
        min_images: int = 3,
        max_side: int = 1600,
        mask_threshold: float = 0.06,
        dilate_px: int = 2,
        gradient_floor: float = 0.02,
        background_percentile: float = 50.0,
        max_alpha: float = 0.95,
    ) -> None:
        if min_images < 2:
            raise ValueError("min_images must be at least 2")
        self.folder = folder
        self.image_paths = [str(p) for p in image_paths]
        self.recursive = bool(recursive)
        self.max_images = max(2, int(max_images))
        self.min_images = max(2, int(min_images))
        self.max_side = max(64, int(max_side))
        self.mask_threshold = float(mask_threshold)
        self.dilate_px = max(0, int(dilate_px))
        self.gradient_floor = max(0.0, float(gradient_floor))
        # Watermark is the sparse foreground: the 50th percentile is background.
        self.background_percentile = float(np.clip(background_percentile, 0.0, 90.0))
        self.max_alpha = float(np.clip(max_alpha, 0.05, 0.98))
        self._cache: Dict[Tuple[int, int], DiffEstimate] = {}

    def _resolve_paths(self, context: Optional[DetectionContext]) -> List[Path]:
        raw: Sequence[Any]
        if self.folder:
            raw = find_images(self.folder, recursive=self.recursive)
        elif self.image_paths:
            raw = self.image_paths
        elif context is not None and context.image_paths:
            raw = list(context.image_paths)
        elif context is not None and context.image_path:
            raw = [context.image_path]
        else:
            raise DetectionError(
                "The diff detector needs several images that share a watermark. "
                "Use --diff-dir with a single image, or run --batch on a folder."
            )
        paths = [Path(p) for p in raw]
        paths = [p for p in paths if p.exists()]
        if len(paths) > self.max_images:
            indices = np.unique(np.linspace(0, len(paths) - 1, self.max_images).round().astype(int))
            paths = [paths[int(i)] for i in indices]
        return paths

    def estimate(self, paths: Sequence[Path], target_shape: Tuple[int, int]) -> DiffEstimate:
        """Estimate mask, alpha and watermark for images of ``target_shape``."""
        target_h, target_w = target_shape
        key = (target_h, target_w)
        if key in self._cache:
            return self._cache[key]
        if len(paths) < self.min_images:
            raise DetectionError(
                f"The diff detector needs at least {self.min_images} images of the same size, "
                f"found {len(paths)}. Use --detector manual or another detector instead."
            )

        scale = min(1.0, self.max_side / float(max(target_h, target_w)))
        est_w, est_h = max(1, int(round(target_w * scale))), max(1, int(round(target_h * scale)))
        images: List[np.ndarray] = []
        skipped: List[str] = []
        for path in paths:
            try:
                loaded = load_image(path)
            except Exception as exc:
                skipped.append(f"{path.name}: {exc}")
                continue
            if loaded.rgb.shape[:2] != (target_h, target_w):
                skipped.append(f"{path.name}: size {loaded.width}x{loaded.height}")
                continue
            if (est_h, est_w) != (target_h, target_w):
                resized = cv2.resize(loaded.rgb, (est_w, est_h), interpolation=cv2.INTER_AREA)
            else:
                resized = loaded.rgb
            images.append(np.ascontiguousarray(resized, dtype=np.uint8))
        if len(images) < self.min_images:
            raise DetectionError(
                f"The diff detector needs at least {self.min_images} same-size images, "
                f"only {len(images)} could be used. Skipped: {'; '.join(skipped[:5])}"
            )
        if skipped:
            logger.warning("Diff detector skipped %d image(s): %s", len(skipped), "; ".join(skipped[:5]))

        gx, gy = _median_gradients(images, gradient_floor=self.gradient_floor)
        reference = images[0].astype(np.float32) / 255.0

        # Integrate the median gradient per channel into the watermark imprint.
        delta = np.zeros((est_h, est_w, 3), dtype=np.float32)
        for channel in range(3):
            divergence = _adjoint_divergence(gx[..., channel], gy[..., channel])
            solved = _dct_poisson(divergence)
            offset = float(np.percentile(solved, self.background_percentile))
            delta[..., channel] = np.maximum(solved - offset, 0.0)

        # The channel with the strongest imprint defines the watermark peak.
        strengths = [float(np.percentile(delta[..., c], 99.5)) for c in range(3)]
        peak_channel = int(np.argmax(strengths))
        degree = delta[..., peak_channel].copy()
        if float(np.percentile(degree, 99.9)) < 0.004:
            raise DetectionError(
                "No common watermark pattern was found in the image gradients. "
                "Check that the images really share the same watermark and size."
            )

        ref_peak = reference[..., peak_channel]
        alpha = degree / np.maximum(1.0 - ref_peak + degree, 1e-4)
        alpha = np.clip(alpha, 0.0, self.max_alpha).astype(np.float32)

        watermark = np.ones((est_h, est_w, 3), dtype=np.float32)
        safe_alpha = np.maximum(alpha, 1e-3)
        for channel in range(3):
            if channel == peak_channel:
                continue
            background = reference[..., channel] - delta[..., channel]
            estimate = background + delta[..., channel] / safe_alpha
            watermark[..., channel] = np.clip(estimate, 0.0, 1.0)
        watermark[..., peak_channel] = 1.0

        mask_small = alpha >= self.mask_threshold
        if self.dilate_px > 0 and mask_small.any():
            mask_small = dilate_mask(mask_small, self.dilate_px)

        if (est_h, est_w) != (target_h, target_w):
            alpha_full = _resize_float(alpha, target_w, target_h)
            watermark_full = np.stack(
                [_resize_float(watermark[..., c], target_w, target_h) for c in range(3)], axis=-1
            )
            mask_full = cv2.resize(mask_small.astype(np.uint8) * 255, (target_w, target_h), interpolation=cv2.INTER_NEAREST) > 0
        else:
            alpha_full, watermark_full, mask_full = alpha, watermark, mask_small

        estimate = DiffEstimate(
            mask=mask_full,
            alpha=np.clip(alpha_full, 0.0, self.max_alpha).astype(np.float32),
            watermark=np.clip(watermark_full, 0.0, 1.0).astype(np.float32),
            details={
                "images_used": len(images),
                "images_skipped": len(skipped),
                "estimation_size": [est_w, est_h],
                "peak_channel": peak_channel,
                "delta_peak_percentile": strengths[peak_channel],
                "gradient_floor": self.gradient_floor,
                "background_percentile": self.background_percentile,
                "mask_threshold": self.mask_threshold,
                "dilate_px": self.dilate_px,
            },
        )
        self._cache[key] = estimate
        return estimate

    def detect(self, image_rgb: np.ndarray, context: Optional[DetectionContext] = None) -> DetectionResult:
        if image_rgb.ndim != 3 or image_rgb.shape[2] != 3:
            raise DetectionError("DiffDetector needs an RGB image.")
        height, width = image_rgb.shape[:2]
        paths = self._resolve_paths(context)
        estimate = self.estimate(paths, (height, width))
        return DetectionResult(
            mask=estimate.mask.copy(),
            source="auto",
            alpha=estimate.alpha.copy(),
            watermark=estimate.watermark.copy(),
            details=dict(estimate.details),
        )
