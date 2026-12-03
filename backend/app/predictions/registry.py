from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .base import PredictionOutput, PredictionProvider, ProviderUnavailable

# Shown in the UI so the roadmap is visible.
PLANNED = [
    {
        "name": "gemini",
        "display_name": "Google Gemini",
        "description": "Planned comparison baseline. Requires the user's own API key.",
        "local": False,
    },
    {
        "name": "classical_ocr",
        "display_name": "Classical OCR (e.g. Tesseract ara)",
        "description": "Planned free, local baseline.",
        "local": True,
    },
]


class ProviderRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, PredictionProvider] = {}

    def register(self, provider: PredictionProvider) -> None:
        if not provider.name:
            raise ValueError("Provider must define a name")
        self._providers[provider.name] = provider

    def unregister(self, name: str) -> None:
        self._providers.pop(name, None)

    def all(self) -> list[PredictionProvider]:
        return list(self._providers.values())

    def get(self, name: str) -> PredictionProvider:
        try:
            return self._providers[name]
        except KeyError:
            raise ProviderUnavailable(f"Provider '{name}' is not installed") from None

    def describe(self) -> list[dict]:
        out = [p.info() for p in self._providers.values()]
        names = {p["name"] for p in out}
        out += [
            {**p, "available": False, "planned": True} for p in PLANNED if p["name"] not in names
        ]
        return out

    def run(
        self, conn: sqlite3.Connection, name: str, photo_id: int, image_path: Path, ts: str
    ) -> int:
        provider = self.get(name)
        if not provider.is_available():
            raise ProviderUnavailable(f"Provider '{name}' is not configured")
        try:
            out: PredictionOutput = provider.predict(image_path)
            return store_prediction(conn, photo_id, provider.name, out, ts)
        except ProviderUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 - record the failure, keep the app running
            failed = PredictionOutput(model="unknown", fields={})
            return store_prediction(conn, photo_id, provider.name, failed, ts, error=str(exc))


def store_prediction(
    conn: sqlite3.Connection,
    photo_id: int,
    provider: str,
    out: PredictionOutput,
    ts: str,
    *,
    image_sha256: str | None = None,
    cache_key: str | None = None,
    error: str | None = None,
) -> int:
    """Insert into ``predictions`` only. Never touches ``annotations``."""
    cur = conn.execute(
        "INSERT INTO predictions(photo_id, provider, model, prompt_version, fields_json,"
        " raw_response, error, created_at, image_sha256, params_json, cache_key, duration_ms,"
        " stats_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            photo_id,
            provider,
            out.model,
            out.prompt_version,
            json.dumps(out.fields, ensure_ascii=False) if out.fields else None,
            out.raw_response,
            error,
            ts,
            image_sha256,
            json.dumps(out.params, ensure_ascii=False) if out.params else None,
            None if error else cache_key,  # failed runs are never served from the cache
            out.duration_ms,
            json.dumps(out.stats, ensure_ascii=False) if out.stats else None,
        ),
    )
    conn.commit()
    return int(cur.lastrowid)


def cached_prediction(conn: sqlite3.Connection, photo_id: int, cache_key: str) -> int | None:
    row = conn.execute(
        "SELECT id FROM predictions WHERE photo_id=? AND cache_key=? AND error IS NULL"
        " ORDER BY id DESC LIMIT 1",
        (photo_id, cache_key),
    ).fetchone()
    return int(row["id"]) if row else None


def _loads(text: str | None):
    return json.loads(text) if text else None


def list_predictions(conn: sqlite3.Connection, photo_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM predictions WHERE photo_id=? ORDER BY id DESC", (photo_id,)
    ).fetchall()
    reviews: dict[int, list[dict]] = {}
    for r in conn.execute(
        "SELECT * FROM prediction_reviews WHERE photo_id=? ORDER BY id", (photo_id,)
    ):
        reviews.setdefault(r["prediction_id"], []).append(
            {
                "id": r["id"],
                "source": r["source"],
                "target": r["field"],
                "decision": r["decision"],
                "applied": _loads(r["applied_json"]),
                "annotation_version": r["annotation_version"],
                "created_at": r["created_at"],
            }
        )
    return [
        {
            "id": r["id"],
            "provider": r["provider"],
            "model": r["model"],
            "prompt_version": r["prompt_version"],
            "fields": _loads(r["fields_json"]),
            "raw_response": r["raw_response"],
            "error": r["error"],
            "created_at": r["created_at"],
            "params": _loads(r["params_json"]),
            "stats": _loads(r["stats_json"]),
            "duration_ms": r["duration_ms"],
            "image_sha256": r["image_sha256"],
            "reviews": reviews.get(r["id"], []),
        }
        for r in rows
    ]


registry = ProviderRegistry()
