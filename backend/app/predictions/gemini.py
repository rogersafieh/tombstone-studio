"""Gemini (Google Gen AI SDK) transcriber for the bulk AI Transcription page.

* Only pixels leave this computer: the photo is decoded, resized and re-encoded as JPEG without EXIF/GPS.
  No file name, path, catalogue label, existing annotation or reference-file value is part of the request.
* The prompt, output schema and parser are the same as for the local model (``extraction.py``), so the
  integrity rules are identical: nothing is translated or invented, unreadable stays unreadable.
* The API key is read from the environment or ``data/secrets/gemini_api_key.txt``; it is never logged,
  stored in the database or sent to the browser. Every error text is scrubbed of the key before use.
* Not registered in the global provider registry on purpose: benchmark runs can never reach the cloud.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..config import Settings
from ..services.imaging import _decode_rgb
from .base import PredictionFailed, PredictionOutput
from .extraction import (
    OUTPUT_SCHEMA,
    PROMPT_VERSION,
    SYSTEM_PROMPT,
    USER_PROMPT,
    ExtractionParseError,
    parse_extraction,
)

# Exact Gemini API model IDs (confirmed against ai.google.dev, 2026-12-01) and the free-tier limits shown
# in the project's Google AI Studio dashboard. Limits are per project; Google can change them, so the
# page lets an administrator lower or raise them for a job.
GEMINI_MODELS: dict[str, dict] = {
    "gemini-3.5-flash-lite": {"label": "Gemini 3.5 Flash Lite", "rpm": 15, "rpd": 500},
    "gemini-3.6-flash": {"label": "Gemini 3.6 Flash", "rpm": 5, "rpd": 20},
}
KEY_ENV_VARS = ("TOMBSTONE_GEMINI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY")
_ENV_LINE = re.compile(r"^\s*(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=\s*(.*?)\s*$")


def _read_env_file(path: Path) -> str | None:
    """The key from a ``.env`` file (only the variables in KEY_ENV_VARS are looked at)."""
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return None
    found: dict[str, str] = {}
    for line in lines:
        m = _ENV_LINE.match(line)
        if m and m.group(1) in KEY_ENV_VARS:
            v = m.group(2)
            if v[:1] in "'\"" and v[-1:] == v[:1] and len(v) >= 2:
                v = v[1:-1]
            elif " #" in v:
                v = v.split(" #", 1)[0].rstrip()
            if v and not v.startswith(("$", "%", "<")):
                found[m.group(1)] = v
    for name in KEY_ENV_VARS:
        if name in found:
            return found[name]
    return None


# --- API key ---------------------------------------------------------------------------------------
def find_api_key(settings: Settings) -> tuple[str | None, str | None]:
    """(key, source). Order: environment variable, key file written by the admin page, ``.env`` files.
    The source is a description such as ``"environment variable GEMINI_API_KEY"``; never the key itself."""
    for name in KEY_ENV_VARS:
        v = os.environ.get(name, "").strip()
        if v:
            return v, f"environment variable {name}"
    try:
        v = settings.gemini_key_file.read_text(encoding="utf-8").strip()
        if v:
            return v, "key file in the data folder"
    except OSError:
        pass
    for path in settings.env_files:
        v = _read_env_file(path)
        if v:
            return v, f"env file {path}"
    return None, None


def save_api_key(settings: Settings, key: str) -> None:
    key = key.strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{20,200}", key):
        raise ValueError("That does not look like a Google AI Studio API key (letters, digits, - and _ only).")
    settings.secrets_dir.mkdir(parents=True, exist_ok=True)
    tmp = settings.gemini_key_file.with_suffix(".tmp")
    tmp.write_text(key, encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(settings.gemini_key_file)


def delete_api_key(settings: Settings) -> bool:
    try:
        settings.gemini_key_file.unlink()
        return True
    except FileNotFoundError:
        return False


# --- errors ----------------------------------------------------------------------------------------
class GeminiError(RuntimeError):
    """A failed request, classified so the job knows whether to retry, wait or stop.

    kind: ``quota_day`` (daily limit reached), ``quota_minute`` (per-minute limit), ``transient``
    (network / server error: retry), ``auth`` (key missing, invalid or not allowed: stop the job),
    ``model`` (unknown model ID: stop the job), ``blocked`` (no usable answer for this photo),
    ``request`` (the request itself was rejected), ``parse`` (answer not usable).
    """

    def __init__(self, kind: str, message: str, *, retry_after: float | None = None, status: int | None = None,
                 output: PredictionOutput | None = None):
        super().__init__(message)
        self.kind = kind
        self.retry_after = retry_after
        self.status = status
        self.output = output


_DAILY = re.compile(r"PerDay|per[ _-]?day|daily", re.I)
_RETRY = re.compile(r"retry(?:Delay)?\W{1,6}(?:in\s+)?(\d+(?:\.\d+)?)\s*s", re.I)


def classify_api_error(exc: BaseException, key: str | None = None) -> GeminiError:
    """Map an SDK / network exception onto a GeminiError (with the key scrubbed from every message)."""
    code = getattr(exc, "code", None)
    status = str(getattr(exc, "status", "") or "")
    payload = getattr(exc, "response_json", None)
    blob = (json.dumps(payload, ensure_ascii=False) if payload else "") + " " + str(exc)
    msg = redact(str(getattr(exc, "message", None) or exc), key)[:600]
    retry = _RETRY.search(blob)
    retry_after = float(retry.group(1)) if retry else None
    if isinstance(code, int):
        if code == 429 or status == "RESOURCE_EXHAUSTED":
            kind = "quota_day" if _DAILY.search(blob) else "quota_minute"
            return GeminiError(kind, msg, retry_after=retry_after, status=429)
        if code in (401, 403) or "API_KEY_INVALID" in blob or "API key not valid" in blob:
            return GeminiError("auth", msg, status=code)
        if code == 404:
            return GeminiError("model", msg, status=code)
        if code in (408, 409) or code >= 500:
            return GeminiError("transient", msg, retry_after=retry_after, status=code)
        return GeminiError("request", msg, status=code)
    return GeminiError("transient", redact(f"{type(exc).__name__}: {exc}", key)[:600])


def redact(text: str, key: str | None) -> str:
    text = text or ""
    if key:
        text = text.replace(key, "[API key]")
    return re.sub(r"AIza[0-9A-Za-z_\-]{20,}", "[API key]", text)


# --- request ---------------------------------------------------------------------------------------
def _gemini_schema() -> dict:
    """The shared output schema without keywords the Gemini structured-output subset may reject."""

    def clean(node):
        if isinstance(node, dict):
            return {k: clean(v) for k, v in node.items() if k not in ("additionalProperties", "maxLength")}
        if isinstance(node, list):
            return [clean(v) for v in node]
        return node

    return clean(OUTPUT_SCHEMA)


@dataclass
class _Prepared:
    jpeg: bytes
    size: tuple[int, int]


def prepare_image(path: Path, max_side: int) -> _Prepared:
    img = _decode_rgb(path)  # orientation applied; the original file is only read
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)  # fresh encode from pixels: no EXIF, GPS or file name travels along
    return _Prepared(buf.getvalue(), img.size)


class GeminiTranscriber:
    """One model ID. ``client_factory`` lets tests inject a fake client (no network)."""

    provider = "gemini"
    prompt_version = PROMPT_VERSION

    def __init__(self, settings: Settings, model_id: str,
                 client_factory: Callable[[str], object] | None = None):
        if model_id not in GEMINI_MODELS:
            raise ValueError(f"Unknown Gemini model '{model_id}'")
        self.settings = settings
        self.model_id = model_id
        self._factory = client_factory
        self._client = None
        self._client_key: str | None = None
        self._lock = threading.Lock()

    # -- availability -----------------------------------------------------------------------------
    def key(self) -> str | None:
        return find_api_key(self.settings)[0]

    def is_available(self) -> bool:
        return self.key() is not None

    def _get_client(self, key: str):
        with self._lock:
            if self._client is None or self._client_key != key:
                if self._factory:
                    self._client = self._factory(key)
                else:
                    from google import genai
                    from google.genai import types

                    self._client = genai.Client(
                        api_key=key,
                        http_options=types.HttpOptions(
                            timeout=self.settings.gemini_timeout_s * 1000,
                            # Retries are decided by the job (they must count against the quota ledger).
                            retry_options=types.HttpRetryOptions(attempts=1),
                        ),
                    )
                self._client_key = key
            return self._client

    # -- caching ------------------------------------------------------------------------------------
    def params(self) -> dict:
        try:
            from importlib.metadata import version

            sdk = version("google-genai")
        except Exception:  # noqa: BLE001
            sdk = "unknown"
        return {
            "provider": "google-genai",
            "sdk_version": sdk,
            "model": self.model_id,
            "prompt_version": self.prompt_version,
            "temperature": 0.0,
            "max_side": self.settings.gemini_max_side,
            "media_resolution": "high",
            "structured_output": "tombstone_extraction",
        }

    def cache_key(self, image_sha256: str) -> str:
        p = self.params()
        p.pop("sdk_version", None)  # a library update alone must not trigger new requests
        return hashlib.sha256(json.dumps({"image": image_sha256, **p}, sort_keys=True).encode()).hexdigest()

    # -- inference ----------------------------------------------------------------------------------
    def predict(self, image_path: Path) -> PredictionOutput:
        key = self.key()
        if not key:
            raise GeminiError("auth", "No Gemini API key is configured.")
        prepared = prepare_image(image_path, self.settings.gemini_max_side)
        t0 = time.monotonic()
        try:
            resp = self._call(key, prepared)
        except GeminiError:
            raise
        except Exception as exc:  # noqa: BLE001 - classify everything the SDK or network can raise
            raise classify_api_error(exc, key) from None
        seconds = round(time.monotonic() - t0, 2)

        usage = getattr(resp, "usage_metadata", None)
        cand = (getattr(resp, "candidates", None) or [None])[0]
        finish = getattr(getattr(cand, "finish_reason", None), "name", None) or str(getattr(cand, "finish_reason", ""))
        stats = {
            "image_sent_px": list(prepared.size),
            "prompt_tokens": getattr(usage, "prompt_token_count", None),
            "output_tokens": getattr(usage, "candidates_token_count", None),
            "thought_tokens": getattr(usage, "thoughts_token_count", None),
            "total_tokens": getattr(usage, "total_token_count", None),
            "request_seconds": seconds,
            "finish_reason": finish,
            "model_version": getattr(resp, "model_version", None),
        }
        try:
            text = resp.text
        except Exception:  # noqa: BLE001 - the SDK raises when there is no text part
            text = None
        out = PredictionOutput(
            model=self.model_id,
            fields={},
            raw_response=redact(text, key) if text else None,
            prompt_version=self.prompt_version,
            params=self.params(),
            stats=stats,
            duration_ms=int(seconds * 1000),
        )
        block = getattr(getattr(resp, "prompt_feedback", None), "block_reason", None)
        if block or not text:
            reason = f"blocked ({getattr(block, 'name', block)})" if block else f"no text returned ({finish or 'unknown'})"
            raise GeminiError("blocked", f"Gemini returned no usable answer: {reason}.", output=out)
        if finish == "MAX_TOKENS":
            raise GeminiError("parse", "The answer was cut off at the output token limit.", output=out)
        try:
            out.fields = parse_extraction(text)
        except ExtractionParseError as exc:
            raise GeminiError("parse", str(exc), output=out) from exc
        looping = [w for w in out.fields.get("warnings", []) if "repeats the same fragment" in w]
        if looping:
            raise GeminiError("parse", "The transcription repeats the same fragment many times; it was not used.",
                              output=out)
        return out

    def _call(self, key: str, prepared: _Prepared):
        from google.genai import types

        client = self._get_client(key)
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            temperature=0.0,
            max_output_tokens=8192,
            response_mime_type="application/json",
            response_json_schema=_gemini_schema(),
            media_resolution=types.MediaResolution.MEDIA_RESOLUTION_HIGH,
        )
        return client.models.generate_content(
            model=self.model_id,
            contents=[types.Part.from_bytes(data=prepared.jpeg, mime_type="image/jpeg"), USER_PROMPT],
            config=config,
        )

    def list_model_ids(self) -> list[str]:
        """IDs the API lists for this key (no photo, no quota use). Used to confirm the configured IDs."""
        key = self.key()
        if not key:
            return []
        try:
            return sorted(m.name.removeprefix("models/") for m in self._get_client(key).models.list())
        except Exception as exc:  # noqa: BLE001
            raise classify_api_error(exc, key) from None


__all__ = [
    "GEMINI_MODELS", "GeminiError", "GeminiTranscriber", "PredictionFailed", "classify_api_error",
    "delete_api_key", "find_api_key", "prepare_image", "redact", "save_api_key",
]
