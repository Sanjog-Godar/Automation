"""Florence-2 open-vocabulary detection with optional SAM mask refinement."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image

from .base import DetectionContext, DetectionResult, Detector, boxes_mask, polygon_mask
from ..errors import DetectionError, MissingDependencyError
from ..masking import dilate_mask

logger = logging.getLogger(__name__)

TASK_PROMPT = "<OPEN_VOCABULARY_DETECTION>"
DEFAULT_PROMPTS = ("watermark", "text overlay")


def _to_float_list(value: object) -> List[float]:
    return [float(v) for v in np.asarray(value).reshape(-1).tolist()]


def extract_boxes_and_polygons(parsed: object) -> Tuple[List[List[float]], List[np.ndarray], List[str]]:
    """Extract boxes, polygons and labels from Florence post-processed output."""
    boxes: List[List[float]] = []
    polygons: List[np.ndarray] = []
    labels: List[str] = []
    if not isinstance(parsed, dict):
        return boxes, polygons, labels
    # The post-processor keys results by the task prompt. Be tolerant of shapes.
    data: Any = parsed.get(TASK_PROMPT, parsed)
    if isinstance(data, list) and data:
        data = data[0]
    if not isinstance(data, dict):
        return boxes, polygons, labels
    raw_boxes = data.get("bboxes")
    raw_polys = data.get("polygons")
    raw_box_labels = data.get("bbox_labels") or []
    raw_poly_labels = data.get("polygon_labels") or []

    if raw_polys is not None and len(raw_polys) > 0:
        for index, poly in enumerate(raw_polys):
            arr = np.asarray(poly, dtype=np.float32)
            if arr.ndim == 2 and arr.shape[1] == 2 and len(arr) >= 3:
                polygons.append(arr)
                if index < len(raw_poly_labels):
                    labels.append(str(raw_poly_labels[index]))
    if raw_boxes is not None and len(raw_boxes) > 0:
        for index, box in enumerate(raw_boxes):
            values = _to_float_list(box)
            if len(values) >= 4:
                boxes.append(values[:4])
                if index < len(raw_box_labels):
                    labels.append(str(raw_box_labels[index]))
    return boxes, polygons, labels


class FlorenceDetector(Detector):
    """Open-vocabulary watermark detection using Florence-2.

    Prompts such as ``watermark`` and ``text overlay`` are run through
    Florence-2's ``<OPEN_VOCABULARY_DETECTION>`` task. The optional ``use_sam``
    step refines each detected box with a SAM mask.
    """

    name = "florence"
    supports_residual_check = True

    def __init__(
        self,
        model_id: str = "microsoft/Florence-2-base",
        prompts: Optional[Sequence[str]] = None,
        use_sam: bool = False,
        sam_model_id: str = "facebook/sam-vit-base",
        dilate_px: int = 4,
        device: str = "auto",
        max_new_tokens: int = 1024,
        num_beams: int = 3,
        cache_dir: Optional[str] = None,
    ) -> None:
        self.model_id = model_id
        self.prompts = tuple(prompts) if prompts else DEFAULT_PROMPTS
        self.use_sam = bool(use_sam)
        self.sam_model_id = sam_model_id
        self.dilate_px = max(0, int(dilate_px))
        self.device_setting = device
        self.max_new_tokens = int(max_new_tokens)
        self.num_beams = int(num_beams)
        self.cache_dir = cache_dir
        self._model: Any = None
        self._processor: Any = None
        self._sam_model: Any = None
        self._sam_processor: Any = None
        self._torch: Any = None
        self._device: str = "cpu"
        self._loaded = False

    def _import_torch(self) -> Any:
        try:
            import torch  # type: ignore
        except ImportError as exc:
            raise MissingDependencyError(
                "The Florence detector", "torch, transformers, torchvision", "florence", str(exc)
            ) from exc
        return torch

    def _load_model(self) -> None:
        if self._loaded:
            return
        try:
            import torch  # type: ignore
            from transformers import AutoModelForCausalLM, AutoProcessor  # type: ignore
        except ImportError as exc:
            raise MissingDependencyError(
                "The Florence detector", "torch, transformers, torchvision", "florence", str(exc)
            ) from exc
        self._torch = torch
        if self.device_setting == "auto":
            self._device = "cuda" if torch.cuda.is_available() else "cpu"
        elif self.device_setting in ("cuda", "gpu"):
            if not torch.cuda.is_available():
                raise DetectionError("Florence was asked to use CUDA, but torch.cuda.is_available() is False.")
            self._device = "cuda:0"
        else:
            self._device = self.device_setting
        load_kwargs: Dict[str, Any] = {"trust_remote_code": True}
        if self.cache_dir:
            load_kwargs["cache_dir"] = self.cache_dir
        try:
            try:
                self._model = AutoModelForCausalLM.from_pretrained(
                    self.model_id, attn_implementation="eager", **load_kwargs
                )
            except (TypeError, ValueError):
                self._model = AutoModelForCausalLM.from_pretrained(self.model_id, **load_kwargs)
            self._model.to(self._device)
            self._model.eval()
            self._processor = AutoProcessor.from_pretrained(self.model_id, **load_kwargs)
        except Exception as exc:
            raise DetectionError(
                f"Could not load Florence model '{self.model_id}'. Check the model name, network access "
                f"and the optional dependencies. Details: {exc}"
            ) from exc
        self._loaded = True

    def _load_sam(self) -> None:
        if self._sam_model is not None:
            return
        torch = self._import_torch()
        try:
            from transformers import SamModel, SamProcessor  # type: ignore
        except ImportError as exc:
            raise MissingDependencyError(
                "SAM refinement", "torch, transformers, torchvision", "florence", str(exc)
            ) from exc
        try:
            load_kwargs: Dict[str, Any] = {}
            if self.cache_dir:
                load_kwargs["cache_dir"] = self.cache_dir
            self._sam_model = SamModel.from_pretrained(self.sam_model_id, **load_kwargs).to(self._device)
            self._sam_model.eval()
            self._sam_processor = SamProcessor.from_pretrained(self.sam_model_id, **load_kwargs)
        except Exception as exc:
            raise DetectionError(
                f"Could not load SAM model '{self.sam_model_id}'. Details: {exc}"
            ) from exc
        self._torch = torch

    def _run_prompt(self, image: Image.Image, prompt: str) -> Dict[str, Any]:
        torch = self._torch
        full_prompt = TASK_PROMPT + prompt
        inputs = self._processor(text=full_prompt, images=image, return_tensors="pt")
        input_ids = inputs["input_ids"].to(self._device)
        pixel_values = inputs["pixel_values"].to(self._device, dtype=torch.float32)
        with torch.inference_mode():
            generated_ids = self._model.generate(
                input_ids=input_ids,
                pixel_values=pixel_values,
                max_new_tokens=self.max_new_tokens,
                num_beams=self.num_beams,
                do_sample=False,
            )
        generated_text = self._processor.batch_decode(generated_ids, skip_special_tokens=False)[0]
        return self._processor.post_process_generation(
            generated_text, task=TASK_PROMPT, image_size=(image.width, image.height)
        )

    def _sam_masks(self, image: Image.Image, boxes: Sequence[Sequence[float]]) -> np.ndarray:
        self._load_sam()
        torch = self._torch
        width, height = image.size
        union = np.zeros((height, width), dtype=bool)
        for box in boxes:
            try:
                inputs = self._sam_processor(image, input_boxes=[[list(box)]], return_tensors="pt")
                inputs = {key: value.to(self._device) for key, value in inputs.items()}
                with torch.inference_mode():
                    outputs = self._sam_model(**inputs, multimask_output=False)
                masks = self._sam_processor.image_processor.post_process_masks(
                    outputs.pred_masks.cpu(),
                    inputs["original_sizes"].cpu(),
                    inputs["reshaped_input_sizes"].cpu(),
                )[0]
                arr = masks.detach().cpu().numpy()
                union |= np.any(arr.reshape(-1, height, width) > 0.0, axis=0)
            except Exception as exc:
                logger.warning("SAM refinement failed for one box (%s); using the box mask.", exc)
        return union

    def detect(self, image_rgb: np.ndarray, context: Optional[DetectionContext] = None) -> DetectionResult:
        if image_rgb.ndim != 3 or image_rgb.shape[2] != 3:
            raise DetectionError("FlorenceDetector needs an RGB image.")
        self._load_model()
        image = Image.fromarray(np.asarray(image_rgb, dtype=np.uint8), mode="RGB")
        height, width = image_rgb.shape[:2]
        all_boxes: List[List[float]] = []
        all_polygons: List[np.ndarray] = []
        labels: List[str] = []
        errors: List[str] = []
        for prompt in self.prompts:
            try:
                parsed = self._run_prompt(image, prompt)
            except Exception as exc:
                errors.append(f"{prompt}: {exc}")
                logger.warning("Florence prompt '%s' failed: %s", prompt, exc)
                continue
            boxes, polygons, found_labels = extract_boxes_and_polygons(parsed)
            all_boxes.extend(boxes)
            all_polygons.extend(polygons)
            labels.extend(found_labels or [prompt] * (len(boxes) + len(polygons)))
        if errors and not all_boxes and not all_polygons:
            raise DetectionError(
                "Florence detection failed for every prompt. Check that the model supports "
                f"open-vocabulary detection. Details: {'; '.join(errors)}"
            )

        mask = polygon_mask((height, width), all_polygons)
        if all_boxes:
            mask |= boxes_mask((height, width), all_boxes)
        refined = False
        if self.use_sam and all_boxes:
            sam_mask = self._sam_masks(image, all_boxes)
            if sam_mask.any():
                mask = sam_mask | polygon_mask((height, width), all_polygons)
                refined = True
        if self.dilate_px > 0 and mask.any():
            mask = dilate_mask(mask, self.dilate_px)
        if not mask.any():
            logger.warning("Florence found no '%s' regions.", "', '".join(self.prompts))
        return DetectionResult(
            mask=mask,
            source="auto",
            labels=labels,
            details={
                "model_id": self.model_id,
                "prompts": list(self.prompts),
                "boxes": len(all_boxes),
                "polygons": len(all_polygons),
                "sam_refined": refined,
                "prompt_errors": errors,
            },
        )
