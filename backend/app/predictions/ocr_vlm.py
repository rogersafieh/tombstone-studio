"""Plain-OCR vision-language models built locally from official weights (benchmark arms).

* Qari-OCR 0.4.0 = official NAMAA-Space LoRA adapter merged into official Qwen3-VL-4B-Instruct.
* Qwen3-VL-4B-Instruct = the same official base, converted by the same pipeline (the control).

Neither model is downloaded as a ready-made GGUF from a third party. ``scripts/build-qari.ps1``
downloads the official safetensors at pinned commits, verifies every file, merges, checks the
merge numerically, converts with llama.cpp's own converter at the pinned engine build, quantizes,
and writes ``PROVENANCE.json`` next to the output files. A model is *available* only when that
record exists, says every check passed, and the files on disk still have the recorded SHA-256.

These models only transcribe (official Qari prompt "Free OCR."). Their output is stored as an
inscription suggestion with no legibility state; a human always decides the state.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..config import Settings
from .extraction import _clean, _looks_looped
from .qwen_local import MANIFEST as ENGINE_MANIFEST
from .qwen_local import SAMPLING, QwenLocalProvider

OCR_PROMPT = "Free OCR."  # the prompt published with Qari-OCR 0.4.0; used for both arms
OCR_PROMPT_VERSION = "plain-ocr-v1"

BUILD_HINT = (
    "Build it from the official weights with scripts\\build-qari.ps1 (downloads ≈9.2 GB of official "
    "files, verifies, merges and converts them; nothing is downloaded until you run it with -Execute)."
)


def _manifest(provider: str, display: str, model: str, quant: str, dest: str, prefix: str) -> dict:
    return {
        "provider": provider,
        "display_name": display,
        "model": {"name": model, "quantization": quant},
        "dest": dest,
        "files": [
            {"role": "model", "name": f"{prefix}-Q4_K_M.gguf", "dest": dest, "sha256": None},
            {"role": "mmproj", "name": f"mmproj-{prefix}-F16.gguf", "dest": dest, "sha256": None},
        ],
    }


QARI_MANIFEST = _manifest(
    "qari_ocr_0_4_0_local", "Qari-OCR 0.4.0 (local, built from official weights)",
    "NAMAA-Space/Qari-OCR-0.4.0-VL-4B-Instruct (merged into Qwen/Qwen3-VL-4B-Instruct)",
    "Q4_K_M language model + F16 vision projector", "models/qari-ocr-0.4.0", "Qari-OCR-0.4.0-VL-4B",
)
QWEN3VL_MANIFEST = _manifest(
    "qwen3_vl_4b_local", "Qwen3-VL-4B-Instruct (local, built from official weights)",
    "Qwen/Qwen3-VL-4B-Instruct", "Q4_K_M language model + F16 vision projector",
    "models/qwen3-vl-4b", "Qwen3-VL-4B-Instruct",
)


class OcrVlmProvider(QwenLocalProvider):
    install_hint = BUILD_HINT
    prompt_version = OCR_PROMPT_VERSION

    def __init__(self, settings: Settings, manifest: dict):
        self.manifest = manifest
        self.name = manifest["provider"]
        self.display_name = manifest["display_name"]
        self.description = (
            f"{manifest['model']['name']}, plain transcription only, run on this computer's CPU by "
            f"llama.cpp {ENGINE_MANIFEST['engine']['version']}. Used as a benchmark arm."
        )
        self.log_name = f"llama-server-{self.name}.log"
        super().__init__(settings)

    # -- provenance ---------------------------------------------------------------------
    def provenance_path(self) -> Path:
        return self.settings.models_root / self.manifest["dest"] / "PROVENANCE.json"

    def provenance(self) -> dict | None:
        p = self.provenance_path()
        if not p.is_file():
            return None
        try:
            return json.loads(p.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def _expected_sha256(self) -> dict[str, str]:
        prov = self.provenance() or {}
        outputs = prov.get("outputs") or {}
        return {role: (outputs.get(role) or {}).get("sha256") for role in ("model", "mmproj")
                if (outputs.get(role) or {}).get("sha256")}

    def missing_files(self) -> list[str]:
        missing = super().missing_files()
        prov = self.provenance()
        if prov is None:
            missing.append("provenance")
        elif not prov.get("all_checks_passed"):
            missing.append("provenance_checks")
        return missing

    # -- request / response -------------------------------------------------------------
    def _body(self, b64: str) -> dict:
        return {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                        {"type": "text", "text": OCR_PROMPT},
                    ],
                }
            ],
            "temperature": SAMPLING["temperature"],
            "top_k": SAMPLING["top_k"],
            "repeat_penalty": SAMPLING["repeat_penalty"],
            "max_tokens": SAMPLING["max_tokens"],
        }

    def _parse(self, text: str) -> dict:
        clean = _clean(text)
        warnings = []
        if _looks_looped(clean):
            warnings.append("inscription: the text repeats the same fragment many times; treat as unreliable.")
        return {
            "text_only": True,
            # No legibility state: a plain OCR model does not say what it could not read.
            "inscription": {"value": clean or None, "state": None},
            "warnings": warnings,
        }

    def _model_label(self) -> str:
        return f"{self.manifest['model']['name']} Q4_K_M (llama.cpp {ENGINE_MANIFEST['engine']['version']})"
