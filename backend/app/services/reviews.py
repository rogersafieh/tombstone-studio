"""Human review of AI predictions: accept, reject or correct one predicted value at a time.

Guarantees
----------
* Nothing is applied without an explicit human decision on that specific value.
* Verified ground truth is never changed: applying a suggestion to a verified annotation is
  refused until the human reopens it.
* Applying a suggestion goes through the normal save path (optimistic version check,
  revision history) and can at most move the annotation to ``in_progress``. Verification is
  always a separate, manual step.
* "accepted" takes the value from the stored prediction, not from the client, so the audit
  trail shows exactly what the model produced.
"""
from __future__ import annotations

import json
import re
import sqlite3

from pydantic import ValidationError

from ..schemas import (
    AdditionalDate,
    AnnotationFields,
    PredictionReviewRequest,
    ReviewDecision,
    Status,
)
from .annotations import NotFound, _check_version, get_annotation, save_annotation
from .importer import now_iso


class ReviewRejected(ValueError):
    """The request is not a valid review (unknown value, incompatible target, ...)."""


class VerifiedLocked(RuntimeError):
    pass


_DATE_SOURCE = re.compile(r"^dates\[(\d+)\]$")
DATE_TARGETS = {"birth_date", "death_date", "additional_dates"}
COMPATIBLE = {
    "language": {"language"},
    "full_name": {"full_name"},
    "inscription": {"inscription"},
    "birth_date": DATE_TARGETS,
    "death_date": DATE_TARGETS,
}


def _predicted(fields: dict, source: str) -> tuple[dict, set[str]]:
    m = _DATE_SOURCE.match(source)
    if m:
        dates = fields.get("dates") or []
        i = int(m.group(1))
        if i >= len(dates):
            raise ReviewRejected(f"The prediction has no {source}.")
        return dates[i], DATE_TARGETS
    if source not in COMPATIBLE or source not in fields:
        raise ReviewRejected(f"Unknown predicted value '{source}'.")
    return fields[source], COMPATIBLE[source]


def _as_target(predicted: dict, target: str) -> object:
    """Shape a predicted value like the ground-truth field it is applied to."""
    if target == "language":
        return predicted["value"]
    value = predicted.get("value") or ""
    if target == "additional_dates":
        if predicted.get("state") == "not_present":
            raise ReviewRejected("There is no date to add: the model found none.")
        return {
            "role": predicted.get("role", "other"),
            "calendar": predicted.get("calendar", "unknown"),
            "value": value,
            "state": predicted.get("state", "legible"),
        }
    out = {"value": value, "state": predicted.get("state", "unreadable")}
    if target in ("birth_date", "death_date"):
        out["calendar"] = predicted.get("calendar", "unknown")
    return out


def review_prediction(
    conn: sqlite3.Connection, prediction_id: int, req: PredictionReviewRequest, annotator: str
) -> dict:
    row = conn.execute("SELECT * FROM predictions WHERE id=?", (prediction_id,)).fetchone()
    if row is None:
        raise NotFound(f"Prediction {prediction_id} not found")
    if row["error"] or not row["fields_json"]:
        raise ReviewRejected("This prediction failed and has no values to review.")
    fields = json.loads(row["fields_json"])
    predicted, targets = _predicted(fields, req.source)
    if req.target not in targets:
        raise ReviewRejected(f"'{req.source}' cannot be applied to '{req.target}'.")

    photo_id = row["photo_id"]
    current = get_annotation(conn, photo_id)
    applied: object = None
    annotation = current

    if req.decision != ReviewDecision.REJECTED:
        if current.status == Status.VERIFIED:
            raise VerifiedLocked(
                "This annotation is verified. AI suggestions never overwrite verified ground "
                "truth: reopen it first if you want to change it."
            )
        _check_version(current, req.expected_version)
        if req.decision == ReviewDecision.ACCEPTED:
            applied = _as_target(predicted, req.target)
        else:
            if req.value is None:
                raise ReviewRejected("A correction needs the corrected value.")
            applied = req.value.get("value") if req.target == "language" else req.value

        content = current.model_dump(mode="json", include=set(AnnotationFields.model_fields))
        if req.target == "additional_dates":
            try:
                entry = AdditionalDate.model_validate(applied)
            except ValidationError as exc:
                raise ReviewRejected(_first_error(exc)) from exc
            content["additional_dates"] = [*content["additional_dates"], entry.model_dump(mode="json")]
        else:
            content[req.target] = applied
        try:
            new_fields = AnnotationFields.model_validate(content)
        except ValidationError as exc:
            raise ReviewRejected(_first_error(exc)) from exc
        annotation = save_annotation(conn, photo_id, new_fields, req.expected_version, annotator, action="ai_review")
        applied = (
            new_fields.additional_dates[-1].model_dump(mode="json")
            if req.target == "additional_dates"
            else new_fields.model_dump(mode="json")[req.target]
        )

    cur = conn.execute(
        "INSERT INTO prediction_reviews(prediction_id, photo_id, field, source, decision,"
        " predicted_json, applied_json, annotation_version, annotator, created_at)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            prediction_id,
            photo_id,
            req.target,
            req.source,
            req.decision.value,
            json.dumps(predicted, ensure_ascii=False),
            json.dumps(applied, ensure_ascii=False) if applied is not None else None,
            annotation.version,
            annotator,
            now_iso(),
        ),
    )
    conn.commit()
    return {
        "annotation": annotation.model_dump(mode="json"),
        "review": {
            "id": int(cur.lastrowid),
            "source": req.source,
            "target": req.target,
            "decision": req.decision.value,
            "applied": applied,
            "annotation_version": annotation.version,
        },
    }


def _first_error(exc: ValidationError) -> str:
    err = exc.errors()[0]
    return str(err.get("msg", "Invalid value")).replace("Value error, ", "")
