"""Detector tests: text polygons, manual masks, Florence parsing, diff estimation."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from watermark_tool.detectors.base import boxes_mask, polygon_mask
from watermark_tool.detectors.diff import DiffDetector
from watermark_tool.detectors.florence import (
    TASK_PROMPT,
    FlorenceDetector,
    extract_boxes_and_polygons,
)
from watermark_tool.detectors.manual import ManualDetector
from watermark_tool.detectors.text import TextDetector, parse_paddle_result
from watermark_tool.errors import DetectionError
from watermark_tool.masking import dilate_mask, mask_iou


class _FakeOcrEngine:
    def run(self, image_rgb: np.ndarray):
        return [
            (np.array([[5, 5], [30, 5], [30, 20], [5, 20]], dtype=np.float32), 0.95, "BASE"),
            (np.array([[40, 30], [70, 30], [70, 50], [40, 50]], dtype=np.float32), 0.80, "WATER"),
            (np.array([[0, 0], [3, 0], [3, 3], [0, 3]], dtype=np.float32), 0.10, "noise"),
        ]


class _FakeDictEngine:
    def detect(self, image_rgb: np.ndarray):
        return {
            "polys": [np.array([[10, 10], [25, 10], [25, 22], [10, 22]], dtype=np.float32)],
            "scores": [0.9],
            "texts": ["BASE"],
        }


def test_text_detector_builds_dilated_polygon_masks_and_filters_confidence() -> None:
    image = np.zeros((64, 96, 3), dtype=np.uint8)
    detector = TextDetector(engine=_FakeOcrEngine(), min_confidence=0.5, dilate_px=2)
    result = detector.detect(image)
    assert result.labels == ["BASE", "WATER"]
    assert result.details["raw_count"] == 3
    assert result.details["kept_count"] == 2
    expected = polygon_mask(
        (64, 96),
        [
            np.array([[5, 5], [30, 5], [30, 20], [5, 20]]),
            np.array([[40, 30], [70, 30], [70, 50], [40, 50]]),
        ],
    )
    expected = dilate_mask(expected, 2)
    assert np.array_equal(result.mask, expected)
    assert result.mask[10, 10]
    assert result.mask[40, 55]
    assert not result.mask[1, 1]  # low-confidence polygon was dropped
    assert not result.mask[60, 90]


def test_text_detector_keywords_and_accepts_dict_output() -> None:
    image = np.zeros((40, 60, 3), dtype=np.uint8)
    filtered = TextDetector(engine=_FakeOcrEngine(), min_confidence=0.5, keywords=["base"], dilate_px=0).detect(image)
    assert filtered.labels == ["BASE"]
    assert filtered.mask[10, 10]
    assert not filtered.mask[35, 50]

    mapped = TextDetector(engine=_FakeDictEngine(), min_confidence=0.5, dilate_px=0).detect(image)
    assert mapped.labels == ["BASE"]
    assert mapped.mask[15, 15]
    assert not mapped.mask[30, 30]


def test_text_detector_unknown_engine_has_clear_error() -> None:
    with pytest.raises(DetectionError) as info:
        TextDetector(engine="bogus").detect(np.zeros((20, 20, 3), np.uint8))
    assert "paddleocr" in str(info.value).lower()


def test_parse_paddle_result_handles_v2_nested_list_and_v3_mapping() -> None:
    box = [[1, 2], [11, 2], [11, 8], [1, 8]]
    v2 = [[[box, ("BASE", 0.9)], [box, ("TWO", 0.4)]]]
    entries = parse_paddle_result(v2)
    assert len(entries) == 2
    assert entries[0][2] == "BASE" and entries[0][1] == pytest.approx(0.9)
    assert entries[1][2] == "TWO"

    v3 = [{
        "rec_polys": [np.asarray(box, dtype=np.float32)],
        "rec_texts": ["BASE"],
        "rec_scores": [0.8],
    }]
    entries = parse_paddle_result(v3)
    assert len(entries) == 1
    assert entries[0][2] == "BASE" and entries[0][1] == pytest.approx(0.8)

    assert parse_paddle_result(None) == []
    assert parse_paddle_result([None, []]) == []


def test_manual_detector_explicit_mask_file_and_missing_mask(tmp_path: Path) -> None:
    image = np.zeros((30, 40, 3), np.uint8)
    mask = np.zeros((30, 40), dtype=bool)
    mask[10:20, 10:25] = True
    result = ManualDetector(mask=mask).detect(image)
    assert result.source == "manual"
    assert np.array_equal(result.mask, mask)

    path = tmp_path / "mask.png"
    Image.fromarray(mask.astype(np.uint8) * 255).save(path)
    from_file = ManualDetector(mask_path=str(path)).detect(image)
    assert from_file.source == "manual" and np.array_equal(from_file.mask, mask)

    with pytest.raises(DetectionError) as info:
        ManualDetector().detect(image)
    assert "mask" in str(info.value).lower()
    with pytest.raises(DetectionError):
        ManualDetector(mask=np.zeros((10, 10), bool)).detect(image)


def test_manual_detector_rejects_wrong_size_mask_file(tmp_path: Path) -> None:
    path = tmp_path / "small.png"
    Image.fromarray(np.zeros((10, 10), np.uint8)).save(path)
    with pytest.raises(Exception):
        ManualDetector(mask_path=str(path)).detect(np.zeros((30, 40, 3), np.uint8))


def test_florence_result_extraction_and_mask_generation_with_fake_model() -> None:
    parsed = {
        TASK_PROMPT: {
            "bboxes": [[10, 10, 40, 30], [50, 60, 70, 80]],
            "bbox_labels": ["watermark", "watermark"],
            "polygons": [[[50, 50], [70, 50], [70, 65], [50, 65]]],
            "polygon_labels": ["text overlay"],
        }
    }
    boxes, polygons, labels = extract_boxes_and_polygons(parsed)
    assert len(boxes) == 2 and len(polygons) == 1
    assert labels == ["text overlay", "watermark", "watermark"]
    assert extract_boxes_and_polygons({}) == ([], [], [])
    assert extract_boxes_and_polygons(None) == ([], [], [])

    calls = []

    class FakeFlorence(FlorenceDetector):
        def _load_model(self) -> None:
            self._loaded = True

        def _run_prompt(self, image, prompt):
            calls.append(prompt)
            return parsed

    image = np.zeros((96, 100, 3), np.uint8)
    detector = FakeFlorence(prompts=("watermark", "text overlay"), dilate_px=2)
    result = detector.detect(image)
    assert calls == ["watermark", "text overlay"]
    assert result.details["boxes"] == 4
    assert result.details["polygons"] == 2
    assert result.details["sam_refined"] is False
    assert result.mask[20, 20]           # first box
    assert result.mask[70, 60]           # second box
    assert result.mask[55, 60]           # polygon
    assert not result.mask[4, 4]         # outside the 2 px dilation
    assert not result.mask[90, 90]


def test_polygon_and_box_mask_helpers() -> None:
    mask = boxes_mask((20, 20), [[2, 3, 6, 8], [15, 15, 12, 12]])
    assert mask[5, 4] and not mask[9, 4]
    assert mask[13, 13]
    poly = polygon_mask((20, 20), [np.array([[2, 2], [10, 2], [10, 10], [2, 10]])])
    assert poly[5, 5]
    assert not poly[12, 12]


def test_diff_detector_estimates_mask_alpha_and_watermark(diff_folder) -> None:
    folder, _clean_path, first = diff_folder
    detector = DiffDetector(folder=str(folder), max_images=16, dilate_px=1)
    result = detector.detect(first.watermarked)
    height, width = first.watermarked.shape[:2]
    assert result.mask.shape == (height, width)
    assert result.alpha is not None and result.alpha.shape == (height, width)
    assert result.watermark is not None and result.watermark.shape == (height, width, 3)
    assert 0.0 <= float(result.alpha.min()) and float(result.alpha.max()) <= 0.95 + 1e-6
    assert 0.0 <= float(result.watermark.min()) and float(result.watermark.max()) <= 1.0 + 1e-6
    coverage = float(result.mask.mean())
    assert 0.02 < coverage < 0.30
    assert result.details["images_used"] >= 16
    # The estimated alpha must line up with the true alpha map.
    true_alpha = first.alpha
    iou = mask_iou(result.mask, true_alpha > 0.05)
    assert iou > 0.30
    core = true_alpha > 0.30
    assert 0.10 < float(result.alpha[core].mean()) < 0.60
    correlation = float(np.corrcoef(result.alpha.ravel(), true_alpha.ravel())[0, 1])
    assert correlation > 0.5
    # The peak channel of the estimated watermark is the white overlay colour (1.0).
    assert float(result.watermark[result.mask].mean(axis=0).max()) > 0.9
    # Detection is cached per image size.
    again = detector.detect(first.watermarked)
    assert np.array_equal(again.mask, result.mask)
    assert np.array_equal(again.alpha, result.alpha)


def test_diff_detector_needs_enough_same_size_images(tmp_path: Path, sample) -> None:
    folder = tmp_path / "few"
    folder.mkdir()
    for index in range(2):
        Image.fromarray(sample.watermarked).save(folder / f"{index}.png")
    detector = DiffDetector(folder=str(folder), min_images=3)
    with pytest.raises(DetectionError) as info:
        detector.detect(sample.watermarked)
    assert "at least 3" in str(info.value)

    with pytest.raises(DetectionError) as info:
        DiffDetector().detect(sample.watermarked)
    assert "diff" in str(info.value).lower()
