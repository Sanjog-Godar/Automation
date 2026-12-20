"""Synthetic end-to-end test: semi-transparent rotated text overlay on a textured scene."""

from __future__ import annotations

import numpy as np
from skimage.metrics import peak_signal_noise_ratio, structural_similarity

from watermark_tool.backends.alpha import AlphaBackend
from watermark_tool.detectors.diff import DiffDetector
from watermark_tool.pipeline import PipelineConfig, WatermarkPipeline


def _psnr(reference: np.ndarray, candidate: np.ndarray) -> float:
    return float(peak_signal_noise_ratio(reference, candidate, data_range=255))


def _ssim(reference: np.ndarray, candidate: np.ndarray) -> float:
    return float(structural_similarity(reference, candidate, channel_axis=2, data_range=255))


def test_synthetic_end_to_end_diff_alpha_improves_psnr_and_ssim(diff_folder) -> None:
    folder, _clean_path, first = diff_folder
    clean = first.clean
    watermarked = first.watermarked

    detector = DiffDetector(folder=str(folder), max_images=16, dilate_px=1)
    detection = detector.detect(watermarked)
    backend = AlphaBackend(residual_inpaint=False)
    pipeline = WatermarkPipeline(
        detector=detector,
        backend=backend,
        config=PipelineConfig(max_mask_area=0.30, feather=2.0, max_passes=1, residual_check=False),
    )
    result = pipeline.process_array(watermarked, detection=detection, detector=detector, backend=backend)

    assert 0.02 < result.mask.mean() < 0.30
    assert result.passes == 1
    assert np.array_equal(result.image[~result.mask], watermarked[~result.mask])
    assert np.array_equal(result.image[result.feather_mask == 0], watermarked[result.feather_mask == 0])

    before_psnr, after_psnr = _psnr(clean, watermarked), _psnr(clean, result.image)
    before_ssim, after_ssim = _ssim(clean, watermarked), _ssim(clean, result.image)
    assert after_psnr > before_psnr + 3.0
    assert after_ssim > before_ssim + 0.02
    # The improvement is not a tiny change in a corner: masked pixels improve clearly.
    masked = result.mask
    masked_error_before = np.abs(watermarked.astype(np.float32) - clean.astype(np.float32))[masked].mean()
    masked_error_after = np.abs(result.image.astype(np.float32) - clean.astype(np.float32))[masked].mean()
    assert masked_error_after < masked_error_before * 0.75
