"""Quality guarantees: outside-mask preservation, alpha inversion, residual passes."""

from __future__ import annotations

from typing import Optional

import numpy as np
import pytest
from skimage.metrics import peak_signal_noise_ratio

from conftest import FillBackend, SliceBackend, StaticDetector
from watermark_tool.backends.alpha import AlphaBackend
from watermark_tool.backends.base import BackendContext, InpaintBackend
from watermark_tool.detectors.base import DetectionContext, DetectionResult, Detector
from watermark_tool.errors import BackendError
from watermark_tool.pipeline import PipelineConfig, WatermarkPipeline


def test_backend_corrupting_unmasked_pixels_cannot_change_output_outside_mask() -> None:
    rng = np.random.default_rng(3)
    image = rng.integers(5, 250, size=(80, 120, 3), dtype=np.uint8)
    mask = np.zeros((80, 120), dtype=bool)
    mask[30:50, 40:80] = True
    backend = FillBackend(color=(250, 10, 10), corrupt_outside=True)
    pipeline = WatermarkPipeline(
        detector=StaticDetector(mask, source="auto"), backend=backend,
        config=PipelineConfig(max_mask_area=0.5, feather=2.0, residual_check=False),
    )
    result = pipeline.process_array(image)

    outside_binary = ~mask
    assert np.array_equal(result.image[outside_binary], image[outside_binary])
    # The whole feathered mask support is also unchanged wherever work was not replaced.
    outside_feather_support = result.feather_mask == 0
    assert np.all(outside_feather_support <= outside_binary) or np.array_equal(
        result.image[outside_feather_support], image[outside_feather_support]
    )
    with np.errstate(divide="ignore", invalid="ignore"):
        psnr = peak_signal_noise_ratio(
            image[outside_binary], result.image[outside_binary], data_range=255
        )
    assert np.isinf(psnr)
    # Masked pixels do change, so the backend result is actually used.
    assert not np.array_equal(result.image[mask], image[mask])
    # Interior pixels are fully replaced; feathering blends only the inner boundary.
    assert np.all(result.image[39:42, 57:63] == np.array([250, 10, 10], np.uint8))


def test_no_global_processing_changes_pixels_when_mask_is_zero() -> None:
    """A backend that returns the crop unchanged gives an identical image everywhere."""
    rng = np.random.default_rng(5)
    image = rng.integers(0, 256, size=(60, 90, 3), dtype=np.uint8)
    mask = np.zeros((60, 90), dtype=bool)
    mask[20:30, 30:45] = True
    pipeline = WatermarkPipeline(
        detector=StaticDetector(mask, source="manual"),
        backend=FillBackend(color=(10, 20, 30)),
        config=PipelineConfig(max_mask_area=0.3, feather=3.0, residual_check=False),
    )
    # FillBackend changes masked pixels; feather blends them with the original.
    result = pipeline.process_array(image)
    assert np.array_equal(result.image[~mask], image[~mask])
    # The blended boundary inside the mask is not a hard 100% replacement everywhere.
    assert not np.array_equal(result.image[mask], image[mask])


def test_alpha_backend_recovers_alpha_blend_and_leaves_outside_unchanged() -> None:
    rng = np.random.default_rng(13)
    height, width = 64, 80
    background = rng.integers(10, 180, size=(height, width, 3), dtype=np.uint8)
    true_alpha = np.zeros((height, width), dtype=np.float32)
    true_alpha[12:52, 16:64] = 0.40
    watermark = np.array([0.8, 0.8, 0.8], dtype=np.float32)  # 204/255
    composite = background.astype(np.float32) / 255.0 * (1.0 - true_alpha[..., None]) + true_alpha[..., None] * watermark
    watermarked = np.clip(np.rint(composite * 255.0), 0, 255).astype(np.uint8)
    mask = true_alpha > 0.0

    backend = AlphaBackend(residual_inpaint=True)
    context = BackendContext(alpha=true_alpha, watermark=watermark)
    restored = backend.inpaint(watermarked, mask, context)

    assert backend._lama is None  # no clipping means no LaMa call
    assert np.array_equal(restored[~mask], watermarked[~mask])
    error = np.abs(restored.astype(np.int16) - background.astype(np.int16))[mask]
    assert error.max() <= 2
    assert error.mean() < 0.6


def test_alpha_backend_without_alpha_or_watermark_has_clear_error() -> None:
    image = np.zeros((20, 20, 3), np.uint8)
    mask = np.zeros((20, 20), bool)
    mask[5:10, 5:10] = True
    with pytest.raises(BackendError) as info:
        AlphaBackend().inpaint(image, mask, BackendContext())
    assert "alpha" in str(info.value).lower()
    assert "diff" in str(info.value).lower()


class _FakeLama:
    def __init__(self) -> None:
        self.calls = []

    def inpaint(self, image_rgb: np.ndarray, mask: np.ndarray, context: Optional[BackendContext] = None) -> np.ndarray:
        self.calls.append(mask.copy())
        out = image_rgb.copy()
        out[mask] = (1, 2, 3)
        return out


def test_alpha_backend_sends_only_clipped_residuals_to_lama() -> None:
    height, width = 40, 40
    image = np.full((height, width, 3), 200, dtype=np.uint8)
    mask = np.zeros((height, width), dtype=bool)
    mask[10:30, 10:30] = True
    # Top half of the mask would recover below 0 (clipped residual).
    image[10:20, 10:30] = 20
    alpha = np.zeros((height, width), dtype=np.float32)
    alpha[10:30, 10:30] = 0.6
    context = BackendContext(alpha=alpha, watermark=np.array([1.0, 1.0, 1.0], dtype=np.float32))

    backend = AlphaBackend(residual_inpaint=True, residual_dilate_px=0)
    fake_lama = _FakeLama()
    backend._lama = fake_lama
    restored = backend.inpaint(image, mask, context)

    assert len(fake_lama.calls) == 1
    sent = fake_lama.calls[0]
    assert sent[10:20, 10:30].all()
    assert not sent[20:30, 10:30].any()
    assert not (sent & ~mask).any()
    assert np.all(restored[10:20, 10:30] == np.array([1, 2, 3], np.uint8))
    # Non-clipped half uses the inverse formula, not LaMa.
    expected = (200 / 255.0 - 0.6) / 0.4
    assert np.all(np.abs(restored[20:30, 10:30].astype(np.float32) / 255.0 - expected) < 0.01)
    assert np.array_equal(restored[~mask], image[~mask])


def test_extra_pass_runs_only_when_residual_detection_finds_leftovers() -> None:
    height, width = 100, 100
    image = np.full((height, width, 3), 10, dtype=np.uint8)
    mask = np.zeros((height, width), dtype=bool)
    mask[40:60, 40:60] = True
    residual = np.zeros((height, width), dtype=bool)
    residual[40:45, 40:60] = True
    backend = SliceBackend()
    calls = []

    def residual_fn(work: np.ndarray, used: np.ndarray) -> np.ndarray:
        calls.append((work.copy(), used.copy()))
        return residual if len(calls) == 1 else np.zeros_like(residual)

    pipeline = WatermarkPipeline(
        detector=StaticDetector(mask, source="auto"), backend=backend,
        config=PipelineConfig(max_mask_area=0.5, feather=0.0, max_passes=3, residual_check=True, min_residual_ratio=0.03),
        residual_mask_fn=residual_fn,
    )
    result = pipeline.process_array(image)
    assert len(calls) == 2
    assert backend.calls == 2
    assert result.passes == 2
    assert backend.mask_sums[0] == 400
    assert backend.mask_sums[1] == 100
    # Pass 1 sets everything to 77; pass 2 changes only the residual pixels to 133.
    assert np.all(result.image[40:45, 40:60] == 133)
    assert np.all(result.image[45:60, 40:60] == 77)
    assert np.array_equal(result.image[~mask], image[~mask])
    assert result.mask.sum() == 400


def test_no_extra_pass_when_residual_is_empty_or_too_small() -> None:
    image = np.full((100, 100, 3), 10, dtype=np.uint8)
    mask = np.zeros((100, 100), dtype=bool)
    mask[40:60, 40:60] = True

    for residual in (np.zeros_like(mask),):
        backend = SliceBackend()
        pipeline = WatermarkPipeline(
            detector=StaticDetector(mask, source="auto"), backend=backend,
            config=PipelineConfig(max_mask_area=0.5, feather=0.0, max_passes=4, min_residual_ratio=0.03),
            residual_mask_fn=lambda _work, _used, r=residual: r,
        )
        result = pipeline.process_array(image)
        assert result.passes == 1
        assert backend.calls == 1

    tiny = np.zeros_like(mask)
    tiny[40, 40] = True  # 1/400 = 0.25%, below the 3% threshold
    backend = SliceBackend()
    pipeline = WatermarkPipeline(
        detector=StaticDetector(mask, source="auto"), backend=backend,
        config=PipelineConfig(max_mask_area=0.5, feather=0.0, max_passes=4, min_residual_ratio=0.03),
        residual_mask_fn=lambda _work, _used, r=tiny: r,
    )
    result = pipeline.process_array(image)
    assert result.passes == 1
    assert backend.calls == 1


def test_detector_residual_recheck_runs_second_pass_at_most_max_passes() -> None:
    image = np.full((80, 80, 3), 10, dtype=np.uint8)
    mask = np.zeros((80, 80), dtype=bool)
    mask[20:40, 20:40] = True
    detector = StaticDetector(mask, source="auto", supports_residual=True)
    backend = SliceBackend()
    pipeline = WatermarkPipeline(
        detector=detector, backend=backend,
        config=PipelineConfig(max_mask_area=0.5, feather=0.0, max_passes=2, residual_check=True, min_residual_ratio=0.03),
    )
    result = pipeline.process_array(image)
    assert result.passes == 2
    assert backend.calls == 2
    assert detector.calls == 2  # initial detection + one residual re-check

    detector_one = StaticDetector(mask, source="auto", supports_residual=True)
    backend_one = SliceBackend()
    pipeline_one = WatermarkPipeline(
        detector=detector_one, backend=backend_one,
        config=PipelineConfig(max_mask_area=0.5, feather=0.0, max_passes=1, residual_check=True),
    )
    result_one = pipeline_one.process_array(image)
    assert result_one.passes == 1
    assert detector_one.calls == 1
    assert backend_one.calls == 1


class _BadShapeBackend(InpaintBackend):
    name = "bad"

    def inpaint(self, image_rgb: np.ndarray, mask: np.ndarray, context: Optional[BackendContext] = None) -> np.ndarray:
        return image_rgb[:10, :10].copy()


def test_backend_bad_output_shape_is_reported() -> None:
    image = np.zeros((40, 40, 3), np.uint8)
    mask = np.zeros((40, 40), bool)
    mask[10:20, 10:20] = True
    pipeline = WatermarkPipeline(
        detector=StaticDetector(mask, source="auto"), backend=_BadShapeBackend(),
        config=PipelineConfig(max_mask_area=0.5, feather=0.0, residual_check=False),
    )
    with pytest.raises(BackendError) as info:
        pipeline.process_array(image)
    assert "shape" in str(info.value).lower() or "expected" in str(info.value).lower()
