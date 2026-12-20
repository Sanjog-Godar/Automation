"""Mask utilities: conversion, feathering, compositing and tiling."""

from __future__ import annotations

from dataclasses import dataclass
from typing import List

import cv2
import numpy as np


@dataclass(frozen=True)
class Tile:
    """A rectangular crop of an image in pixel coordinates (x1/y1 are exclusive)."""

    x0: int
    y0: int
    x1: int
    y1: int

    @property
    def width(self) -> int:
        return self.x1 - self.x0

    @property
    def height(self) -> int:
        return self.y1 - self.y0

    def slices(self) -> tuple:
        return (slice(self.y0, self.y1), slice(self.x0, self.x1))


def as_binary_mask(mask: np.ndarray) -> np.ndarray:
    """Return a boolean copy of a mask (non-zero or >= 50% means selected)."""
    arr = np.asarray(mask)
    if arr.ndim == 3:
        arr = arr[..., 0]
    if arr.ndim != 2:
        raise ValueError(f"Mask must be 2-D, got shape {arr.shape}")
    if arr.dtype == np.bool_:
        return arr.copy()
    if np.issubdtype(arr.dtype, np.floating):
        threshold = 0.5 if float(arr.max(initial=0.0)) <= 1.0 else 127.5
        return arr >= threshold
    if arr.size == 0:
        return np.zeros(arr.shape, dtype=bool)
    return arr >= 128 if int(arr.max()) > 1 else arr.astype(bool)


def dilate_mask(mask: np.ndarray, pixels: int) -> np.ndarray:
    """Dilate a boolean mask by about ``pixels`` pixels with an ellipse kernel."""
    binary = as_binary_mask(mask)
    if pixels <= 0 or not binary.any():
        return binary
    size = 2 * int(pixels) + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
    dilated = cv2.dilate(binary.astype(np.uint8) * 255, kernel)
    return dilated > 0


def mask_area_fraction(mask: np.ndarray) -> float:
    """Return the share of selected pixels in the mask, in the range 0..1."""
    binary = as_binary_mask(mask)
    return float(binary.mean()) if binary.size else 0.0


def feather_mask(mask: np.ndarray, feather_px: float = 2.0) -> np.ndarray:
    """Return a float32 mask in [0, 1] with a Gaussian-feathered edge.

    With ``feather_px <= 0`` the result is a hard mask. Very small tails
    (below 1e-4) are set to exactly zero so untouched pixels stay exact.
    """
    binary = as_binary_mask(mask).astype(np.float32)
    if feather_px <= 0:
        return binary
    blurred = cv2.GaussianBlur(binary, (0, 0), sigmaX=float(feather_px), sigmaY=float(feather_px))
    blurred[blurred < 1e-4] = 0.0
    return np.clip(blurred, 0.0, 1.0).astype(np.float32)


def composite(original: np.ndarray, result: np.ndarray, alpha_mask: np.ndarray) -> np.ndarray:
    """Blend ``result`` over ``original`` with a float mask in [0, 1].

    Pixels where the mask is zero are copied exactly from ``original``.
    """
    if original.shape != result.shape:
        raise ValueError(f"Shape mismatch: {original.shape} vs {result.shape}")
    m = np.asarray(alpha_mask, dtype=np.float32)
    if m.shape != original.shape[:2]:
        raise ValueError(f"Mask shape {m.shape} does not match image {original.shape[:2]}")
    m3 = m[..., None]
    blended = original.astype(np.float32) * (1.0 - m3) + result.astype(np.float32) * m3
    out = np.clip(np.rint(blended), 0, 255).astype(np.uint8)
    untouched = m == 0
    if np.any(untouched):
        out[untouched] = original[untouched]
    return out


def _merge_padded_boxes(boxes: List[tuple], padding: int, width: int, height: int) -> List[tuple]:
    """Merge boxes whose padded rectangles overlap, while they fit one tile."""
    regions = [
        [max(0, x0 - padding), max(0, y0 - padding), min(width, x1 + padding), min(height, y1 + padding)]
        for x0, y0, x1, y1 in boxes
    ]
    merged = True
    while merged:
        merged = False
        result: List[list] = []
        while regions:
            cur = regions.pop()
            changed = True
            while changed:
                changed = False
                for i, other in enumerate(regions):
                    if cur[0] <= other[2] and other[0] <= cur[2] and cur[1] <= other[3] and other[1] <= cur[3]:
                        result_box = [min(cur[0], other[0]), min(cur[1], other[1]), max(cur[2], other[2]), max(cur[3], other[3])]
                        regions.pop(i)
                        cur = result_box
                        changed = True
                        merged = True
                        break
            result.append(cur)
        regions = result
    return [tuple(box) for box in regions]


def _split_region(box: tuple, max_tile: int, overlap: int) -> List[Tile]:
    """Split one rectangular region into overlapping tiles no larger than ``max_tile``."""
    x0, y0, x1, y1 = box
    width, height = x1 - x0, y1 - y0

    def starts(origin: int, length: int) -> List[int]:
        if length <= max_tile:
            return [origin]
        stride = max(1, max_tile - overlap)
        values = list(range(origin, origin + length - max_tile + 1, stride))
        last = origin + length - max_tile
        if values[-1] != last:
            values.append(last)
        return sorted(set(values))

    xs = starts(x0, width)
    ys = starts(y0, height)
    tiles: List[Tile] = []
    for sy in ys:
        for sx in xs:
            tiles.append(Tile(sx, sy, min(sx + max_tile, x1), min(sy + max_tile, y1)))
    return tiles


def tile_boxes(mask: np.ndarray, max_tile: int = 768, padding: int = 64, overlap: int = 32) -> List[Tile]:
    """Return overlapping crops around the connected regions of ``mask``.

    Nearby mask components share one padded crop. Regions larger than
    ``max_tile`` are split into overlapping windows. Padding gives each crop
    surrounding image context for the inpainting backend.
    """
    binary = as_binary_mask(mask)
    height, width = binary.shape
    if not binary.any():
        return []
    count, _labels, stats, _centroids = cv2.connectedComponentsWithStats(binary.astype(np.uint8), 8)
    boxes = []
    for label in range(1, count):
        x, y, w, h, area = stats[label]
        if area <= 0:
            continue
        boxes.append((int(x), int(y), int(x + w), int(y + h)))
    if not boxes:
        return []
    padding = max(0, int(padding))
    regions = _merge_padded_boxes(boxes, padding, width, height)
    tiles: List[Tile] = []
    for region in regions:
        tiles.extend(_split_region(region, max_tile, overlap))
    # Drop tiles without any mask pixel (possible after merging/splitting).
    tiles = [tile for tile in tiles if binary[tile.slices()].any()]
    return tiles


def mask_iou(first: np.ndarray, second: np.ndarray) -> float:
    """Intersection over union of two binary masks."""
    a = as_binary_mask(first)
    b = as_binary_mask(second)
    if a.shape != b.shape:
        raise ValueError("Masks must have the same shape")
    union = np.logical_or(a, b).sum()
    return float(np.logical_and(a, b).sum() / union) if union else 1.0
