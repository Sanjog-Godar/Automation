"""PIL-based image and mask IO.

PIL is used for all writes because ``cv2.imwrite`` ignores WebP quality
settings and cannot write EXIF, ICC profiles, DPI or alpha reliably.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional, Sequence, Tuple, Union

import numpy as np
from PIL import Image

from ..errors import WatermarkToolError
from ..masking import as_binary_mask

SUPPORTED_EXTENSIONS: Dict[str, str] = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".webp": "WEBP",
    ".bmp": "BMP",
    ".tif": "TIFF",
    ".tiff": "TIFF",
}

_PATH = Union[str, Path]


@dataclass
class ImageMetadata:
    """File metadata that must survive a load/save cycle."""

    format: str = "PNG"
    exif: Optional[bytes] = None
    icc_profile: Optional[bytes] = None
    dpi: Optional[Tuple[float, float]] = None
    is_grayscale: bool = False
    original_mode: str = "RGB"


@dataclass
class LoadedImage:
    """An image decoded to RGB, plus its optional alpha and metadata."""

    rgb: np.ndarray
    alpha: Optional[np.ndarray]
    metadata: ImageMetadata
    path: Optional[str] = None
    width: int = 0
    height: int = 0

    def __post_init__(self) -> None:
        self.height, self.width = int(self.rgb.shape[0]), int(self.rgb.shape[1])


def _normalise_format(fmt: Optional[str], suffix: Optional[str] = None) -> str:
    if fmt:
        name = fmt.upper()
        if name == "JPG":
            name = "JPEG"
        if name == "TIF":
            name = "TIFF"
        return name
    if suffix and suffix.lower() in SUPPORTED_EXTENSIONS:
        return SUPPORTED_EXTENSIONS[suffix.lower()]
    raise WatermarkToolError("Cannot determine the output image format.")


def _normalise_dpi(value: object) -> Optional[Tuple[float, float]]:
    if value is None:
        return None
    if isinstance(value, (tuple, list)) and len(value) >= 2:
        try:
            x, y = float(value[0]), float(value[1])
        except (TypeError, ValueError):
            return None
        if x > 0 and y > 0:
            return (x, y)
    return None


def _dpi_from_exif(exif: Optional[bytes]) -> Optional[Tuple[float, float]]:
    """Read X/Y resolution tags from EXIF (used by WebP, which has no DPI field)."""
    if not exif:
        return None
    try:
        obj = Image.Exif()
        obj.load(exif)
        x = obj.get(282)
        y = obj.get(283)
        unit = obj.get(296, 2)
        if x is None or y is None:
            return None
        x_value, y_value = float(x), float(y)
        if int(unit) == 3:  # pixels per centimetre
            x_value, y_value = x_value * 2.54, y_value * 2.54
        if x_value > 0 and y_value > 0:
            return (x_value, y_value)
    except Exception:
        return None
    return None


def load_image(path: _PATH) -> LoadedImage:
    """Load an image as RGB while keeping alpha, EXIF, ICC profile and DPI."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Image not found: {path}")
    try:
        with Image.open(path) as image:
            image.load()
            fmt = _normalise_format(image.format, path.suffix)
            mode = image.mode
            exif = image.info.get("exif")
            if not exif:
                try:
                    exif_obj = image.getexif()
                    exif = exif_obj.tobytes() if len(exif_obj) else None
                except Exception:
                    exif = None
            icc = image.info.get("icc_profile")
            dpi = _normalise_dpi(image.info.get("dpi"))
            if dpi is None and exif:
                dpi = _dpi_from_exif(bytes(exif))
            has_alpha = mode in ("RGBA", "LA", "PA") or (mode == "P" and "transparency" in image.info)
            if mode in ("I;16", "I;16B", "I;16L", "I", "F"):
                # 16/32-bit grayscale: scale down to 8-bit.
                arr = np.asarray(image, dtype=np.float32)
                max_value = float(arr.max()) if arr.size else 1.0
                if max_value > 255.0:
                    arr = arr * (255.0 / max(65535.0 if max_value > 255.0 else max_value, 1.0))
                arr = np.clip(arr, 0, 255).astype(np.uint8)
                rgb = np.repeat(arr[..., None], 3, axis=2)
                alpha = None
                is_grayscale = True
            elif has_alpha:
                rgba = np.asarray(image.convert("RGBA"), dtype=np.uint8)
                rgb = rgba[..., :3].copy()
                alpha = rgba[..., 3].copy()
                is_grayscale = mode in ("LA",)
            else:
                rgb = np.asarray(image.convert("RGB"), dtype=np.uint8).copy()
                alpha = None
                is_grayscale = mode in ("L", "1")
    except (OSError, ValueError) as exc:
        raise WatermarkToolError(f"Could not read image {path}: {exc}") from exc

    metadata = ImageMetadata(
        format=fmt,
        exif=bytes(exif) if exif else None,
        icc_profile=bytes(icc) if icc else None,
        dpi=dpi,
        is_grayscale=is_grayscale,
        original_mode=mode,
    )
    return LoadedImage(rgb=rgb, alpha=alpha, metadata=metadata, path=str(path))


def _is_grayscale(rgb: np.ndarray) -> bool:
    return bool(np.array_equal(rgb[..., 0], rgb[..., 1]) and np.array_equal(rgb[..., 0], rgb[..., 2]))


def _flatten_alpha(rgb: np.ndarray, alpha: Optional[np.ndarray]) -> np.ndarray:
    if alpha is None:
        return rgb
    a = alpha.astype(np.float32)[..., None] / 255.0
    flat = rgb.astype(np.float32) * a + 255.0 * (1.0 - a)
    return np.clip(np.rint(flat), 0, 255).astype(np.uint8)


def _to_pil(
    rgb: np.ndarray,
    alpha: Optional[np.ndarray],
    fmt: str,
    prefer_grayscale: bool,
) -> Image.Image:
    rgb = np.asarray(rgb, dtype=np.uint8)
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError(f"rgb must have shape (H, W, 3), got {rgb.shape}")
    gray = prefer_grayscale and _is_grayscale(rgb)
    if fmt == "JPEG":
        rgb = _flatten_alpha(rgb, alpha)
        return Image.fromarray(rgb[..., 0] if gray else rgb, mode="L" if gray else "RGB")
    if alpha is not None:
        rgba = np.dstack([rgb, np.asarray(alpha, dtype=np.uint8)])
        return Image.fromarray(rgba, mode="RGBA")
    return Image.fromarray(rgb[..., 0] if gray else rgb, mode="L" if gray else "RGB")


def _exif_with_dpi(exif: Optional[bytes], dpi: Optional[Tuple[float, float]]) -> Optional[bytes]:
    """Return EXIF bytes that include X/Y resolution and resolution unit."""
    if dpi is None:
        return exif
    try:
        obj = Image.Exif()
        if exif:
            obj.load(exif)
        obj[282] = float(dpi[0])  # XResolution
        obj[283] = float(dpi[1])  # YResolution
        obj[296] = 2  # ResolutionUnit: inches
        return obj.tobytes()
    except Exception:
        return exif


def save_image(
    path: _PATH,
    rgb: np.ndarray,
    metadata: Optional[ImageMetadata] = None,
    alpha: Optional[np.ndarray] = None,
    quality: int = 95,
    lossless_webp: bool = False,
    png_compression: int = 6,
    format: Optional[str] = None,
) -> Path:
    """Save an RGB result with PIL, preserving alpha, EXIF, ICC, DPI and format.

    The format comes from the output suffix when it is known, otherwise from
    ``metadata.format``. JPEG has no alpha channel, so alpha is flattened on
    white when the output really is a JPEG.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    rgb = np.asarray(rgb, dtype=np.uint8)
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError(f"rgb must have shape (H, W, 3), got {rgb.shape}")
    meta = metadata or ImageMetadata()
    if alpha is not None:
        alpha = np.asarray(alpha, dtype=np.uint8)
        if alpha.shape != rgb.shape[:2]:
            raise ValueError(f"alpha shape {alpha.shape} does not match rgb {rgb.shape[:2]}")
    if not 1 <= int(quality) <= 100:
        raise ValueError("quality must be between 1 and 100")
    suffix = path.suffix.lower()
    fmt = _normalise_format(format or SUPPORTED_EXTENSIONS.get(suffix), suffix)

    image = _to_pil(rgb, alpha, fmt, meta.is_grayscale)
    params: Dict[str, object] = {}
    exif = meta.exif
    if fmt == "WEBP":
        # WebP has no DPI save option; keep it in EXIF resolution tags.
        exif = _exif_with_dpi(exif, meta.dpi)
    if exif:
        params["exif"] = exif
    if meta.icc_profile:
        params["icc_profile"] = meta.icc_profile
    if meta.dpi and fmt in ("JPEG", "PNG", "TIFF"):
        params["dpi"] = meta.dpi

    if fmt == "JPEG":
        params.update(quality=int(quality), optimize=True, progressive=True)
    elif fmt == "WEBP":
        params.update(quality=int(quality), method=4, lossless=bool(lossless_webp))
    elif fmt == "PNG":
        params.update(compress_level=int(np.clip(png_compression, 0, 9)))
    elif fmt == "TIFF":
        params.update(compression="tiff_lzw")
    elif fmt == "BMP":
        pass
    else:
        raise WatermarkToolError(f"Unsupported output format: {fmt}")

    try:
        image.save(path, format=fmt, **params)
    except (OSError, ValueError, TypeError) as exc:
        raise WatermarkToolError(f"Could not save image {path}: {exc}") from exc
    return path


def save_mask(path: _PATH, mask: np.ndarray) -> Path:
    """Save a binary mask as a white-on-black PNG."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    binary = as_binary_mask(mask)
    data = (binary.astype(np.uint8) * 255)
    Image.fromarray(data, mode="L").save(path, format="PNG", compress_level=6)
    return path


def load_mask(path: _PATH, expected_shape: Optional[Tuple[int, int]] = None) -> np.ndarray:
    """Load a mask PNG as a boolean array, rejecting mismatched dimensions."""
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Mask not found: {path}")
    try:
        with Image.open(path) as image:
            mask = np.asarray(image.convert("L"), dtype=np.uint8)
    except OSError as exc:
        raise WatermarkToolError(f"Could not read mask {path}: {exc}") from exc
    if expected_shape is not None and mask.shape[:2] != tuple(expected_shape):
        raise WatermarkToolError(
            f"Mask {path} is {mask.shape[1]}x{mask.shape[0]}, "
            f"but the image is {expected_shape[1]}x{expected_shape[0]}."
        )
    return as_binary_mask(mask)


def find_images(directory: _PATH, recursive: bool = False) -> list[Path]:
    """List supported image files in a directory, sorted by name."""
    root = Path(directory)
    if not root.is_dir():
        raise NotADirectoryError(f"Input folder not found: {root}")
    iterator = root.rglob("*") if recursive else root.glob("*")
    files = [
        item for item in iterator
        if item.is_file() and item.suffix.lower() in SUPPORTED_EXTENSIONS
    ]
    return sorted(files, key=lambda item: str(item).lower())


def make_output_path(
    input_path: _PATH,
    output: Optional[_PATH] = None,
    output_dir: Optional[_PATH] = None,
    suffix: str = "_no_watermark",
) -> Path:
    """Build the default output path for an input image."""
    input_path = Path(input_path)
    filename = f"{input_path.stem}{suffix}{input_path.suffix}"
    if output_dir is not None:
        return Path(output_dir) / filename
    if output is not None:
        candidate = Path(output)
        if candidate.exists() and candidate.is_dir():
            return candidate / filename
        if str(output).endswith(("/", "\\")):
            return candidate / filename
        return candidate
    return input_path.with_name(filename)


def image_size(path: _PATH) -> Tuple[int, int]:
    """Return ``(width, height)`` without decoding pixel data."""
    with Image.open(path) as image:
        return image.size


def list_supported_extensions() -> Sequence[str]:
    """Return the supported image extensions."""
    return tuple(sorted(SUPPORTED_EXTENSIONS))
