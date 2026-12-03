"""Opt-in smoke test against the real Qwen3.5-4B model (≈1.5–3 min, ≈5.5 GB RAM).

Skipped unless enabled, so the normal suite stays fast and needs no model:

    $env:TOMBSTONE_RUN_REAL_VLM = "1"
    $env:TOMBSTONE_REAL_VLM_IMAGE = "C:\\path\\to\\a\\tombstone.jpg"   # read-only
    .venv\\Scripts\\python -m pytest tests/test_qwen_real.py -s
"""
from __future__ import annotations

import dataclasses
import os
from pathlib import Path

import pytest

from app.config import PROJECT_ROOT
from app.predictions import InferenceContext
from app.predictions.qwen_local import QwenLocalProvider
from app.services.imaging import sha256_file

pytestmark = pytest.mark.skipif(
    os.environ.get("TOMBSTONE_RUN_REAL_VLM") != "1", reason="set TOMBSTONE_RUN_REAL_VLM=1 to run"
)


def test_real_model_extracts_structured_fields(settings):
    image = Path(os.environ["TOMBSTONE_REAL_VLM_IMAGE"])
    before = sha256_file(image)
    provider = QwenLocalProvider(dataclasses.replace(settings, models_root=PROJECT_ROOT))
    assert provider.is_available(), f"missing: {provider.missing_files()}"
    phases: list[str] = []
    try:
        out = provider.predict(image, InferenceContext(report=lambda phase, **_: phases.append(phase)))
    finally:
        provider.server.stop()
    f = out.fields
    assert f["language"]["value"] in {"arabic", "hebrew", "mixed", "unknown"}
    for key in ("full_name", "inscription", "birth_date", "death_date"):
        assert f[key]["state"] in {"legible", "partially_legible", "unreadable", "not_present"}
        if f[key]["state"] in {"unreadable", "not_present"}:
            assert f[key]["value"] is None
    assert {"loading_model", "reading_image", "generating"} <= set(phases)
    assert out.stats["prompt_tokens"] > 0 and out.stats["generated_tokens"] > 0
    assert sha256_file(image) == before  # original untouched
    print("\n", out.stats, "\n", out.raw_response)
