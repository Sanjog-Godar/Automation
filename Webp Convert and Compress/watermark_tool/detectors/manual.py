"""Manual masks: brush UI, mask PNG load/save, and explicit masks."""

from __future__ import annotations

from pathlib import Path
from typing import Optional, Sequence

import cv2
import numpy as np

from .base import DetectionContext, DetectionResult, Detector
from ..errors import DetectionError
from ..io.image_io import load_mask
from ..masking import as_binary_mask


def draw_mask_interactive(
    image_rgb: np.ndarray,
    initial_mask: Optional[np.ndarray] = None,
    title: str = "Watermark mask - draw the area, then press S or Enter",
    window_width: int = 1500,
    window_height: int = 900,
) -> np.ndarray:
    """Open a small OpenCV brush window and return a boolean mask.

    Left drag paints, right drag erases, the mouse wheel changes brush size,
    ``R`` resets, ``S``/Enter accepts and ``Esc``/``Q`` cancels.
    The window is scaled to fit the screen; the returned mask is full size.
    """
    rgb = np.asarray(image_rgb, dtype=np.uint8)
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        raise DetectionError("Manual brush needs an RGB image.")
    height, width = rgb.shape[:2]
    base_bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    mask = as_binary_mask(initial_mask).astype(np.uint8) * 255 if initial_mask is not None else np.zeros((height, width), np.uint8)
    if mask.shape != (height, width):
        raise DetectionError("The starting mask has a different size than the image.")

    scale = min(1.0, window_width / float(width), window_height / float(height), 40.0)
    disp_w, disp_h = max(1, int(round(width * scale))), max(1, int(round(height * scale)))
    display_base = cv2.resize(base_bgr, (disp_w, disp_h), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
    state = {"drawing": 0, "last": None, "brush": max(3, int(round(15 * scale))), "dirty": False}

    window = title.split(" - ")[0]

    def to_image(x: int, y: int) -> tuple:
        ix = int(np.clip(round(x / scale), 0, width - 1))
        iy = int(np.clip(round(y / scale), 0, height - 1))
        return ix, iy

    def apply_line(x: int, y: int, erase: bool) -> None:
        ix, iy = to_image(x, y)
        px, py = state["last"] if state["last"] is not None else (ix, iy)
        thickness = max(1, int(round(state["brush"] / scale * 2)))
        color = 0 if erase else 255
        cv2.line(mask, (px, py), (ix, iy), color, thickness=thickness, lineType=cv2.LINE_8)
        cv2.circle(mask, (ix, iy), max(1, thickness // 2), color, -1)
        state["last"] = (ix, iy)
        state["dirty"] = True

    def on_mouse(event: int, x: int, y: int, flags: int, _param: object) -> None:
        if event == cv2.EVENT_MOUSEWHEEL:
            delta = 2 if flags > 0 else -2
            state["brush"] = int(np.clip(state["brush"] + delta, 2, max(4, int(120 * scale))))
        elif event == cv2.EVENT_LBUTTONDOWN:
            state["drawing"] = 1
            state["last"] = None
            apply_line(x, y, erase=False)
        elif event == cv2.EVENT_RBUTTONDOWN:
            state["drawing"] = 2
            state["last"] = None
            apply_line(x, y, erase=True)
        elif event == cv2.EVENT_MOUSEMOVE and state["drawing"]:
            apply_line(x, y, erase=state["drawing"] == 2)
        elif event in (cv2.EVENT_LBUTTONUP, cv2.EVENT_RBUTTONUP):
            state["drawing"] = 0
            state["last"] = None

    def render() -> np.ndarray:
        small_mask = cv2.resize(mask, (disp_w, disp_h), interpolation=cv2.INTER_NEAREST)
        canvas = display_base.copy()
        color = np.zeros_like(canvas)
        color[:, :, 2] = small_mask  # red in BGR
        canvas = cv2.addWeighted(canvas, 0.72, color, 0.45, 0)
        cv2.putText(
            canvas,
            f"Brush {state['brush'] / scale * 2:.0f}px | L draw, R erase, wheel size, R reset, S save, Esc cancel",
            (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 3, cv2.LINE_AA,
        )
        cv2.putText(
            canvas,
            f"Brush {state['brush'] / scale * 2:.0f}px | L draw, R erase, wheel size, R reset, S save, Esc cancel",
            (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (20, 20, 20), 1, cv2.LINE_AA,
        )
        return canvas

    try:
        cv2.namedWindow(window, cv2.WINDOW_AUTOSIZE)
        cv2.setMouseCallback(window, on_mouse)
    except cv2.error as exc:
        raise DetectionError(
            "Cannot open an OpenCV window here (no display support). "
            "Use --mask-in with a mask PNG, or the Tkinter GUI."
        ) from exc

    try:
        while True:
            cv2.imshow(window, render())
            key = cv2.waitKey(20) & 0xFF
            if key in (ord("s"), ord("S"), 13, 32):
                break
            if key in (27, ord("q"), ord("Q")):
                raise DetectionError("Manual mask cancelled.")
            if key in (ord("r"), ord("R")):
                # The first R clears; this matches the documented "R reset".
                mask[:] = 0
                state["dirty"] = True
            elif key in (ord("+"), ord("=")):
                state["brush"] = int(np.clip(state["brush"] + 2, 2, max(4, int(120 * scale))))
            elif key == ord("-"):
                state["brush"] = int(np.clip(state["brush"] - 2, 2, max(4, int(120 * scale))))
    finally:
        try:
            cv2.destroyWindow(window)
            cv2.waitKey(1)
        except cv2.error:
            pass
    return mask > 0


class ManualDetector(Detector):
    """Use an explicit mask, a mask PNG, or the interactive brush UI."""

    name = "manual"
    supports_residual_check = False

    def __init__(
        self,
        mask: Optional[np.ndarray] = None,
        mask_path: Optional[str] = None,
        allow_interactive: bool = False,
    ) -> None:
        self._mask = as_binary_mask(mask) if mask is not None else None
        self.mask_path = Path(mask_path) if mask_path else None
        self.allow_interactive = allow_interactive

    def detect(self, image_rgb: np.ndarray, context: Optional[DetectionContext] = None) -> DetectionResult:
        height, width = image_rgb.shape[:2]
        if self._mask is not None:
            if self._mask.shape != (height, width):
                raise DetectionError(
                    f"Manual mask is {self._mask.shape[1]}x{self._mask.shape[0]}, "
                    f"but the image is {width}x{height}."
                )
            return DetectionResult(mask=self._mask.copy(), source="manual")
        if self.mask_path is not None:
            mask = load_mask(self.mask_path, expected_shape=(height, width))
            return DetectionResult(mask=mask, source="manual")
        interactive = self.allow_interactive or (context is not None and context.allow_interactive)
        if interactive:
            mask = draw_mask_interactive(image_rgb)
            return DetectionResult(mask=mask, source="manual")
        raise DetectionError(
            "The manual detector needs a mask. Draw one in the GUI, pass --mask-in mask.png, "
            "or use --interactive to open the brush window."
        )


def save_manual_mask(mask: np.ndarray, path: str) -> Path:
    """Convenience wrapper used by the GUI and CLI."""
    from ..io.image_io import save_mask

    return save_mask(path, mask)
