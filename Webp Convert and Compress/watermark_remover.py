"""Compatibility entry point for the refactored watermark remover.

Examples:
    python watermark_remover.py                      # open the Tkinter GUI
    python watermark_remover.py -i image.png --backend lama
    python watermark_remover.py image.png -m mask.png -o cleaned.png
    python watermark_remover.py --batch frames --detector diff --backend alpha

The implementation lives in the ``watermark_tool`` package:
``detectors/``, ``backends/``, ``io/``, ``gui/``, ``pipeline.py`` and ``cli.py``.
The old fake "ai"/"mixed" algorithms and the global auto detector were removed.
"""

from __future__ import annotations

from watermark_tool.cli import main
from watermark_tool.pipeline import LegacyWatermarkRemover

# Old callers imported WatermarkRemover. Keep only the honest methods it had.
WatermarkRemover = LegacyWatermarkRemover

__all__ = ["LegacyWatermarkRemover", "WatermarkRemover", "main"]


if __name__ == "__main__":
    raise SystemExit(main())
