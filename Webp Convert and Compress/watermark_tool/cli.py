"""Command line interface for the watermark removal tool."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from .backends import BACKEND_NAMES, create_backend
from .detectors import DETECTOR_NAMES, DetectionContext, create_detector, draw_mask_interactive
from .errors import DetectionError, MaskCapExceeded, WatermarkToolError
from .io.image_io import find_images, make_output_path, save_mask
from .pipeline import PipelineConfig, ProgressEvent, WatermarkPipeline

logger = logging.getLogger("watermark_tool")

PROGRAM_DESCRIPTION = (
    "Remove visible watermarks from images. Mask detectors: manual, text (PaddleOCR/CRAFT), "
    "florence (Florence-2 +/- SAM), diff (multi-image median gradients). Backends: lama, "
    "alpha (inverse blending + LaMa residuals), telea/ns (scratches only), sd (optional)."
)


def _csv(text: Optional[str]) -> List[str]:
    return [part.strip() for part in (text or "").split(",") if part.strip()]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="watermark-remover",
        description=PROGRAM_DESCRIPTION,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python watermark_remover.py                         # open the Tkinter GUI\n"
            "  python watermark_remover.py -i photo.png --detector manual --backend lama\n"
            "  python watermark_remover.py photo.png -m mask.png --backend lama -o clean.png\n"
            "  python watermark_remover.py photo.png --detector text --backend lama\n"
            "  python watermark_remover.py --batch frames --detector diff --backend alpha -o cleaned\n"
            "  python watermark_remover.py --batch frames --detector florence --backend lama\n"
        ),
    )
    parser.add_argument("image", nargs="?", help="Input image path (single-image mode)")
    parser.add_argument("-b", "--batch", metavar="INPUT_DIR", help="Process every image in this folder")
    parser.add_argument("-o", "--output", help="Output file (single image) or output folder (batch)")
    parser.add_argument("--gui", action="store_true", help="Open the Tkinter GUI")
    parser.add_argument("--no-gui", action="store_true", help="Never open the GUI; require image or --batch")

    # Mask generation
    parser.add_argument("--detector", choices=DETECTOR_NAMES, default="manual",
                        help="Mask source (default: manual)")
    parser.add_argument("-m", "--mask-in", metavar="PNG", help="Manual mask PNG (white = remove); implies manual detector")
    parser.add_argument("--mask-out", metavar="PNG", help="Save the mask used by a single-image run")
    parser.add_argument("-i", "--interactive", action="store_true",
                        help="Open the OpenCV brush window when no mask is supplied")
    parser.add_argument("--no-interactive", action="store_true",
                        help="Never open a brush window; fail with a clear error instead")
    parser.add_argument("--dilate-px", type=int, default=None,
                        help="Extra mask dilation in pixels (default: detector's own, 4 for text/Florence)")

    # Text detector
    parser.add_argument("--text-engine", choices=["paddleocr", "craft"], default="paddleocr",
                        help="OCR/text engine for --detector text (default: paddleocr)")
    parser.add_argument("--lang", default="en", help="PaddleOCR language code (default: en)")
    parser.add_argument("--min-confidence", type=float, default=0.3, help="Minimum OCR confidence (default: 0.3)")
    parser.add_argument("--keywords", help="Comma-separated words; keep only OCR boxes whose text contains one")

    # Florence detector
    parser.add_argument("--florence-model", default="microsoft/Florence-2-base",
                        help="Florence-2 model id (default: microsoft/Florence-2-base)")
    parser.add_argument("--florence-prompts", default="watermark,text overlay",
                        help="Comma-separated open-vocabulary prompts (default: watermark,text overlay)")
    parser.add_argument("--sam", action="store_true", help="Refine Florence boxes with SAM masks")
    parser.add_argument("--sam-model", default="facebook/sam-vit-base", help="SAM model id for --sam")

    # Diff detector
    parser.add_argument("--diff-dir", metavar="DIR",
                        help="Folder of same-watermark images for --detector diff (single-image mode)")
    parser.add_argument("--diff-max-images", type=int, default=24, help="Maximum images used by diff (default: 24)")
    parser.add_argument("--diff-min-images", type=int, default=3, help="Minimum same-size images for diff (default: 3)")
    parser.add_argument("--diff-max-side", type=int, default=1600, help="Estimate diff alpha at this maximum side")
    parser.add_argument("--diff-threshold", type=float, default=0.06, help="Alpha threshold for the diff mask (default: 0.06)")
    parser.add_argument("--diff-gradient-floor", type=float, default=0.02,
                        help="Soft threshold on median gradients (default: 0.02)")
    parser.add_argument("--diff-background-percentile", type=float, default=50.0,
                        help="Percentile treated as background when integrating gradients (default: 50)")

    # Backends
    parser.add_argument("--backend", choices=BACKEND_NAMES, default="lama",
                        help="Removal backend (default: lama). telea/ns are scratches-only fallbacks")
    parser.add_argument("--device", default="auto", help="auto, cpu, cuda or a torch device string (default: auto)")
    parser.add_argument("--lama-impl", choices=["auto", "simple", "iopaint"], default="auto",
                        help="LaMa implementation (default: auto: simple-lama-inpainting, then IOPaint)")
    parser.add_argument("--lama-model", help="Local big-lama TorchScript path for simple-lama-inpainting")
    parser.add_argument("--inpaint-radius", type=int, default=3, help="Telea/NS radius (default: 3); scratches only")
    parser.add_argument("--alpha-no-residual-inpaint", action="store_true",
                        help="Alpha backend: do not send clipped residuals to LaMa")
    parser.add_argument("--sd-model", default="runwayml/stable-diffusion-inpainting", help="Diffusers model id for --backend sd")
    parser.add_argument("--sd-prompt", default="clean detailed game background, natural textures, high quality")
    parser.add_argument("--sd-negative-prompt", default="text, watermark, letters, logo, blurry, low quality")
    parser.add_argument("--sd-steps", type=int, default=25, help="Stable Diffusion steps (default: 25)")
    parser.add_argument("--sd-guidance", type=float, default=7.0, help="Stable Diffusion guidance scale (default: 7.0)")
    parser.add_argument("--sd-seed", type=int, default=0, help="Stable Diffusion seed (default: 0)")

    # Quality / performance
    parser.add_argument("--max-mask-area", type=float, default=0.30,
                        help="Automatic masks above this image share fall back to manual (default: 0.30)")
    parser.add_argument("--feather", type=float, default=2.0, help="Gaussian feather sigma in pixels (0 = hard mask)")
    parser.add_argument("--mask-dilate", type=int, default=0, help="Extra dilation applied by the pipeline (default: 0)")
    parser.add_argument("--max-passes", type=int, default=2,
                        help="Maximum removal passes; extra passes run only when residual detection finds leftovers")
    parser.add_argument("--no-residual-check", action="store_true", help="Disable the residual re-check between passes")
    parser.add_argument("--tile-size", type=int, default=768, help="Maximum tile side sent to the backend (default: 768)")
    parser.add_argument("--tile-padding", type=int, default=64, help="Context padding around mask components (default: 64)")
    parser.add_argument("--tile-overlap", type=int, default=32, help="Overlap between split tiles (default: 32)")
    parser.add_argument("-q", "--quality", type=int, default=95, help="JPEG/WebP quality 1-100 (default: 95)")
    parser.add_argument("--lossless-webp", action="store_true", help="Save WebP without loss (alpha is always kept)")

    # Batch
    parser.add_argument("--mask-mode", choices=["reuse", "per-image"], default="reuse",
                        help="Batch: reuse one mask per image size (default) or detect for every image")
    parser.add_argument("-r", "--recursive", action="store_true", help="Batch: include subfolders")
    return parser


def _build_detector(args: argparse.Namespace, interactive: bool) -> object:
    if args.detector == "manual":
        return create_detector(
            "manual",
            mask_path=args.mask_in,
            allow_interactive=interactive and not args.no_interactive,
        )
    if args.detector == "text":
        return create_detector(
            "text",
            engine=args.text_engine,
            lang=args.lang,
            min_confidence=args.min_confidence,
            dilate_px=4 if args.dilate_px is None else max(0, int(args.dilate_px)),
            keywords=_csv(args.keywords) or None,
            device=args.device,
        )
    if args.detector == "florence":
        return create_detector(
            "florence",
            model_id=args.florence_model,
            prompts=_csv(args.florence_prompts) or None,
            use_sam=args.sam,
            sam_model_id=args.sam_model,
            dilate_px=4 if args.dilate_px is None else max(0, int(args.dilate_px)),
            device=args.device,
        )
    if args.detector == "diff":
        return create_detector(
            "diff",
            folder=args.diff_dir,
            recursive=args.recursive,
            max_images=args.diff_max_images,
            min_images=args.diff_min_images,
            max_side=args.diff_max_side,
            mask_threshold=args.diff_threshold,
            dilate_px=1 if args.dilate_px is None else max(0, int(args.dilate_px)),
            gradient_floor=args.diff_gradient_floor,
            background_percentile=args.diff_background_percentile,
        )
    raise WatermarkToolError(f"Unknown detector '{args.detector}'.")


def _build_backend(args: argparse.Namespace) -> object:
    if args.backend == "lama":
        return create_backend("lama", impl=args.lama_impl, device=args.device, model_path=args.lama_model)
    if args.backend == "alpha":
        return create_backend(
            "alpha",
            device=args.device,
            impl=args.lama_impl,
            residual_inpaint=not args.alpha_no_residual_inpaint,
        )
    if args.backend in ("telea", "ns"):
        return create_backend(args.backend, radius=args.inpaint_radius)
    if args.backend == "sd":
        return create_backend(
            "sd",
            model_id=args.sd_model,
            prompt=args.sd_prompt,
            negative_prompt=args.sd_negative_prompt,
            steps=args.sd_steps,
            guidance=args.sd_guidance,
            seed=args.sd_seed,
            device=args.device,
        )
    raise WatermarkToolError(f"Unknown backend '{args.backend}'.")


def _build_config(args: argparse.Namespace) -> PipelineConfig:
    return PipelineConfig(
        mask_dilate=max(0, int(args.mask_dilate)),
        max_mask_area=args.max_mask_area,
        feather=args.feather,
        max_passes=args.max_passes,
        residual_check=not args.no_residual_check,
        tile_size=args.tile_size,
        tile_padding=args.tile_padding,
        tile_overlap=args.tile_overlap,
        quality=args.quality,
        lossless_webp=args.lossless_webp,
    )


def _single_fallback(args: argparse.Namespace, name: str = "") -> object:
    def fallback(rgb: object, exc: MaskCapExceeded) -> object:
        if args.no_interactive:
            return None
        logger.warning("%s The automatic mask is too large. Opening the manual brush.")
        title = f"Manual fallback mask {name}".strip()
        try:
            fallback_mask = draw_mask_interactive(rgb, title=title)  # type: ignore[arg-type]
        except DetectionError as brush_error:
            raise exc from brush_error
        if fallback_mask is None or not fallback_mask.any():
            raise exc
        return fallback_mask

    return fallback


def _batch_fallback(args: argparse.Namespace) -> object:
    def fallback(rgb: object, exc: MaskCapExceeded, path: Path) -> object:
        if args.no_interactive:
            return None
        logger.warning("%s The automatic mask is too large for %s. Opening the manual brush.", exc, path.name)
        try:
            fallback_mask = draw_mask_interactive(rgb, title=f"Manual fallback mask {path.stem}")  # type: ignore[arg-type]
        except DetectionError as brush_error:
            raise exc from brush_error
        if fallback_mask is None or not fallback_mask.any():
            raise exc
        return fallback_mask

    return fallback


def _run_single(args: argparse.Namespace) -> int:
    image_path = Path(args.image)  # type: ignore[arg-type]
    if not image_path.is_file():
        raise WatermarkToolError(f"Image not found: {image_path}")
    if args.mask_in and args.detector != "manual":
        raise WatermarkToolError("--mask-in is a manual mask. Use --detector manual, or remove --mask-in.")
    detector = _build_detector(args, interactive=args.interactive)
    backend = _build_backend(args)
    pipeline = WatermarkPipeline(detector=detector, backend=backend, config=_build_config(args))
    if args.output:
        output_arg = Path(args.output)
        if output_arg.is_dir() or str(args.output).endswith(("/", "\\")):
            output_path = make_output_path(image_path, output_dir=output_arg)
        else:
            output_path = output_arg
    else:
        output_path = None
    context = DetectionContext(image_path=str(image_path))
    logger.info("Processing %s with detector=%s backend=%s", image_path.name, args.detector, args.backend)
    result = pipeline.process_file(
        image_path,
        output_path=output_path,
        context=context,
        fallback_mask_provider=_single_fallback(args, image_path.stem),  # type: ignore[arg-type]
    )
    if args.mask_out:
        save_mask(args.mask_out, result.mask)
        logger.info("Mask saved: %s", args.mask_out)
    assert result.output_path is not None
    logger.info(
        "Saved %s | mask %.1f%% | passes %d | tiles %d%s",
        result.output_path,
        result.mask_fraction * 100.0,
        result.passes,
        result.tiles,
        f" | auto mask {result.auto_mask_fraction:.1%} was replaced by manual" if result.auto_mask_fraction is not None else "",
    )
    return 0


def _run_batch(args: argparse.Namespace) -> int:
    input_dir = Path(args.batch)  # type: ignore[arg-type]
    if args.mask_in:
        raise WatermarkToolError("--mask-in is for a single image. For batch, use --mask-mode or draw a fallback mask.")
    if args.mask_out:
        raise WatermarkToolError("--mask-out is only for a single image.")
    files = find_images(input_dir, recursive=args.recursive)
    if not files:
        raise WatermarkToolError(f"No supported images found in {input_dir}")
    output_dir = Path(args.output) if args.output else input_dir / "watermark_removed"
    if output_dir.exists() and output_dir.is_file():
        raise WatermarkToolError(f"Batch output must be a folder, but {output_dir} is a file.")
    detector = _build_detector(args, interactive=args.interactive)
    backend = _build_backend(args)
    pipeline = WatermarkPipeline(detector=detector, backend=backend, config=_build_config(args))

    def progress(event: ProgressEvent) -> None:
        name = Path(event.path).name
        if event.status == "ok":
            logger.info("[%d/%d] OK   %s", event.index + 1, event.total, name)
        elif event.status == "failed":
            logger.warning("[%d/%d] FAIL %s: %s", event.index + 1, event.total, name, event.message)

    logger.info(
        "Batch: %d image(s), detector=%s backend=%s mask-mode=%s output=%s",
        len(files), args.detector, args.backend, args.mask_mode, output_dir,
    )
    report = pipeline.process_batch(
        files,
        output_dir=output_dir,
        relative_to=input_dir,
        mask_mode=args.mask_mode,
        progress_cb=progress,
        fallback_mask_provider=_batch_fallback(args) if args.interactive and not args.no_interactive else None,  # type: ignore[arg-type]
    )
    logger.info(
        "Batch complete: %d succeeded, %d failed (of %d). Output: %s",
        report.succeeded, report.failed, report.total, output_dir,
    )
    for failure in report.failures:
        logger.error("FAILED %s: %s", failure.path, failure.error)
    return 0 if not report.failures else 1


def _launch_gui() -> int:
    try:
        from .gui.app import main as gui_main
    except ImportError as exc:
        raise WatermarkToolError(f"The GUI needs Tkinter and Pillow: {exc}") from exc
    gui_main()
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point. Returns a process exit code."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.gui or (not args.image and not args.batch and not args.no_gui):
        if args.gui and (args.image or args.batch):
            parser.error("--gui cannot be combined with image or --batch.")
        try:
            return _launch_gui()
        except WatermarkToolError as exc:
            logger.error("%s", exc)
            return 2
    if not args.image and not args.batch:
        parser.error("Provide an image path, --batch INPUT_DIR, or --gui.")
    try:
        if args.batch:
            return _run_batch(args)
        return _run_single(args)
    except KeyboardInterrupt:
        logger.warning("Cancelled by user.")
        return 130
    except (WatermarkToolError, FileNotFoundError, NotADirectoryError, ValueError) as exc:
        logger.error("%s", exc)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
