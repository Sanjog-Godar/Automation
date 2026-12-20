"""Synthetic benchmark: semi-transparent rotated "BASE" text over textured scenes.

This writes demo images and metrics to samples/benchmark/ and
docs/watermark_remover/benchmark_results.json. It needs the [lama] and [test]
extras (real LaMa runs for the alpha residuals and for the LaMa backend).

Run: python scripts/benchmark_synthetic.py
"""

from __future__ import annotations

import json
import logging
import platform
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict

import cv2
import numpy as np
import torch
from PIL import Image, ImageDraw, ImageFont
from skimage.metrics import peak_signal_noise_ratio, structural_similarity

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from watermark_tool.backends import AlphaBackend, LamaBackend, TeleaBackend
from watermark_tool.detectors.diff import DiffDetector
from watermark_tool.io.image_io import save_mask
from watermark_tool.masking import mask_iou
from watermark_tool.pipeline import PipelineConfig, WatermarkPipeline
from watermark_tool.synthetic import make_synthetic_sample

FRAME_COUNT = 24
HEIGHT, WIDTH = 600, 960
OPACITY = 0.35
SEED = 10
OUT_DIR = ROOT / "samples" / "benchmark"
RESULTS_JSON = ROOT / "docs" / "watermark_remover" / "benchmark_results.json"


def psnr(reference: np.ndarray, candidate: np.ndarray) -> float:
    return float(peak_signal_noise_ratio(reference, candidate, data_range=255))


def ssim(reference: np.ndarray, candidate: np.ndarray) -> float:
    return float(structural_similarity(reference, candidate, channel_axis=2, data_range=255))


def metrics(clean: np.ndarray, before: np.ndarray, after: np.ndarray) -> Dict[str, float]:
    changed_outside = int(np.any(after != before, axis=2).sum())
    return {
        "psnr_db": round(psnr(clean, after), 3),
        "ssim": round(ssim(clean, after), 5),
        "mean_abs_error_masked": round(
            float(np.abs(after.astype(np.float32) - clean.astype(np.float32)).mean()), 3
        ),
        "changed_pixels_before_vs_after": changed_outside,
    }


def mask_overlay(image: np.ndarray, mask: np.ndarray) -> np.ndarray:
    out = image.astype(np.float32)
    tint = np.array([255, 64, 64], dtype=np.float32)[None, None, :]
    m = (mask.astype(np.float32) * 0.45)[..., None]
    return np.clip(out * (1.0 - m) + tint * m, 0, 255).astype(np.uint8)


def load_font(size: int) -> ImageFont.ImageFont:
    for candidate in (
        "C:/Windows/Fonts/arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ):
        try:
            return ImageFont.truetype(candidate, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def labelled(image: np.ndarray, text: str, font: ImageFont.ImageFont) -> Image.Image:
    panel = Image.fromarray(image)
    bar = Image.new("RGB", (panel.width, 36), (30, 42, 54))
    ImageDraw.Draw(bar).text((10, 7), text, font=font, fill=(255, 255, 255))
    result = Image.new("RGB", (panel.width, panel.height + bar.height))
    result.paste(bar, (0, 0))
    result.paste(panel, (0, bar.height))
    return result


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    RESULTS_JSON.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()

    samples = [
        make_synthetic_sample(height=HEIGHT, width=WIDTH, seed=SEED + index, opacity=OPACITY)
        for index in range(FRAME_COUNT)
    ]
    target = samples[0]
    clean = target.clean
    watermarked = target.watermarked
    true_alpha = target.alpha
    true_mask = true_alpha > 0.05

    with tempfile.TemporaryDirectory(prefix="wm_bench_frames_") as temp_dir:
        frame_dir = Path(temp_dir)
        for index, sample in enumerate(samples):
            Image.fromarray(sample.watermarked).save(frame_dir / f"frame_{index:02d}.png")

        detector = DiffDetector(folder=str(frame_dir), max_images=FRAME_COUNT, dilate_px=1)
        t0 = time.time()
        detection = detector.detect(watermarked)
        detect_seconds = time.time() - t0

        mask = detection.mask
        config_single = PipelineConfig(
            max_mask_area=0.30, feather=2.0, max_passes=1, residual_check=False,
        )

        # 1) Telea fallback with the same estimated mask (scratches-only baseline).
        telea_backend = TeleaBackend(radius=3)
        telea_pipeline = WatermarkPipeline(detector=detector, backend=telea_backend, config=config_single)
        t0 = time.time()
        telea_result = telea_pipeline.process_array(
            watermarked, detection=detection, detector=detector, backend=telea_backend
        )
        telea_seconds = time.time() - t0

        # 2) Alpha backend: inverse blend + LaMa only on clipped residual pixels.
        alpha_backend = AlphaBackend(device="cpu")
        alpha_pipeline = WatermarkPipeline(detector=detector, backend=alpha_backend, config=config_single)
        t0 = time.time()
        alpha_result = alpha_pipeline.process_array(
            watermarked, detection=detection, detector=detector, backend=alpha_backend
        )
        alpha_seconds = time.time() - t0

        # 3) LaMa backend on the estimated mask (tiled around mask components).
        lama_backend = LamaBackend(device="cpu")
        lama_pipeline = WatermarkPipeline(detector=detector, backend=lama_backend, config=config_single)
        t0 = time.time()
        lama_result = lama_pipeline.process_array(
            watermarked, detection=detection, detector=detector, backend=lama_backend
        )
        lama_seconds = time.time() - t0

    before_metrics = {
        "psnr_db": round(psnr(clean, watermarked), 3),
        "ssim": round(ssim(clean, watermarked), 5),
        "mean_abs_error_masked": round(
            float(np.abs(watermarked.astype(np.float32) - clean.astype(np.float32)).mean()), 3
        ),
    }

    def result_entry(result, seconds: float) -> Dict[str, object]:
        entry = metrics(clean, watermarked, result.image)
        outside_changed = int(np.any(result.image[~mask] != watermarked[~mask], axis=1).sum())
        entry.update({
            "seconds": round(seconds, 2),
            "passes": result.passes,
            "tiles": result.tiles,
            "changed_pixels_outside_mask": outside_changed,
        })
        return entry

    results: Dict[str, object] = {
        "synthetic_setup": {
            "description": "Semi-transparent rotated 'BASE' text overlay on generated game-style scenes",
            "frames_used_for_diff": FRAME_COUNT,
            "image_size": [WIDTH, HEIGHT],
            "watermark_opacity": OPACITY,
            "text_angle_degrees": 28.0,
            "seed": SEED,
        },
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "numpy": np.__version__,
            "opencv": cv2.__version__,
            "torch": torch.__version__,
            "torch_cuda_available": bool(torch.cuda.is_available()),
            "lama_device": "cpu",
        },
        "diff_detection": {
            "seconds": round(detect_seconds, 2),
            "mask_coverage": round(float(mask.mean()), 5),
            "true_coverage_alpha_gt_0.05": round(float(true_mask.mean()), 5),
            "mask_iou_vs_true": round(mask_iou(mask, true_mask), 4),
            "estimated_alpha_mean_on_true_core": round(float(detection.alpha[true_alpha > 0.30].mean()), 4),
            "true_alpha_mean_on_true_core": round(float(true_alpha[true_alpha > 0.30].mean()), 4),
            "details": detection.details,
        },
        "before": before_metrics,
        "telea_scratches_only": result_entry(telea_result, telea_seconds),
        "alpha_backend": result_entry(alpha_result, alpha_seconds),
        "lama_backend": result_entry(lama_result, lama_seconds),
        "alpha_residual_lama_loaded": alpha_backend._lama is not None,
        "total_seconds": round(time.time() - started, 2),
    }

    # Save visual artefacts.
    Image.fromarray(clean).save(OUT_DIR / "clean.png")
    Image.fromarray(watermarked).save(OUT_DIR / "watermarked.png")
    save_mask(OUT_DIR / "diff_mask.png", mask)
    Image.fromarray(mask_overlay(watermarked, mask)).save(OUT_DIR / "diff_mask_overlay.png")
    Image.fromarray(telea_result.image).save(OUT_DIR / "result_telea.png")
    Image.fromarray(alpha_result.image).save(OUT_DIR / "result_alpha.png")
    Image.fromarray(lama_result.image).save(OUT_DIR / "result_lama.png")

    font = load_font(19)
    panels = [
        labelled(watermarked, "Before: watermarked input", font),
        labelled(mask_overlay(watermarked, mask), "Diff mask overlay (red)", font),
        labelled(telea_result.image, "Telea fallback (scratches only)", font),
        labelled(alpha_result.image, "Alpha backend + LaMa residuals", font),
        labelled(lama_result.image, "LaMa backend", font),
        labelled(clean, "Clean ground truth", font),
    ]
    cols = 2
    rows = (len(panels) + cols - 1) // cols
    cell_w = max(panel.width for panel in panels)
    cell_h = max(panel.height for panel in panels)
    sheet = Image.new("RGB", (cell_w * cols, cell_h * rows), (20, 26, 32))
    for index, panel in enumerate(panels):
        row, col = divmod(index, cols)
        sheet.paste(panel, (col * cell_w, row * cell_h))
    sheet.save(OUT_DIR / "comparison.png")

    RESULTS_JSON.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
