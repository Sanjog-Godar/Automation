# Watermark Remover v2 - Results Report

## Scope and sample note

The request describes an attached game-base screenshot with a faint, semi-transparent,
diagonal, repeated "BASE" watermark. **No sample image was present in the message or
in the workspace**, so I could not measure that specific file.

To still verify the pipeline end to end, I generated a synthetic sample that matches
the description:

- 960 x 600 textured game-style scene (sky, horizon, grass, buildings, rocks, lines).
- Repeated diagonal text `BASE`, rotated 28 degrees.
- White overlay with opacity 0.35, so the true per-pixel alpha is `0.35 * text coverage`.
- 24 frames with the same watermark and different random backgrounds for the `diff`
  detector. Frame 0 is the evaluated "before" image.

The numbers below are for this synthetic sample only. They are not a claim about
your attached screenshot. To get its real before/after numbers, run the tool with the
commands at the end of this report.

## Environment

- Windows 10, Python 3.9.0
- NumPy 2.0.2, OpenCV 4.13.0, Pillow 11.3.0, scikit-image 0.24.0
- PyTorch 2.8.0+cpu, `torch.cuda.is_available() == False`
- LaMa: `simple-lama-inpainting` 0.1.0 with `big-lama.pt`, running on CPU

## Synthetic before/after results

All methods used the same `diff` auto mask (unless noted). "Changed outside mask"
counts pixels outside the estimated mask that differ from the input after the run.

| Image / method | PSNR (dB) vs clean | SSIM vs clean | Mean abs error (all pixels) | Time | Changed outside mask |
| --- | ---: | ---: | ---: | ---: | ---: |
| Before (watermarked input) | 25.710 | 0.93853 | 3.281 | - | - |
| Telea fallback (scratches only) | 29.009 | 0.95204 | 1.542 | 0.52 s | 0 |
| Alpha backend + LaMa residuals | **33.345** | **0.97766** | **1.240** | 0.39 s* | 0 |
| LaMa backend | 31.087 | 0.95343 | 1.295 | 23.61 s | 0 |

\* In the 960 x 600 benchmark, alpha inversion produced no clipped residual pixels,
so LaMa was not called for the alpha row and the time is only the inverse-blend cost.
The residual path was verified separately (see "What was run" below).

Mask and alpha estimation (`diff`, 24 frames, 5.67 s):

| Metric | Value |
| --- | ---: |
| Estimated mask coverage | 9.21% of the image |
| True coverage (`alpha > 0.05`) | 7.35% of the image |
| Mask IoU vs true coverage | 0.798 |
| Estimated alpha mean on true core (`alpha > 0.30`) | 0.306 |
| True alpha mean on true core | 0.348 |

The estimated mask stays below the 30% cap. The mean alpha on core text pixels is
slightly conservative (0.306 vs 0.348). All three backends leave zero pixels changed
outside the estimated mask.

## Visual check

I viewed the downscaled `samples/benchmark/comparison_preview.jpg` contact sheet.
It has six panels: watermarked input, diff mask overlay, Telea fallback, alpha + LaMa
residuals, LaMa backend, and clean ground truth.

Observed in that sheet:

- The input shows repeated diagonal `BASE` text across the scene.
- The red diff-mask overlay covers the visible text, including parts over sky, grass
  and buildings.
- The alpha result looks close to the clean ground truth; the repeated text is not
  visibly present at the preview size.
- The Telea panel leaves obvious smears and copied shapes where text crossed texture
  and building edges.
- The LaMa panel removes the text but visibly changes some building and object edges
  inside the mask (for example the building/window shapes in the upper middle and
  right). That matches its lower PSNR/SSIM than alpha on this synthetic set.

Full-size files are in `samples/benchmark/`:

- `clean.png`, `watermarked.png`
- `diff_mask.png`, `diff_mask_overlay.png`
- `result_telea.png`, `result_alpha.png`, `result_lama.png`
- `comparison.png` (full-size sheet), `comparison_preview.jpg` (downscaled)

I did not view the Tkinter GUI itself as an image. Its behaviour was checked with a
programmatic smoke test (see below).

## What was run and what passed

- `pytest -q`: **46 tests passed**. Coverage includes: auto mask cap and manual
  fallback, tile planning and overlapping tiles, exact unchanged pixels outside the
  mask with `PSNR = inf`, global-processing removal, alpha inversion, clipped
  residuals sent only to the residual backend, extra passes only on detected
  residuals, PIL metadata round trips (PNG, JPEG, WebP, TIFF), text polygon parsing,
  manual mask loading, Florence result parsing with a fake model, `diff` estimation on
  synthetic frames, batch reuse and failure reports, CLI smoke cases, and GUI
  undo/redo state.
- `python scripts/benchmark_synthetic.py`: **succeeded**; wrote the table above,
  `benchmark_results.json`, and the images in `samples/benchmark/`.
- `python scripts/gui_smoke.py`: **GUI_SMOKE_OK**. It opened a real Tk window, loaded
  a synthetic image, drew a mask, ran undo/redo, zoom, pan, mask PNG save/load,
  overlay toggle, worker-thread processing with Telea, and rendered the before/after
  slider. It also ran the batch path on two same-size images and one broken file:
  the drawn mask was reused, progress reached 2, and the failure report appeared
  through a stubbed message box. No global `bind_all` wheel binding was present.
- CLI single-image `diff + alpha` on a synthetic 24-frame set: **exit 0**; this run
  hit 60 residual pixels and loaded real LaMa on CPU successfully.
- CLI batch `diff + alpha --mask-mode reuse` on 16 small synthetic frames: **exit 0**,
  16/16 succeeded. This run hit the real LaMa residual path on every frame (about
  1580-2010 residual pixels per frame), so that path is verified with real LaMa.

## Fixed problems from the request

| Requested fix | Status in the refactor |
| --- | --- |
| Replace `_auto_detect_watermark` that masked ~95% of busy images | Removed. Detection is fully pluggable (`manual`, `text`, `florence`, `diff`). No edge/variance/outlier auto detector remains. |
| Remove fake `ai` algorithm and false GPU docstring claims | Removed. Only real backends remain: LaMa, alpha, Telea/NS, optional SD. `ai` and `mixed` are rejected. GPU use is real torch device selection and is logged/selected only when available. |
| Stop whole-image denoise/sharpen/colour matching | Removed entirely. Only masked pixels are replaced, then blended with a feathered mask. |
| Telea/NS cannot handle large semi-transparent text | Kept as labelled scratches-only fallbacks; LaMa and alpha are the real paths for large text. |
| Pluggable mask generation via `--detector` | `manual`, `text` (PaddleOCR/CRAFT), `florence` (Florence-2 + optional SAM), `diff` (median gradients). See the unverified list below. |
| Auto mask capped at ~30%, warn and fall back to manual | Implemented for all automatic detectors. CLI opens the brush when interactive fallback is allowed; GUI warns and switches to manual mode; batch CLI can fall back and reuse the drawn mask per size. |
| Backends via `--backend`: lama, alpha, telea/ns, optional sd | Implemented. Alpha uses `J = (I - alpha*W)/(1 - alpha)` and sends only clipped residuals to LaMa. SD is off unless explicitly selected. IOPaint's LaMa is an optional implementation branch. |
| Never modify pixels outside the feathered mask | Enforced by pasting only mask pixels and compositing with the feathered mask. Tests assert `PSNR = inf` outside the mask. |
| Remove global pre/post processing | Done; no global pre/post step exists. |
| Tiled processing around mask components | Done: connected mask regions get padded crops; large regions split into overlapping windows no larger than `--tile-size`. |
| Preserve alpha, EXIF/ICC, format, DPI; PIL save with quality | Done with PIL. Alpha, EXIF, ICC, DPI and format round-trip tests pass. WebP DPI is stored in EXIF resolution tags because WebP has no DPI field. |
| Multiple passes only if residual detection finds leftovers | Done, capped by `--max-passes`; tests cover zero residual, too-small residual and detected residual. |
| GUI: before/after slider, mask overlay toggle, undo/redo, zoom/pan | Implemented and covered by the GUI smoke test (not visually inspected). |
| GUI worker threads update Tk only via `root.after` | Workers push events to a queue; a `root.after` poll updates Tk on the main thread. |
| Batch reuse one mask per size or per-image; progress and failure report | Implemented in pipeline, CLI and GUI; tested for reuse, per-image and failures. |
| Fix global `bind_all` mouse-wheel handler | Removed. Mouse wheel is bound recursively on the left panel only; the canvas has its own zoom wheel binding. |
| Split into `detectors/`, `backends/`, `io/`, `gui/`, `cli.py` | Done inside the `watermark_tool` package. `watermark_remover.py` is a compatibility entry point. |
| `pyproject.toml` extras `[lama]`, `[florence]`, `[sd]`, `[gui]` plus lazy loading, caching and clear errors | Done. Also added `[text]`, `[text-craft]` and `[test]`. Lazy imports and missing-dependency messages are implemented. Models are cached by their libraries (torch/Hugging Face cache); `diff` caches per image size. |
| Type hints, docstrings, logging, pytest tests and synthetic PSNR/SSIM test | Done; 46 tests pass. |
| README and short report | This file and `README.md` in this folder. |

## Implemented but NOT verified here

These paths exist in code and pass import/parse-level tests where applicable, but
their models or packages were not installed or exercised:

- **PaddleOCR / CRAFT text detector**: parser and polygon mask logic are tested with
  fake engines, including PaddleOCR 2.x-style and 3.x-style outputs. No real OCR
  model was run. A faint watermark may be missed by OCR.
- **Florence-2 + SAM**: result extraction and mask generation are tested with a fake
  model subclass. No real Florence-2 or SAM weights were downloaded or run.
- **Stable Diffusion backend**: diffusers is not installed here. The backend was not
  executed. Expect a large download and slow CPU inference if CUDA is unavailable.
- **IOPaint LaMa branch**: `simple-lama-inpainting` was used. `--lama-impl iopaint`
  was not run.
- **CUDA execution**: no CUDA device was available. Device selection resolves to CPU
  here; the CUDA branch was not measured.
- **Real attached sample**: not available in the workspace, so it was not processed.
- **Manual GUI interaction**: the GUI smoke test calls the same methods as the
  controls, but I did not click through dialogs, brush strokes or batch failure
  message boxes by hand. The open question is only the interactive Tk event handling,
  not the processing pipeline.

## Reproduce

```bash
pip install -e ".[lama,test]"
pytest -q
python scripts/benchmark_synthetic.py
python scripts/gui_smoke.py
```

To run on your own image:

```bash
# 1) Draw a manual mask in the brush window, then remove it with LaMa:
python watermark_remover.py your_image.png --detector manual --interactive --backend lama -o your_image_clean.png

# 2) Or estimate mask+alpha from a folder of same-watermark frames:
python watermark_remover.py your_image.png \
  --detector diff --diff-dir frames_folder --backend alpha \
  -o your_image_clean.png --mask-out your_image_mask.png

# 3) Or open the GUI:
python watermark_remover.py
```

For the best `alpha` result, use a folder of at least 15-30 same-size frames that
share the watermark and have varied backgrounds.
