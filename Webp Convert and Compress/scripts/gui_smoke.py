"""Non-interactive GUI smoke test: build the window, draw a mask, process, zoom, undo.

Run: python scripts/gui_smoke.py
It opens a Tk window briefly and prints PASS lines. No file dialogs or message boxes
are triggered on the success path.
"""

from __future__ import annotations

import sys
import tempfile
import time
import tkinter as tk
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from watermark_tool.gui.app import WatermarkRemoverApp
from watermark_tool.io.image_io import load_image, load_mask, save_mask
from watermark_tool.synthetic import make_synthetic_sample


def main() -> int:
    temp_dir = tempfile.TemporaryDirectory(prefix="wm_gui_smoke_")
    work = Path(temp_dir.name)
    sample = make_synthetic_sample(height=240, width=360, seed=100, opacity=0.35, spacing=(140, 80), font_size=28, angle=25)
    source = work / "input.png"
    from PIL import Image

    Image.fromarray(sample.watermarked).save(source)
    root = tk.Tk()
    app = WatermarkRemoverApp(root)
    root.update()
    print("PASS window created")
    app._set_queue([str(source)], 0)
    root.update()
    assert app.original_rgb is not None and app.mask is not None
    print("PASS image loaded and rendered", app.original_rgb.shape)

    # Draw a manual mask through the same state path as the brush.
    app.mask[15:70, 20:110] = True
    app.mask[100:160, 190:300] = True
    app.history.push(app.mask)
    app._save_current_mask_to_cache()
    app._render()
    root.update()
    print("PASS mask drawn and overlay rendered")

    # Undo and redo.
    app.undo_mask()
    assert not app.mask.any()
    app.redo_mask()
    assert app.mask.any()
    print("PASS undo and redo")

    # Zoom (wheel event) and pan (middle button event).
    before = app.scale
    app._zoom(SimpleNamespace(x=200, y=150), 1.2)
    assert app.scale > before
    app._pan_start = app._start_pan(SimpleNamespace(x=200, y=150))
    app._on_pan_move(SimpleNamespace(x=230, y=170))
    app._on_pan_end(SimpleNamespace(x=230, y=170))
    print("PASS zoom and pan")

    # Mask PNG save/load.
    mask_path = work / "mask.png"
    save_mask(mask_path, app.mask)
    loaded_mask = load_mask(mask_path, expected_shape=app.mask.shape)
    assert np.array_equal(loaded_mask, app.mask)
    print("PASS mask PNG save and load")

    # Compare slider and overlay toggle render without Tk errors.
    app.overlay_var.set(False)
    app._render()
    app.overlay_var.set(True)
    app.overlay_var.set(True)
    app._render()
    print("PASS overlay toggle")

    # Process with the dependency-free Telea scratch fallback in a worker thread.
    app.backend_var.set("telea")
    app.detector_var.set("manual")
    app.process_current()
    deadline = time.time() + 30
    while app._busy and time.time() < deadline:
        root.update()
        time.sleep(0.02)
    assert not app._busy, "worker did not finish"
    result = app._current_result()
    assert result is not None
    assert source.as_posix() in app.path_results or str(source) in app.path_results
    assert np.array_equal(result.image[~app.mask], app.original_rgb[~app.mask])
    print("PASS worker processed current image with Telea; outside mask unchanged")

    # Before/after slider values (0 = all before, 1 = all after).
    for value in (0.0, 0.5, 1.0):
        app.compare_var.set(value)
        app._on_compare_changed()
        root.update()
        time.sleep(0.03)
        root.update()
    assert app.compare_scale.instate(["!disabled"])
    print("PASS before/after slider rendered")

    # Check that no global bind_all handler exists and the left panel owns wheel events.
    assert not root.bind_all("<MouseWheel>")
    assert app.left_canvas.bind("<MouseWheel>")
    assert app.canvas.bind("<MouseWheel>")
    print("PASS mouse wheel is bound to left panel and canvas separately")

    # Batch path: reuse the drawn mask for a same-size image, and report a broken file.
    from tkinter import messagebox

    messages = []
    old_showinfo, old_showwarning, old_showerror = (
        messagebox.showinfo, messagebox.showwarning, messagebox.showerror,
    )
    messagebox.showinfo = lambda *a, **k: messages.append(("info", a))
    messagebox.showwarning = lambda *a, **k: messages.append(("warning", a))
    messagebox.showerror = lambda *a, **k: messages.append(("error", a))
    try:
        second_sample = make_synthetic_sample(height=240, width=360, seed=101, opacity=0.35, spacing=(140, 80), font_size=28, angle=25)
        second = work / "second.png"
        Image.fromarray(second_sample.watermarked).save(second)
        broken = work / "broken.png"
        broken.write_bytes(b"not an image")
        app._set_queue([str(source), str(second), str(broken)], 0)
        root.update()
        app.mask[15:70, 20:110] = True
        app.mask[100:160, 190:300] = True
        app.history.push(app.mask)
        app._save_current_mask_to_cache()
        app.detector_var.set("manual")
        app.backend_var.set("telea")
        app.mask_mode_var.set("reuse")
        app.process_all()
        deadline = time.time() + 30
        while app._busy and time.time() < deadline:
            root.update()
            time.sleep(0.02)
        assert not app._busy, "batch worker did not finish"
        report = app.batch_report
        assert report is not None
        assert report.total == 3 and report.succeeded == 2 and report.failed == 1
        assert report.failures[0].path.name == "broken.png"
        assert any(kind == "warning" for kind, _args in messages)
        assert len(app.path_results) == 2
        assert app.progress["value"] == 2
        print("PASS batch reuse, progress and failure report")
    finally:
        messagebox.showinfo, messagebox.showwarning, messagebox.showerror = (
            old_showinfo, old_showwarning, old_showerror,
        )

    app._on_close()
    print("GUI_SMOKE_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
