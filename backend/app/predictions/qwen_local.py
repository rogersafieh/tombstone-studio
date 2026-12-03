"""Qwen3.5-4B (4-bit GGUF) running locally through llama.cpp's llama-server, CPU only.

Pinned files are listed in ``qwen_manifest.json`` and installed by ``scripts/install-qwen.ps1``.
The photo is sent as pixels only: no file name, path or catalogue label reaches the model.
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import threading
import time
from pathlib import Path

from ..config import Settings
from ..services.imaging import _decode_rgb, sha256_file
from .base import InferenceContext, PredictionFailed, PredictionOutput, PredictionProvider
from .extraction import (
    OUTPUT_SCHEMA,
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    USER_PROMPT,
    ExtractionParseError,
    parse_extraction,
)
from .llama_server import LlamaServer, ServerSpec, default_threads

MANIFEST: dict = json.loads((Path(__file__).with_name("qwen_manifest.json")).read_text("utf-8"))

# Greedy decoding: transcription should be reproducible, not creative. Repetition penalties
# are off because inscriptions legitimately repeat words (ابن، بن، الله).
SAMPLING = {"temperature": 0.0, "top_k": 1, "repeat_penalty": 1.0, "max_tokens": 1500}


class QwenLocalProvider(PredictionProvider):
    name = MANIFEST["provider"]
    display_name = MANIFEST["display_name"]
    description = (
        "Qwen3.5-4B vision-language model, 4-bit, run on this computer's CPU by llama.cpp. "
        "No internet connection or API key is used."
    )
    local = True
    manifest: dict = MANIFEST
    install_hint = "Run scripts\\install-qwen.ps1 (downloads ≈3.7 GB, verified by SHA-256)."
    log_name = "llama-server.log"

    def __init__(self, settings: Settings):
        self.settings = settings
        self.server = LlamaServer(self._spec)
        self._verified: dict[str, tuple[float, int, bool]] = {}
        self._verify_lock = threading.Lock()

    # -- files ------------------------------------------------------------------------
    def files(self) -> dict[str, Path]:
        root = self.settings.models_root
        out = {
            f["role"]: root / f["dest"] / f["name"]
            for f in self.manifest["files"]
            if f["role"] in ("model", "mmproj")
        }
        engine = MANIFEST["engine"]  # every local model shares the pinned llama.cpp build
        out["engine"] = root / engine["dir"] / engine["executable"]
        return out

    def missing_files(self) -> list[str]:
        files = self.files()
        if self.settings.vlm_server_cmd:
            files.pop("engine")
        return [role for role, p in files.items() if not p.is_file()]

    def is_available(self) -> bool:
        return not self.missing_files()

    def verify_files(self) -> dict[str, bool]:
        """Re-hash model files against the pinned SHA-256 (cached per size + mtime)."""
        out: dict[str, bool] = {}
        expected = self._expected_sha256()
        with self._verify_lock:
            for role, path in self.files().items():
                if role not in expected:
                    continue
                if not path.is_file():
                    out[role] = False
                    continue
                st = path.stat()
                cached = self._verified.get(role)
                if cached and cached[:2] == (st.st_mtime, st.st_size):
                    out[role] = cached[2]
                    continue
                ok = sha256_file(path) == expected[role]
                self._verified[role] = (st.st_mtime, st.st_size, ok)
                out[role] = ok
        return out

    def _expected_sha256(self) -> dict[str, str]:
        return {f["role"]: f["sha256"] for f in self.manifest["files"] if f.get("sha256")}

    def _spec(self) -> ServerSpec:
        files = self.files()
        cmd = list(self.settings.vlm_server_cmd or [str(files["engine"])])
        return ServerSpec(
            command=cmd,
            model=files["model"],
            mmproj=files["mmproj"],
            ctx=self.settings.vlm_ctx,
            threads=self.settings.vlm_threads or default_threads(),
            log_path=self.settings.log_dir / self.log_name,
            min_free_ram_gb=self.settings.vlm_min_free_ram_gb,
        )

    # -- caching ----------------------------------------------------------------------
    def params(self, options: dict | None = None) -> dict:
        options = options or {}
        sha = self._expected_sha256()
        return {
            "model": self.manifest["model"]["name"],
            "model_file_sha256": sha.get("model"),
            "mmproj_file_sha256": sha.get("mmproj"),
            "quantization": self.manifest["model"]["quantization"],
            "engine": f"llama.cpp {MANIFEST['engine']['version']}",
            "prompt_version": self.prompt_version,
            "max_side": int(options.get("max_side") or self.settings.vlm_max_side),
            "thinking": False,
            **SAMPLING,
        }

    def cache_key(self, image_sha256: str, options: dict | None = None) -> str:
        blob = json.dumps({"image": image_sha256, **self.params(options)}, sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()

    # -- request / response (overridden by plain-OCR providers) -------------------------
    prompt_version = PROMPT_VERSION

    def _body(self, b64: str) -> dict:
        return {
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                        {"type": "text", "text": USER_PROMPT},
                    ],
                },
            ],
            "temperature": SAMPLING["temperature"],
            "top_k": SAMPLING["top_k"],
            "repeat_penalty": SAMPLING["repeat_penalty"],
            "max_tokens": SAMPLING["max_tokens"],
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "tombstone_extraction", "schema": OUTPUT_SCHEMA},
            },
        }

    def _parse(self, text: str) -> dict:
        return parse_extraction(text)  # raises ExtractionParseError

    def _model_label(self) -> str:
        return f"{self.manifest['model']['name']} Q4_K_M (llama.cpp {MANIFEST['engine']['version']})"

    # -- inference --------------------------------------------------------------------
    @staticmethod
    def _prepare_image(path: Path, max_side: int) -> tuple[str, tuple[int, int]]:
        img = _decode_rgb(path)  # HEIC/JPEG/PNG with orientation applied; original untouched
        img.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=92)
        return base64.b64encode(buf.getvalue()).decode("ascii"), img.size

    def predict(
        self,
        image_path: Path,
        ctx: InferenceContext | None = None,
        options: dict | None = None,
    ) -> PredictionOutput:
        ctx = ctx or InferenceContext()
        params = self.params(options)
        t0 = time.monotonic()

        loaded_now = False
        if not self.server.is_ready():  # not loaded yet, unloaded when idle, or crashed
            ctx.report("loading_model")
            self.server.ensure_started(ctx.cancel)
            loaded_now = True
        ctx.report("preparing_image")
        b64, size = self._prepare_image(image_path, params["max_side"])

        body = self._body(b64)

        peak = {"ws": 0.0}
        sampling = threading.Event()

        def sample_memory() -> None:
            while not sampling.wait(0.5):
                m = self.server.memory()
                if m:
                    peak["ws"] = max(peak["ws"], m["working_set_gb"])

        sampler = threading.Thread(target=sample_memory, daemon=True)
        sampler.start()
        t_infer = time.monotonic()
        try:
            ctx.report("reading_image")

            def on_event(kind: str, data: dict) -> None:
                if kind == "prompt":
                    ctx.report(
                        "reading_image",
                        prompt_total=data.get("total"),
                        prompt_processed=data.get("processed"),
                    )
                else:
                    ctx.report("generating", generated_tokens=data["n"])

            result = self.server.chat_stream(body, ctx.cancel, on_event)
        finally:
            sampling.set()
        m = self.server.memory() or {}
        timings = result.timings or {}
        stats = {
            "image_sent_px": list(size),
            "prompt_tokens": timings.get("prompt_n", result.prompt_tokens),
            "generated_tokens": timings.get("predicted_n", result.generated_tokens),
            "prompt_seconds": round(timings.get("prompt_ms", 0) / 1000, 1),
            "generation_seconds": round(timings.get("predicted_ms", 0) / 1000, 1),
            "prompt_tokens_per_s": round(timings.get("prompt_per_second", 0), 1),
            "generation_tokens_per_s": round(timings.get("predicted_per_second", 0), 2),
            "inference_seconds": round(time.monotonic() - t_infer, 1),
            "model_load_seconds": self.server.load_seconds if loaded_now else 0,
            "finish_reason": result.finish_reason,
            "engine_peak_working_set_gb": round(max(peak["ws"], m.get("working_set_gb", 0)), 2),
            "engine_private_gb": m.get("private_gb"),
            "threads": self._spec().threads,
        }
        out = PredictionOutput(
            model=self._model_label(),
            fields={},
            raw_response=result.text,
            prompt_version=self.prompt_version,
            params=params,
            stats=stats,
            duration_ms=int((time.monotonic() - t0) * 1000),
        )
        if result.finish_reason == "length":
            raise PredictionFailed(
                "The model's answer was cut off at the token limit (it may have started repeating "
                "itself). Nothing was stored as a suggestion; try 'Run again' with a different image size.",
                out,
            )
        try:
            out.fields = self._parse(result.text)
        except ExtractionParseError as exc:
            raise PredictionFailed(str(exc), out) from exc
        return out
