"""OCR / text detection masks (PaddleOCR or CRAFT)."""

from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any, Iterable, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .base import DetectionContext, DetectionResult, Detector, polygon_mask
from ..errors import DetectionError, MissingDependencyError
from ..masking import dilate_mask

logger = logging.getLogger(__name__)

Entry = Tuple[np.ndarray, float, str]


def _add_entry(entries: List[Entry], box: object, score: object, text: object) -> None:
    if box is None:
        return
    try:
        points = np.asarray(box, dtype=np.float32)
    except (TypeError, ValueError):
        return
    if points.ndim == 1 and points.size == 4:
        x1, y1, x2, y2 = points.tolist()
        points = np.array([[x1, y1], [x2, y1], [x2, y2], [x1, y2]], dtype=np.float32)
    if points.ndim != 2 or points.shape[1] != 2 or len(points) < 3:
        return
    try:
        value = float(score) if score is not None else 1.0
    except (TypeError, ValueError):
        value = 1.0
    entries.append((points, value, str(text) if text is not None else ""))


def _as_mapping(obj: object) -> Optional[dict]:
    if isinstance(obj, dict):
        return obj
    json_attr = getattr(obj, "json", None)
    if callable(json_attr):
        try:
            json_attr = json_attr()
        except Exception:
            json_attr = None
    if isinstance(json_attr, dict):
        return json_attr.get("res", json_attr) if isinstance(json_attr.get("res", json_attr), dict) else json_attr
    if hasattr(obj, "keys"):
        try:
            return {key: obj[key] for key in obj.keys()}
        except Exception:
            return None
    return None


def parse_paddle_result(result: object) -> List[Entry]:
    """Parse PaddleOCR 2.x nested lists or 3.x OCRResult objects."""
    entries: List[Entry] = []
    if result is None:
        return entries

    # PaddleOCR 3.x: one mapping per image with rec_polys/rec_texts/rec_scores.
    top_items = result if isinstance(result, (list, tuple)) else [result]
    for item in top_items:
        mapping = _as_mapping(item)
        if mapping is not None:
            polys = mapping.get("rec_polys")
            if polys is None:
                polys = mapping.get("dt_polys")
            if polys is None:
                polys = mapping.get("polys")
            scores = mapping.get("rec_scores")
            if scores is None:
                scores = mapping.get("dt_scores")
            texts = mapping.get("rec_texts")
            if texts is None:
                texts = mapping.get("texts")
            if polys is not None:
                try:
                    poly_list = list(polys)
                except TypeError:
                    poly_list = []
                score_list = list(scores) if scores is not None else []
                text_list = list(texts) if texts is not None else []
                for index, poly in enumerate(poly_list):
                    score = score_list[index] if index < len(score_list) else 1.0
                    text = text_list[index] if index < len(text_list) else ""
                    _add_entry(entries, poly, score, text)
            continue

        # PaddleOCR 2.x: page -> [[box, (text, score)], ...].
        page = item if isinstance(item, (list, tuple)) else []
        if page and isinstance(page[0], (list, tuple)) and len(page[0]) == 2 and isinstance(page[0][1], (list, tuple)):
            page_items: Iterable = page
        elif len(page) == 2 and isinstance(page[1], (list, tuple)):
            page_items = [page]
        else:
            page_items = page
        for line in page_items:
            if not isinstance(line, (list, tuple)) or len(line) < 2:
                continue
            box, recognition = line[0], line[1]
            if isinstance(recognition, (list, tuple)) and len(recognition) >= 2:
                _add_entry(entries, box, recognition[1], recognition[0])
            elif isinstance(recognition, str):
                _add_entry(entries, box, 1.0, recognition)
    return entries


def normalise_entries(raw: object) -> List[Entry]:
    """Accept common OCR engine outputs and return ``(polygon, score, text)``."""
    entries: List[Entry] = []
    if raw is None:
        return entries
    if isinstance(raw, dict):
        mapping = _as_mapping(raw) or {}
        polys = mapping.get("polys") or mapping.get("boxes") or mapping.get("rec_polys")
        scores = mapping.get("scores") or mapping.get("rec_scores") or []
        texts = mapping.get("texts") or mapping.get("rec_texts") or []
        if polys is not None:
            for index, poly in enumerate(list(polys)):
                score = scores[index] if index < len(scores) else 1.0
                text = texts[index] if index < len(texts) else ""
                _add_entry(entries, poly, score, text)
        return entries
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                _add_entry(entries, item[0], item[1], item[2] if len(item) > 2 else "")
            else:
                mapping = _as_mapping(item)
                if mapping is not None:
                    entries.extend(normalise_entries(mapping))
    return entries


class TextDetector(Detector):
    """Detect text with PaddleOCR (default) or CRAFT and return polygon masks."""

    name = "text"
    supports_residual_check = True

    def __init__(
        self,
        engine: object = "paddleocr",
        lang: str = "en",
        min_confidence: float = 0.3,
        dilate_px: int = 4,
        keywords: Optional[Sequence[str]] = None,
        device: str = "auto",
    ) -> None:
        if min_confidence < 0 or min_confidence > 1:
            raise ValueError("min_confidence must be between 0 and 1")
        self.engine = engine
        self.lang = lang
        self.min_confidence = float(min_confidence)
        self.dilate_px = max(0, int(dilate_px))
        self.keywords = [word.strip().lower() for word in (keywords or []) if word.strip()]
        self.device = device
        self._model: Optional[object] = None
        self._engine_name: Optional[str] = None
        self._model_loaded = False

    @property
    def engine_name(self) -> str:
        if isinstance(self.engine, str):
            return self.engine.lower()
        return type(self.engine).__name__

    def _load_model(self) -> None:
        if self._model_loaded:
            return
        name = self.engine_name
        if not isinstance(self.engine, str):
            self._model = self.engine
            self._engine_name = name
            self._model_loaded = True
            return
        if name == "paddleocr":
            try:
                from paddleocr import PaddleOCR  # type: ignore
            except ImportError as exc:
                raise MissingDependencyError(
                    "Text detection with PaddleOCR", "paddleocr and paddlepaddle", "text", str(exc)
                ) from exc
            device_kwargs: dict = {}
            if self.device in ("cuda", "gpu"):
                device_kwargs = {"use_gpu": True, "device": "gpu"}
            elif self.device == "cpu":
                device_kwargs = {"use_gpu": False, "device": "cpu"}
            options = [
                {"use_angle_cls": True, "lang": self.lang, "show_log": False, **device_kwargs},
                {"use_textline_orientation": True, "lang": self.lang, **device_kwargs},
                {"lang": self.lang, **device_kwargs},
            ]
            last_error: Optional[Exception] = None
            for kwargs in options:
                try:
                    self._model = PaddleOCR(**kwargs)
                    break
                except Exception as exc:  # API differs between major versions
                    last_error = exc
            if self._model is None:
                raise DetectionError(f"Could not start PaddleOCR: {last_error}")
            self._engine_name = "paddleocr"
        elif name == "craft":
            try:
                from craft_text_detector import Craft  # type: ignore
            except ImportError as exc:
                raise MissingDependencyError(
                    "Text detection with CRAFT", "craft-text-detector", "text-craft", str(exc)
                ) from exc
            cuda = self.device in ("cuda", "gpu")
            try:
                self._model = Craft(output_dir=None, crop_type="box", cuda=cuda)
            except TypeError:
                self._model = Craft(cuda=cuda)
            self._engine_name = "craft"
        else:
            raise DetectionError(f"Unknown text engine '{name}'. Use 'paddleocr' or 'craft'.")
        self._model_loaded = True

    def _run_paddle(self, image_rgb: np.ndarray) -> List[Entry]:
        model = self._model
        assert model is not None
        bgr = cv2.cvtColor(image_rgb, cv2.COLOR_RGB2BGR)
        raw = None
        if hasattr(model, "predict"):
            try:
                raw = model.predict(bgr)
            except Exception as exc:
                logger.debug("PaddleOCR predict() failed: %s", exc)
                raw = None
        if raw is None:
            ocr = getattr(model, "ocr", None)
            if ocr is None:
                raise DetectionError("This PaddleOCR version has neither predict() nor ocr().")
            raw = ocr(bgr, cls=True)
        return parse_paddle_result(raw)

    def _run_craft(self, image_rgb: np.ndarray, context: Optional[DetectionContext]) -> List[Entry]:
        model = self._model
        assert model is not None
        temp_path: Optional[str] = None
        try:
            if context is not None and context.image_path and Path(context.image_path).exists():
                path = str(context.image_path)
            else:
                with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
                    temp_path = handle.name
                cv2.imwrite(temp_path, cv2.cvtColor(image_rgb, cv2.COLOR_RGB2BGR))
                path = temp_path
            raw = model.detect_text(path)  # type: ignore[attr-defined]
            if isinstance(raw, dict):
                polys = raw.get("polys")
                if polys is None or len(polys) == 0:
                    polys = raw.get("boxes")
                if polys is None:
                    return []
                return [(np.asarray(p, dtype=np.float32), 1.0, "") for p in polys]
            return normalise_entries(raw)
        finally:
            if temp_path:
                try:
                    Path(temp_path).unlink(missing_ok=True)
                except OSError:
                    pass

    def _run_custom(self, image_rgb: np.ndarray) -> List[Entry]:
        engine = self._model
        for method_name in ("run", "detect"):
            method = getattr(engine, method_name, None)
            if callable(method):
                return normalise_entries(method(image_rgb))
        if callable(engine):
            return normalise_entries(engine(image_rgb))
        raise DetectionError("The custom text engine must be callable or define run()/detect().")

    def _keep(self, entry: Entry) -> bool:
        _poly, score, text = entry
        if score < self.min_confidence:
            return False
        if self.keywords:
            lowered = text.lower()
            return any(word in lowered for word in self.keywords)
        return True

    def detect(self, image_rgb: np.ndarray, context: Optional[DetectionContext] = None) -> DetectionResult:
        if image_rgb.ndim != 3 or image_rgb.shape[2] != 3:
            raise DetectionError("TextDetector needs an RGB image.")
        self._load_model()
        if not isinstance(self.engine, str):
            entries = self._run_custom(image_rgb)
        elif self._engine_name == "paddleocr":
            entries = self._run_paddle(image_rgb)
        elif self._engine_name == "craft":
            entries = self._run_craft(image_rgb, context)
        else:  # pragma: no cover - guarded in _load_model
            raise DetectionError("Text engine was not initialised.")

        kept = [entry for entry in entries if self._keep(entry)]
        mask = polygon_mask(image_rgb.shape[:2], [entry[0] for entry in kept])
        if self.dilate_px > 0 and mask.any():
            mask = dilate_mask(mask, self.dilate_px)
        if not kept:
            logger.warning("The text detector found no text that passed the filters.")
        return DetectionResult(
            mask=mask,
            source="auto",
            labels=[entry[2] for entry in kept],
            details={
                "engine": self.engine_name,
                "raw_count": len(entries),
                "kept_count": len(kept),
                "dilate_px": self.dilate_px,
            },
        )
