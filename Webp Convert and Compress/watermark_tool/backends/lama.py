"""LaMa inpainting backend (simple-lama-inpainting or IOPaint)."""

from __future__ import annotations

import importlib.util
import logging
import os
from typing import Any, Optional

import cv2
import numpy as np
from PIL import Image

from .base import BackendContext, InpaintBackend
from ..errors import BackendError, MissingDependencyError

logger = logging.getLogger(__name__)


class _SimpleLamaRunner:
    """TorchScript LaMa runner using simple-lama-inpainting's model + helpers.

    It loads the TorchScript file with ``map_location=device``. The original
    ``SimpleLama`` wrapper in version 0.1.0 calls ``torch.jit.load`` without a
    map location, which fails on CPU-only torch builds when the weights were
    saved from CUDA.
    """

    def __init__(self, torch_module: Any, device: Any, model_path: Optional[str] = None) -> None:
        try:
            from simple_lama_inpainting.models.model import LAMA_MODEL_URL  # type: ignore
            try:
                from simple_lama_inpainting.utils import download_model, prepare_img_and_mask  # type: ignore
            except ImportError:
                # simple-lama-inpainting 0.1.2+ moved the helpers to utils.util.
                from simple_lama_inpainting.utils.util import download_model, prepare_img_and_mask  # type: ignore
        except ImportError as exc:
            raise MissingDependencyError(
                "The LaMa backend", "simple-lama-inpainting", "lama", str(exc)
            ) from exc
        path = model_path or os.environ.get("LAMA_MODEL")
        if path:
            if not os.path.exists(path):
                raise FileNotFoundError(f"LaMa model file not found: {path}")
        else:
            path = download_model(LAMA_MODEL_URL)
        self._torch = torch_module
        self._prepare = prepare_img_and_mask
        self._device = device
        self.model = torch_module.jit.load(path, map_location=device)
        self.model.eval()
        self.model.to(device)

    def __call__(self, image: Image.Image, mask: Image.Image) -> Image.Image:
        image_tensor, mask_tensor = self._prepare(image, mask, self._device)
        with self._torch.inference_mode():
            inpainted = self.model(image_tensor, mask_tensor)
        result = inpainted[0].permute(1, 2, 0).detach().cpu().numpy()
        result = np.clip(result * 255, 0, 255).astype(np.uint8)
        return Image.fromarray(result)


class LamaBackend(InpaintBackend):
    """Large-mask inpainting with LaMa. Uses CUDA when torch reports it."""

    name = "lama"
    description = "LaMa inpainting (large masks); CUDA when available, else CPU"

    def __init__(self, impl: str = "auto", device: str = "auto", model_path: Optional[str] = None) -> None:
        if impl not in ("auto", "simple", "iopaint"):
            raise ValueError("impl must be 'auto', 'simple' or 'iopaint'")
        self.impl = impl
        self.device_setting = device
        self.model_path = model_path
        self._runner: Any = None
        self._runner_kind: Optional[str] = None
        self._torch: Any = None
        self._device: str = "cpu"
        self._request_cls: Any = None

    def _import_torch(self) -> Any:
        try:
            import torch  # type: ignore
        except ImportError as exc:
            raise MissingDependencyError(
                "The LaMa backend", "torch and simple-lama-inpainting (or iopaint)", "lama", str(exc)
            ) from exc
        return torch

    def _resolve_device(self) -> str:
        torch = self._import_torch()
        self._torch = torch
        if self.device_setting == "auto":
            return "cuda" if torch.cuda.is_available() else "cpu"
        if self.device_setting in ("cuda", "gpu"):
            if not torch.cuda.is_available():
                raise BackendError(
                    "LaMa was asked to use CUDA, but torch.cuda.is_available() is False. "
                    "Use --device cpu or install a CUDA-enabled torch build."
                )
            return "cuda"
        if self.device_setting == "cpu":
            return "cpu"
        # Allow explicit torch device strings such as "cuda:1" or "mps".
        if self.device_setting.startswith("cuda") and not torch.cuda.is_available():
            raise BackendError("LaMa was asked to use CUDA, but torch.cuda.is_available() is False.")
        return self.device_setting

    def _ensure_loaded(self) -> None:
        if self._runner is not None:
            return
        device = self._resolve_device()
        self._device = device
        impl = self.impl
        has_simple = importlib.util.find_spec("simple_lama_inpainting") is not None
        has_iopaint = importlib.util.find_spec("iopaint") is not None
        if impl == "auto":
            if has_simple:
                impl = "simple"
            elif has_iopaint:
                impl = "iopaint"
            else:
                raise MissingDependencyError(
                    "The LaMa backend", "simple-lama-inpainting (or iopaint)", "lama",
                    "neither package is installed",
                )
        if impl == "simple":
            if not has_simple:
                raise MissingDependencyError(
                    "The LaMa backend", "simple-lama-inpainting", "lama", "package is not installed"
                )
            try:
                self._runner = _SimpleLamaRunner(self._torch, self._torch.device(device), self.model_path)
            except MissingDependencyError:
                raise
            except Exception as exc:
                raise BackendError(
                    "Could not load the LaMa model. The first run downloads big-lama.pt; "
                    f"check network access or set LAMA_MODEL to a local TorchScript file. Details: {exc}"
                ) from exc
            self._runner_kind = "simple"
            logger.info("Loaded simple-lama-inpainting on %s", device)
        else:
            if not has_iopaint:
                raise MissingDependencyError(
                    "The LaMa backend", "iopaint", "lama", "package is not installed"
                )
            try:
                from iopaint.model_manager import ModelManager  # type: ignore
                from iopaint.schema import InpaintRequest  # type: ignore
                device_name = "cuda" if str(device).startswith("cuda") else str(device)
                self._runner = ModelManager(name="lama", device=device_name)
                self._request_cls = InpaintRequest
            except Exception as exc:
                raise BackendError(f"Could not load IOPaint LaMa. Details: {exc}") from exc
            self._runner_kind = "iopaint"
            logger.info("Loaded IOPaint LaMa on %s", device)

    def _cuda_available(self) -> bool:
        try:
            return bool(self._torch.cuda.is_available())
        except Exception:
            return False

    def inpaint(
        self,
        image_rgb: np.ndarray,
        mask: np.ndarray,
        context: Optional[BackendContext] = None,
    ) -> np.ndarray:
        binary = self._check_inputs(image_rgb, mask)
        if not binary.any():
            return image_rgb.copy()
        self._ensure_loaded()
        height, width = image_rgb.shape[:2]
        try:
            if self._runner_kind == "simple":
                pil_image = Image.fromarray(np.ascontiguousarray(image_rgb, dtype=np.uint8), mode="RGB")
                pil_mask = Image.fromarray(binary.astype(np.uint8) * 255, mode="L")
                result = self._runner(pil_image, pil_mask)
                if isinstance(result, Image.Image):
                    arr = np.asarray(result.convert("RGB"), dtype=np.uint8)
                else:
                    arr = np.asarray(result, dtype=np.uint8)
                if arr.shape[:2] != (height, width):
                    arr = cv2.resize(arr, (width, height), interpolation=cv2.INTER_LINEAR)
            else:
                bgr = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2BGR)
                mask_u8 = (binary.astype(np.uint8) * 255)
                result = self._runner(bgr, mask_u8, self._request_cls())
                arr = np.asarray(result, dtype=np.uint8)
                if arr.shape[:2] != (height, width):
                    arr = cv2.resize(arr, (width, height), interpolation=cv2.INTER_LINEAR)
                if arr.ndim == 3 and arr.shape[2] == 3:
                    arr = cv2.cvtColor(arr, cv2.COLOR_BGR2RGB)
        except BackendError:
            raise
        except Exception as exc:
            raise BackendError(f"LaMa inpainting failed: {exc}") from exc
        if arr.ndim != 3 or arr.shape[2] != 3:
            raise BackendError(f"LaMa returned an unexpected result with shape {arr.shape}.")
        out = image_rgb.copy()
        out[binary] = arr[:height, :width][binary]
        return out
