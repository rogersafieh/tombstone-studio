"""Image decoding, derived-image cache and non-destructive OpenCV enhancement.

Originals are only ever *opened for reading*. Every derived image (thumbnail,
preview, full-resolution JPEG, enhanced view) is written to the cache
directory, keyed by the original's SHA-256, using an atomic temp-file rename.
"""
from __future__ import annotations

import hashlib
import logging
import os
import tempfile
import threading
from enum import Enum
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()
log = logging.getLogger(__name__)

Image.MAX_IMAGE_PIXELS = 200_000_000  # large phone photos are legitimate input


class ImageSize(str, Enum):
    THUMB = "thumb"
    PREVIEW = "preview"
    FULL = "full"


class Enhancement(str, Enum):
    CLAHE = "clahe"  # local contrast boost; good for weathered engravings
    GRAY_CLAHE = "gray_clahe"
    SHARPEN = "sharpen"
    THRESHOLD = "threshold"  # adaptive binarisation of carved text
    EMBOSS = "emboss"  # relief shading that can reveal shallow carving


class ImageDecodeError(RuntimeError):
    pass


class OriginalMissingError(FileNotFoundError):
    pass


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def probe(path: Path) -> dict:
    """Return width/height (after orientation), format and capture time without full decode."""
    try:
        with Image.open(path) as img:
            fmt = (img.format or path.suffix.lstrip(".")).upper()
            exif = img.getexif()
            orientation = exif.get(0x0112, 1)
            w, h = img.size
            if orientation in (5, 6, 7, 8):
                w, h = h, w
            captured = exif.get_ifd(0x8769).get(36867) or exif.get(306)
            return {
                "width": w,
                "height": h,
                "format": fmt,
                "captured_at": str(captured) if captured else None,
            }
    except Exception as exc:  # noqa: BLE001 - surface any decoder failure uniformly
        raise ImageDecodeError(f"Cannot read image: {exc}") from exc


def _decode_rgb(path: Path) -> Image.Image:
    if not path.is_file():
        raise OriginalMissingError(str(path))
    try:
        with Image.open(path) as img:
            img = ImageOps.exif_transpose(img)
            return img.convert("RGB")
    except OriginalMissingError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ImageDecodeError(f"Cannot decode {path.name}: {exc}") from exc


class ImageCache:
    def __init__(self, cache_dir: Path, thumb_size: int, preview_size: int, quality: int):
        self.cache_dir = cache_dir.resolve()
        self.sizes = {ImageSize.THUMB: thumb_size, ImageSize.PREVIEW: preview_size}
        self.quality = quality
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    # -- paths -------------------------------------------------------------
    def _path(self, sha: str, name: str) -> Path:
        p = (self.cache_dir / sha[:2] / f"{sha}_{name}.jpg").resolve()
        if self.cache_dir not in p.parents:
            raise ValueError("Cache path escaped cache directory")
        return p

    def _lock(self, key: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(key, threading.Lock())

    def _write_atomic(self, img: Image.Image, dest: Path, original: Path) -> None:
        if dest.resolve() == original.resolve():
            raise RuntimeError("Refusing to overwrite an original photograph")
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=dest.parent, suffix=".tmp")
        os.close(fd)
        try:
            img.save(tmp, "JPEG", quality=self.quality, optimize=True)
            os.replace(tmp, dest)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    # -- public API ----------------------------------------------------------
    def derived(self, original: Path, sha: str, size: ImageSize) -> Path:
        dest = self._path(sha, size.value)
        if dest.exists():
            return dest
        with self._lock(dest.name):
            if dest.exists():
                return dest
            img = _decode_rgb(original)
            limit = self.sizes.get(size)
            if limit:
                img.thumbnail((limit, limit), Image.Resampling.LANCZOS)
            self._write_atomic(img, dest, original)
            log.info("cached %s (%s)", original.name, size.value)
            return dest

    def enhanced(
        self, original: Path, sha: str, mode: Enhancement, size: ImageSize = ImageSize.PREVIEW
    ) -> Path:
        dest = self._path(sha, f"{size.value}_{mode.value}")
        if dest.exists():
            return dest
        base = self.derived(original, sha, size)
        with self._lock(dest.name):
            if dest.exists():
                return dest
            bgr = cv2.imdecode(np.fromfile(str(base), dtype=np.uint8), cv2.IMREAD_COLOR)
            if bgr is None:
                raise ImageDecodeError(f"OpenCV could not read cached preview for {original.name}")
            out = apply_enhancement(bgr, mode)
            rgb = cv2.cvtColor(out, cv2.COLOR_BGR2RGB) if out.ndim == 3 else out
            self._write_atomic(Image.fromarray(rgb), dest, original)
            return dest


def apply_enhancement(bgr: np.ndarray, mode: Enhancement) -> np.ndarray:
    """Pure function: returns a new array, never mutates input."""
    if mode == Enhancement.CLAHE:
        lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
        l, a, b = cv2.split(lab)
        l = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(l)
        return cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    if mode == Enhancement.GRAY_CLAHE:
        return cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(gray)
    if mode == Enhancement.SHARPEN:
        blur = cv2.GaussianBlur(bgr, (0, 0), sigmaX=3)
        return cv2.addWeighted(bgr, 1.8, blur, -0.8, 0)
    if mode == Enhancement.THRESHOLD:
        eq = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
        eq = cv2.medianBlur(eq, 3)
        return cv2.adaptiveThreshold(
            eq, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 10
        )
    if mode == Enhancement.EMBOSS:
        kernel = np.array([[-2, -1, 0], [-1, 1, 1], [0, 1, 2]], dtype=np.float32)
        emb = cv2.filter2D(gray, cv2.CV_32F, kernel) + 128
        return np.clip(emb, 0, 255).astype(np.uint8)
    raise ValueError(f"Unknown enhancement {mode}")
