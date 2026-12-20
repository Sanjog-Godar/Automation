"""End-to-end watermark removal pipeline: detection, tiled removal, compositing."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np

from .backends import BackendContext, InpaintBackend, create_backend
from .detectors import DetectionContext, DetectionResult, Detector, create_detector
from .errors import BackendError, DetectionError, MaskCapExceeded, NoMaskError
from .io.image_io import (
    ImageMetadata,
    LoadedImage,
    load_image,
    make_output_path,
    save_image,
)
from .masking import (
    as_binary_mask,
    composite,
    dilate_mask,
    feather_mask,
    mask_area_fraction,
    tile_boxes,
)

logger = logging.getLogger(__name__)

FallbackMaskProvider = Callable[[np.ndarray, MaskCapExceeded], Optional[np.ndarray]]
BatchFallbackProvider = Callable[[np.ndarray, MaskCapExceeded, Path], Optional[np.ndarray]]
ManualMaskProvider = Callable[[np.ndarray, Path], Optional[np.ndarray]]
ResidualMaskFn = Callable[[np.ndarray, np.ndarray], Optional[np.ndarray]]
ProgressCallback = Callable[["ProgressEvent"], None]


@dataclass
class PipelineConfig:
    """Quality and performance settings."""

    mask_dilate: int = 0
    max_mask_area: float = 0.30
    feather: float = 2.0
    max_passes: int = 2
    residual_check: bool = True
    min_residual_ratio: float = 0.03
    tile_size: int = 768
    tile_padding: int = 64
    tile_overlap: int = 32
    quality: int = 95
    lossless_webp: bool = False

    def __post_init__(self) -> None:
        if not 0.0 < self.max_mask_area <= 1.0:
            raise ValueError("max_mask_area must be in (0, 1]")
        if self.feather < 0:
            raise ValueError("feather must be 0 or more")
        if self.max_passes < 1:
            raise ValueError("max_passes must be at least 1")
        if self.tile_size < 64:
            raise ValueError("tile_size must be at least 64")
        if self.tile_padding < 0:
            raise ValueError("tile_padding must be 0 or more")
        if not 1 <= self.quality <= 100:
            raise ValueError("quality must be between 1 and 100")


@dataclass
class ProcessResult:
    """Output image plus the masks and counters used to make it."""

    image: np.ndarray
    mask: np.ndarray
    feather_mask: np.ndarray
    detection: DetectionResult
    passes: int = 1
    tiles: int = 0
    residual_ratio: float = 0.0
    mask_fraction: float = 0.0
    auto_mask_fraction: Optional[float] = None
    input_path: Optional[Path] = None
    output_path: Optional[Path] = None
    metadata: Optional[ImageMetadata] = None


@dataclass
class ProgressEvent:
    """One batch progress update sent to a callback (and then to the GUI queue)."""

    index: int
    total: int
    path: str
    status: str  # "start", "ok" or "failed"
    message: str = ""


@dataclass
class BatchFailure:
    path: Path
    error: str


@dataclass
class BatchItem:
    input_path: Path
    output_path: Optional[Path]
    result: ProcessResult


@dataclass
class BatchReport:
    items: List[BatchItem] = field(default_factory=list)
    failures: List[BatchFailure] = field(default_factory=list)
    total: int = 0
    mask_mode: str = "reuse"

    @property
    def succeeded(self) -> int:
        return len(self.items)

    @property
    def failed(self) -> int:
        return len(self.failures)

    def failure_summary(self, limit: int = 8) -> str:
        lines = [f"{failure.path.name}: {failure.error}" for failure in self.failures[:limit]]
        if len(self.failures) > limit:
            lines.append(f"... and {len(self.failures) - limit} more")
        return "\n".join(lines)


def _copy_detection(detection: DetectionResult) -> DetectionResult:
    return DetectionResult(
        mask=detection.mask.copy(),
        source=detection.source,
        labels=list(detection.labels),
        alpha=detection.alpha.copy() if detection.alpha is not None else None,
        watermark=detection.watermark.copy() if detection.watermark is not None else None,
        details=dict(detection.details),
    )


class WatermarkPipeline:
    """Detect a mask, remove the watermark in tiles, then composite the result."""

    def __init__(
        self,
        detector: Union[Detector, str] = "manual",
        backend: Union[InpaintBackend, str] = "lama",
        config: Optional[PipelineConfig] = None,
        detector_kwargs: Optional[Dict[str, Any]] = None,
        backend_kwargs: Optional[Dict[str, Any]] = None,
        residual_mask_fn: Optional[ResidualMaskFn] = None,
    ) -> None:
        self.config = config or PipelineConfig()
        if isinstance(detector, str):
            self.detector: Detector = create_detector(detector, **(detector_kwargs or {}))
        else:
            self.detector = detector
        if isinstance(backend, str):
            self.backend: InpaintBackend = create_backend(backend, **(backend_kwargs or {}))
        else:
            self.backend = backend
        self.residual_mask_fn = residual_mask_fn

    # ------------------------------------------------------------------ detection
    def _normalise_detection(
        self,
        image_rgb: np.ndarray,
        detection: DetectionResult,
        fallback_mask_provider: Optional[FallbackMaskProvider] = None,
    ) -> Tuple[DetectionResult, np.ndarray, float, Optional[float]]:
        shape = image_rgb.shape[:2]
        binary = as_binary_mask(detection.mask)
        if binary.shape != shape:
            raise DetectionError(f"Detector returned mask shape {binary.shape}, expected {shape}.")
        if self.config.mask_dilate > 0 and binary.any():
            binary = dilate_mask(binary, self.config.mask_dilate)
        fraction = mask_area_fraction(binary)
        auto_fraction: Optional[float] = None
        if detection.source != "manual" and fraction > self.config.max_mask_area:
            exc = MaskCapExceeded(fraction, self.config.max_mask_area)
            if fallback_mask_provider is None:
                raise exc
            logger.warning("%s Falling back to a manual mask.", exc)
            fallback = fallback_mask_provider(image_rgb, exc)
            if fallback is None:
                raise exc
            fallback_mask = as_binary_mask(fallback)
            if fallback_mask.shape != shape:
                raise DetectionError(
                    f"Manual fallback mask shape {fallback_mask.shape} does not match the image {shape}."
                )
            auto_fraction = fraction
            binary = fallback_mask
            fraction = mask_area_fraction(binary)
            detection = DetectionResult(
                mask=binary.copy(),
                source="manual",
                labels=["manual fallback"],
                details={"auto_mask_fraction": auto_fraction, "fallback": True},
            )
        if not binary.any():
            raise NoMaskError(
                "The detector returned an empty mask. Draw a mask, load a mask PNG, "
                "or adjust the detector settings."
            )
        return replace(detection, mask=binary.copy()), binary, fraction, auto_fraction

    def detect_only(
        self,
        image_rgb: np.ndarray,
        context: Optional[DetectionContext] = None,
        detector: Optional[Detector] = None,
        fallback_mask_provider: Optional[FallbackMaskProvider] = None,
    ) -> DetectionResult:
        """Run only mask generation, including the mask-area cap (for the GUI)."""
        active_detector = detector or self.detector
        detection = active_detector.detect(image_rgb, context)
        normalised, _binary, _fraction, auto_fraction = self._normalise_detection(
            image_rgb, detection, fallback_mask_provider
        )
        if auto_fraction is not None:
            normalised.details["auto_mask_fraction"] = auto_fraction
        return normalised

    # ------------------------------------------------------------------ residual
    def _detect_residual(
        self,
        work_rgb: np.ndarray,
        used_mask: np.ndarray,
        detector: Detector,
        context: Optional[DetectionContext],
    ) -> Optional[np.ndarray]:
        raw: Optional[np.ndarray] = None
        if self.residual_mask_fn is not None:
            raw = self.residual_mask_fn(work_rgb.copy(), used_mask.copy())
        elif detector.supports_residual_check and self.config.residual_check:
            check_context = replace(context, allow_interactive=False) if context is not None else DetectionContext(allow_interactive=False)
            try:
                raw = detector.detect(work_rgb, check_context).mask
            except Exception as exc:
                logger.warning("Residual re-check failed and was skipped: %s", exc)
                return None
        if raw is None:
            return None
        residual = as_binary_mask(raw)
        if residual.shape != used_mask.shape:
            raise DetectionError(f"Residual mask shape {residual.shape} does not match the image.")
        # Only look near the area the first pass handled.
        margin = max(4, int(round(self.config.feather * 2.0)) + 2)
        near = dilate_mask(used_mask, margin)
        return residual & near

    # ------------------------------------------------------------------ tiling
    def _tile_context(
        self,
        detection: DetectionResult,
        tile: Any,
        tile_index: int,
        total_tiles: int,
        pass_index: int,
        image_path: Optional[str],
    ) -> BackendContext:
        alpha = detection.alpha
        watermark = detection.watermark
        if alpha is not None:
            alpha_arr = np.asarray(alpha)
            if alpha_arr.ndim == 3:
                alpha_arr = alpha_arr[..., 0]
            if alpha_arr.ndim == 2 and tile.y1 <= alpha_arr.shape[0] and tile.x1 <= alpha_arr.shape[1]:
                alpha = alpha_arr[tile.slices()].copy()
            else:
                # Let the backend report the shape mismatch with a clear message.
                alpha = alpha_arr
        if watermark is not None:
            wm = np.asarray(watermark)
            if wm.ndim == 3 and wm.shape[2] == 3 and tile.y1 <= wm.shape[0] and tile.x1 <= wm.shape[1]:
                watermark = wm[tile.slices()].copy()
            else:
                watermark = wm
        return BackendContext(
            alpha=alpha,
            watermark=watermark,
            tile_index=tile_index,
            total_tiles=total_tiles,
            pass_index=pass_index,
            image_path=image_path,
        )

    # ------------------------------------------------------------------ single image
    def process_array(
        self,
        image_rgb: np.ndarray,
        context: Optional[DetectionContext] = None,
        detection: Optional[DetectionResult] = None,
        detector: Optional[Detector] = None,
        backend: Optional[InpaintBackend] = None,
        fallback_mask_provider: Optional[FallbackMaskProvider] = None,
    ) -> ProcessResult:
        """Remove the watermark from an in-memory RGB uint8 image."""
        image = np.asarray(image_rgb)
        if image.dtype != np.uint8 or image.ndim != 3 or image.shape[2] != 3:
            raise ValueError("image_rgb must be a uint8 array with shape (H, W, 3).")
        active_detector = detector or self.detector
        active_backend = backend or self.backend

        if detection is None:
            detection = active_detector.detect(image, context)
        normalised, mask, mask_fraction, auto_fraction = self._normalise_detection(
            image, detection, fallback_mask_provider
        )

        accumulated = mask.copy()
        current_mask = mask.copy()
        work = image.copy()
        passes = 0
        tiles_done = 0
        residual_ratio = 0.0
        max_passes = 1 if active_backend.name == "alpha" and normalised.alpha is None else self.config.max_passes

        for pass_index in range(max_passes):
            tiles = tile_boxes(
                current_mask,
                max_tile=self.config.tile_size,
                padding=self.config.tile_padding,
                overlap=self.config.tile_overlap,
            )
            if not tiles:
                break
            tile_outputs: List[Tuple[Any, np.ndarray, np.ndarray]] = []
            for tile_index, tile in enumerate(tiles):
                local_mask = current_mask[tile.slices()]
                if not local_mask.any():
                    continue
                crop = np.ascontiguousarray(work[tile.slices()])
                tile_context = self._tile_context(
                    normalised,
                    tile,
                    tile_index,
                    len(tiles),
                    pass_index,
                    context.image_path if context is not None and context.image_path else None,
                )
                try:
                    filled = active_backend.inpaint(crop, local_mask.copy(), tile_context)
                except Exception as exc:
                    if isinstance(exc, (BackendError, MaskCapExceeded, NoMaskError)):
                        raise
                    raise BackendError(f"{active_backend.name} backend failed on a tile: {exc}") from exc
                filled_arr = np.asarray(filled)
                if filled_arr.shape != crop.shape or filled_arr.dtype != np.uint8:
                    raise BackendError(
                        f"{active_backend.name} backend returned {filled_arr.shape}/{filled_arr.dtype}; "
                        f"expected {crop.shape}/uint8."
                    )
                tile_outputs.append((tile, local_mask, filled_arr))
            for tile, local_mask, filled in tile_outputs:
                target = work[tile.slices()]
                target[local_mask] = filled[local_mask]
            passes += 1
            tiles_done += len(tiles)

            if pass_index + 1 >= max_passes or not self.config.residual_check:
                break
            residual = self._detect_residual(work, accumulated, active_detector, context)
            if residual is None:
                break
            residual_ratio = float(residual.sum()) / float(max(int(accumulated.sum()), 1))
            if residual.any() and residual_ratio >= self.config.min_residual_ratio:
                if self.config.mask_dilate > 0:
                    residual = dilate_mask(residual, self.config.mask_dilate)
                logger.info(
                    "Pass %d left a residual on %.1f%% of the mask; running another pass.",
                    passes, residual_ratio * 100.0,
                )
                current_mask = residual
                accumulated |= residual
            else:
                break

        feathered = feather_mask(accumulated, self.config.feather)
        output = composite(image, work, feathered)
        final_detection = replace(normalised, mask=accumulated.copy())
        return ProcessResult(
            image=output,
            mask=accumulated,
            feather_mask=feathered,
            detection=final_detection,
            passes=passes,
            tiles=tiles_done,
            residual_ratio=residual_ratio,
            mask_fraction=mask_fraction,
            auto_mask_fraction=auto_fraction,
        )

    def process_file(
        self,
        input_path: Union[str, Path],
        output_path: Optional[Union[str, Path]] = None,
        context: Optional[DetectionContext] = None,
        detector: Optional[Detector] = None,
        backend: Optional[InpaintBackend] = None,
        fallback_mask_provider: Optional[FallbackMaskProvider] = None,
        save: bool = True,
    ) -> ProcessResult:
        """Process one image file and save the result with its original metadata."""
        input_path = Path(input_path)
        loaded = load_image(input_path)
        if output_path is None:
            output_path = make_output_path(input_path)
        output_path = Path(output_path)
        if context is None:
            context = DetectionContext(image_path=str(input_path))
        result = self.process_array(
            loaded.rgb,
            context=context,
            detector=detector,
            backend=backend,
            fallback_mask_provider=fallback_mask_provider,
        )
        if save:
            save_image(
                output_path,
                result.image,
                metadata=loaded.metadata,
                alpha=loaded.alpha,
                quality=self.config.quality,
                lossless_webp=self.config.lossless_webp,
            )
        result = replace(
            result,
            input_path=input_path,
            output_path=output_path,
            metadata=loaded.metadata,
        )
        return result

    # ------------------------------------------------------------------ batch
    def process_batch(
        self,
        paths: Sequence[Union[str, Path]],
        output_dir: Optional[Union[str, Path]] = None,
        relative_to: Optional[Union[str, Path]] = None,
        mask_mode: str = "reuse",
        mask_provider: Optional[ManualMaskProvider] = None,
        detector_context_paths: Optional[Sequence[Union[str, Path]]] = None,
        progress_cb: Optional[ProgressCallback] = None,
        fallback_mask_provider: Optional[BatchFallbackProvider] = None,
        detector: Optional[Detector] = None,
        backend: Optional[InpaintBackend] = None,
    ) -> BatchReport:
        """Process many images; failures are collected instead of stopping the run.

        ``mask_mode='reuse'`` detects once per image size and reuses that mask
        (and alpha/watermark estimate) for later images of the same size.
        ``mask_mode='per-image'`` runs the detector for every image.
        """
        if mask_mode not in ("reuse", "per-image"):
            raise ValueError("mask_mode must be 'reuse' or 'per-image'")
        path_list = [Path(p) for p in paths]
        total = len(path_list)
        relative_root = Path(relative_to) if relative_to is not None else None
        out_root = Path(output_dir) if output_dir is not None else None
        context_paths = [str(Path(p)) for p in (detector_context_paths if detector_context_paths is not None else path_list)]
        active_detector = detector or self.detector
        active_backend = backend or self.backend

        report = BatchReport(total=total, mask_mode=mask_mode)
        auto_cache: Dict[Tuple[int, int], DetectionResult] = {}
        manual_cache: Dict[Tuple[int, int], np.ndarray] = {}
        fallback_cache: Dict[Tuple[int, int], np.ndarray] = {}

        def emit(event: ProgressEvent) -> None:
            if progress_cb is None:
                return
            try:
                progress_cb(event)
            except Exception as exc:  # A UI callback must not stop the batch.
                logger.debug("Progress callback failed: %s", exc)

        for index, path in enumerate(path_list):
            emit(ProgressEvent(index=index, total=total, path=str(path), status="start"))
            try:
                loaded = load_image(path)
                shape = loaded.rgb.shape[:2]
                context = DetectionContext(image_path=str(path), image_paths=context_paths)
                precomputed: Optional[DetectionResult] = None
                used_provider_mask = False

                if mask_provider is not None:
                    provided: Optional[np.ndarray] = None
                    if mask_mode == "reuse" and shape in manual_cache:
                        provided = manual_cache[shape]
                    else:
                        supplied = mask_provider(loaded.rgb, path)
                        if supplied is not None:
                            supplied_arr = as_binary_mask(supplied)
                            if supplied_arr.shape != shape:
                                raise DetectionError(
                                    f"Provided manual mask {supplied_arr.shape} does not match image {shape}."
                                )
                            if mask_mode == "reuse":
                                manual_cache[shape] = supplied_arr
                            provided = supplied_arr
                    if provided is not None:
                        precomputed = DetectionResult(mask=provided.copy(), source="manual")
                        used_provider_mask = True
                if precomputed is None and mask_mode == "reuse" and shape in auto_cache:
                    precomputed = _copy_detection(auto_cache[shape])
                if precomputed is None and mask_mode == "reuse" and shape in manual_cache:
                    precomputed = DetectionResult(mask=manual_cache[shape].copy(), source="manual")

                def fallback_for_image(rgb: np.ndarray, exc: MaskCapExceeded, _shape: Tuple[int, int] = shape, _path: Path = path) -> Optional[np.ndarray]:
                    if fallback_mask_provider is None:
                        return None
                    if _shape in fallback_cache:
                        return fallback_cache[_shape].copy()
                    supplied = fallback_mask_provider(rgb, exc, _path)
                    if supplied is None:
                        return None
                    supplied_arr = as_binary_mask(supplied)
                    if supplied_arr.shape != _shape:
                        raise DetectionError(
                            f"Fallback mask {supplied_arr.shape} does not match image {_shape}."
                        )
                    fallback_cache[_shape] = supplied_arr
                    return supplied_arr.copy()

                detection_input = precomputed
                result = self.process_array(
                    loaded.rgb,
                    context=context,
                    detection=detection_input,
                    detector=active_detector,
                    backend=active_backend,
                    fallback_mask_provider=fallback_for_image,
                )

                if mask_mode == "reuse":
                    if detection_input is None:
                        if result.detection.source == "manual":
                            # A manual fallback was drawn after the auto mask hit the cap.
                            manual_cache[shape] = result.detection.mask.copy()
                        else:
                            auto_cache[shape] = _copy_detection(result.detection)
                    elif used_provider_mask or result.detection.source == "manual":
                        manual_cache[shape] = result.detection.mask.copy()

                output_path: Optional[Path] = None
                if out_root is not None:
                    if relative_root is not None:
                        try:
                            relative = path.resolve().relative_to(relative_root.resolve())
                        except ValueError:
                            relative = Path(path.name)
                    else:
                        relative = Path(path.name)
                    output_path = out_root / relative.with_name(f"{path.stem}_no_watermark{path.suffix}")
                    save_image(
                        output_path,
                        result.image,
                        metadata=loaded.metadata,
                        alpha=loaded.alpha,
                        quality=self.config.quality,
                        lossless_webp=self.config.lossless_webp,
                    )
                result = replace(result, input_path=path, output_path=output_path, metadata=loaded.metadata)
                report.items.append(BatchItem(input_path=path, output_path=output_path, result=result))
                emit(
                    ProgressEvent(
                        index=index, total=total, path=str(path), status="ok",
                        message=f"passes={result.passes}, tiles={result.tiles}",
                    )
                )
            except Exception as exc:
                logger.warning("Batch item failed: %s: %s", path, exc)
                report.failures.append(BatchFailure(path=path, error=str(exc)))
                emit(ProgressEvent(index=index, total=total, path=str(path), status="failed", message=str(exc)))
        return report


class LegacyWatermarkRemover:
    """Small compatibility wrapper for callers of the old ``WatermarkRemover`` class."""

    def __init__(self, algorithm: str = "telea") -> None:
        if algorithm == "mixed":
            raise ValueError("The fake 'mixed' algorithm was removed. Choose lama, alpha, telea, ns or sd.")
        if algorithm == "ai":
            raise ValueError("The fake 'ai' algorithm was removed. Use backend 'lama' instead.")
        self.pipeline = WatermarkPipeline(detector="manual", backend=algorithm)

    def remove_watermark(
        self,
        image_path: str,
        mask_path: Optional[str] = None,
        output_path: Optional[str] = None,
        interactive: bool = False,
    ) -> str:
        if mask_path:
            detector = create_detector("manual", mask_path=mask_path)
        else:
            detector = create_detector("manual", allow_interactive=interactive)
        result = self.pipeline.process_file(
            image_path, output_path=output_path, detector=detector
        )
        assert result.output_path is not None
        return str(result.output_path)

    def batch_process(
        self,
        input_dir: str,
        output_dir: Optional[str] = None,
        mask_dir: Optional[str] = None,
        recursive: bool = False,
    ) -> List[str]:
        from .io.image_io import find_images, load_mask

        files = find_images(input_dir, recursive=recursive)
        out_root = Path(output_dir) if output_dir else Path(input_dir) / "watermark_removed"

        def provider(rgb: np.ndarray, path: Path) -> Optional[np.ndarray]:
            if not mask_dir:
                return None
            for name in (f"{path.stem}_mask.png", f"{path.stem}_mask{path.suffix}", f"{path.stem}.png"):
                candidate = Path(mask_dir) / name
                if candidate.exists():
                    return load_mask(candidate, expected_shape=rgb.shape[:2])
            return None

        report = self.pipeline.process_batch(
            files, output_dir=out_root, relative_to=input_dir,
            mask_mode="reuse", mask_provider=provider,
        )
        return [str(item.output_path) for item in report.items if item.output_path]
