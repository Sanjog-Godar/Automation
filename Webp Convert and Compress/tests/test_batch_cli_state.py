"""Batch reuse/failure reporting, CLI smoke tests and GUI history state."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import numpy as np
import pytest
from PIL import Image

from conftest import FillBackend
from watermark_tool.cli import main
from watermark_tool.detectors.base import DetectionContext, DetectionResult, Detector
from watermark_tool.gui.state import MaskHistory
from watermark_tool.io.image_io import load_image, load_mask, save_mask
from watermark_tool.pipeline import PipelineConfig, WatermarkPipeline


class CountingDetector(Detector):
    name = "counting"
    supports_residual_check = False

    def __init__(self) -> None:
        self.calls = 0

    def detect(self, image_rgb: np.ndarray, context: Optional[DetectionContext] = None) -> DetectionResult:
        self.calls += 1
        mask = np.zeros(image_rgb.shape[:2], dtype=bool)
        mask[4:14, 4:14] = True
        return DetectionResult(mask=mask, source="auto")


def _write_image(path: Path, height: int, width: int, seed: int = 0) -> np.ndarray:
    path.parent.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    rgb = rng.integers(0, 256, size=(height, width, 3), dtype=np.uint8)
    Image.fromarray(rgb).save(path)
    return rgb


def test_batch_reuse_caches_one_mask_per_size_and_reports_failures(tmp_path: Path) -> None:
    input_dir = tmp_path / "in"
    files = [
        input_dir / "a.png",
        input_dir / "b.png",
        input_dir / "sub" / "c.png",
        input_dir / "small_1.png",
        input_dir / "small_2.png",
    ]
    originals = {}
    for index, path in enumerate(files):
        originals[path] = _write_image(path, 40 if "small" in path.name else 50, 50 if "small" in path.name else 60, seed=index)
    broken = input_dir / "broken.png"
    broken.write_bytes(b"this is not an image")
    paths = files[:3] + [broken] + files[3:]

    detector = CountingDetector()
    backend = FillBackend(color=(250, 10, 10))
    pipeline = WatermarkPipeline(
        detector=detector, backend=backend,
        config=PipelineConfig(max_mask_area=0.5, feather=0.0, residual_check=False),
    )
    events = []
    output_dir = tmp_path / "out"
    report = pipeline.process_batch(
        paths, output_dir=output_dir, relative_to=input_dir, mask_mode="reuse",
        detector=detector, backend=backend, progress_cb=events.append,
    )

    # Three large images share one detection, two small images share another.
    assert detector.calls == 2
    assert report.total == 6
    assert report.succeeded == 5
    assert report.failed == 1
    assert report.failures[0].path == broken
    assert "Could not read image" in report.failures[0].error
    assert report.failure_summary().startswith("broken.png")
    assert [event.status for event in events] == [
        "start", "ok", "start", "ok", "start", "ok",
        "start", "failed", "start", "ok", "start", "ok",
    ]
    assert len(backend.mask_sums) == 5
    assert all(mask_sum == 100 for mask_sum in backend.mask_sums)

    # Relative paths are kept and unmasked pixels match the source files.
    expected_out = {
        "a.png": output_dir / "a_no_watermark.png",
        "b.png": output_dir / "b_no_watermark.png",
        "sub/c.png": output_dir / "sub" / "c_no_watermark.png",
        "small_1.png": output_dir / "small_1_no_watermark.png",
        "small_2.png": output_dir / "small_2_no_watermark.png",
    }
    for relative, target in expected_out.items():
        assert target.exists(), target
        source_path = input_dir / relative
        out = load_image(target).rgb
        src = originals[source_path]
        mask = np.zeros(src.shape[:2], dtype=bool)
        mask[4:14, 4:14] = True
        assert np.array_equal(out[~mask], src[~mask])
        assert np.all(out[mask] == np.array([250, 10, 10], np.uint8))


def test_batch_per_image_calls_detector_for_every_valid_image(tmp_path: Path) -> None:
    files = []
    for index in range(3):
        path = tmp_path / f"{index}.png"
        _write_image(path, 40, 50, seed=index)
        files.append(path)
    detector = CountingDetector()
    backend = FillBackend()
    pipeline = WatermarkPipeline(
        detector=detector, backend=backend,
        config=PipelineConfig(max_mask_area=0.5, feather=0.0, residual_check=False),
    )
    report = pipeline.process_batch(files, mask_mode="per-image", detector=detector, backend=backend)
    assert report.succeeded == 3 and report.failed == 0
    assert detector.calls == 3
    assert backend.calls == 3


def test_batch_manual_mask_provider_reuses_mask_without_running_detector(tmp_path: Path) -> None:
    files = []
    for index in range(3):
        path = tmp_path / f"{index}.png"
        _write_image(path, 30, 40, seed=index)
        files.append(path)
    manual_mask = np.zeros((30, 40), dtype=bool)
    manual_mask[10:20, 10:25] = True
    provider_calls = []

    class NeverDetector(Detector):
        name = "never"

        def detect(self, image_rgb: np.ndarray, context: Optional[DetectionContext] = None) -> DetectionResult:
            self.calls = getattr(self, "calls", 0) + 1
            raise AssertionError("detector must not run when a manual mask is provided")

    def provider(rgb: np.ndarray, path: Path) -> Optional[np.ndarray]:
        provider_calls.append(path.name)
        return manual_mask.copy() if rgb.shape[:2] == manual_mask.shape else None

    detector = NeverDetector()
    backend = FillBackend()
    pipeline = WatermarkPipeline(
        detector=detector, backend=backend,
        config=PipelineConfig(max_mask_area=0.3, feather=0.0, residual_check=False),
    )
    report = pipeline.process_batch(
        files, mask_mode="reuse", mask_provider=provider, detector=detector, backend=backend,
    )
    assert report.succeeded == 3 and report.failed == 0
    assert provider_calls == ["0.png"]  # reused for the same size after the first image
    assert len(backend.mask_sums) == 3 and all(value == 150 for value in backend.mask_sums)
    assert not hasattr(detector, "calls")


def test_mask_history_undo_redo_and_redo_truncation() -> None:
    history = MaskHistory(max_entries=5)
    zero = np.zeros((8, 8), dtype=bool)
    one = zero.copy(); one[1:3, 1:3] = True
    two = one.copy(); two[5:7, 5:7] = True
    three = two.copy(); three[0, 0] = True

    assert not history.can_undo and not history.can_redo
    assert history.undo() is None and history.redo() is None
    history.reset(zero)
    assert history.push(zero) is False
    assert history.push(one) is True
    assert history.push(two) is True
    assert history.can_undo and not history.can_redo
    assert np.array_equal(history.undo(), one)
    assert np.array_equal(history.undo(), zero)
    assert history.undo() is None
    assert history.can_redo
    assert np.array_equal(history.redo(), one)
    # A new push after undo drops the old redo branch.
    assert history.push(three) is True
    assert not history.can_redo
    assert np.array_equal(history.current(), three)
    # A different mask shape resets the stack.
    assert history.push(np.zeros((4, 4), dtype=bool)) is True
    assert not history.can_undo
    assert np.array_equal(history.current(), np.zeros((4, 4), dtype=bool))
    # The stack is bounded.
    bounded = MaskHistory(max_entries=3)
    bounded.reset(zero)
    for index in range(10):
        m = zero.copy(); m[0, 0] = bool(index % 2); m[0, 1] = bool((index // 2) % 2)
        bounded.push(m)
    assert len(bounded._items) <= 3


def _make_cli_case(tmp_path: Path):
    rng = np.random.default_rng(21)
    rgb = rng.integers(0, 256, size=(60, 80, 3), dtype=np.uint8)
    source = tmp_path / "photo.png"
    Image.fromarray(rgb).save(source)
    mask = np.zeros((60, 80), dtype=bool)
    mask[20:32, 30:50] = True
    mask_path = tmp_path / "mask.png"
    save_mask(mask_path, mask)
    return source, rgb, mask, mask_path


def test_cli_single_manual_telea(tmp_path: Path) -> None:
    source, rgb, mask, mask_path = _make_cli_case(tmp_path)
    output = tmp_path / "cleaned.png"
    mask_out = tmp_path / "used_mask.png"
    code = main([
        str(source), "--detector", "manual", "--mask-in", str(mask_path),
        "--backend", "telea", "-o", str(output), "--mask-out", str(mask_out),
    ])
    assert code == 0
    assert output.exists()
    out = load_image(output).rgb
    assert np.array_equal(out[~mask], rgb[~mask])
    assert not np.array_equal(out[mask], rgb[mask])
    assert np.array_equal(load_mask(mask_out), mask)


def test_cli_alpha_without_diff_alpha_map_fails_cleanly(tmp_path: Path) -> None:
    source, _rgb, _mask, mask_path = _make_cli_case(tmp_path)
    output = tmp_path / "no.png"
    code = main([
        str(source), "--detector", "manual", "--mask-in", str(mask_path),
        "--backend", "alpha", "-o", str(output),
    ])
    assert code == 2
    assert not output.exists()


def test_cli_missing_manual_mask_and_invalid_combinations(tmp_path: Path) -> None:
    source, _rgb, _mask, mask_path = _make_cli_case(tmp_path)
    assert main([str(source), "--no-interactive"]) == 2
    assert main([str(source), "--detector", "text", "--mask-in", str(mask_path)]) == 2
    assert main([str(source), "--detector", "text", "--mask-in", str(mask_path), "--backend", "telea"]) == 2

    # argparse rejects removed fake backends before any work starts.
    with pytest.raises(SystemExit) as info:
        main([str(source), "--detector", "manual", "-m", str(mask_path), "--backend", "ai"])
    assert info.value.code == 2


def test_legacy_wrapper_rejects_removed_fake_algorithms() -> None:
    from watermark_tool.pipeline import LegacyWatermarkRemover

    with pytest.raises(ValueError, match="fake"):
        LegacyWatermarkRemover("ai")
    with pytest.raises(ValueError, match="fake"):
        LegacyWatermarkRemover("mixed")
    remover = LegacyWatermarkRemover("telea")
    assert remover.pipeline.backend.name == "telea"
