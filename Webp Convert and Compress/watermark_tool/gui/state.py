"""Pure GUI state helpers (no Tk imports, easy to unit test)."""

from __future__ import annotations

from typing import List, Optional

import numpy as np

from ..masking import as_binary_mask


class MaskHistory:
    """Bounded undo/redo stack of boolean masks."""

    def __init__(self, max_entries: int = 30) -> None:
        self.max_entries = max(2, int(max_entries))
        self._items: List[np.ndarray] = []
        self._index: int = -1

    def reset(self, initial: Optional[np.ndarray] = None) -> None:
        self._items = []
        self._index = -1
        if initial is not None:
            self._items.append(as_binary_mask(initial))
            self._index = 0

    def push(self, mask: np.ndarray) -> bool:
        """Push a new state. Returns False when it equals the current state."""
        binary = as_binary_mask(mask)
        if self._index >= 0 and self._items[self._index].shape == binary.shape:
            if np.array_equal(self._items[self._index], binary):
                return False
        if self._index >= 0 and self._items[self._index].shape != binary.shape:
            self.reset(binary)
            return True
        # Drop redo states.
        self._items = self._items[: self._index + 1]
        self._items.append(binary)
        if len(self._items) > self.max_entries:
            self._items = self._items[-self.max_entries :]
        self._index = len(self._items) - 1
        return True

    @property
    def can_undo(self) -> bool:
        return self._index > 0

    @property
    def can_redo(self) -> bool:
        return 0 <= self._index < len(self._items) - 1

    def current(self) -> Optional[np.ndarray]:
        if self._index < 0:
            return None
        return self._items[self._index].copy()

    def undo(self) -> Optional[np.ndarray]:
        if not self.can_undo:
            return None
        self._index -= 1
        return self._items[self._index].copy()

    def redo(self) -> Optional[np.ndarray]:
        if not self.can_redo:
            return None
        self._index += 1
        return self._items[self._index].copy()
