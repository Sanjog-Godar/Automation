"""PIL save/load tests: alpha, EXIF, ICC, DPI, format and WebP quality."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from conftest import FillBackend
from watermark_tool.detectors.manual import ManualDetector
from watermark_tool.errors import WatermarkToolError
from watermark_tool.io.image_io import (
    ImageMetadata,
    load_image,
    load_mask,
    make_output_path,
    save_image,
    save_mask,
)
from watermark_tool.pipeline import PipelineConfig, WatermarkPipeline


def make_rgb(height: int = 40, width: int = 56) -> np.ndarray:
    y, x = np.mgrid[0:height, 0:width]
    rgb = np.zeros((height, width, 3), dtype=np.uint8)
    rgb[..., 0] = (x * 4 + y) % 256
    rgb[..., 1] = (y * 6 + 30) % 256
    rgb[..., 2] = ((x + y) * 3 + 80) % 256
    rgb[15:28, 20:38] = (240, 40, 20)  # fine detail for lossy checks
    return rgb


def make_alpha(height: int = 40, width: int = 56) -> np.ndarray:
    y, x = np.mgrid[0:height, 0:width]
    return ((x * 255) // max(1, width - 1)).astype(np.uint8)


def make_exif() -> bytes:
    exif = Image.Exif()
    exif[271] = "TestMaker"
    exif[272] = "TestModel"
    exif[305] = "watermark-tool-tests"
    exif[282] = 300.0
    exif[283] = 300.0
    exif[296] = 2
    return exif.tobytes()


def exif_tags(data: bytes | None) -> dict:
    assert data
    exif = Image.Exif()
    exif.load(data)
    return {
        "make": exif.get(271),
        "model": exif.get(272),
        "software": exif.get(305),
        "xres": float(exif.get(282)) if exif.get(282) is not None else None,
        "yres": float(exif.get(283)) if exif.get(283) is not None else None,
        "unit": exif.get(296),
    }


def make_metadata(fmt: str) -> ImageMetadata:
    return ImageMetadata(
        format=fmt, exif=make_exif(), icc_profile=b"test-icc-profile-bytes",
        dpi=(300.0, 300.0), is_grayscale=False,
    )


def test_png_roundtrip_keeps_alpha_exif_icc_and_dpi(tmp_path: Path) -> None:
    rgb, alpha = make_rgb(), make_alpha()
    target = tmp_path / "out.png"
    save_image(target, rgb, make_metadata("PNG"), alpha=alpha, quality=95)
    loaded = load_image(target)
    assert loaded.metadata.format == "PNG"
    assert np.array_equal(loaded.rgb, rgb)
    assert loaded.alpha is not None and np.array_equal(loaded.alpha, alpha)
    assert loaded.metadata.exif == make_metadata("PNG").exif
    assert loaded.metadata.icc_profile == b"test-icc-profile-bytes"
    assert loaded.metadata.dpi == pytest.approx((300.0, 300.0), abs=0.05)


def test_jpeg_roundtrip_keeps_exif_icc_dpi_and_uses_quality(tmp_path: Path) -> None:
    rgb = make_rgb()
    target = tmp_path / "out.jpg"
    save_image(target, rgb, make_metadata("JPEG"), alpha=None, quality=95)
    loaded = load_image(target)
    assert loaded.metadata.format == "JPEG"
    assert loaded.alpha is None
    assert loaded.rgb.shape == rgb.shape
    assert np.abs(loaded.rgb.astype(np.float32) - rgb.astype(np.float32)).mean() < 10.0
    assert loaded.metadata.icc_profile == b"test-icc-profile-bytes"
    tags = exif_tags(loaded.metadata.exif)
    assert tags["make"] == "TestMaker" and tags["model"] == "TestModel"
    assert tags["xres"] == pytest.approx(300.0, abs=0.1)
    assert tags["unit"] == 2
    assert loaded.metadata.dpi == pytest.approx((300.0, 300.0), abs=0.1)

    low = tmp_path / "low.jpg"
    save_image(low, rgb, make_metadata("JPEG"), quality=20)
    assert low.stat().st_size < target.stat().st_size


def test_webp_roundtrip_keeps_alpha_exif_icc_dpi_and_quality(tmp_path: Path) -> None:
    rgb, alpha = make_rgb(), make_alpha()
    target = tmp_path / "out.webp"
    save_image(target, rgb, make_metadata("WEBP"), alpha=alpha, quality=95)
    loaded = load_image(target)
    assert loaded.metadata.format == "WEBP"
    assert loaded.alpha is not None and np.array_equal(loaded.alpha, alpha)
    assert np.abs(loaded.rgb.astype(np.float32) - rgb.astype(np.float32)).mean() < 12.0
    assert loaded.metadata.icc_profile == b"test-icc-profile-bytes"
    tags = exif_tags(loaded.metadata.exif)
    assert tags["make"] == "TestMaker" and tags["model"] == "TestModel"
    # WebP has no DPI field; the resolution is kept in EXIF and read back from there.
    assert tags["xres"] == pytest.approx(300.0, abs=0.1)
    assert loaded.metadata.dpi == pytest.approx((300.0, 300.0), abs=0.2)

    # WebP quality really reaches the encoder (cv2.imwrite would ignore it).
    rng = np.random.default_rng(0)
    noisy = rng.integers(0, 256, size=(128, 128, 3), dtype=np.uint8)
    low = tmp_path / "low.webp"
    high = tmp_path / "high.webp"
    save_image(low, noisy, ImageMetadata(format="WEBP"), quality=10)
    save_image(high, noisy, ImageMetadata(format="WEBP"), quality=95)
    assert low.stat().st_size < high.stat().st_size
    assert np.abs(load_image(low).rgb.astype(np.int16) - load_image(high).rgb.astype(np.int16)).mean() > 5.0


def test_tiff_roundtrip_keeps_alpha_and_metadata(tmp_path: Path) -> None:
    rgb, alpha = make_rgb(), make_alpha()
    target = tmp_path / "out.tiff"
    save_image(target, rgb, make_metadata("TIFF"), alpha=alpha)
    loaded = load_image(target)
    assert loaded.metadata.format == "TIFF"
    assert np.array_equal(loaded.rgb, rgb)
    assert loaded.alpha is not None and np.array_equal(loaded.alpha, alpha)
    assert loaded.metadata.icc_profile == b"test-icc-profile-bytes"
    tags = exif_tags(loaded.metadata.exif)
    assert tags["make"] == "TestMaker" and tags["model"] == "TestModel"
    assert loaded.metadata.dpi == pytest.approx((300.0, 300.0), abs=0.1)


def test_exif_is_not_changed_when_webp_has_no_dpi(tmp_path: Path) -> None:
    target = tmp_path / "nodpi.webp"
    meta = ImageMetadata(format="WEBP", exif=make_exif(), icc_profile=b"icc")
    save_image(target, make_rgb(), meta, alpha=make_alpha(), quality=90)
    loaded = load_image(target)
    # WebP stores EXIF with a TIFF header instead of the JPEG-style Exif prefix,
    # so compare the tags themselves rather than the raw bytes.
    loaded_tags = exif_tags(loaded.metadata.exif)
    expected_tags = exif_tags(meta.exif)
    for key in ("make", "model", "software", "unit"):
        assert loaded_tags[key] == expected_tags[key]
    # The EXIF itself still holds the resolution tags, so DPI is read back.
    assert loaded.metadata.dpi == pytest.approx((300.0, 300.0), abs=0.2)


def test_mask_roundtrip_and_size_check(tmp_path: Path) -> None:
    mask = np.zeros((30, 40), dtype=bool)
    mask[5:10, 7:20] = True
    path = tmp_path / "mask.png"
    save_mask(path, mask)
    assert np.array_equal(load_mask(path, expected_shape=(30, 40)), mask)
    with pytest.raises(WatermarkToolError):
        load_mask(path, expected_shape=(31, 40))


def test_unsupported_output_suffix_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(WatermarkToolError):
        save_image(tmp_path / "out.xyz", make_rgb())


def test_pipeline_file_keeps_alpha_exif_icc_dpi_format_and_unmasked_pixels(tmp_path: Path) -> None:
    rgb, alpha = make_rgb(90, 120), make_alpha(90, 120)
    source = tmp_path / "source.png"
    save_image(source, rgb, make_metadata("PNG"), alpha=alpha, quality=95)
    loaded = load_image(source)
    mask = np.zeros((90, 120), dtype=bool)
    mask[34:54, 46:78] = True
    pipeline = WatermarkPipeline(
        detector=ManualDetector(mask=mask), backend=FillBackend(color=(7, 8, 9)),
        config=PipelineConfig(max_mask_area=0.30, feather=0.0, residual_check=False),
    )
    output = tmp_path / "cleaned.png"
    result = pipeline.process_file(source, output_path=output)
    assert result.output_path == output
    assert output.exists()
    reloaded = load_image(output)
    assert reloaded.metadata.format == "PNG"
    assert reloaded.alpha is not None and np.array_equal(reloaded.alpha, alpha)
    assert reloaded.metadata.exif == loaded.metadata.exif
    assert reloaded.metadata.icc_profile == loaded.metadata.icc_profile
    assert reloaded.metadata.dpi == pytest.approx(loaded.metadata.dpi, abs=0.05)
    # Unmasked pixels are exact; masked pixels changed to the backend colour.
    assert np.array_equal(reloaded.rgb[~mask], rgb[~mask])
    assert np.all(reloaded.rgb[34:54, 46:78] == np.array([7, 8, 9], np.uint8))


def test_make_output_path(tmp_path: Path) -> None:
    source = tmp_path / "photo.jpg"
    assert make_output_path(source) == tmp_path / "photo_no_watermark.jpg"
    assert make_output_path(source, output=tmp_path / "x.png") == tmp_path / "x.png"
    assert make_output_path(source, output_dir=tmp_path / "out") == tmp_path / "out" / "photo_no_watermark.jpg"
