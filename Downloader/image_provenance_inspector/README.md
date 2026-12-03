# Image Provenance Inspector

A cross-platform desktop GUI app (Tkinter + Pillow + NumPy + ExifTool) to inspect image metadata (`EXIF`, `XMP`, `IPTC`, `C2PA/JUMBF`, `PNG` text chunks) for AI/provenance markers, save metadata-cleaned privacy copies, verify pixel identity, trace editing timelines, and batch-clean folders.

## Features

- **Metadata Inspector**: Calls `exiftool -a -G1 -j` and highlights provenance/AI-related tags (`DigitalSourceType`, `trainedAlgorithmicMedia`, `CreatorTool`, `c2pa`, `jumbf`, `Content Credentials`, `parameters`, `Software`) in orange, with a filter checkbox and plain-language verdict.
- **Drag & Drop**: Supports `tkinterdnd2` if installed, with graceful fallback to the **Open Image** button (JPG, PNG, WEBP).
- **Clean & Save Workflow**:
  - **Save Privacy Copy**: Re-encodes pixels only (applying EXIF orientation first via `ImageOps.exif_transpose`) to `<name>_clean.<ext>` without overwriting the original.
  - **Clean & Save As...**: Choose between **Privacy clean (recommended)** (strips GPS, device/serial, timestamps, thumbnails, and prompt/parameter fields) and **Remove all metadata**, with optional **Keep color profile (ICC)**. Uses ExifTool lossless cleaning first on JPEG/privacy mode, falling back to Pillow (`quality=95`, `subsampling=0` for JPEG; `lossless=True` for WEBP).
  - **First-time Reminder Dialog**: Reminds users to follow platform disclosure rules for AI-generated/edited images, with an option to keep a backup of the original (enabled by default).
- **Compare Tab**: Side-by-side thumbnails, `numpy` max/mean pixel difference (`Visually identical` if `max diff <= 3`), and a before/after metadata report showing removed/remaining tags.
- **Timeline Tab**: Compare multiple editing steps in order to see which step introduced AI/provenance markers.
- **Batch Clean Tab**: Queue a folder of images, choose an output folder, and clean with progress tracking and a log panel.

## Important Limitations

- This tool **only reads file metadata**. It cannot detect invisible pixel watermarks (such as SynthID) or predict platform AI-detection classifier results.
- If a real photo is mislabeled, use the **Timeline** tab to find which editing step added the marker, then redo that step without AI tools or appeal through the platform.
- If an image is AI-generated or AI-edited, follow the disclosure rules of the platform, client, or publication you share it on.

## Setup

### 1. Install ExifTool

ExifTool must be installed and available on your `PATH`:

- **Windows**:
  ```powershell
  winget install OliverBetz.ExifTool
  ```
  *(or `choco install exiftool`)*
- **macOS**:
  ```bash
  brew install exiftool
  ```
- **Linux**:
  - Debian / Ubuntu:
    ```bash
    sudo apt install libimage-exiftool-perl
    ```
  - Fedora:
    ```bash
    sudo dnf install perl-Image-ExifTool
    ```

Verify installation:
```bash
exiftool -ver
```

### 2. Install Python Dependencies

```bash
python -m venv .venv
```

Activate the virtual environment and install packages:

- **Windows (PowerShell)**:
  ```powershell
  .\.venv\Scripts\Activate.ps1
  pip install -r requirements.txt
  ```
- **macOS / Linux**:
  ```bash
  source .venv/bin/activate
  pip install -r requirements.txt
  ```

*(Optional)* Enable drag-and-drop:
```bash
pip install tkinterdnd2
```

### 3. Run the App

```bash
python app.py
```
