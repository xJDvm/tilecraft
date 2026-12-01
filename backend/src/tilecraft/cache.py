"""Byte-budgeted least-recently-used cache.

:class:`ByteLRU` keeps entries until the sum of their declared sizes would exceed
the budget, then evicts from the least recently used end. Callers state each
entry's size, so the cache does not need to know what the values are. The cache
is safe to share between threads.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Hashable
from typing import Generic, TypeVar

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")

DEFAULT_MAX_BYTES = 64 * 1024 * 1024
"""Default budget of 64 MiB."""


class ByteLRU(Generic[K, V]):
    """A cache that evicts least recently used entries to stay within a byte budget.

    Args:
        max_bytes: Total size allowed for the stored entries, in bytes. Zero
            disables storage entirely.

    Attributes:
        hits: Number of :meth:`get` calls that found their key.
        misses: Number of :meth:`get` calls that did not.
        evictions: Number of entries removed to make room for new ones.

    Raises:
        ValueError: If ``max_bytes`` is negative.
    """

    def __init__(self, max_bytes: int = DEFAULT_MAX_BYTES) -> None:
        if max_bytes < 0:
            raise ValueError(f"max_bytes must be >= 0, got {max_bytes}")
        self._max_bytes = max_bytes
        self._entries: OrderedDict[K, tuple[V, int]] = OrderedDict()
        self._size = 0
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0
        self.evictions = 0

    @property
    def max_bytes(self) -> int:
        """The byte budget the cache keeps itself within."""
        return self._max_bytes

    @property
    def size(self) -> int:
        """Sum of the sizes of the stored entries, in bytes."""
        with self._lock:
            return self._size

    def __len__(self) -> int:
        """Number of stored entries."""
        with self._lock:
            return len(self._entries)

    def get(self, key: K) -> V | None:
        """Return the value stored under ``key`` and mark it as most recently used.

        Counts a hit or a miss. Returns ``None`` when the key is absent.
        """
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self.misses += 1
                return None
            self.hits += 1
            self._entries.move_to_end(key)
            return entry[0]

    def put(self, key: K, value: V, size: int) -> bool:
        """Store ``value`` under ``key`` with the declared ``size`` in bytes.

        Replaces any entry already stored under ``key``. Least recently used
        entries are evicted until the budget holds. A value larger than the
        whole budget is not stored; a previous entry under the same key is
        removed, so stale data is never returned.

        Returns:
            True if the value was stored, False if it was too large.

        Raises:
            ValueError: If ``size`` is negative.
        """
        if size < 0:
            raise ValueError(f"size must be >= 0, got {size}")
        with self._lock:
            self._discard(key)
            if size > self._max_bytes:
                return False
            while self._size + size > self._max_bytes:
                _, (_, evicted_size) = self._entries.popitem(last=False)
                self._size -= evicted_size
                self.evictions += 1
            self._entries[key] = (value, size)
            self._size += size
            return True

    def _discard(self, key: K) -> None:
        """Remove ``key`` if present. The caller must hold the lock."""
        entry = self._entries.pop(key, None)
        if entry is not None:
            self._size -= entry[1]
