"""
Image Provenance Inspector
A cross-platform Tkinter desktop GUI application to inspect image metadata
(EXIF, XMP, IPTC, C2PA/JUMBF, PNG text chunks) for AI/provenance markers,
compare metadata-cleaned privacy copies, trace editing timelines, and batch-clean folders.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageOps, ImageTk
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD  # type: ignore

    HAS_DND = True
except ImportError:
    DND_FILES = None
    TkinterDnD = None
    HAS_DND = False


SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}

PROVENANCE_KEYWORDS = (
    "digitalsourcetype",
    "trainedalgorithmicmedia",
    "creatortool",
    "c2pa",
    "jumbf",
    "content credentials",
    "parameters",
    "software",
)

PRIVACY_CLEAN_EXIFTOOL_ARGS = [
    "-gps:all=",
    "-SerialNumber=",
    "-InternalSerialNumber=",
    "-LensSerialNumber=",
    "-CameraSerialNumber=",
    "-BodySerialNumber=",
    "-Make=",
    "-Model=",
    "-UniqueCameraModel=",
    "-HostComputer=",
    "-OwnerName=",
    "-Artist=",
    "-Creator=",
    "-AllDates=",
    "-CreateDate=",
    "-ModifyDate=",
    "-DateTimeOriginal=",
    "-OffsetTime=",
    "-OffsetTimeOriginal=",
    "-OffsetTimeDigitized=",
    "-ThumbnailImage=",
    "-PreviewImage=",
    "-Parameters=",
    "-Prompt=",
    "-NegativePrompt=",
    "-Workflow=",
    "-UserComment=",
    "-ImageDescription=",
    "-PNG:Parameters=",
    "-PNG:Prompt=",
    "-PNG:Description=",
    "-PNG:Comment=",
    "-PNG:Software=",
    "-XMP-dc:Description=",
    "-XMP-xmp:CreatorTool=",
]

EXIFTOOL_INSTALL_HELP = (
    "ExifTool was not found on your system PATH.\n\n"
    "Install instructions:\n"
    "• Windows: winget install OliverBetz.ExifTool  (or choco install exiftool)\n"
    "• macOS:   brew install exiftool\n"
    "• Linux:   sudo apt install libimage-exiftool-perl  (Debian/Ubuntu)\n"
    "           sudo dnf install perl-Image-ExifTool    (Fedora)\n\n"
    "After installing, restart this application."
)

REMINDER_TEXT = (
    "Cleaned copies are meant for privacy and file cleanup. "
    "If an image is AI-generated or AI-edited, follow the disclosure rules "
    "of the platform, client or publication you share it on."
)

HELP_NOTES_TEXT = (
    "Important Limitations & Guidance\n"
    "────────────────────────────────────────────────────────\n\n"
    "1. Metadata Only:\n"
    "   This tool only reads file metadata (EXIF, XMP, IPTC, C2PA/JUMBF, "
    "PNG text chunks). It cannot detect invisible pixel watermarks "
    "(such as SynthID) or predict platform AI-classifier results.\n\n"
    "2. Troubleshooting Mislabeled Real Photos:\n"
    "   If a real photo is mislabeled as AI, use the Timeline tab to compare "
    "versions across your editing workflow and find which step added the "
    "marker. You can then redo that step without AI tools or appeal "
    "through the platform.\n\n"
    "3. Disclosure:\n"
    "   If an image is AI-generated or AI-edited, follow the disclosure "
    "rules of the platform, client, or publication you share it on."
)


@dataclass
class MetadataTag:
    """Represents a single metadata tag extracted by ExifTool."""

    group: str
    tag: str
    value: str
    is_provenance: bool = False


@dataclass
class InspectionResult:
    """Result of inspecting an image file with ExifTool."""

    file_path: Path
    tags: List[MetadataTag] = field(default_factory=list)
    total_tags: int = 0
    provenance_count: int = 0
    has_c2pa: bool = False
    verdict: str = ""
    error: Optional[str] = None


@dataclass
class ComparisonResult:
    """Result of pixel-level comparison between original and cleaned images."""

    max_diff: float
    mean_diff: float
    verdict: str
    is_identical: bool
    orig_size: Tuple[int, int]
    clean_size: Tuple[int, int]


@dataclass
class CleanOutcome:
    """Result of cleaning and saving an image copy."""

    output_path: Path
    method_used: str
    backup_path: Optional[Path] = None
    before_inspection: Optional[InspectionResult] = None
    after_inspection: Optional[InspectionResult] = None
    comparison: Optional[ComparisonResult] = None
    removed_tags: List[str] = field(default_factory=list)
    remaining_tags: List[MetadataTag] = field(default_factory=list)
    unremoved_provenance: List[MetadataTag] = field(default_factory=list)
    error: Optional[str] = None


def _subprocess_kwargs() -> Dict[str, Any]:
    """Return platform-specific subprocess kwargs (hides console window on Windows)."""
    kwargs: Dict[str, Any] = {}
    if sys.platform.startswith("win") and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    return kwargs


def find_exiftool() -> Optional[str]:
    """Locate the exiftool executable on PATH or common Windows install locations."""
    found = shutil.which("exiftool")
    if found:
        return found
    if sys.platform.startswith("win"):
        candidates = [
            Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "ExifTool" / "ExifTool.exe",
            Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "ExifTool" / "ExifTool.exe",
            Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "ExifTool" / "ExifTool.exe",
            Path("C:/ProgramData/chocolatey/bin/exiftool.exe"),
        ]
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate)
    return None


def is_provenance_tag(tag_name: str, value: str, group: str = "") -> bool:
    """Check whether a tag, group, or value matches provenance/AI-related keywords."""
    haystack = f"{group} {tag_name} {value}".lower()
    return any(kw in haystack for kw in PROVENANCE_KEYWORDS)


def format_tag_value(val: Any) -> str:
    """Convert an arbitrary JSON value from ExifTool into a readable string."""
    if isinstance(val, (dict, list)):
        text = json.dumps(val, ensure_ascii=False)
    else:
        text = str(val)
    if len(text) > 500:
        return text[:497] + "..."
    return text


def inspect_image_metadata(file_path: Path) -> InspectionResult:
    """Run `exiftool -a -G1 -j` on an image file and parse provenance markers."""
    result = InspectionResult(file_path=file_path)

    if not file_path.exists():
        result.error = f"File not found: {file_path}"
        return result

    exiftool_cmd = find_exiftool()
    if not exiftool_cmd:
        result.error = "EXIFTOOL_NOT_FOUND"
        return result

    try:
        proc = subprocess.run(
            [exiftool_cmd, "-a", "-G1", "-j", str(file_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            **_subprocess_kwargs(),
        )
    except FileNotFoundError:
        result.error = "EXIFTOOL_NOT_FOUND"
        return result
    except subprocess.TimeoutExpired:
        result.error = "ExifTool timed out while reading metadata."
        return result
    except Exception as exc:
        result.error = f"Failed to run ExifTool: {exc}"
        return result

    if proc.returncode != 0 and not proc.stdout.strip():
        stderr = proc.stderr.strip() or "Unknown ExifTool error."
        result.error = f"ExifTool error: {stderr}"
        return result

    try:
        parsed = json.loads(proc.stdout)
        if not isinstance(parsed, list) or not parsed:
            result.error = "ExifTool returned no metadata."
            return result
        raw_dict: Dict[str, Any] = parsed[0]
    except json.JSONDecodeError as exc:
        result.error = f"Could not parse ExifTool output: {exc}"
        return result

    tags: List[MetadataTag] = []
    has_c2pa = False

    for full_key, raw_val in raw_dict.items():
        if full_key == "SourceFile":
            continue
        if ":" in full_key:
            group, tag_name = full_key.split(":", 1)
        else:
            group, tag_name = "File", full_key

        val_str = format_tag_value(raw_val)
        prov = is_provenance_tag(tag_name, val_str, group)
        lower_combined = f"{group} {tag_name} {val_str}".lower()
        if "c2pa" in lower_combined or "jumbf" in lower_combined or "content credentials" in lower_combined:
            has_c2pa = True

        tags.append(MetadataTag(group=group, tag=tag_name, value=val_str, is_provenance=prov))

    result.tags = tags
    result.total_tags = len(tags)
    result.provenance_count = sum(1 for t in tags if t.is_provenance)
    result.has_c2pa = has_c2pa

    if has_c2pa:
        result.verdict = "Contains C2PA / Content Credentials manifest"
    elif result.provenance_count > 0:
        result.verdict = f"Contains {result.provenance_count} provenance/AI-related metadata marker(s)"
    else:
        result.verdict = "No provenance markers found in file metadata"

    return result


def compare_images_numpy(orig_path: Path, clean_path: Path) -> ComparisonResult:
    """Compare two images pixel-by-pixel after applying EXIF orientation."""
    with Image.open(orig_path) as orig_raw:
        orig_img = ImageOps.exif_transpose(orig_raw).convert("RGB")
        orig_arr = np.asarray(orig_img, dtype=np.int16)

    with Image.open(clean_path) as clean_raw:
        clean_img = ImageOps.exif_transpose(clean_raw).convert("RGB")
        clean_arr = np.asarray(clean_img, dtype=np.int16)

    if orig_arr.shape != clean_arr.shape:
        raise ValueError(
            f"Image dimensions do not match: {orig_img.size} vs {clean_img.size}"
        )

    diff = np.abs(orig_arr - clean_arr)
    max_diff = float(np.max(diff)) if diff.size else 0.0
    mean_diff = float(np.mean(diff)) if diff.size else 0.0
    is_identical = max_diff <= 3.0
    verdict = (
        "Visually identical"
        if is_identical
        else "Differences detected (likely lossy re-encode)"
    )
    return ComparisonResult(
        max_diff=max_diff,
        mean_diff=mean_diff,
        verdict=verdict,
        is_identical=is_identical,
        orig_size=orig_img.size,
        clean_size=clean_img.size,
    )


def _pillow_clean_save(
    src_path: Path,
    dest_path: Path,
    keep_icc: bool,
) -> None:
    """Re-encode image pixels cleanly via Pillow without EXIF/XMP/IPTC/PNG text metadata."""
    with Image.open(src_path) as raw_img:
        transposed = ImageOps.exif_transpose(raw_img)
        icc_profile = transposed.info.get("icc_profile") if keep_icc else None

        # Copy raw pixel data into a fresh Image so no residual metadata dict remains
        clean_img = Image.new(transposed.mode, transposed.size)
        clean_img.putdata(list(transposed.getdata()))

        ext = dest_path.suffix.lower()
        save_kwargs: Dict[str, Any] = {}
        if icc_profile:
            save_kwargs["icc_profile"] = icc_profile

        if ext in {".jpg", ".jpeg"}:
            if clean_img.mode not in ("RGB", "L"):
                clean_img = clean_img.convert("RGB")
            save_kwargs["quality"] = 95
            save_kwargs["subsampling"] = 0
            clean_img.save(dest_path, format="JPEG", **save_kwargs)
        elif ext == ".webp":
            save_kwargs["lossless"] = True
            clean_img.save(dest_path, format="WEBP", **save_kwargs)
        elif ext == ".png":
            clean_img.save(dest_path, format="PNG", **save_kwargs)
        else:
            clean_img.save(dest_path, **save_kwargs)


def _exiftool_lossless_clean(
    src_path: Path,
    dest_path: Path,
    mode: str,
    keep_icc: bool,
) -> Tuple[bool, str]:
    """
    Attempt lossless metadata cleaning using ExifTool on a temp copy.
    Returns (success, description_or_error).
    """
    ext = src_path.suffix.lower()
    if ext not in {".jpg", ".jpeg", ".png", ".webp"}:
        return False, "Unsupported extension for ExifTool route."

    exiftool_cmd = find_exiftool()
    if not exiftool_cmd:
        return False, "ExifTool not found"

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir) / f"work{ext}"
        icc_path = Path(tmpdir) / "profile.icc"
        shutil.copy2(src_path, tmp_path)

        has_icc = False
        if keep_icc and mode == "all":
            try:
                icc_proc = subprocess.run(
                    [exiftool_cmd, "-icc_profile", "-b", str(src_path)],
                    capture_output=True,
                    timeout=20,
                    **_subprocess_kwargs(),
                )
                if icc_proc.returncode == 0 and icc_proc.stdout:
                    icc_path.write_bytes(icc_proc.stdout)
                    has_icc = True
            except Exception:
                has_icc = False

        if mode == "privacy":
            args = [exiftool_cmd, *PRIVACY_CLEAN_EXIFTOOL_ARGS, "-overwrite_original", str(tmp_path)]
        else:
            args = [exiftool_cmd, "-all=", "-overwrite_original", str(tmp_path)]

        try:
            proc = subprocess.run(
                args,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                **_subprocess_kwargs(),
            )
            if proc.returncode != 0:
                return False, proc.stderr.strip() or "ExifTool cleaning failed."

            if has_icc and mode == "all":
                icc_restore = subprocess.run(
                    [exiftool_cmd, f"-icc_profile<={icc_path}", "-overwrite_original", str(tmp_path)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=20,
                    **_subprocess_kwargs(),
                )
                if icc_restore.returncode != 0:
                    return False, "Failed to re-embed ICC profile."

            shutil.copy2(tmp_path, dest_path)
            return True, f"ExifTool lossless ({mode})"
        except FileNotFoundError:
            return False, "ExifTool not found"
        except Exception as exc:
            return False, str(exc)


def clean_and_save_image(
    src_path: Path,
    dest_path: Path,
    mode: str,
    keep_icc: bool,
    create_backup: bool,
    force_pillow: bool = False,
) -> CleanOutcome:
    """
    Clean metadata from `src_path` and write to `dest_path`.
    Uses ExifTool lossless route first (when appropriate), falling back to Pillow.
    """
    outcome = CleanOutcome(output_path=dest_path, method_used="")

    try:
        before_insp = inspect_image_metadata(src_path)
        outcome.before_inspection = before_insp

        backup_path: Optional[Path] = None
        if create_backup:
            candidate = src_path.with_name(f"{src_path.stem}_backup{src_path.suffix}")
            if candidate.resolve() == dest_path.resolve():
                candidate = src_path.with_name(f"{src_path.stem}_orig_backup{src_path.suffix}")
            idx = 1
            while candidate.exists():
                candidate = src_path.with_name(f"{src_path.stem}_backup_{idx}{src_path.suffix}")
                idx += 1
            shutil.copy2(src_path, candidate)
            backup_path = candidate
        outcome.backup_path = backup_path

        dest_path.parent.mkdir(parents=True, exist_ok=True)

        used_lossless = False
        if not force_pillow and src_path.suffix.lower() in {".jpg", ".jpeg"}:
            ok, info = _exiftool_lossless_clean(src_path, dest_path, mode=mode, keep_icc=keep_icc)
            if ok:
                used_lossless = True
                outcome.method_used = info

        if not used_lossless:
            # For privacy mode on PNG/WEBP or fallback when exiftool is unavailable/fails
            if not force_pillow and mode == "privacy":
                ok, info = _exiftool_lossless_clean(src_path, dest_path, mode=mode, keep_icc=keep_icc)
                if ok:
                    used_lossless = True
                    outcome.method_used = info

        if not used_lossless:
            _pillow_clean_save(src_path, dest_path, keep_icc=keep_icc)
            outcome.method_used = "Pillow pixel re-encode"

        after_insp = inspect_image_metadata(dest_path)
        outcome.after_inspection = after_insp

        if before_insp.error is None and after_insp.error is None:
            before_keys = {f"{t.group}:{t.tag}" for t in before_insp.tags}
            after_keys = {f"{t.group}:{t.tag}" for t in after_insp.tags}
            outcome.removed_tags = sorted(before_keys - after_keys)
            outcome.remaining_tags = after_insp.tags
            outcome.unremoved_provenance = [t for t in after_insp.tags if t.is_provenance]

        try:
            outcome.comparison = compare_images_numpy(src_path, dest_path)
        except Exception as comp_exc:
            outcome.error = f"Saved, but pixel comparison failed: {comp_exc}"

        return outcome

    except Exception as exc:
        outcome.error = str(exc)
        return outcome


def make_default_clean_path(src_path: Path) -> Path:
    """Generate a non-overwriting `<name>_clean.<ext>` path next to `src_path`."""
    candidate = src_path.with_name(f"{src_path.stem}_clean{src_path.suffix}")
    idx = 1
    while candidate.exists():
        candidate = src_path.with_name(f"{src_path.stem}_clean_{idx}{src_path.suffix}")
        idx += 1
    return candidate


class ImageProvenanceApp:
    """Main Tkinter GUI controller for Image Provenance Inspector."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Image Provenance Inspector")
        self.root.geometry("1150x780")
        self.root.minsize(920, 620)

        self.current_file: Optional[Path] = None
        self.last_clean_file: Optional[Path] = None
        self.current_inspection: Optional[InspectionResult] = None
        self.timeline_files: List[Path] = []
        self.batch_files: List[Path] = []
        self.batch_cancel_event = threading.Event()

        self.show_only_provenance = tk.BooleanVar(value=False)
        self.clean_mode = tk.StringVar(value="privacy")
        self.keep_icc = tk.BooleanVar(value=True)
        self.dont_show_reminder = tk.BooleanVar(value=False)
        self.keep_backup = tk.BooleanVar(value=True)

        self.status_var = tk.StringVar(value="Ready. Open an image (JPG, PNG, WEBP) to inspect.")
        self.summary_tags_var = tk.StringVar(value="0 total tags, 0 provenance-related")
        self.summary_verdict_var = tk.StringVar(value="No image loaded")

        self._orig_thumb_ref: Optional[ImageTk.PhotoImage] = None
        self._clean_thumb_ref: Optional[ImageTk.PhotoImage] = None

        self._ui_queue: queue.Queue[Callable[[], None]] = queue.Queue()

        self._build_menu()
        self._build_ui()
        self._setup_dnd()
        self._poll_ui_queue()

    def _poll_ui_queue(self) -> None:
        """Execute queued UI callbacks on the main Tkinter thread."""
        while not self._ui_queue.empty():
            try:
                cb = self._ui_queue.get_nowait()
                cb()
            except Exception as exc:
                self.status_var.set(f"UI update error: {exc}")
        self.root.after(80, self._poll_ui_queue)

    def _run_on_ui(self, callback: Callable[[], None]) -> None:
        """Schedule a callback to run on the main thread."""
        self._ui_queue.put(callback)

    def _build_menu(self) -> None:
        menubar = tk.Menu(self.root)

        file_menu = tk.Menu(menubar, tearoff=False)
        file_menu.add_command(label="Open Image...", command=self.on_open_image)
        file_menu.add_command(label="Save Privacy Copy", command=self.on_save_privacy_copy)
        file_menu.add_command(label="Clean & Save As...", command=self.on_clean_save_as)
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self.root.destroy)
        menubar.add_cascade(label="File", menu=file_menu)

        help_menu = tk.Menu(menubar, tearoff=False)
        help_menu.add_command(label="Important Notes & Limitations", command=self.show_help_notes)
        help_menu.add_command(label="ExifTool Setup Instructions", command=self.show_exiftool_help)
        menubar.add_cascade(label="Help", menu=help_menu)

        self.root.config(menu=menubar)

    def _build_ui(self) -> None:
        # Top toolbar
        toolbar = ttk.Frame(self.root, padding=(10, 8))
        toolbar.pack(fill="x")

        ttk.Button(toolbar, text="Open Image", command=self.on_open_image).pack(side="left", padx=(0, 6))
        ttk.Button(toolbar, text="Save Privacy Copy", command=self.on_save_privacy_copy).pack(side="left", padx=(0, 6))
        ttk.Button(toolbar, text="Clean & Save As...", command=self.on_clean_save_as).pack(side="left", padx=(0, 14))

        # Cleaning options inline frame
        opts_frame = ttk.LabelFrame(toolbar, text="Cleaning Options", padding=(8, 2))
        opts_frame.pack(side="left", fill="x", expand=True)

        ttk.Radiobutton(
            opts_frame,
            text="Privacy clean (recommended)",
            variable=self.clean_mode,
            value="privacy",
        ).pack(side="left", padx=(0, 8))

        ttk.Radiobutton(
            opts_frame,
            text="Remove all metadata",
            variable=self.clean_mode,
            value="all",
        ).pack(side="left", padx=(0, 12))

        ttk.Checkbutton(
            opts_frame,
            text="Keep color profile (ICC)",
            variable=self.keep_icc,
        ).pack(side="left")

        # Summary bar
        summary_frame = ttk.Frame(self.root, padding=(10, 4))
        summary_frame.pack(fill="x")

        self.file_label = ttk.Label(summary_frame, text="File: None", font=("Segoe UI", 9, "bold"))
        self.file_label.pack(side="left")

        ttk.Label(summary_frame, textvariable=self.summary_verdict_var, foreground="#B25900").pack(
            side="right", padx=(10, 0)
        )
        ttk.Label(summary_frame, textvariable=self.summary_tags_var).pack(side="right", padx=(10, 10))

        # Notebook tabs
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=10, pady=(4, 6))

        self.tab_inspector = ttk.Frame(self.notebook, padding=8)
        self.tab_compare = ttk.Frame(self.notebook, padding=8)
        self.tab_timeline = ttk.Frame(self.notebook, padding=8)
        self.tab_batch = ttk.Frame(self.notebook, padding=8)

        self.notebook.add(self.tab_inspector, text="Metadata Inspector")
        self.notebook.add(self.tab_compare, text="Compare")
        self.notebook.add(self.tab_timeline, text="Timeline")
        self.notebook.add(self.tab_batch, text="Batch Clean")

        self._build_inspector_tab()
        self._build_compare_tab()
        self._build_timeline_tab()
        self._build_batch_tab()

        # Status bar
        status_frame = ttk.Frame(self.root, padding=(10, 4))
        status_frame.pack(fill="x", side="bottom")

        self.progress_bar = ttk.Progressbar(status_frame, mode="indeterminate", length=160)
        self.progress_bar.pack(side="right", padx=(8, 0))

        ttk.Label(status_frame, textvariable=self.status_var, anchor="w").pack(side="left", fill="x", expand=True)

    def _build_inspector_tab(self) -> None:
        filter_row = ttk.Frame(self.tab_inspector)
        filter_row.pack(fill="x", pady=(0, 6))

        ttk.Checkbutton(
            filter_row,
            text="Show only provenance/AI-related tags",
            variable=self.show_only_provenance,
            command=self._refresh_metadata_tree,
        ).pack(side="left")

        dnd_hint = (
            "Tip: Drag & drop a JPG, PNG, or WEBP file here."
            if HAS_DND
            else "Tip: Use 'Open Image' (install tkinterdnd2 for drag-and-drop)."
        )
        ttk.Label(filter_row, text=dnd_hint, foreground="#555555").pack(side="right")

        tree_frame = ttk.Frame(self.tab_inspector)
        tree_frame.pack(fill="both", expand=True)

        columns = ("group", "tag", "value")
        self.meta_tree = ttk.Treeview(tree_frame, columns=columns, show="headings", selectmode="browse")
        self.meta_tree.heading("group", text="Group")
        self.meta_tree.heading("tag", text="Tag")
        self.meta_tree.heading("value", text="Value")

        self.meta_tree.column("group", width=150, minwidth=100, stretch=False)
        self.meta_tree.column("tag", width=240, minwidth=140, stretch=False)
        self.meta_tree.column("value", width=650, minwidth=200, stretch=True)

        self.meta_tree.tag_configure("provenance", background="#FFE0B2", foreground="#000000")

        y_scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.meta_tree.yview)
        x_scroll = ttk.Scrollbar(tree_frame, orient="horizontal", command=self.meta_tree.xview)
        self.meta_tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)

        self.meta_tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)

    def _build_compare_tab(self) -> None:
        top_info = ttk.Frame(self.tab_compare)
        top_info.pack(fill="x", pady=(0, 8))

        self.compare_verdict_label = ttk.Label(
            top_info,
            text="Save a privacy copy or cleaned copy to compare pixels and metadata.",
            font=("Segoe UI", 10, "bold"),
        )
        self.compare_verdict_label.pack(side="left")

        self.compare_metrics_label = ttk.Label(top_info, text="")
        self.compare_metrics_label.pack(side="right")

        thumbs_frame = ttk.Frame(self.tab_compare)
        thumbs_frame.pack(fill="both", expand=True)
        thumbs_frame.columnconfigure(0, weight=1)
        thumbs_frame.columnconfigure(1, weight=1)
        thumbs_frame.rowconfigure(0, weight=1)

        orig_box = ttk.LabelFrame(thumbs_frame, text="Original", padding=8)
        orig_box.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        self.orig_thumb_label = ttk.Label(orig_box, text="No image", anchor="center")
        self.orig_thumb_label.pack(fill="both", expand=True)

        clean_box = ttk.LabelFrame(thumbs_frame, text="Cleaned Copy", padding=8)
        clean_box.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        self.clean_thumb_label = ttk.Label(clean_box, text="No cleaned copy yet", anchor="center")
        self.clean_thumb_label.pack(fill="both", expand=True)

        # Before/After Metadata summary
        ba_frame = ttk.LabelFrame(self.tab_compare, text="Before / After Metadata Report", padding=8)
        ba_frame.pack(fill="both", expand=False, pady=(8, 0))

        self.before_after_text = ScrolledText(ba_frame, height=8, wrap="word", state="disabled")
        self.before_after_text.pack(fill="both", expand=True)

    def _build_timeline_tab(self) -> None:
        ctrl = ttk.Frame(self.tab_timeline)
        ctrl.pack(fill="x", pady=(0, 8))

        ttk.Button(ctrl, text="Add Files to Timeline...", command=self.on_timeline_add).pack(side="left", padx=(0, 6))
        ttk.Button(ctrl, text="Clear Timeline", command=self.on_timeline_clear).pack(side="left")

        ttk.Label(
            ctrl,
            text="Add files in editing order (e.g. original → retouched → exported) to spot where AI markers appear.",
            foreground="#555555",
        ).pack(side="right")

        cols = ("step", "file", "total", "provenance", "c2pa", "markers")
        self.timeline_tree = ttk.Treeview(self.tab_timeline, columns=cols, show="headings")
        self.timeline_tree.heading("step", text="Step")
        self.timeline_tree.heading("file", text="File")
        self.timeline_tree.heading("total", text="Total Tags")
        self.timeline_tree.heading("provenance", text="Provenance Tags")
        self.timeline_tree.heading("c2pa", text="C2PA / JUMBF")
        self.timeline_tree.heading("markers", text="Sample Provenance Markers")

        self.timeline_tree.column("step", width=60, stretch=False)
        self.timeline_tree.column("file", width=250, stretch=False)
        self.timeline_tree.column("total", width=90, stretch=False)
        self.timeline_tree.column("provenance", width=120, stretch=False)
        self.timeline_tree.column("c2pa", width=110, stretch=False)
        self.timeline_tree.column("markers", width=400, stretch=True)
        self.timeline_tree.tag_configure("provenance", background="#FFE0B2", foreground="#000000")

        y_scroll = ttk.Scrollbar(self.tab_timeline, orient="vertical", command=self.timeline_tree.yview)
        self.timeline_tree.configure(yscrollcommand=y_scroll.set)
        self.timeline_tree.pack(side="left", fill="both", expand=True)
        y_scroll.pack(side="right", fill="y")

    def _build_batch_tab(self) -> None:
        top = ttk.Frame(self.tab_batch)
        top.pack(fill="x", pady=(0, 8))

        ttk.Button(top, text="Add Folder...", command=self.on_batch_add_folder).pack(side="left", padx=(0, 6))
        ttk.Button(top, text="Choose Output Folder...", command=self.on_batch_choose_output).pack(
            side="left", padx=(0, 6)
        )
        self.batch_start_btn = ttk.Button(top, text="Start Batch Clean", command=self.on_batch_start)
        self.batch_start_btn.pack(side="left", padx=(0, 6))
        self.batch_cancel_btn = ttk.Button(
            top, text="Cancel", command=self.on_batch_cancel, state="disabled"
        )
        self.batch_cancel_btn.pack(side="left")

        self.batch_out_var = tk.StringVar(value="Output folder: (not selected)")
        ttk.Label(top, textvariable=self.batch_out_var).pack(side="right")

        prog_frame = ttk.Frame(self.tab_batch)
        prog_frame.pack(fill="x", pady=(0, 8))
        self.batch_progress = ttk.Progressbar(prog_frame, mode="determinate")
        self.batch_progress.pack(fill="x", expand=True)

        self.batch_log = ScrolledText(self.tab_batch, height=20, wrap="word", state="disabled")
        self.batch_log.pack(fill="both", expand=True)
        self.batch_output_dir: Optional[Path] = None

    def _setup_dnd(self) -> None:
        """Enable drag-and-drop if tkinterdnd2 is installed."""
        if not HAS_DND or DND_FILES is None:
            return
        try:
            self.root.drop_target_register(DND_FILES)
            self.root.dnd_bind("<<Drop>>", self._on_drop_file)
        except Exception:
            pass

    def _on_drop_file(self, event: Any) -> None:
        raw = str(getattr(event, "data", "")).strip()
        if not raw:
            return
        # Handle brace-wrapped paths on Windows/macOS when spaces exist
        if raw.startswith("{") and "}" in raw:
            first = raw[1 : raw.index("}")]
        else:
            first = raw.split()[0]
        self.load_image(Path(first))

    def _set_busy(self, busy: bool, message: str) -> None:
        self.status_var.set(message)
        if busy:
            self.progress_bar.start(12)
        else:
            self.progress_bar.stop()

    def on_open_image(self) -> None:
        file_str = filedialog.askopenfilename(
            title="Select an image",
            filetypes=[
                ("Supported Images", "*.jpg *.jpeg *.png *.webp"),
                ("JPEG", "*.jpg *.jpeg"),
                ("PNG", "*.png"),
                ("WEBP", "*.webp"),
                ("All files", "*.*"),
            ],
        )
        if file_str:
            self.load_image(Path(file_str))

    def load_image(self, path: Path) -> None:
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            messagebox.showwarning(
                "Unsupported file",
                f"'{path.name}' is not a supported format (JPG, PNG, WEBP).",
            )
            return

        self.current_file = path
        self.file_label.config(text=f"File: {path.name}")
        self._set_busy(True, f"Inspecting {path.name}...")

        def worker() -> None:
            res = inspect_image_metadata(path)
            self._run_on_ui(lambda: self._on_inspection_complete(res))

        threading.Thread(target=worker, daemon=True).start()

    def _on_inspection_complete(self, res: InspectionResult) -> None:
        self._set_busy(False, "Inspection complete.")
        self.current_inspection = res

        if res.error == "EXIFTOOL_NOT_FOUND":
            self.summary_tags_var.set("ExifTool not found")
            self.summary_verdict_var.set("Install ExifTool to inspect metadata")
            self.meta_tree.delete(*self.meta_tree.get_children())
            self.status_var.set("Error: ExifTool not found on PATH.")
            self.show_exiftool_help()
            return

        if res.error:
            self.summary_tags_var.set("Error reading metadata")
            self.summary_verdict_var.set(res.error)
            self.meta_tree.delete(*self.meta_tree.get_children())
            self.status_var.set(f"Error: {res.error}")
            return

        self.summary_tags_var.set(f"{res.total_tags} total tags, {res.provenance_count} provenance-related")
        self.summary_verdict_var.set(res.verdict)
        self._refresh_metadata_tree()
        self.status_var.set(f"Loaded {res.file_path.name}: {res.verdict}")

    def _refresh_metadata_tree(self) -> None:
        self.meta_tree.delete(*self.meta_tree.get_children())
        if not self.current_inspection or self.current_inspection.error:
            return

        only_prov = self.show_only_provenance.get()
        for tag in self.current_inspection.tags:
            if only_prov and not tag.is_provenance:
                continue
            row_tags = ("provenance",) if tag.is_provenance else ()
            self.meta_tree.insert("", "end", values=(tag.group, tag.tag, tag.value), tags=row_tags)

    def _maybe_show_reminder_dialog(self) -> bool:
        """
        Show the first-time reminder dialog with 'Don't show again' and
        'Also keep a backup of the original with metadata' checkboxes.
        Returns True if the user proceeds, False if cancelled.
        """
        if self.dont_show_reminder.get():
            return True

        dialog = tk.Toplevel(self.root)
        dialog.title("Privacy & Disclosure Reminder")
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.resizable(False, False)

        result = {"proceed": False}

        frame = ttk.Frame(dialog, padding=16)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text=REMINDER_TEXT, wraplength=430, justify="left").pack(anchor="w", pady=(0, 12))

        ttk.Checkbutton(
            frame,
            text="Also keep a backup of the original with metadata",
            variable=self.keep_backup,
        ).pack(anchor="w", pady=(0, 6))

        ttk.Checkbutton(
            frame,
            text="Don't show again",
            variable=self.dont_show_reminder,
        ).pack(anchor="w", pady=(0, 14))

        btns = ttk.Frame(frame)
        btns.pack(fill="x")

        def on_ok() -> None:
            result["proceed"] = True
            dialog.destroy()

        def on_cancel() -> None:
            result["proceed"] = False
            dialog.destroy()

        ttk.Button(btns, text="Continue", command=on_ok).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Cancel", command=on_cancel).pack(side="right")

        dialog.wait_window()
        return result["proceed"]

    def on_save_privacy_copy(self) -> None:
        if not self.current_file:
            messagebox.showinfo("No Image", "Please open an image first.")
            return
        if not self._maybe_show_reminder_dialog():
            return

        dest = make_default_clean_path(self.current_file)
        # Pixel-only privacy copy uses Pillow pixel re-encode directly
        self._start_clean_job(
            src_path=self.current_file,
            dest_path=dest,
            mode="all",
            keep_icc=self.keep_icc.get(),
            create_backup=self.keep_backup.get(),
            force_pillow=True,
        )

    def on_clean_save_as(self) -> None:
        if not self.current_file:
            messagebox.showinfo("No Image", "Please open an image first.")
            return
        if not self._maybe_show_reminder_dialog():
            return

        default_name = f"{self.current_file.stem}_clean{self.current_file.suffix}"
        ext = self.current_file.suffix.lower()
        chosen = filedialog.asksaveasfilename(
            title="Clean & Save As",
            initialdir=str(self.current_file.parent),
            initialfile=default_name,
            defaultextension=ext,
            filetypes=[
                ("Image", f"*{ext}"),
                ("JPEG", "*.jpg *.jpeg"),
                ("PNG", "*.png"),
                ("WEBP", "*.webp"),
            ],
        )
        if not chosen:
            return

        dest_path = Path(chosen)
        if dest_path.resolve() == self.current_file.resolve():
            confirm = messagebox.askyesno(
                "Overwrite Original?",
                "You selected the original file path. Are you sure you want to overwrite the original?",
            )
            if not confirm:
                return

        self._start_clean_job(
            src_path=self.current_file,
            dest_path=dest_path,
            mode=self.clean_mode.get(),
            keep_icc=self.keep_icc.get(),
            create_backup=self.keep_backup.get(),
            force_pillow=False,
        )

    def _start_clean_job(
        self,
        src_path: Path,
        dest_path: Path,
        mode: str,
        keep_icc: bool,
        create_backup: bool,
        force_pillow: bool,
    ) -> None:
        self._set_busy(True, f"Cleaning & saving {dest_path.name}...")

        def worker() -> None:
            outcome = clean_and_save_image(
                src_path=src_path,
                dest_path=dest_path,
                mode=mode,
                keep_icc=keep_icc,
                create_backup=create_backup,
                force_pillow=force_pillow,
            )
            self._run_on_ui(lambda: self._on_clean_complete(src_path, outcome))

        threading.Thread(target=worker, daemon=True).start()

    def _on_clean_complete(self, src_path: Path, outcome: CleanOutcome) -> None:
        self._set_busy(False, f"Saved cleaned copy: {outcome.output_path.name}")

        if outcome.error and not outcome.output_path.exists():
            messagebox.showerror("Save Error", f"Failed to save cleaned copy:\n{outcome.error}")
            self.status_var.set(f"Error: {outcome.error}")
            return

        self.last_clean_file = outcome.output_path
        self._update_compare_tab(src_path, outcome)
        self.notebook.select(self.tab_compare)

        if outcome.error:
            self.status_var.set(f"Saved {outcome.output_path.name} ({outcome.error})")

    def _make_thumbnail(self, path: Path, max_size: Tuple[int, int] = (440, 340)) -> ImageTk.PhotoImage:
        with Image.open(path) as raw:
            img = ImageOps.exif_transpose(raw).convert("RGB")
            img.thumbnail(max_size, Image.Resampling.LANCZOS)
            return ImageTk.PhotoImage(img)

    def _update_compare_tab(self, src_path: Path, outcome: CleanOutcome) -> None:
        try:
            self._orig_thumb_ref = self._make_thumbnail(src_path)
            self.orig_thumb_label.config(image=self._orig_thumb_ref, text="")
        except Exception as exc:
            self.orig_thumb_label.config(image="", text=f"Thumbnail error: {exc}")

        try:
            self._clean_thumb_ref = self._make_thumbnail(outcome.output_path)
            self.clean_thumb_label.config(image=self._clean_thumb_ref, text="")
        except Exception as exc:
            self.clean_thumb_label.config(image="", text=f"Thumbnail error: {exc}")

        if outcome.comparison:
            comp = outcome.comparison
            color = "#1B7A2B" if comp.is_identical else "#B25900"
            self.compare_verdict_label.config(text=comp.verdict, foreground=color)
            self.compare_metrics_label.config(
                text=f"Max pixel diff: {comp.max_diff:.2f} | Mean diff: {comp.mean_diff:.4f} | Method: {outcome.method_used}"
            )
        else:
            self.compare_verdict_label.config(
                text=outcome.error or "Comparison unavailable", foreground="#B25900"
            )
            self.compare_metrics_label.config(text=f"Method: {outcome.method_used}")

        lines: List[str] = [
            f"Original: {src_path.name}",
            f"Cleaned:  {outcome.output_path.name}",
        ]
        if outcome.backup_path:
            lines.append(f"Backup:   {outcome.backup_path.name}")

        before_total = outcome.before_inspection.total_tags if outcome.before_inspection else 0
        after_total = outcome.after_inspection.total_tags if outcome.after_inspection else 0
        after_prov = outcome.after_inspection.provenance_count if outcome.after_inspection else 0

        lines.append(
            f"Tags removed: {len(outcome.removed_tags)} | Tags remaining: {after_total} "
            f"(was {before_total}) | Remaining provenance tags: {after_prov}"
        )

        if outcome.unremoved_provenance:
            lines.append("\nProvenance tags that could not be removed:")
            for t in outcome.unremoved_provenance:
                lines.append(f"  - [{t.group}] {t.tag}: {t.value}")
        else:
            lines.append("\nNo provenance/AI tags remain in the cleaned file.")

        if outcome.remaining_tags:
            sample = ", ".join(f"{t.group}:{t.tag}" for t in outcome.remaining_tags[:20])
            more = f" ... (+{len(outcome.remaining_tags) - 20} more)" if len(outcome.remaining_tags) > 20 else ""
            lines.append(f"\nRemaining tags: {sample}{more}")

        self.before_after_text.config(state="normal")
        self.before_after_text.delete("1.0", "end")
        self.before_after_text.insert("1.0", "\n".join(lines))
        self.before_after_text.config(state="disabled")

    def on_timeline_add(self) -> None:
        files = filedialog.askopenfilenames(
            title="Select images in editing order",
            filetypes=[
                ("Supported Images", "*.jpg *.jpeg *.png *.webp"),
                ("All files", "*.*"),
            ],
        )
        if not files:
            return

        new_paths = [Path(f) for f in files if Path(f).suffix.lower() in SUPPORTED_EXTENSIONS]
        if not new_paths:
            return

        start_idx = len(self.timeline_files) + 1
        self.timeline_files.extend(new_paths)
        self._set_busy(True, f"Analyzing {len(new_paths)} timeline file(s)...")

        def worker() -> None:
            rows: List[Tuple[int, InspectionResult]] = []
            for offset, p in enumerate(new_paths):
                rows.append((start_idx + offset, inspect_image_metadata(p)))
            self._run_on_ui(lambda: self._on_timeline_analyzed(rows))

        threading.Thread(target=worker, daemon=True).start()

    def _on_timeline_analyzed(self, rows: List[Tuple[int, InspectionResult]]) -> None:
        self._set_busy(False, "Timeline updated.")
        for step_num, res in rows:
            if res.error:
                self.timeline_tree.insert(
                    "",
                    "end",
                    values=(step_num, res.file_path.name, "-", "-", "-", res.error),
                )
            else:
                sample = ", ".join(
                    f"{t.tag}" for t in res.tags if t.is_provenance
                )[:120] or "None"
                row_tag = ("provenance",) if res.provenance_count > 0 else ()
                self.timeline_tree.insert(
                    "",
                    "end",
                    values=(
                        step_num,
                        res.file_path.name,
                        res.total_tags,
                        res.provenance_count,
                        "Yes" if res.has_c2pa else "No",
                        sample,
                    ),
                    tags=row_tag,
                )

    def on_timeline_clear(self) -> None:
        self.timeline_files.clear()
        self.timeline_tree.delete(*self.timeline_tree.get_children())
        self.status_var.set("Timeline cleared.")

    def _append_batch_log(self, text: str) -> None:
        self.batch_log.config(state="normal")
        self.batch_log.insert("end", text + "\n")
        self.batch_log.see("end")
        self.batch_log.config(state="disabled")

    def on_batch_add_folder(self) -> None:
        folder = filedialog.askdirectory(title="Select folder containing images")
        if not folder:
            return

        folder_path = Path(folder)
        queued: List[Path] = []
        skipped = 0
        for item in sorted(folder_path.iterdir()):
            if item.is_file():
                if item.suffix.lower() in SUPPORTED_EXTENSIONS:
                    queued.append(item)
                else:
                    skipped += 1

        self.batch_files = queued
        self._append_batch_log(
            f"Queued {len(queued)} supported image(s) from '{folder_path}' (skipped {skipped} unsupported file(s))."
        )
        self.status_var.set(f"Batch: {len(queued)} image(s) queued.")

    def on_batch_choose_output(self) -> None:
        folder = filedialog.askdirectory(title="Select output folder for cleaned images")
        if folder:
            self.batch_output_dir = Path(folder)
            self.batch_out_var.set(f"Output folder: {self.batch_output_dir}")

    def on_batch_start(self) -> None:
        if not self.batch_files:
            messagebox.showinfo("No Files", "Click 'Add Folder...' first to queue images.")
            return
        if not self.batch_output_dir:
            messagebox.showinfo("No Output Folder", "Click 'Choose Output Folder...' first.")
            return
        if not self._maybe_show_reminder_dialog():
            return

        self.batch_cancel_event.clear()
        self.batch_start_btn.config(state="disabled")
        self.batch_cancel_btn.config(state="normal")
        self.batch_progress.config(maximum=len(self.batch_files), value=0)

        files = list(self.batch_files)
        out_dir = self.batch_output_dir
        mode = self.clean_mode.get()
        keep_icc = self.keep_icc.get()
        create_backup = self.keep_backup.get()

        def worker() -> None:
            for idx, src in enumerate(files, start=1):
                if self.batch_cancel_event.is_set():
                    self._run_on_ui(lambda: self._append_batch_log("Batch cancelled by user."))
                    break

                dest = out_dir / f"{src.stem}_clean{src.suffix}"
                if dest.resolve() == src.resolve():
                    dest = make_default_clean_path(src)

                outcome = clean_and_save_image(
                    src_path=src,
                    dest_path=dest,
                    mode=mode,
                    keep_icc=keep_icc,
                    create_backup=create_backup,
                    force_pillow=False,
                )

                def update_ui(i: int = idx, s: Path = src, o: CleanOutcome = outcome) -> None:
                    self.batch_progress.config(value=i)
                    if o.error and not o.output_path.exists():
                        self._append_batch_log(f"[ERROR] {s.name}: {o.error}")
                    else:
                        comp_str = o.comparison.verdict if o.comparison else (o.error or "No comparison")
                        after_total = o.after_inspection.total_tags if o.after_inspection else "?"
                        self._append_batch_log(
                            f"[OK] {s.name} -> {o.output_path.name} | {o.method_used} | "
                            f"Removed: {len(o.removed_tags)}, Remaining: {after_total} | {comp_str}"
                        )

                self._run_on_ui(update_ui)

            self._run_on_ui(self._on_batch_finished)

        threading.Thread(target=worker, daemon=True).start()

    def on_batch_cancel(self) -> None:
        self.batch_cancel_event.set()
        self.status_var.set("Cancelling batch...")

    def _on_batch_finished(self) -> None:
        self.batch_start_btn.config(state="normal")
        self.batch_cancel_btn.config(state="disabled")
        self.status_var.set("Batch cleaning finished.")

    def show_help_notes(self) -> None:
        messagebox.showinfo("Important Notes & Limitations", HELP_NOTES_TEXT)

    def show_exiftool_help(self) -> None:
        messagebox.showinfo("ExifTool Setup", EXIFTOOL_INSTALL_HELP)


def main() -> None:
    """Application entry point."""
    root = TkinterDnD.Tk() if HAS_DND and TkinterDnD is not None else tk.Tk()
    ImageProvenanceApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
