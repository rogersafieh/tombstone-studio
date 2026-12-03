"""Background pre-generation of thumbnails/previews so browsing HEIC files feels instant."""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .imaging import ImageCache, ImageSize

log = logging.getLogger(__name__)


class CacheWarmer:
    def __init__(self, cache: ImageCache, workers: int = 2):
        self.cache = cache
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="warm")

    def _warm(self, path: Path, sha: str) -> None:
        for size in (ImageSize.THUMB, ImageSize.PREVIEW):
            try:
                self.cache.derived(path, sha, size)
            except Exception as exc:  # noqa: BLE001 - warming is best effort
                log.warning("cache warm failed for %s: %s", path.name, exc)
                return

    def submit(self, items: list[tuple[Path, str]]) -> None:
        for path, sha in items:
            self.pool.submit(self._warm, path, sha)

    def shutdown(self) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)
