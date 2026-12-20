"""Optional Stable Diffusion inpainting backend (off by default)."""

from __future__ import annotations

import logging
from typing import Any, Optional

import cv2
import numpy as np
from PIL import Image

from .base import BackendContext, InpaintBackend
from ..errors import BackendError, MissingDependencyError

logger = logging.getLogger(__name__)


class StableDiffusionBackend(InpaintBackend):
    """Diffusers Stable Diffusion inpainting. Large download and slow on CPU."""

    name = "sd"
    description = "Optional diffusers Stable Diffusion inpainting (large model, off by default)"

    def __init__(
        self,
        model_id: str = "runwayml/stable-diffusion-inpainting",
        prompt: str = "clean detailed game background, natural textures, high quality",
        negative_prompt: str = "text, watermark, letters, logo, blurry, low quality",
        steps: int = 25,
        guidance: float = 7.0,
        seed: int = 0,
        device: str = "auto",
        cache_dir: Optional[str] = None,
    ) -> None:
        self.model_id = model_id
        self.prompt = prompt
        self.negative_prompt = negative_prompt
        self.steps = max(1, int(steps))
        self.guidance = float(guidance)
        self.seed = int(seed)
        self.device_setting = device
        self.cache_dir = cache_dir
        self._pipe: Any = None
        self._torch: Any = None
        self._device: str = "cpu"

    def _load(self) -> None:
        if self._pipe is not None:
            return
        try:
            import torch  # type: ignore
            from diffusers import StableDiffusionInpaintPipeline  # type: ignore
        except ImportError as exc:
            raise MissingDependencyError(
                "The Stable Diffusion backend", "torch and diffusers", "sd", str(exc)
            ) from exc
        self._torch = torch
        if self.device_setting == "auto":
            self._device = "cuda" if torch.cuda.is_available() else "cpu"
        elif self.device_setting in ("cuda", "gpu"):
            if not torch.cuda.is_available():
                raise BackendError("Stable Diffusion was asked to use CUDA, but CUDA is not available.")
            self._device = "cuda"
        else:
            self._device = self.device_setting
        if self._device == "cpu":
            logger.warning("Stable Diffusion on CPU is very slow. Prefer a CUDA device or the LaMa backend.")
        dtype = torch.float16 if self._device.startswith("cuda") else torch.float32
        try:
            kwargs: dict = {"torch_dtype": dtype, "safety_checker": None}
            if self.cache_dir:
                kwargs["cache_dir"] = self.cache_dir
            pipe = StableDiffusionInpaintPipeline.from_pretrained(self.model_id, **kwargs)
            pipe = pipe.to(self._device)
            try:
                pipe.enable_attention_slicing()
            except Exception:
                pass
            self._pipe = pipe
        except Exception as exc:
            raise BackendError(
                f"Could not load Stable Diffusion model '{self.model_id}'. Check the model id, "
                f"network access and GPU memory. Details: {exc}"
            ) from exc

    def inpaint(
        self,
        image_rgb: np.ndarray,
        mask: np.ndarray,
        context: Optional[BackendContext] = None,
    ) -> np.ndarray:
        binary = self._check_inputs(image_rgb, mask)
        if not binary.any():
            return image_rgb.copy()
        self._load()
        height, width = image_rgb.shape[:2]
        # Diffusers requires sizes divisible by 8. Pad by edge replication.
        pad_h = (-height) % 8
        pad_w = (-width) % 8
        if pad_h or pad_w:
            image_padded = cv2.copyMakeBorder(image_rgb, 0, pad_h, 0, pad_w, cv2.BORDER_REPLICATE)
            mask_padded = cv2.copyMakeBorder(binary.astype(np.uint8) * 255, 0, pad_h, 0, pad_w, cv2.BORDER_CONSTANT, value=0)
        else:
            image_padded = image_rgb
            mask_padded = binary.astype(np.uint8) * 255
        pil_image = Image.fromarray(np.ascontiguousarray(image_padded), mode="RGB")
        pil_mask = Image.fromarray(np.ascontiguousarray(mask_padded), mode="L")
        try:
            generator = self._torch.Generator(device="cpu").manual_seed(self.seed)
            result = self._pipe(
                prompt=self.prompt,
                negative_prompt=self.negative_prompt,
                image=pil_image,
                mask_image=pil_mask,
                width=image_padded.shape[1],
                height=image_padded.shape[0],
                num_inference_steps=self.steps,
                guidance_scale=self.guidance,
                generator=generator,
            ).images[0]
            arr = np.asarray(result.convert("RGB"), dtype=np.uint8)[:height, :width]
        except Exception as exc:
            raise BackendError(f"Stable Diffusion inpainting failed: {exc}") from exc
        out = image_rgb.copy()
        out[binary] = arr[binary]
        return out
