"""Extraction contract for vision-language models: prompt, output JSON schema and parser.

The model is asked to transcribe exactly what is carved and to mark anything it cannot read
explicitly. It is never asked (or allowed) to guess. The parser enforces the same integrity
rules as ground truth: text in a field marked ``unreadable`` / ``not_present`` is discarded
and reported as a warning instead of being kept.

Output stored in ``predictions.fields_json``::

    {
      "language":   {"value": "arabic"},
      "full_name":  {"value": "…" | None, "state": "legible"},
      "inscription":{"value": "…" | None, "state": "partially_legible"},
      "birth_date": {"value": … , "state": …, "calendar": …, "source": "dates[0]"},   # first birth date
      "death_date": {"value": … , "state": …, "calendar": …, "source": "dates[1]"},   # first death date
      "dates": [ {"role": "death", "calendar": "hijri", "value": "…", "state": "legible"}, … ],
      "warnings": ["…"]
    }
"""
from __future__ import annotations

import json
import re
import unicodedata

PROMPT_VERSION = "tombstone-extract-v1"

STATES = ["legible", "partially_legible", "unreadable", "not_present"]
DATE_STATES = ["legible", "partially_legible", "unreadable"]
EMPTY_STATES = {"unreadable", "not_present"}
CALENDARS = ["hijri", "gregorian", "hebrew", "unknown"]
ROLES = ["birth", "death", "other"]
LANGUAGES = ["arabic", "hebrew", "mixed", "unknown"]
ILLEGIBLE = "[؟]"

SYSTEM_PROMPT = (
    "You are a careful epigrapher transcribing gravestone inscriptions for a verified research "
    "dataset. You read Arabic, Hebrew and inscriptions that mix Arabic, Hebrew and Latin script. "
    "You copy exactly what is carved. You never guess, complete or invent text, names or dates."
)

USER_PROMPT = f"""Transcribe the inscription on this gravestone photograph and extract its fields.

Rules:
1. Copy the text exactly as carved, in its original script. Do not translate, transliterate, correct spelling, add vowel marks that are not carved, or complete words that are only partly visible.
2. Keep the line structure of the stone: one carved line = one line of text, separated by \\n.
3. Where part of the text cannot be read, write {ILLEGIBLE} in its place and use the state "partially_legible".
4. If a field is carved but cannot be read at all, use the state "unreadable" with empty text. If it is not carved on the stone, use "not_present" with empty text. Never infer a name or date from context.
5. inscription: the complete inscription, all lines, including religious formulas and verses.
6. language: "arabic", "hebrew", "mixed" (text in more than one script) or "unknown".
7. full_name: the name of the deceased exactly as carved, including father's or family name when carved with it. Leave out formulas such as المرحوم / المرحومة / فقيد / פ"נ / ז"ל.
8. dates: every date carved on the stone, one entry per date, in the order they appear. role is "birth", "death" or "other". calendar is "hijri", "gregorian" or "hebrew" when the stone shows it (for example هـ, م, month names, Hebrew-letter years such as תשמ"ה, or the year itself), otherwise "unknown". text is the date exactly as carved, keeping the original digits (Arabic-Indic ٠١٢٣ or Western 0123). If the same date is given in two calendars, make two entries. Use an empty list if no date is carved.

Answer with JSON only."""


def _field_schema(states: list[str], max_len: int) -> dict:
    return {
        "type": "object",
        "properties": {
            "text": {"type": "string", "maxLength": max_len},
            "state": {"type": "string", "enum": states},
        },
        "required": ["text", "state"],
        "additionalProperties": False,
    }


# Property order matters for constrained decoding: the model transcribes the whole
# inscription first, then derives the structured fields from it.
OUTPUT_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "inscription": _field_schema(STATES, 4000),
        "language": {"type": "string", "enum": LANGUAGES},
        "full_name": _field_schema(STATES, 300),
        "dates": {
            "type": "array",
            "maxItems": 8,
            "items": {
                "type": "object",
                "properties": {
                    "role": {"type": "string", "enum": ROLES},
                    "calendar": {"type": "string", "enum": CALENDARS},
                    "text": {"type": "string", "maxLength": 120},
                    "state": {"type": "string", "enum": DATE_STATES},
                },
                "required": ["role", "calendar", "text", "state"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["inscription", "language", "full_name", "dates"],
    "additionalProperties": False,
}


class ExtractionParseError(ValueError):
    pass


def _clean(text: object) -> str:
    s = unicodedata.normalize("NFC", str(text or "")).replace("\r\n", "\n").replace("\r", "\n")
    s = s.replace("\\n", "\n")  # some models double-escape line breaks inside JSON strings
    return "\n".join(line.rstrip() for line in s.split("\n")).strip()


def _field(raw: object, name: str, states: list[str], warnings: list[str]) -> dict:
    if not isinstance(raw, dict):
        warnings.append(f"{name}: missing in model output; treated as unreadable.")
        return {"value": None, "state": "unreadable"}
    state = raw.get("state")
    text = _clean(raw.get("text"))
    if state not in states:
        warnings.append(f"{name}: unknown state {state!r}; treated as unreadable.")
        return {"value": None, "state": "unreadable"}
    if state in EMPTY_STATES:
        if text:
            warnings.append(
                f"{name}: model marked it {state} but also returned text; the text was discarded."
            )
        return {"value": None, "state": state}
    if not text:
        warnings.append(f"{name}: model marked it {state} but returned no text; set to unreadable.")
        return {"value": None, "state": "unreadable"}
    if state == "legible" and ILLEGIBLE in text:
        state = "partially_legible"
    if _looks_looped(text):
        warnings.append(
            f"{name}: the text repeats the same fragment many times; the model probably got stuck. "
            "Treat this value as unreliable."
        )
    return {"value": text, "state": state}


_REPEAT = re.compile(r"(.{4,}?)\1{3,}", re.S)


def _looks_looped(text: str) -> bool:
    """A chunk of 4+ characters repeated 4+ times in a row: the model got stuck repeating itself."""
    return bool(_REPEAT.search(text))


def _strip_wrappers(raw: str) -> str:
    s = raw.strip()
    s = re.sub(r"^<think>.*?</think>\s*", "", s, flags=re.S)
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", s, flags=re.S)
    if fence:
        s = fence.group(1)
    if not s.startswith("{"):
        start, end = s.find("{"), s.rfind("}")
        if start >= 0 and end > start:
            s = s[start : end + 1]
    return s


def parse_extraction(raw: str) -> dict:
    """Validate and normalise raw model output into prediction fields. Never invents values."""
    if not raw or not raw.strip():
        raise ExtractionParseError("The model returned an empty answer.")
    try:
        data = json.loads(_strip_wrappers(raw))
    except json.JSONDecodeError as exc:
        raise ExtractionParseError(
            f"The model's answer is not valid JSON ({exc.msg} at position {exc.pos}). "
            "It may have been cut off; the raw answer is kept with the prediction."
        ) from exc
    if not isinstance(data, dict):
        raise ExtractionParseError("The model's answer is JSON but not an object.")

    warnings: list[str] = []
    language = data.get("language")
    if language not in LANGUAGES:
        warnings.append(f"language: unknown value {language!r}; treated as unknown.")
        language = "unknown"

    dates: list[dict] = []
    raw_dates = data.get("dates") if isinstance(data.get("dates"), list) else []
    for i, d in enumerate(raw_dates):
        if not isinstance(d, dict):
            continue
        f = _field(d, f"dates[{i}]", DATE_STATES, warnings)
        role = d.get("role") if d.get("role") in ROLES else "other"
        calendar = d.get("calendar") if d.get("calendar") in CALENDARS else "unknown"
        dates.append({"role": role, "calendar": calendar, **f})

    fields: dict = {
        "language": {"value": language},
        "full_name": _field(data.get("full_name"), "full_name", STATES, warnings),
        "inscription": _field(data.get("inscription"), "inscription", STATES, warnings),
        "dates": dates,
    }
    for role, key in (("birth", "birth_date"), ("death", "death_date")):
        idx = next((i for i, d in enumerate(dates) if d["role"] == role), None)
        if idx is None:
            # The model listed no such date. That is its claim, shown for review, not a fact.
            fields[key] = {"value": None, "state": "not_present", "calendar": "unknown"}
        else:
            d = dates[idx]
            fields[key] = {
                "value": d["value"],
                "state": d["state"],
                "calendar": d["calendar"],
                "source": f"dates[{idx}]",
            }
    fields["warnings"] = warnings
    return fields
