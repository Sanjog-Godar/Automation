"""Mask-area cap, manual fallback and tile planning tests."""

from __future__ import annotations

import numpy as np
import pytest

from conftest import FillBackend, StaticDetector
from watermark_tool.errors import MaskCapExceeded
from watermark_tool.masking import feather_mask, tile_boxes
from watermark_tool.pipeline import PipelineConfig, WatermarkPipeline


def make_image(height: int = 100, width: int = 100) -> np.ndarray:
    rng = np.random.default_rng(7)
    return rng.integers(20, 220, size=(height, width, 3), dtype=np.uint8)


def test_auto_mask_over_30_percent_is_rejected_before_backend_runs() -> None:
    image = make_image()
    mask = np.zeros((100, 100), dtype=bool)
    mask[:, :40] = True  # 40% of the image
    backend = FillBackend()
    pipeline = WatermarkPipeline(
        detector=StaticDetector(mask, source="auto"), backend=backend,
        config=PipelineConfig(max_mask_area=0.30, feather=0.0),
    )
    with pytest.raises(MaskCapExceeded) as info:
        pipeline.process_array(image)
    assert info.value.fraction == pytest.approx(0.40)
    assert info.value.limit == pytest.approx(0.30)
    assert backend.calls == 0


def test_over_cap_auto_mask_falls_back_to_manual_mask() -> None:
    image = make_image()
    automatic = np.zeros((100, 100), dtype=bool)
    automatic[:, :40] = True
    manual = np.zeros((100, 100), dtype=bool)
    manual[45:55, 45:55] = True
    backend = FillBackend()
    pipeline = WatermarkPipeline(
        detector=StaticDetector(automatic, source="auto"), backend=backend,
        config=PipelineConfig(max_mask_area=0.30, feather=0.0, residual_check=False),
    )
    fallback_calls = []

    def fallback(rgb: np.ndarray, exc: MaskCapExceeded) -> np.ndarray:
        fallback_calls.append((rgb.shape, exc.fraction))
        return manual

    result = pipeline.process_array(image, fallback_mask_provider=fallback)
    assert len(fallback_calls) == 1
    assert fallback_calls[0][0] == image.shape
    assert fallback_calls[0][1] == pytest.approx(0.40)
    assert np.array_equal(result.mask, manual)
    assert result.auto_mask_fraction == pytest.approx(0.40)
    assert result.detection.source == "manual"
    assert result.detection.details["fallback"] is True
    assert result.mask_fraction == pytest.approx(0.01)
    assert backend.calls == 1
    # The fallback mask was used: output changed inside it and nowhere else.
    assert np.array_equal(result.image[manual], np.tile(np.array([250, 10, 10], np.uint8), (100, 1)))
    assert np.array_equal(result.image[~manual], image[~manual])


def test_over_cap_raises_when_fallback_returns_none() -> None:
    image = make_image()
    automatic = np.zeros((100, 100), dtype=bool)
    automatic[:, :50] = True
    pipeline = WatermarkPipeline(
        detector=StaticDetector(automatic, source="auto"), backend=FillBackend(),
        config=PipelineConfig(max_mask_area=0.30),
    )
    with pytest.raises(MaskCapExceeded):
        pipeline.process_array(image, fallback_mask_provider=lambda _rgb, _exc: None)


def test_detect_only_applies_cap_to_auto_but_not_manual() -> None:
    image = make_image()
    big = np.zeros((100, 100), dtype=bool)
    big[:, :60] = True
    auto_pipeline = WatermarkPipeline(
        detector=StaticDetector(big, source="auto"), backend=FillBackend(),
        config=PipelineConfig(max_mask_area=0.30),
    )
    with pytest.raises(MaskCapExceeded):
        auto_pipeline.detect_only(image)
    manual_pipeline = WatermarkPipeline(
        detector=StaticDetector(big, source="manual"), backend=FillBackend(),
        config=PipelineConfig(max_mask_area=0.30),
    )
    result = manual_pipeline.detect_only(image)
    assert result.source == "manual"
    assert result.mask.mean() == pytest.approx(0.60)


def test_explicit_manual_mask_is_not_limited_by_auto_cap() -> None:
    image = make_image()
    manual = np.zeros((100, 100), dtype=bool)
    manual[:, :90] = True  # 90% is allowed for a manual mask
    backend = FillBackend()
    pipeline = WatermarkPipeline(
        detector=StaticDetector(manual, source="manual"), backend=backend,
        config=PipelineConfig(max_mask_area=0.30, feather=0.0, residual_check=False),
    )
    result = pipeline.process_array(image)
    assert result.passes == 1
    assert result.auto_mask_fraction is None
    assert result.mask_fraction == pytest.approx(0.90)
    assert backend.calls == 1
    assert np.array_equal(result.image[~manual], image[~manual])


def test_tiles_cover_all_components_with_padding() -> None:
    mask = np.zeros((300, 300), dtype=bool)
    mask[20:30, 20:30] = True
    mask[250:260, 250:260] = True
    tiles = tile_boxes(mask, max_tile=128, padding=10, overlap=8)
    assert len(tiles) == 2
    for (x0, y0, x1, y1) in ((10, 10, 40, 40), (240, 240, 270, 270)):
        covering = [tile for tile in tiles if tile.x0 <= x0 + 10 < tile.x1 and tile.y0 <= y0 + 10 < tile.y1]
        assert len(covering) == 1
        tile = covering[0]
        assert tile.width <= 128 and tile.height <= 128
        # Crop includes 10 px of context padding around each small component.
        assert (tile.x0, tile.y0, tile.x1, tile.y1) == (x0, y0, x1, y1)


def test_large_component_splits_into_overlapping_bounded_tiles() -> None:
    mask = np.zeros((200, 600), dtype=bool)
    mask[80:120, 50:550] = True
    tiles = tile_boxes(mask, max_tile=160, padding=20, overlap=24)
    assert len(tiles) > 1
    assert all(tile.width <= 160 and tile.height <= 160 for tile in tiles)
    covered = np.zeros_like(mask)
    for tile in tiles:
        covered[tile.slices()] |= mask[tile.slices()]
    assert np.array_equal(covered, mask)
    xs = sorted((tile.x0, tile.x1) for tile in tiles)
    # Neighbouring windows overlap; they are not just adjacent.
    assert any(xs[i + 1][0] < xs[i][1] for i in range(len(xs) - 1))


def test_tiled_pipeline_uses_multiple_tiles_and_preserves_unmasked_pixels() -> None:
    rng = np.random.default_rng(11)
    image = rng.integers(10, 240, size=(200, 600, 3), dtype=np.uint8)
    mask = np.zeros((200, 600), dtype=bool)
    mask[80:120, 50:550] = True
    backend = FillBackend()
    pipeline = WatermarkPipeline(
        detector=StaticDetector(mask, source="auto"), backend=backend,
        config=PipelineConfig(
            max_mask_area=0.5, feather=0.0, residual_check=False,
            tile_size=160, tile_padding=20, tile_overlap=24,
        ),
    )
    result = pipeline.process_array(image)
    assert result.passes == 1
    assert result.tiles > 1
    assert backend.calls == len(backend.tile_shapes) == result.tiles
    assert np.array_equal(result.image[~mask], image[~mask])
    assert np.array_equal(result.image[mask], np.tile(np.array([250, 10, 10], np.uint8), (mask.sum(), 1)))


def test_feather_mask_is_bounded_and_zero_outside_support() -> None:
    mask = np.zeros((50, 50), dtype=bool)
    mask[20:30, 20:30] = True
    feathered = feather_mask(mask, 2.0)
    assert feathered.min() >= 0.0 and feathered.max() <= 1.0 + 1e-6
    assert np.all(feathered[:12, :] == 0.0)
    assert np.all(feathered[40:, :] == 0.0)
    assert feathered[25, 25] == pytest.approx(1.0, abs=0.05)
    hard = feather_mask(mask, 0.0)
    assert hard.dtype == np.float32
    assert np.array_equal(hard > 0.5, mask)
