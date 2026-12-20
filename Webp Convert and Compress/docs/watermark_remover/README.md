# Watermark Remover (refactored v2)

A Python tool that removes **visible** watermarks from images. It is built from small
pluggable parts:

- **Detectors** produce a mask. `manual`, `text` (PaddleOCR/CRAFT), `florence`
  (Florence-2, optional SAM) and `diff` (multi-image median gradients).
- **Backends** remove the watermark inside the mask. `lama`, `alpha` (inverse alpha
  blending plus LaMa on residuals), `telea`/`ns` (scratches-only fallbacks) and an
  optional `sd` (Stable Diffusion inpainting).
- **One pipeline** caps automatic masks, tiles large masks, runs extra passes only
  when residual detection finds leftovers, and composites with a feathered mask.
- **PIL image IO** keeps alpha, EXIF, ICC, DPI and format.
- **A Tkinter GUI** and a command line interface.

The old global auto detector and the fake `ai` / `mixed` algorithms were removed.
Telea and Navier-Stokes are labelled **scratches only**. Nothing here claims GPU or
AI behaviour that is not actually implemented.

## What was verified on this machine

Verified by tests and runs in this repository:

- `manual` masks (brush UI code, explicit masks, mask PNG load/save).
- `diff` detector on a synthetic set of same-watermark frames.
- `alpha` and `lama` backends, including real LaMa on CPU through
  `simple-lama-inpainting` (model `big-lama.pt`).
- `telea` fallback.
- CLI single-image and batch paths.
- PIL metadata round trips for PNG, JPEG, WebP and TIFF.
- Tkinter GUI smoke test: window creation, loading, mask edit, undo/redo, zoom/pan,
  worker-thread processing, before/after slider rendering, and the batch path
  (mask reuse, progress and failure report with a broken file).

Implemented but **not executed here** because the optional packages/models were not
installed:

- `text` detector with PaddleOCR or CRAFT.
- `florence` detector with Florence-2 and SAM.
- `sd` backend with diffusers Stable Diffusion inpainting.
- IOPaint's LaMa implementation (`--lama-impl iopaint`).
- A CUDA run. The test machine reported `torch.cuda.is_available() == False` and
  the benchmark used CPU. The code selects CUDA only when torch reports it.

No sample image was attached to the request in this workspace. The report therefore
uses a generated synthetic sample with the described watermark style. Run the tool
on your real image with the commands below.

## Project layout

```
watermark_remover.py          compatibility entry point: python watermark_remover.py ...
pyproject.toml                package, extras and console script
watermark_tool/
  cli.py                      argument parser and command line logic
  pipeline.py                 detection -> tiled removal -> composite, batch mode
  masking.py                  mask conversion, dilation, feathering, tiles, compositing
  errors.py                   clear error types, including missing optional packages
  synthetic.py                synthetic scenes/watermarks used by tests and benchmark
  detectors/
    base.py                   Detector interface, result types, polygon/box helpers
    manual.py                 explicit mask, mask PNG, OpenCV brush window
    text.py                   PaddleOCR and CRAFT text boxes -> polygon masks
    florence.py               Florence-2 open-vocabulary detection, optional SAM
    diff.py                   median-gradient watermark estimation, alpha matte
  backends/
    base.py                   InpaintBackend interface
    lama.py                   LaMa via simple-lama-inpainting or IOPaint
    alpha.py                  J = (I - alpha*W)/(1 - alpha), LaMa on clipped residuals
    classical.py              Telea and Navier-Stokes (scratches only)
    sd.py                     optional diffusers SD inpainting
  io/
    image_io.py               PIL load/save, metadata, mask PNG, file discovery
  gui/
    app.py                    Tkinter application
    state.py                  undo/redo mask history (Tk-free, unit tested)
docs/watermark_remover/
  README.md                   this file
  REPORT.md                   before/after results and verification notes
  benchmark_results.json      machine-readable benchmark results
samples/benchmark/            synthetic before/after images and comparison sheet
scripts/
  benchmark_synthetic.py      regenerates the benchmark and report numbers
  gui_smoke.py                non-interactive GUI smoke test
tests/                        pytest suite
```

## Install

Python 3.9 or newer is required.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate

pip install -e .                 # core: numpy, opencv-python, Pillow
pip install -e ".[gui]"          # Tkinter GUI deps (Tk itself is a system package on Linux)
pip install -e ".[lama]"         # LaMa backend: torch + simple-lama-inpainting
pip install -e ".[test]"         # pytest + scikit-image for SSIM/benchmark
```

Other extras:

| Extra | What it enables | Notes |
| --- | --- | --- |
| `lama` | `--backend lama` and LaMa residuals in `--backend alpha` | First run downloads `big-lama.pt` (about 200 MB) into the torch cache. Set `LAMA_MODEL` or `--lama-model` to use a local file. |
| `florence` | `--detector florence`, optional `--sam` | Downloads Florence-2 and SAM weights on first use. |
| `text` | `--detector text --text-engine paddleocr` | Downloads PaddleOCR/PaddlePaddle model weights. |
| `text-craft` | `--detector text --text-engine craft` | Downloads CRAFT weights. |
| `sd` | `--backend sd` | Large diffusers model, slow on CPU, off by default. |
| `gui` | Tkinter GUI | On Debian/Ubuntu: `sudo apt install python3-tk`. |
| `test` | `pytest` and the benchmark | Also needs `[lama]` for the LaMa part of the benchmark. |

For CUDA, install a CUDA-enabled PyTorch build that matches your driver **before**
installing the extras. The code uses CUDA only if `torch.cuda.is_available()` is true.
Missing packages produce an error that names the extra to install. IOPaint is not
installed by an extra: `pip install iopaint` and use `--lama-impl iopaint`.

## Quick start: GUI

```bash
python watermark_remover.py
# or
python -m watermark_tool
```

1. Click **Open Image(s)**. Multiple files fill the batch queue.
2. Select a detector: `manual`, `text`, or `florence`.
   - `manual`: left-drag draws, right-drag erases. **Detect Mask** is not needed.
   - `text` / `florence`: select the detector and click **Detect Mask**, or leave the
     mask empty and click **Process Current** to detect and remove in one run.
3. Select a backend: `lama`, `alpha`, `telea`, `ns`, or `sd`.
   - `telea` and `ns` are scratches-only fallbacks.
   - `alpha` needs an alpha matte and watermark colour. Those come from the CLI
     `diff` detector, so `alpha` is normally a CLI workflow. A plain manual mask
     with `alpha` gives a clear error instead of a fake result.
4. Click **Process Current**. Use the **Before / After** slider below the canvas:
   left side shows the original, right side shows the result. At the far right the
   whole view is the result; at the far left it is the original.
5. Use **Show mask overlay**, **Undo** / **Redo** (Ctrl+Z / Ctrl+Y), **Load PNG** and
   **Save PNG** for masks, and **Save Current** for the result.
6. Batch:
   - **Batch mask**: `reuse` detects once per image size; `per-image` detects for each
     image. A drawn/loaded mask is reused for every image of the same size.
   - **Process All (Batch)** runs in a worker thread, shows progress, and shows a
     failure report at the end.
   - **Save All** writes `<name>_no_watermark.<ext>` files to a folder.

Canvas controls: mouse wheel zooms, middle-drag or Ctrl+left-drag pans. Mouse-wheel
scrolling of the left settings panel is bound only on that panel; there is no global
`bind_all` handler. Tk widgets are updated only on the main thread through a queue
polled with `root.after`.

If an automatic mask covers more than 30% of the image, the GUI warns and switches
to manual mode. Draw a mask or load a mask PNG, then process again.

## Command line usage

Run `python watermark_remover.py --help` for all options. The default detector is
`manual`; the default backend is `lama`.

### Manual mask PNG (no extra detector dependencies)

```bash
python watermark_remover.py photo.png --detector manual --mask-in mask.png --backend lama -o cleaned.png
```

Mask convention: white/selected pixels are removed, black pixels are untouched.
`--mask-out used_mask.png` saves the final mask. With a manual mask that covers more
than 30% of the image, the cap does not apply; the cap is for automatic masks.

### Interactive OpenCV brush window

```bash
python watermark_remover.py photo.png --detector manual --interactive --backend lama
```

Left-drag paints, right-drag erases, mouse wheel changes brush size, `R` clears,
`S` or Enter accepts, `Esc` cancels. Use `--no-interactive` to forbid opening a
brush window; in that case a too-large automatic mask fails with a clear error.

### Text detector (PaddleOCR or CRAFT)

```bash
pip install -e ".[text]"
python watermark_remover.py photo.png --detector text --text-engine paddleocr --backend lama

pip install -e ".[text-craft]"
python watermark_remover.py photo.png --detector text --text-engine craft --backend lama
```

Text boxes become polygon masks and are dilated by 4 pixels by default
(`--dilate-px` changes it). `--min-confidence` and `--keywords "base,watermark"`
filter detections. OCR masks **all** matching text, so a screenshot with menus and
HUD text may exceed the 30% cap and fall back to manual. Faint low-contrast
watermarks may not be detected by OCR at all.

### Florence-2 open-vocabulary detector

```bash
pip install -e ".[florence]"
python watermark_remover.py photo.png --detector florence --backend lama
python watermark_remover.py photo.png --detector florence --sam --backend lama
```

Prompts default to `watermark,text overlay` (`--florence-prompts` changes them).
`--sam` refines each detected box with a SAM mask. The base model is
`microsoft/Florence-2-base`; use `--florence-model` to choose another checkpoint.
The detector runs on CUDA when available, else CPU.

### Multi-image `diff` detector and `alpha` backend

Use this when many same-size images share one visible watermark and the backgrounds
differ between images. The detector takes the pixel-wise median of image gradients
(Dekel et al.), integrates it with a Poisson solve, and derives a mask, alpha matte
and watermark colour. The `alpha` backend then computes

```
J = (I - alpha * W) / (1 - alpha)
```

and sends only clipped residual pixels to LaMa.

```bash
# Single image using a folder of frames for estimation
python watermark_remover.py frames/scene_00.png \
  --detector diff --diff-dir frames --backend alpha -o cleaned/scene_00.png

# Batch: reuse one estimate per image size
python watermark_remover.py --batch frames --detector diff --backend alpha \
  --mask-mode reuse -o cleaned

# Batch with LaMa instead of alpha inversion
python watermark_remover.py --batch frames --detector diff --backend lama -o cleaned_lama
```

`diff` needs at least 3 same-size images (default `--diff-min-images 3`; more images
usually give a cleaner estimate; default `--diff-max-images 24`). The estimate is
computed at up to 1600 px on the long side (`--diff-max-side`) and resized back.
Tune with `--diff-threshold`, `--diff-gradient-floor` and
`--diff-background-percentile`.

Limits of `diff`:

- Shared static background structure (for example a fixed HUD or grid present in
  every frame) can leak into the estimate. Use frames with varied backgrounds.
- The current estimator assumes a bright/light watermark added over the scene.
- Images larger than `--diff-max-side` are estimated at reduced resolution.
- `diff` is not a selectable detector in the GUI. Use the CLI for `alpha`.

### Fast fallbacks (scratches only)

```bash
python watermark_remover.py photo.png --detector manual --mask-in mask.png --backend telea
python watermark_remover.py photo.png --detector manual --mask-in mask.png --backend ns
```

These use OpenCV Telea / Navier-Stokes with radius 3. They are fast but smear large
semi-transparent text. They are kept only as fallbacks for scratches and thin marks.

### Optional Stable Diffusion backend

```bash
pip install -e ".[sd]"
python watermark_remover.py photo.png --detector manual --mask-in mask.png \
  --backend sd --device cuda --sd-steps 25 --sd-seed 0
```

Off by default. It uses `runwayml/stable-diffusion-inpainting` by default
(`--sd-model` changes it). It is slow on CPU and was not run on this machine.

### Batch options

```bash
python watermark_remover.py --batch INPUT_DIR [-o OUTPUT_DIR] [--recursive] \
  [--detector ...] [--backend ...] [--mask-mode reuse|per-image]
```

- `reuse` (default): detect once per image size and reuse that mask/estimate for all
  images of that size.
- `per-image`: run the detector for every image.
- Default output folder: `INPUT_DIR/watermark_removed`. File names are
  `<stem>_no_watermark<suffix>`; relative subfolders are kept with `--recursive`.
- Progress and failures are logged. The exit code is 0 when all items succeed, 1 when
  some items fail, and 2 for a setup or fatal error.
- With `--interactive`, a too-large automatic mask opens the brush as a fallback and
  the drawn mask is reused for later images of the same size in `reuse` mode.

## Quality rules implemented

1. **No changes outside the mask.** Each backend is called on a crop and only pixels
   inside that crop's binary mask are copied back. The final image is
   `original * (1 - m) + result * m` with a Gaussian-feathered float mask `m`.
   Pixels outside the binary mask are copied from the original exactly, and the test
   suite checks `PSNR = inf` outside the mask.
2. **No global denoise, sharpen or colour matching.** Those old steps were removed.
   Only masked pixels change.
3. **Tiling.** Connected mask regions are padded with context. Regions larger than
   `--tile-size` are split into overlapping windows. Each crop is inpainted and pasted
   back only where its mask is set. Defaults: tile 768, padding 64, overlap 32.
4. **Metadata.** PIL is used for saving. Alpha is kept for PNG, WebP and TIFF. EXIF,
   ICC profile, DPI and format are preserved. WebP has no DPI field, so DPI is stored
   in EXIF resolution tags and read back from there. When converting an alpha image to
   JPEG, alpha is flattened on white because JPEG has no alpha channel. `--quality`
   and `--lossless-webp` control the encoder (unlike `cv2.imwrite` on WebP).
5. **Extra passes only on residuals.** After a pass, the pipeline either asks the
   detector to re-check the result (text/Florence support this) or uses a supplied
   residual function. A new pass runs only when the residual overlaps the old mask
   and is at least 3% of it. `--max-passes` defaults to 2; `--no-residual-check`
   disables the re-check.

## Tests and benchmark

```bash
pip install -e ".[test]"
pytest -q

# Needs LaMa and scikit-image; regenerates samples/benchmark and benchmark_results.json
pip install -e ".[lama,test]"
python scripts/benchmark_synthetic.py

# Brief Tk window smoke test; no dialogs are opened on the success path
python scripts/gui_smoke.py
```

The test suite covers: mask area cap and manual fallback, tiled processing, exact
unchanged pixels outside the mask (`PSNR = inf`), alpha inversion, residual passes,
PNG/JPEG/WebP/TIFF alpha/EXIF/ICC/DPI handling, text polygon parsing, manual mask
loading, Florence result parsing (with a fake model), diff estimation on synthetic
frames, batch reuse/failure reports, CLI smoke cases and GUI undo/redo state.
The synthetic end-to-end test overlays a semi-transparent rotated `BASE` watermark
on a textured scene and asserts PSNR/SSIM improvements.

## Known limitations

- Inpainting invents plausible content; it cannot recover the exact pixels that the
  watermark hid. Large opaque watermarks will always leave some reconstruction.
- The automatic mask cap is 30% by default. Use `--max-mask-area` to change it.
- `diff` needs several aligned images with varied backgrounds and a light watermark.
- OCR and Florence depend on optional models and may miss faint or unusual watermarks.
  The manual brush or mask PNG is the reliable fallback.
- The GUI was smoke-tested programmatically; the optional detector/backend error
  dialogs and mouse interactions were not clicked through by hand in this session.
- GPU support is implemented through torch device selection but was not exercised
  here.

See `REPORT.md` for the synthetic before/after numbers and what was not verified.
