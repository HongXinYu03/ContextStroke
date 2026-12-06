"""Bounded in-memory store for the images sent in one selection run."""

from __future__ import annotations

import threading
from collections import OrderedDict


class DebugStore:
    def __init__(self, max_runs: int = 20, max_bytes: int = 128 * 1024 * 1024) -> None:
        self.max_runs = max_runs
        self.max_bytes = max_bytes
        self._runs: OrderedDict[str, list[bytes]] = OrderedDict()
        self._bytes = 0
        self._lock = threading.Lock()

    def put(self, run_id: str, images: list[bytes]) -> None:
        size = sum(len(item) for item in images)
        with self._lock:
            if run_id in self._runs:
                self._bytes -= sum(len(item) for item in self._runs.pop(run_id))
            self._runs[run_id] = images
            self._bytes += size
            self._evict()

    def get(self, run_id: str, index: int) -> bytes | None:
        with self._lock:
            images = self._runs.get(run_id)
            if images is None or index < 0 or index >= len(images):
                return None
            self._runs.move_to_end(run_id)
            return images[index]

    def _evict(self) -> None:
        while self._runs and (len(self._runs) > self.max_runs or self._bytes > self.max_bytes):
            _run_id, images = self._runs.popitem(last=False)
            self._bytes -= sum(len(item) for item in images)


debug_store = DebugStore()
