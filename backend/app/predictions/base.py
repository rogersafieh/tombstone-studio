from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path


class ProviderUnavailable(RuntimeError):
    pass


class PredictionFailed(RuntimeError):
    """Inference ran but produced no usable result. ``output`` (if any) keeps the raw answer."""

    def __init__(self, message: str, output: "PredictionOutput | None" = None):
        super().__init__(message)
        self.output = output


@dataclass
class InferenceContext:
    """Passed to long-running providers: progress reporting and cooperative cancellation."""

    cancel: threading.Event = field(default_factory=threading.Event)
    report: Callable[..., None] = lambda phase, **info: None


@dataclass
class PredictionOutput:
    """Normalised model output, shaped like ground-truth fields.

    ``fields`` maps field name -> {"value": str | None, "state": str, ...}.
    Providers must return ``value: None`` with state ``unreadable`` rather than
    inventing text.
    """

    model: str
    fields: dict[str, dict]
    raw_response: str | None = None
    prompt_version: str | None = None
    extra: dict = field(default_factory=dict)
    params: dict = field(default_factory=dict)  # everything that affects the output
    stats: dict = field(default_factory=dict)  # timings, token counts, memory
    duration_ms: int | None = None


class PredictionProvider(ABC):
    name: str = ""
    display_name: str = ""
    description: str = ""
    local: bool = True  # runs fully on this machine

    @abstractmethod
    def is_available(self) -> bool:
        """True when dependencies / weights / credentials are present."""

    @abstractmethod
    def predict(
        self,
        image_path: Path,
        ctx: InferenceContext | None = None,
        options: dict | None = None,
    ) -> PredictionOutput:
        """Run inference on an image (read-only access)."""

    def cache_key(self, image_sha256: str, options: dict | None = None) -> str | None:
        """Identifies an equivalent earlier run, so it can be reused. None = never cache."""
        return None

    def info(self) -> dict:
        return {
            "name": self.name,
            "display_name": self.display_name,
            "description": self.description,
            "local": self.local,
            "available": self.is_available(),
            "planned": False,
        }
