"""Synthetic game-style images and semi-transparent text watermarks for tests."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont


@dataclass
class SyntheticSample:
    """A clean image, a watermarked image and the exact overlay alpha map."""

    clean: np.ndarray
    watermarked: np.ndarray
    alpha: np.ndarray
    text_mask: np.ndarray


def _load_font(size: int) -> ImageFont.ImageFont:
    candidates = [
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ]
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def watermark_layer(
    height: int,
    width: int,
    text: str = "BASE",
    angle: float = 28.0,
    spacing: Tuple[int, int] = (250, 150),
    font_size: int = 54,
) -> np.ndarray:
    """Return a float32 coverage map (0..1) for repeated rotated text."""
    layer = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(layer)
    font = _load_font(font_size)
    step_x, step_y = spacing
    for row, y in enumerate(range(-step_y, height + step_y, step_y)):
        offset = (row % 2) * (step_x // 2)
        for x in range(-step_x, width + step_x, step_x):
            draw.text((x + offset, y), text, font=font, fill=255)
    if angle:
        layer = layer.rotate(angle, resample=Image.Resampling.BICUBIC, expand=False)
    return np.asarray(layer, dtype=np.float32) / 255.0


def apply_watermark(
    clean_rgb: np.ndarray,
    coverage: np.ndarray,
    opacity: float = 0.35,
    color: Sequence[int] = (255, 255, 255),
) -> Tuple[np.ndarray, np.ndarray]:
    """Overlay a semi-transparent watermark: I = (1 - a) J + a W."""
    alpha = np.clip(coverage.astype(np.float32) * float(opacity), 0.0, 1.0)
    color_arr = np.asarray(color, dtype=np.float32)[None, None, :]
    clean = clean_rgb.astype(np.float32)
    out = clean * (1.0 - alpha[..., None]) + color_arr * alpha[..., None]
    return np.clip(np.rint(out), 0, 255).astype(np.uint8), alpha


def make_clean_game_scene(height: int = 600, width: int = 960, seed: int = 0) -> np.ndarray:
    """Make a detailed, textured game-base style scene without any watermark."""
    rng = np.random.default_rng(seed)
    y = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    x = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]
    # Sky-to-ground gradient with large soft patches.
    horizon = 0.42 + 0.05 * np.sin(x * 6.0 + seed) + 0.02 * np.sin(x * 17.0)
    ground = (y > horizon).astype(np.float32)
    sky_top = np.array([52, 116, 176], dtype=np.float32)
    sky_bottom = np.array([170, 207, 222], dtype=np.float32)
    grass_a = np.array([66, 128, 72], dtype=np.float32)
    grass_b = np.array([125, 148, 84], dtype=np.float32)
    sky_t = np.clip(y / np.maximum(horizon, 1e-3), 0.0, 1.0)
    sky = sky_top * (1 - sky_t[..., None]) + sky_bottom * sky_t[..., None]
    grass_t = np.clip((y - horizon) / np.maximum(1.0 - horizon, 1e-3), 0.0, 1.0)
    grass = grass_a * (1 - grass_t[..., None]) + grass_b * grass_t[..., None]
    image = sky * (1 - ground[..., None]) + grass * ground[..., None]

    # Procedural textures: mid-frequency blobs + fine grain + directional streaks.
    low = cv2.resize(rng.normal(0, 1, (max(2, height // 32), max(2, width // 32))).astype(np.float32), (width, height), interpolation=cv2.INTER_CUBIC)
    mid = cv2.resize(rng.normal(0, 1, (max(2, height // 6), max(2, width // 6))).astype(np.float32), (width, height), interpolation=cv2.INTER_CUBIC)
    grain = rng.normal(0, 1, (height, width)).astype(np.float32)
    image += 18.0 * low[..., None] + 11.0 * mid[..., None] + 10.0 * grain[..., None]

    # Tiled structures, paths, rocks and foliage-like ellipses.
    overlay = np.zeros((height, width, 3), dtype=np.float32)
    for _ in range(28):
        cx, cy = int(rng.integers(0, width)), int(rng.integers(0, height))
        rx, ry = int(rng.integers(18, 85)), int(rng.integers(10, 55))
        angle = float(rng.uniform(0, 180))
        color = rng.integers(35, 225, size=3).astype(np.float32)
        cv2.ellipse(overlay, (cx, cy), (rx, ry), angle, 0, 360, tuple(float(v) for v in color), -1)
    blend = (low[..., None] > -0.2).astype(np.float32) * 0.32
    image = image * (1 - blend) + (image * 0.45 + overlay) * blend

    # Hard-edged lines and building-like rectangles. Their positions vary per
    # seed so the images do not share background edges (a diff-detector premise).
    for gx in rng.integers(0, width, size=max(3, width // 110)):
        dx = int(rng.integers(-width // 5, width // 5))
        cv2.line(image, (int(gx), 0), (int(gx) + dx, height), (25, 35, 45), 2, cv2.LINE_AA)
    for gy in rng.integers(0, height, size=max(3, height // 90)):
        dy = int(rng.integers(-height // 5, height // 5))
        cv2.line(image, (0, int(gy)), (width, int(gy) + dy), (35, 40, 50), 2, cv2.LINE_AA)
    for _ in range(9):
        x0, y0 = int(rng.integers(20, width - 150)), int(rng.integers(30, height - 110))
        w, h = int(rng.integers(45, 150)), int(rng.integers(30, 110))
        color = tuple(int(v) for v in rng.integers(40, 215, size=3))
        cv2.rectangle(image, (x0, y0), (x0 + w, y0 + h), color, -1)
        cv2.rectangle(image, (x0, y0), (x0 + w, y0 + h), (20, 25, 30), 2)
        for wx in range(x0 + 8, x0 + w - 8, 18):
            cv2.rectangle(image, (wx, y0 + 8), (wx + 7, y0 + min(24, h - 8)), (235, 210, 130), -1)

    # Bright highlights and dark edges so OCR and tiled inpainting see detail.
    for _ in range(50):
        cx, cy = int(rng.integers(0, width)), int(rng.integers(0, height))
        radius = int(rng.integers(2, 8))
        value = int(rng.integers(180, 250))
        cv2.circle(image, (cx, cy), radius, (value, value, value), -1, cv2.LINE_AA)

    return np.clip(np.rint(image), 0, 255).astype(np.uint8)


def make_synthetic_sample(
    height: int = 600,
    width: int = 960,
    seed: int = 0,
    text: str = "BASE",
    opacity: float = 0.35,
    angle: float = 28.0,
    spacing: Tuple[int, int] = (250, 150),
    font_size: int = 54,
) -> SyntheticSample:
    """Build one clean scene and the same scene with a faint text watermark."""
    clean = make_clean_game_scene(height, width, seed=seed)
    coverage = watermark_layer(height, width, text=text, angle=angle, spacing=spacing, font_size=font_size)
    watermarked, alpha = apply_watermark(clean, coverage, opacity=opacity)
    return SyntheticSample(clean=clean, watermarked=watermarked, alpha=alpha, text_mask=coverage > 0.02)


def write_synthetic_folder(
    folder: Path,
    count: int = 6,
    height: int = 600,
    width: int = 960,
    seed: int = 10,
    opacity: float = 0.35,
    text: str = "BASE",
    angle: float = 28.0,
    spacing: Tuple[int, int] = (250, 150),
    font_size: int = 54,
) -> Tuple[Path, Path, SyntheticSample]:
    """Write ``count`` watermarked images and a clean ground-truth file for image 0.

    The clean file is placed next to the folder (not inside it), so the folder
    contains only watermarked images for the ``diff`` detector.
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    first: Optional[SyntheticSample] = None
    for index in range(count):
        sample = make_synthetic_sample(
            height=height, width=width, seed=seed + index, opacity=opacity,
            text=text, angle=angle, spacing=spacing, font_size=font_size,
        )
        if first is None:
            first = sample
        Image.fromarray(sample.watermarked).save(folder / f"scene_{index:02d}.png")
    clean_path = folder.parent / f"{folder.name}_clean.png"
    assert first is not None
    Image.fromarray(first.clean).save(clean_path)
    return folder, clean_path, first
