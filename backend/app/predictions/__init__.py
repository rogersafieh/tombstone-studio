"""Pluggable AI/OCR prediction providers (Phase 2+).

Phase 1 ships only the interface, a registry and storage. Predictions live in
their own table and are never merged into, or exported as, ground truth.

To add a model later (e.g. a local Qwen-VL, Gemini, or a classical OCR engine):

    from app.predictions import PredictionProvider, PredictionOutput, registry

    class QwenProvider(PredictionProvider):
        name = "qwen_vl_local"
        display_name = "Qwen-VL (local)"
        def is_available(self) -> bool: ...
        def predict(self, image_path): return PredictionOutput(model=..., fields={...})

    registry.register(QwenProvider())
"""
from .base import (
    InferenceContext,
    PredictionFailed,
    PredictionOutput,
    PredictionProvider,
    ProviderUnavailable,
)
from .registry import registry

__all__ = [
    "InferenceContext",
    "PredictionFailed",
    "PredictionOutput",
    "PredictionProvider",
    "ProviderUnavailable",
    "registry",
]
