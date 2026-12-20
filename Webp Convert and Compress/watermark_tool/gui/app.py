"""Tkinter GUI: before/after slider, mask overlay, undo/redo, zoom/pan and batch."""

from __future__ import annotations

import logging
import queue
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
import tkinter as tk
from PIL import Image, ImageTk
from tkinter import filedialog, messagebox, ttk

from .state import MaskHistory
from ..backends import create_backend
from ..detectors import DetectionContext, DetectionResult, create_detector
from ..errors import MaskCapExceeded
from ..io.image_io import (
    ImageMetadata,
    load_image,
    load_mask,
    save_image,
    save_mask,
)
from ..masking import as_binary_mask
from ..pipeline import BatchReport, PipelineConfig, ProcessResult, WatermarkPipeline

logger = logging.getLogger(__name__)

DETECTOR_HINTS = {
    "manual": "Draw on the image with the left mouse button. Right button erases. You can also load or save a mask PNG.",
    "text": "PaddleOCR finds text boxes and masks them. Install with: pip install -e \".[text]\".",
    "florence": "Florence-2 open-vocabulary detection for 'watermark' and 'text overlay'. Install with \".[florence]\". CLI can add SAM.",
}
BACKEND_HINTS = {
    "lama": "LaMa inpainting for large masks. Uses CUDA when available, else CPU. Install with \".[lama]\".",
    "alpha": "Inverse alpha blending. Needs the alpha map from the CLI diff detector; a plain mask gives an error.",
    "telea": "Fast OpenCV Telea fallback for scratches and thin marks ONLY. It smears large text.",
    "ns": "Fast OpenCV Navier-Stokes fallback for scratches and thin marks ONLY.",
    "sd": "Optional Stable Diffusion inpainting. Off by default, large download, slow on CPU.",
}
SUPPORTED_FILETYPES = [
    ("Images", "*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff"),
    ("All files", "*.*"),
]


class WatermarkRemoverApp:
    """Main Tkinter application. All widgets are updated on the Tk main thread."""

    POLL_MS = 50

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Watermark Remover")
        self.root.geometry("1320x860")
        self.root.minsize(1020, 680)
        self.root.configure(bg="#f0f0f0")

        # Worker -> UI event queue. Workers never touch Tk directly.
        self._events: "queue.Queue[Tuple[Any, ...]]" = queue.Queue()
        self._closing = False
        self._busy = False

        # Image state
        self.queue_paths: List[str] = []
        self.current_index = 0
        self.current_path: Optional[str] = None
        self.original_rgb: Optional[np.ndarray] = None
        self.alpha: Optional[np.ndarray] = None
        self.metadata: Optional[ImageMetadata] = None
        self.mask: Optional[np.ndarray] = None
        self.history = MaskHistory(max_entries=30)
        self.path_masks: Dict[str, np.ndarray] = {}
        self.path_results: Dict[str, ProcessResult] = {}
        self.path_meta: Dict[str, Tuple[ImageMetadata, Optional[np.ndarray]]] = {}
        self.batch_report: Optional[BatchReport] = None

        # View transform (screen = image * scale + offset)
        self.scale = 1.0
        self.offset_x = 0.0
        self.offset_y = 0.0
        self._auto_fit = True
        self._photo: Optional[ImageTk.PhotoImage] = None
        self._canvas_bg = (236, 240, 241)
        self._panning = False
        self._pan_anchor = (0.0, 0.0, 0.0, 0.0)
        self._drawing = 0  # 0 none, 1 draw, 2 erase
        self._last_point: Optional[Tuple[int, int]] = None
        self._compare_job: Optional[str] = None

        # Tk variables
        self.detector_var = tk.StringVar(value="manual")
        self.backend_var = tk.StringVar(value="lama")
        self.mask_mode_var = tk.StringVar(value="reuse")
        self.overlay_var = tk.BooleanVar(value=True)
        self.compare_var = tk.DoubleVar(value=0.5)
        self.brush_var = tk.IntVar(value=18)
        self.info_var = tk.StringVar(value="")
        self.status_var = tk.StringVar(value="Ready. Open one or more images to start.")
        self.nav_var = tk.StringVar(value="No images loaded")
        self.compare_label_var = tk.StringVar(value="")

        self._build_ui()
        self._bind_left_mousewheel(self.left_container)
        self._update_info()
        self._update_compare_label()
        self._update_controls()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Control-z>", lambda _e: self.undo_mask())
        self.root.bind("<Control-y>", lambda _e: self.redo_mask())
        self.root.bind("<Control-Shift-Z>", lambda _e: self.redo_mask())
        self.root.after(self.POLL_MS, self._poll_events)

    # ================================================================== UI setup
    def _button(self, parent: tk.Widget, text: str, command: Any, bg: str) -> tk.Button:
        return tk.Button(
            parent, text=text, command=command, bg=bg, fg="white",
            activebackground=bg, activeforeground="white", disabledforeground="#e6e6e6",
            relief=tk.FLAT, cursor="hand2", font=("Segoe UI", 10, "bold"),
            pady=6, padx=8, takefocus=0,
        )

    def _section(self, parent: tk.Widget, title: str) -> tk.LabelFrame:
        frame = tk.LabelFrame(
            parent, text=title, bg="white", fg="#2c3e50",
            font=("Segoe UI", 10, "bold"), bd=1, relief=tk.GROOVE,
            padx=10, pady=8,
        )
        frame.pack(fill=tk.X, padx=14, pady=(8, 0))
        return frame

    def _build_ui(self) -> None:
        status_bar = tk.Label(
            self.root, textvariable=self.status_var, bg="#34495e", fg="white",
            anchor=tk.W, padx=10, pady=5, font=("Segoe UI", 9),
        )
        status_bar.pack(side=tk.BOTTOM, fill=tk.X)

        main = tk.Frame(self.root, bg="#f0f0f0")
        main.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # ---------- Left panel (scrollable, wheel is scoped to this panel) ----------
        self.left_container = tk.Frame(main, bg="white", width=360, highlightbackground="#d0d7de", highlightthickness=1)
        self.left_container.pack(side=tk.LEFT, fill=tk.Y, padx=(0, 10))
        self.left_container.pack_propagate(False)
        self.left_canvas = tk.Canvas(self.left_container, bg="white", highlightthickness=0, width=342)
        left_scroll = tk.Scrollbar(self.left_container, orient="vertical", command=self.left_canvas.yview)
        self.left_inner = tk.Frame(self.left_canvas, bg="white")
        self._left_window = self.left_canvas.create_window((0, 0), window=self.left_inner, anchor="nw", width=340)
        self.left_inner.bind("<Configure>", lambda _e: self.left_canvas.configure(scrollregion=self.left_canvas.bbox("all")))
        self.left_canvas.bind("<Configure>", lambda e: self.left_canvas.itemconfigure(self._left_window, width=e.width))
        self.left_canvas.configure(yscrollcommand=left_scroll.set)
        left_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.left_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        title = tk.Label(self.left_inner, text="Watermark Remover", bg="#2c3e50", fg="white",
                         font=("Segoe UI", 16, "bold"), pady=12)
        title.pack(fill=tk.X)

        files = self._section(self.left_inner, "1. Images")
        self.btn_open = self._button(files, "Open Image(s)...", self.open_images, "#3498db")
        self.btn_open.pack(fill=tk.X)
        nav = tk.Frame(files, bg="white")
        nav.pack(fill=tk.X, pady=(8, 0))
        self.btn_prev = self._button(nav, "< Prev", self.load_previous, "#34495e")
        self.btn_prev.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 3))
        self.btn_next = self._button(nav, "Next >", self.load_next, "#34495e")
        self.btn_next.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(3, 0))
        tk.Label(files, textvariable=self.nav_var, bg="white", fg="#555555",
                 font=("Segoe UI", 9), wraplength=300, justify=tk.LEFT).pack(fill=tk.X, pady=(6, 0))

        detect = self._section(self.left_inner, "2. Mask and Method")
        row = tk.Frame(detect, bg="white")
        row.pack(fill=tk.X)
        tk.Label(row, text="Detector", bg="white", width=9, anchor=tk.W).pack(side=tk.LEFT)
        self.detector_combo = ttk.Combobox(row, textvariable=self.detector_var, state="readonly",
                                           values=("manual", "text", "florence"), width=18)
        self.detector_combo.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.detector_combo.bind("<<ComboboxSelected>>", self._on_method_change)
        row = tk.Frame(detect, bg="white")
        row.pack(fill=tk.X, pady=(6, 0))
        tk.Label(row, text="Backend", bg="white", width=9, anchor=tk.W).pack(side=tk.LEFT)
        self.backend_combo = ttk.Combobox(row, textvariable=self.backend_var, state="readonly",
                                          values=("lama", "alpha", "telea", "ns", "sd"), width=18)
        self.backend_combo.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.backend_combo.bind("<<ComboboxSelected>>", self._on_method_change)
        tk.Label(detect, textvariable=self.info_var, bg="white", fg="#555555",
                 font=("Segoe UI", 9), wraplength=300, justify=tk.LEFT).pack(fill=tk.X, pady=(6, 0))

        brush = self._section(self.left_inner, "3. Manual Mask")
        b_row = tk.Frame(brush, bg="white")
        b_row.pack(fill=tk.X)
        tk.Label(b_row, text="Brush", bg="white", width=6, anchor=tk.W).pack(side=tk.LEFT)
        self.brush_scale = tk.Scale(b_row, from_=3, to=100, orient=tk.HORIZONTAL, variable=self.brush_var,
                                    bg="white", highlightthickness=0, showvalue=True, length=200)
        self.brush_scale.pack(side=tk.LEFT, fill=tk.X, expand=True)
        act = tk.Frame(brush, bg="white")
        act.pack(fill=tk.X, pady=(6, 0))
        self.btn_detect = self._button(act, "Detect Mask", self.detect_mask, "#e67e22")
        self.btn_detect.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 3))
        self.btn_clear = self._button(act, "Clear", self.clear_mask, "#95a5a6")
        self.btn_clear.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=3)
        hist = tk.Frame(brush, bg="white")
        hist.pack(fill=tk.X, pady=(6, 0))
        self.btn_undo = self._button(hist, "Undo", self.undo_mask, "#7f8c8d")
        self.btn_undo.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 3))
        self.btn_redo = self._button(hist, "Redo", self.redo_mask, "#7f8c8d")
        self.btn_redo.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=3)
        mask_files = tk.Frame(brush, bg="white")
        mask_files.pack(fill=tk.X, pady=(6, 0))
        self.btn_load_mask = self._button(mask_files, "Load PNG", self.load_mask_png, "#16a085")
        self.btn_load_mask.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 3))
        self.btn_save_mask = self._button(mask_files, "Save PNG", self.save_mask_png, "#16a085")
        self.btn_save_mask.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=3)
        opts = tk.Frame(brush, bg="white")
        opts.pack(fill=tk.X, pady=(8, 0))
        tk.Checkbutton(opts, text="Show mask overlay", variable=self.overlay_var, command=self._render,
                       bg="white", activebackground="white", anchor=tk.W).pack(side=tk.LEFT)

        process = self._section(self.left_inner, "4. Remove and Save")
        self.btn_process = self._button(process, "Process Current", self.process_current, "#27ae60")
        self.btn_process.pack(fill=tk.X)
        batch_row = tk.Frame(process, bg="white")
        batch_row.pack(fill=tk.X, pady=(6, 0))
        tk.Label(batch_row, text="Batch mask", bg="white").pack(side=tk.LEFT)
        self.mask_mode_combo = ttk.Combobox(batch_row, textvariable=self.mask_mode_var, state="readonly",
                                            values=("reuse", "per-image"), width=10)
        self.mask_mode_combo.pack(side=tk.LEFT, padx=(6, 0), fill=tk.X, expand=True)
        self.mask_mode_combo.bind("<<ComboboxSelected>>", lambda _e: self._update_info())
        self.btn_process_all = self._button(process, "Process All (Batch)", self.process_all, "#16a085")
        self.btn_process_all.pack(fill=tk.X, pady=(6, 0))
        self.progress = ttk.Progressbar(process, mode="determinate", maximum=1, value=0)
        self.progress.pack(fill=tk.X, pady=(8, 0))
        save_row = tk.Frame(process, bg="white")
        save_row.pack(fill=tk.X, pady=(8, 0))
        self.btn_save = self._button(save_row, "Save Current", self.save_current, "#9b59b6")
        self.btn_save.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=(0, 3))
        self.btn_save_all = self._button(save_row, "Save All", self.save_all, "#8e44ad")
        self.btn_save_all.pack(side=tk.LEFT, expand=True, fill=tk.X, padx=3)

        help_frame = self._section(self.left_inner, "Tips")
        help_text = (
            "Wheel over image: zoom. Middle-drag or Ctrl+left-drag: pan.\n"
            "Left-drag: draw mask. Right-drag: erase.\n"
            "The 'alpha' backend needs 'diff' detection, which is CLI-only.\n"
            "telea/ns are scratches-only fallbacks."
        )
        tk.Label(help_frame, text=help_text, bg="white", fg="#555555", font=("Segoe UI", 9),
                 wraplength=300, justify=tk.LEFT).pack(fill=tk.X)
        tk.Frame(self.left_inner, bg="white", height=16).pack()

        # ---------- Right workspace ----------
        right = tk.Frame(main, bg="white", highlightbackground="#d0d7de", highlightthickness=1)
        right.pack(side=tk.RIGHT, fill=tk.BOTH, expand=True)
        hint = tk.Label(
            right,
            text="Wheel: zoom | Middle-drag or Ctrl+drag: pan | Left: draw | Right: erase | Ctrl+Z / Ctrl+Y: undo / redo",
            bg="white", fg="#555555", font=("Segoe UI", 9), anchor=tk.W, padx=8, pady=4,
        )
        hint.pack(side=tk.BOTTOM, fill=tk.X)
        compare_bar = tk.Frame(right, bg="white")
        compare_bar.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=(0, 6))
        tk.Label(compare_bar, text="Before", bg="white", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
        self.compare_scale = ttk.Scale(
            compare_bar, from_=0.0, to=1.0, variable=self.compare_var,
            command=self._on_compare_changed, length=300,
        )
        self.compare_scale.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=8)
        tk.Label(compare_bar, text="After", bg="white", font=("Segoe UI", 9, "bold")).pack(side=tk.LEFT)
        tk.Label(compare_bar, textvariable=self.compare_label_var, bg="white", fg="#555555",
                 font=("Segoe UI", 9), width=25, anchor=tk.E).pack(side=tk.RIGHT)

        self.canvas = tk.Canvas(right, bg="#ecf0f1", highlightthickness=0, cursor="crosshair")
        self.canvas.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        self.canvas.bind("<ButtonPress-1>", self._on_left_down)
        self.canvas.bind("<B1-Motion>", self._on_left_move)
        self.canvas.bind("<ButtonRelease-1>", self._on_left_up)
        self.canvas.bind("<ButtonPress-3>", self._on_right_down)
        self.canvas.bind("<B3-Motion>", self._on_right_move)
        self.canvas.bind("<ButtonRelease-3>", self._on_right_up)
        self.canvas.bind("<ButtonPress-2>", self._on_pan_start)
        self.canvas.bind("<B2-Motion>", self._on_pan_move)
        self.canvas.bind("<ButtonRelease-2>", self._on_pan_end)
        self.canvas.bind("<MouseWheel>", self._on_canvas_wheel)
        self.canvas.bind("<Button-4>", lambda e: self._zoom(e, 1.12))
        self.canvas.bind("<Button-5>", lambda e: self._zoom(e, 1.0 / 1.12))
        self.canvas.bind("<Configure>", self._on_canvas_configure)

    # ================================================================== mouse wheel
    def _on_left_mousewheel(self, event: tk.Event) -> str:
        num = getattr(event, "num", None)
        if num == 4:
            steps = -3
        elif num == 5:
            steps = 3
        else:
            delta = int(getattr(event, "delta", 0))
            if delta == 0:
                return "break"
            steps = -3 if delta > 0 else 3
            if abs(delta) >= 120:
                steps = int(-delta / 120 * 3)
        self.left_canvas.yview_scroll(steps, "units")
        return "break"

    def _bind_left_mousewheel(self, widget: tk.Widget) -> None:
        """Bind wheel events on the left panel only. No global bind_all is used."""
        widget.bind("<MouseWheel>", self._on_left_mousewheel, add="+")
        widget.bind("<Button-4>", self._on_left_mousewheel, add="+")
        widget.bind("<Button-5>", self._on_left_mousewheel, add="+")
        for child in widget.winfo_children():
            self._bind_left_mousewheel(child)

    # ================================================================== helpers
    @staticmethod
    def _key(path: Any) -> str:
        return str(Path(path))

    def _config_from_ui(self) -> PipelineConfig:
        return PipelineConfig()

    def _detector_kwargs(self, name: str) -> Dict[str, Any]:
        if name == "text":
            return {"engine": "paddleocr", "device": "auto"}
        if name == "florence":
            return {"device": "auto", "use_sam": False}
        return {}

    def _backend_kwargs(self, name: str) -> Dict[str, Any]:
        if name in ("lama", "alpha"):
            return {"device": "auto", "impl": "auto"}
        return {"device": "auto"} if name == "sd" else {}

    def _on_method_change(self, _event: Optional[tk.Event] = None) -> None:
        self._update_info()
        self._update_controls()

    def _update_info(self) -> None:
        detector = self.detector_var.get()
        backend = self.backend_var.get()
        mode_text = (
            "Batch reuse: one automatic mask per image size."
            if self.mask_mode_var.get() == "reuse"
            else "Batch per-image: run the detector for every image."
        )
        text = f"{DETECTOR_HINTS.get(detector, '')}\n{BACKEND_HINTS.get(backend, '')}\n{mode_text}"
        self.info_var.set(text)

    def _update_compare_label(self) -> None:
        after = float(self.compare_var.get())
        self.compare_label_var.set(f"Before {round((1.0 - after) * 100)}% | After {round(after * 100)}%")

    def _current_result(self) -> Optional[ProcessResult]:
        if self.current_path is None:
            return None
        return self.path_results.get(self.current_path)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.root.configure(cursor="watch" if busy else "")
        self._update_controls()

    def _update_controls(self) -> None:
        has_image = self.original_rgb is not None and self.mask is not None
        has_mask = bool(has_image and self.mask is not None and self.mask.any())
        has_result = self._current_result() is not None
        any_results = bool(self.path_results)
        normal = tk.NORMAL
        disabled = tk.DISABLED
        busy_off = not self._busy

        def set_state(widget: tk.Widget, enabled: bool) -> None:
            try:
                widget.configure(state=normal if enabled else disabled)
            except tk.TclError:
                pass

        set_state(self.btn_open, busy_off)
        set_state(self.btn_prev, busy_off and len(self.queue_paths) > 1 and self.current_index > 0)
        set_state(self.btn_next, busy_off and len(self.queue_paths) > 1 and self.current_index < len(self.queue_paths) - 1)
        set_state(self.btn_detect, busy_off and has_image and self.detector_var.get() != "manual")
        set_state(self.btn_clear, busy_off and has_mask)
        set_state(self.btn_undo, busy_off and self.history.can_undo)
        set_state(self.btn_redo, busy_off and self.history.can_redo)
        set_state(self.btn_load_mask, busy_off and has_image)
        set_state(self.btn_save_mask, busy_off and has_mask)
        set_state(self.btn_process, busy_off and has_image)
        set_state(self.btn_process_all, busy_off and bool(self.queue_paths))
        set_state(self.btn_save, busy_off and has_result)
        set_state(self.btn_save_all, busy_off and any_results)
        state = ([disabled] if (self._busy or not has_result) else ["!disabled"])
        self.compare_scale.state(state)
        if not has_result:
            self.compare_var.set(0.5)
            self._update_compare_label()
        self._update_nav()

    def _update_nav(self) -> None:
        if not self.queue_paths:
            self.nav_var.set("No images loaded")
            return
        processed = sum(1 for key in self.path_masks if key in self.path_results)
        name = Path(self.queue_paths[self.current_index]).name
        pct = 0.0
        if self.mask is not None and self.mask.size:
            pct = float(self.mask.mean()) * 100.0
        self.nav_var.set(
            f"Image {self.current_index + 1}/{len(self.queue_paths)}: {name}\n"
            f"Processed: {len(self.path_results)} | Mask: {pct:.1f}% of image"
        )

    # ================================================================== image loading
    def open_images(self) -> None:
        if self._busy:
            return
        filenames = filedialog.askopenfilenames(title="Open one or more images", filetypes=SUPPORTED_FILETYPES)
        if not filenames:
            return
        self._set_queue(list(filenames), 0)

    def _set_queue(self, paths: List[str], index: int) -> None:
        self.queue_paths = list(paths)
        self.current_index = max(0, min(index, len(paths) - 1))
        self.path_masks = {}
        self.path_results = {}
        self.path_meta = {}
        self.batch_report = None
        self.progress.configure(maximum=max(1, len(self.queue_paths)), value=0)
        self._load_current()

    def _load_current(self) -> None:
        if not self.queue_paths:
            return
        raw_path = self.queue_paths[self.current_index]
        key = self._key(raw_path)
        try:
            loaded = load_image(raw_path)
        except Exception as exc:
            messagebox.showerror("Open failed", f"Could not open {Path(raw_path).name}:\n{exc}")
            self.status_var.set(f"Failed to open {Path(raw_path).name}")
            return
        self.current_path = key
        self.original_rgb = loaded.rgb
        self.alpha = loaded.alpha
        self.metadata = loaded.metadata
        self.path_meta[key] = (loaded.metadata, loaded.alpha)
        existing = self.path_masks.get(key)
        if existing is None or existing.shape != loaded.rgb.shape[:2]:
            existing = np.zeros(loaded.rgb.shape[:2], dtype=bool)
        self.mask = existing.copy()
        self.history.reset(self.mask)
        self._auto_fit = True
        self.root.update_idletasks()
        if not self.path_results:
            self.compare_var.set(0.5)
        self._fit_view()
        self._render()
        self._update_controls()
        result = self.path_results.get(key)
        state_text = " | result ready" if result is not None else ""
        self.status_var.set(f"{Path(raw_path).name} ({loaded.width}x{loaded.height}){state_text}")

    def _save_current_mask_to_cache(self) -> None:
        if self.current_path is not None and self.mask is not None:
            self.path_masks[self.current_path] = self.mask.copy()

    def load_previous(self) -> None:
        if self._busy or self.current_index <= 0:
            return
        self._save_current_mask_to_cache()
        self.current_index -= 1
        self._load_current()

    def load_next(self) -> None:
        if self._busy or self.current_index >= len(self.queue_paths) - 1:
            return
        self._save_current_mask_to_cache()
        self.current_index += 1
        self._load_current()

    # ================================================================== view/render
    def _fit_view(self) -> None:
        if self.original_rgb is None:
            return
        cw = max(self.canvas.winfo_width(), 10)
        ch = max(self.canvas.winfo_height(), 10)
        ih, iw = self.original_rgb.shape[:2]
        self.scale = min(cw / float(iw), ch / float(ih)) * 0.96
        self.offset_x = (cw - iw * self.scale) / 2.0
        self.offset_y = (ch - ih * self.scale) / 2.0

    def _on_canvas_configure(self, _event: tk.Event) -> None:
        if self._auto_fit and self.original_rgb is not None:
            self._fit_view()
            self._render()

    def _screen_to_image(self, sx: float, sy: float) -> Tuple[float, float]:
        return (sx - self.offset_x) / self.scale, (sy - self.offset_y) / self.scale

    def _on_canvas_wheel(self, event: tk.Event) -> str:
        factor = 1.12 if getattr(event, "delta", 0) > 0 else 1.0 / 1.12
        return self._zoom(event, factor)

    def _zoom(self, event: tk.Event, factor: float) -> str:
        if self.original_rgb is None:
            return "break"
        sx, sy = float(event.x), float(event.y)
        ix, iy = self._screen_to_image(sx, sy)
        new_scale = float(np.clip(self.scale * factor, 0.03, 32.0))
        self.scale = new_scale
        self.offset_x = sx - ix * new_scale
        self.offset_y = sy - iy * new_scale
        self._auto_fit = False
        self._render()
        return "break"

    def _on_compare_changed(self, _value: Optional[str] = None) -> None:
        self._update_compare_label()
        if self._compare_job is not None:
            try:
                self.root.after_cancel(self._compare_job)
            except tk.TclError:
                pass
        self._compare_job = self.root.after(16, self._render_compare_now)

    def _render_compare_now(self) -> None:
        self._compare_job = None
        self._render()

    def _show_canvas(self, rgb_bgra: np.ndarray) -> None:
        self._photo = ImageTk.PhotoImage(Image.fromarray(rgb_bgra))
        self.canvas.create_image(0, 0, anchor=tk.NW, image=self._photo)

    def _render(self) -> None:
        self.canvas.delete("all")
        if self.original_rgb is None or self.mask is None:
            return
        cw = max(self.canvas.winfo_width(), 1)
        ch = max(self.canvas.winfo_height(), 1)
        ih, iw = self.original_rgb.shape[:2]
        processed: Optional[np.ndarray] = None
        result = self._current_result()
        if result is not None:
            processed = result.image

        x0 = max(0, int(np.floor((0.0 - self.offset_x) / self.scale)))
        y0 = max(0, int(np.floor((0.0 - self.offset_y) / self.scale)))
        x1 = min(iw, int(np.ceil((cw - self.offset_x) / self.scale)))
        y1 = min(ih, int(np.ceil((ch - self.offset_y) / self.scale)))
        background = np.empty((ch, cw, 3), dtype=np.uint8)
        background[:] = self._canvas_bg
        if x1 <= x0 or y1 <= y0:
            self._show_canvas(background)
            return

        tw = max(1, int(round((x1 - x0) * self.scale)))
        th = max(1, int(round((y1 - y0) * self.scale)))
        interpolation = cv2.INTER_AREA if self.scale < 1.0 else (cv2.INTER_NEAREST if self.scale >= 3.0 else cv2.INTER_LINEAR)
        original_view = cv2.resize(self.original_rgb[y0:y1, x0:x1], (tw, th), interpolation=interpolation)
        compare = float(np.clip(self.compare_var.get(), 0.0, 1.0))
        px = int(round(self.offset_x + x0 * self.scale))
        py = int(round(self.offset_y + y0 * self.scale))

        if processed is not None:
            processed_view = cv2.resize(processed[y0:y1, x0:x1], (tw, th), interpolation=interpolation)
            view = processed_view.copy()
            split_px = int(round((1.0 - compare) * cw))
            local_split = int(np.clip(split_px - px, 0, tw))
            if local_split > 0:
                view[:, :local_split] = original_view[:, :local_split]
        else:
            view = original_view

        if self.overlay_var.get() and self.mask.any():
            mask_crop = self.mask[y0:y1, x0:x1].astype(np.uint8)
            mask_view = cv2.resize(mask_crop, (tw, th), interpolation=cv2.INTER_NEAREST).astype(np.float32) * 0.42
            if mask_view.any():
                tint = np.array([255, 64, 64], dtype=np.float32)[None, None, :]
                alpha = mask_view[..., None]
                view = np.clip(view.astype(np.float32) * (1.0 - alpha) + tint * alpha, 0, 255).astype(np.uint8)

        dst_x0, dst_y0 = max(0, px), max(0, py)
        dst_x1, dst_y1 = min(cw, px + tw), min(ch, py + th)
        if dst_x1 > dst_x0 and dst_y1 > dst_y0:
            src_x0, src_y0 = dst_x0 - px, dst_y0 - py
            src_x1, src_y1 = src_x0 + (dst_x1 - dst_x0), src_y0 + (dst_y1 - dst_y0)
            background[dst_y0:dst_y1, dst_x0:dst_x1] = view[src_y0:src_y1, src_x0:src_x1]
        self._show_canvas(background)

        if processed is not None:
            self.canvas.create_text(12, 12, text="Before", anchor=tk.NW, fill="white",
                                    font=("Segoe UI", 10, "bold"))
            self.canvas.create_text(cw - 12, 12, text="After", anchor=tk.NE, fill="white",
                                    font=("Segoe UI", 10, "bold"))
            split_px = int(round((1.0 - compare) * cw))
            if 0 < split_px < cw:
                self.canvas.create_line(split_px, 0, split_px, ch, fill="#ffcc33", width=2)
                self.canvas.create_oval(split_px - 6, ch // 2 - 6, split_px + 6, ch // 2 + 6,
                                        fill="#ffcc33", outline="#2c3e50")

    # ================================================================== drawing / pan
    def _start_pan(self, event: tk.Event) -> None:
        self._panning = True
        self._pan_anchor = (float(event.x), float(event.y), self.offset_x, self.offset_y)
        self.canvas.configure(cursor="fleur")

    def _stop_pan(self) -> None:
        self._panning = False
        self.canvas.configure(cursor="crosshair")

    def _on_pan_start(self, event: tk.Event) -> str:
        if self.original_rgb is None:
            return "break"
        self._start_pan(event)
        return "break"

    def _on_pan_move(self, event: tk.Event) -> str:
        if not self._panning:
            return "break"
        sx, sy, ox, oy = self._pan_anchor
        self.offset_x = ox + (float(event.x) - sx)
        self.offset_y = oy + (float(event.y) - sy)
        self._auto_fit = False
        self._render()
        return "break"

    def _on_pan_end(self, _event: tk.Event) -> str:
        self._stop_pan()
        return "break"

    def _begin_stroke(self, mode: int, sx: float, sy: float) -> None:
        if self.original_rgb is None or self.mask is None or self._busy:
            return
        self._drawing = mode
        self._last_point = None
        self._paint_segment(sx, sy, erase=(mode == 2))

    def _paint_segment(self, sx: float, sy: float, erase: bool) -> None:
        if self.mask is None or self.original_rgb is None or self._drawing == 0:
            return
        ih, iw = self.mask.shape
        ix, iy = self._screen_to_image(sx, sy)
        ix = int(np.clip(round(ix), 0, iw - 1))
        iy = int(np.clip(round(iy), 0, ih - 1))
        start = self._last_point if self._last_point is not None else (ix, iy)
        thickness = max(1, int(round(float(self.brush_var.get()) * 2.0)))
        mask_u8 = np.ascontiguousarray(self.mask, dtype=np.uint8)
        color = 0 if erase else 1
        cv2.line(mask_u8, start, (ix, iy), color, thickness=thickness, lineType=cv2.LINE_8)
        cv2.circle(mask_u8, (ix, iy), max(1, thickness // 2), color, -1)
        self.mask = mask_u8.astype(bool)
        self._last_point = (ix, iy)
        self._render()

    def _commit_stroke(self) -> None:
        if self.mask is None:
            return
        if self.history.push(self.mask):
            self._save_current_mask_to_cache()
            self.status_var.set(f"Mask updated: {float(self.mask.mean()) * 100:.1f}% of image")
        self._update_controls()

    def _on_left_down(self, event: tk.Event) -> str:
        if getattr(event, "state", 0) & 0x0004:  # Ctrl + left = pan
            if self.original_rgb is not None:
                self._start_pan(event)
            return "break"
        self._begin_stroke(1, float(event.x), float(event.y))
        return "break"

    def _on_left_move(self, event: tk.Event) -> str:
        if self._panning:
            return self._on_pan_move(event)
        if self._drawing == 1:
            self._paint_segment(float(event.x), float(event.y), erase=False)
        return "break"

    def _on_left_up(self, _event: tk.Event) -> str:
        if self._panning:
            self._stop_pan()
        if self._drawing == 1:
            self._drawing = 0
            self._last_point = None
            self._commit_stroke()
        return "break"

    def _on_right_down(self, event: tk.Event) -> str:
        self._begin_stroke(2, float(event.x), float(event.y))
        return "break"

    def _on_right_move(self, event: tk.Event) -> str:
        if self._drawing == 2:
            self._paint_segment(float(event.x), float(event.y), erase=True)
        return "break"

    def _on_right_up(self, _event: tk.Event) -> str:
        if self._drawing == 2:
            self._drawing = 0
            self._last_point = None
            self._commit_stroke()
        return "break"

    # ================================================================== mask actions
    def clear_mask(self) -> None:
        if self._busy or self.mask is None or self.original_rgb is None:
            return
        self.mask = np.zeros(self.original_rgb.shape[:2], dtype=bool)
        self.history.push(self.mask)
        self._save_current_mask_to_cache()
        self._render()
        self._update_controls()
        self.status_var.set("Mask cleared.")

    def undo_mask(self) -> None:
        if self._busy or self.mask is None:
            return
        previous = self.history.undo()
        if previous is None:
            return
        self.mask = previous
        self._save_current_mask_to_cache()
        self._render()
        self._update_controls()
        self.status_var.set("Undo mask change.")

    def redo_mask(self) -> None:
        if self._busy or self.mask is None:
            return
        following = self.history.redo()
        if following is None:
            return
        self.mask = following
        self._save_current_mask_to_cache()
        self._render()
        self._update_controls()
        self.status_var.set("Redo mask change.")

    def load_mask_png(self) -> None:
        if self._busy or self.original_rgb is None or self.mask is None:
            return
        filename = filedialog.askopenfilename(title="Load mask PNG", filetypes=[("PNG", "*.png"), ("All files", "*.*")])
        if not filename:
            return
        try:
            loaded = load_mask(filename, expected_shape=self.original_rgb.shape[:2])
        except Exception as exc:
            messagebox.showerror("Mask load failed", str(exc))
            return
        self.mask = loaded
        self.history.push(self.mask)
        self._save_current_mask_to_cache()
        self._render()
        self._update_controls()
        self.status_var.set(f"Loaded mask {Path(filename).name}: {float(self.mask.mean()) * 100:.1f}% of image")

    def save_mask_png(self) -> None:
        if self.mask is None or self.original_rgb is None:
            return
        initial = "mask.png"
        if self.current_path:
            initial = f"{Path(self.current_path).stem}_mask.png"
        filename = filedialog.asksaveasfilename(title="Save mask PNG", defaultextension=".png",
                                                initialfile=initial, filetypes=[("PNG", "*.png")])
        if not filename:
            return
        try:
            save_mask(filename, self.mask)
        except Exception as exc:
            messagebox.showerror("Mask save failed", str(exc))
            return
        self.status_var.set(f"Mask saved: {Path(filename).name}")

    # ================================================================== detection worker
    def detect_mask(self) -> None:
        if self._busy or self.original_rgb is None or self.current_path is None:
            return
        detector_name = self.detector_var.get()
        if detector_name == "manual":
            messagebox.showinfo(
                "Manual mask",
                "The manual detector uses your brush mask. Draw on the image, or use Load PNG.",
            )
            return
        path = self.current_path
        image_rgb = self.original_rgb.copy()
        detector_kwargs = self._detector_kwargs(detector_name)
        config = self._config_from_ui()
        self._set_busy(True)
        self.status_var.set(f"Detecting mask with '{detector_name}'...")

        def work() -> None:
            try:
                detector = create_detector(detector_name, **detector_kwargs)
                pipeline = WatermarkPipeline(detector=detector, backend="telea", config=config)
                detection = pipeline.detect_only(image_rgb, DetectionContext(image_path=path), detector=detector)
                self._events.put(("detected", path, detection))
            except MaskCapExceeded as exc:
                self._events.put(("mask_cap", path, str(exc)))
            except Exception as exc:
                logger.exception("Mask detection failed")
                self._events.put(("error", "Mask detection failed", str(exc)))

        threading.Thread(target=work, daemon=True, name="wm-detect").start()

    def _handle_detected(self, path: str, detection: DetectionResult) -> None:
        if path != self.current_path or self.mask is None:
            return
        mask = as_binary_mask(detection.mask)
        if mask.shape != self.mask.shape:
            messagebox.showerror("Detect failed", "The mask size does not match the current image.")
            return
        self.mask = mask.copy()
        self.history.push(self.mask)
        self._save_current_mask_to_cache()
        self._render()
        self._update_controls()
        label_text = f", labels={len(detection.labels)}" if detection.labels else ""
        self.status_var.set(
            f"Detected mask with '{self.detector_var.get()}': {float(self.mask.mean()) * 100:.1f}% of image{label_text}. "
            "Review it before processing."
        )

    # ================================================================== process current
    def process_current(self) -> None:
        if self._busy or self.original_rgb is None or self.current_path is None or self.mask is None:
            return
        detector_name = self.detector_var.get()
        backend_name = self.backend_var.get()
        manual_mask = self.mask.copy() if self.mask.any() else None
        if manual_mask is None and detector_name == "manual":
            messagebox.showwarning(
                "No mask",
                "Draw the watermark area with the left mouse button, load a mask PNG, "
                "or select the text/florence detector and run Detect Mask.",
            )
            return
        path = self.current_path
        image_rgb = self.original_rgb.copy()
        detector_kwargs = self._detector_kwargs(detector_name) if manual_mask is None else {}
        active_detector_name = detector_name if manual_mask is None else "manual"
        backend_kwargs = self._backend_kwargs(backend_name)
        config = self._config_from_ui()
        self._set_busy(True)
        self.status_var.set(
            f"Processing {Path(path).name} with backend '{backend_name}' "
            f"({'manual mask' if manual_mask is not None else detector_name + ' detector'})..."
        )

        def work() -> None:
            try:
                detector = create_detector(active_detector_name, **detector_kwargs)
                backend = create_backend(backend_name, **backend_kwargs)
                pipeline = WatermarkPipeline(detector=detector, backend=backend, config=config)
                detection = DetectionResult(mask=manual_mask.copy(), source="manual") if manual_mask is not None else None
                result = pipeline.process_array(
                    image_rgb,
                    context=DetectionContext(image_path=path),
                    detection=detection,
                    detector=detector,
                    backend=backend,
                )
                self._events.put(("processed", path, result))
            except MaskCapExceeded as exc:
                self._events.put(("mask_cap", path, str(exc)))
            except Exception as exc:
                logger.exception("Processing failed")
                self._events.put(("error", "Processing failed", str(exc)))

        threading.Thread(target=work, daemon=True, name="wm-process").start()

    def _handle_processed(self, path: str, result: ProcessResult) -> None:
        self.path_results[path] = result
        self.path_meta.setdefault(path, (result.metadata, None)) if result.metadata is not None else None
        if path == self.current_path:
            if result.detection.source != "manual":
                self.mask = result.mask.copy()
                self.history.push(self.mask)
            self._save_current_mask_to_cache()
            self._update_compare_label()
            self._render()
        self._update_controls()
        self.status_var.set(
            f"Done: {Path(path).name} | style source={result.detection.source} | mask={result.mask_fraction * 100:.1f}% | "
            f"passes={result.passes} tiles={result.tiles}. Slide right for After, left for Before."
        )

    # ================================================================== batch
    def process_all(self) -> None:
        if self._busy or not self.queue_paths:
            if not self.queue_paths:
                messagebox.showwarning("No images", "Open one or more images first.")
            return
        paths = list(self.queue_paths)
        detector_name = self.detector_var.get()
        backend_name = self.backend_var.get()
        mask_mode = self.mask_mode_var.get()
        manual_mask = self.mask.copy() if self.mask is not None and self.mask.any() else None
        manual_shape = manual_mask.shape if manual_mask is not None else None
        if manual_mask is None and detector_name == "manual":
            messagebox.showwarning(
                "Manual detector",
                "Batch with the manual detector needs a drawn or loaded mask for the first image. "
                "Draw a mask, or select the text/florence detector and try again.",
            )
            return
        detector_kwargs = self._detector_kwargs(detector_name)
        backend_kwargs = self._backend_kwargs(backend_name)
        config = self._config_from_ui()

        def provider(rgb: np.ndarray, _path: Path) -> Optional[np.ndarray]:
            if manual_mask is not None and rgb.shape[:2] == manual_shape:
                return manual_mask.copy()
            return None

        self.progress.configure(maximum=max(1, len(paths)), value=0)
        self._set_busy(True)
        self.status_var.set(f"Batch: 0/{len(paths)} | starting with backend '{backend_name}'...")

        def work() -> None:
            try:
                detector = create_detector(detector_name, **detector_kwargs)
                backend = create_backend(backend_name, **backend_kwargs)
                pipeline = WatermarkPipeline(detector=detector, backend=backend, config=config)
                report = pipeline.process_batch(
                    paths,
                    mask_mode=mask_mode,
                    mask_provider=provider if manual_mask is not None else None,
                    detector_context_paths=paths,
                    progress_cb=lambda event: self._events.put(("progress", event)),
                    detector=detector,
                    backend=backend,
                )
                self._events.put(("batch_done", report))
            except Exception as exc:
                logger.exception("Batch processing failed")
                self._events.put(("error", "Batch processing failed", str(exc)))

        threading.Thread(target=work, daemon=True, name="wm-batch").start()

    def _handle_progress(self, event: Any) -> None:
        self.progress.configure(maximum=max(1, event.total), value=event.index + (0 if event.status == "start" else 1))
        name = Path(event.path).name
        if event.status == "start":
            self.status_var.set(f"Batch {event.index + 1}/{event.total}: processing {name}...")
        elif event.status == "ok":
            self.status_var.set(f"Batch {event.index + 1}/{event.total}: done {name}")
        else:
            self.status_var.set(f"Batch {event.index + 1}/{event.total}: failed {name}")

    def _handle_batch_done(self, report: BatchReport) -> None:
        self.batch_report = report
        for item in report.items:
            key = self._key(item.input_path)
            self.path_results[key] = item.result
            self.path_masks[key] = item.result.mask.copy()
            if item.result.metadata is not None:
                self.path_meta.setdefault(key, (item.result.metadata, None))
        current_key = self.current_path
        if current_key and current_key in self.path_results:
            current_result = self.path_results[current_key]
            if current_result.detection.source != "manual":
                self.mask = current_result.mask.copy()
                self.history.push(self.mask)
            self._save_current_mask_to_cache()
            self._render()
        self._set_busy(False)
        self.progress.configure(maximum=max(1, report.total), value=report.succeeded)
        summary = f"Batch complete: {report.succeeded}/{report.total} succeeded, {report.failed} failed."
        if report.failures:
            summary += "\n\nFailures:\n" + report.failure_summary()
        if report.succeeded:
            summary += "\n\nClick 'Save All' to export the processed images."
        self.status_var.set(f"Batch complete: {report.succeeded}/{report.total} succeeded, {report.failed} failed.")
        if report.failures:
            messagebox.showwarning("Batch finished with failures", summary)
        else:
            messagebox.showinfo("Batch complete", summary)

    # ================================================================== save
    def save_current(self) -> None:
        if self._busy:
            return
        if self.current_path is None:
            return
        result = self.path_results.get(self.current_path)
        if result is None:
            messagebox.showwarning("No result", "Process the current image first.")
            return
        source = Path(self.current_path)
        suggested = f"{source.stem}_no_watermark{source.suffix}"
        filename = filedialog.asksaveasfilename(
            title="Save processed image", initialfile=suggested,
            defaultextension=source.suffix or ".png",
            filetypes=[
                ("PNG", "*.png"), ("JPEG", "*.jpg *.jpeg"),
                ("WebP", "*.webp"), ("TIFF", "*.tif *.tiff"), ("All files", "*.*"),
            ],
        )
        if not filename:
            return
        try:
            save_image(
                filename, result.image, metadata=self.metadata, alpha=self.alpha,
                quality=95, lossless_webp=False,
            )
        except Exception as exc:
            messagebox.showerror("Save failed", str(exc))
            return
        self.status_var.set(f"Saved: {Path(filename).name}")

    def save_all(self) -> None:
        if self._busy:
            return
        if not self.path_results:
            messagebox.showwarning("No results", "Process one or more images first.")
            return
        output_dir = filedialog.askdirectory(title="Select output folder")
        if not output_dir:
            return
        saved = 0
        errors: List[str] = []
        for raw_path in self.queue_paths:
            key = self._key(raw_path)
            result = self.path_results.get(key)
            if result is None:
                continue
            source = Path(raw_path)
            try:
                if key in self.path_meta:
                    meta, alpha = self.path_meta[key]
                else:
                    loaded = load_image(source)
                    meta, alpha = loaded.metadata, loaded.alpha
                    self.path_meta[key] = (meta, alpha)
                if alpha is None and result.metadata is not None:
                    meta = result.metadata
                target = Path(output_dir) / f"{source.stem}_no_watermark{source.suffix}"
                save_image(target, result.image, metadata=meta, alpha=alpha, quality=95, lossless_webp=False)
                saved += 1
            except Exception as exc:
                errors.append(f"{source.name}: {exc}")
        summary = f"Saved {saved} image(s) to:\n{output_dir}"
        if errors:
            summary += "\n\nFailures:\n" + "\n".join(errors[:8])
            messagebox.showwarning("Save finished with failures", summary)
            self.status_var.set(f"Saved {saved} image(s); {len(errors)} failed.")
        else:
            messagebox.showinfo("Saved", summary)
            self.status_var.set(f"Saved {saved} image(s) to {output_dir}")

    # ================================================================== worker events
    def _poll_events(self) -> None:
        """Drain worker events on the Tk main thread. Rescheduled via root.after."""
        if self._closing:
            return
        try:
            while True:
                event = self._events.get_nowait()
                kind = event[0]
                if kind == "progress":
                    self._handle_progress(event[1])
                elif kind == "detected":
                    self._set_busy(False)
                    self._handle_detected(event[1], event[2])
                elif kind == "processed":
                    self._set_busy(False)
                    self._handle_processed(event[1], event[2])
                elif kind == "mask_cap":
                    self._set_busy(False)
                    self.detector_var.set("manual")
                    self._update_info()
                    self._update_controls()
                    self.status_var.set("Automatic mask was too large. Falling back to manual mask.")
                    messagebox.showwarning(
                        "Mask too large - manual fallback",
                        f"{event[2]}\n\nFallback to manual mode: draw the watermark area with the left mouse button, "
                        "or load a mask PNG, then process again.",
                    )
                elif kind == "batch_done":
                    self._handle_batch_done(event[1])
                elif kind == "error":
                    self._set_busy(False)
                    self.status_var.set(f"{event[1]}: {event[2]}")
                    messagebox.showerror(str(event[1]), str(event[2]))
        except queue.Empty:
            pass
        except Exception:
            logger.exception("Error while handling a worker event")
            self._busy = False
            self._update_controls()
        if not self._closing:
            self.root.after(self.POLL_MS, self._poll_events)

    def _on_close(self) -> None:
        self._closing = True
        self.root.destroy()


def main() -> None:
    """Launch the Tkinter GUI."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    root = tk.Tk()
    WatermarkRemoverApp(root)
    root.mainloop()


if __name__ == "__main__":  # pragma: no cover
    main()
