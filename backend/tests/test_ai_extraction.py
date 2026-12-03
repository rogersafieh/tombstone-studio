"""Extraction contract: prompt rules and the parser's integrity guarantees (no model needed)."""
from __future__ import annotations

import json

import pytest

from app.predictions.extraction import (
    OUTPUT_SCHEMA,
    USER_PROMPT,
    ExtractionParseError,
    parse_extraction,
)


def _answer(**over) -> str:
    base = {
        "inscription": {"text": "الفاتحة\nالمرحوم محمد", "state": "legible"},
        "language": "arabic",
        "full_name": {"text": "محمد", "state": "legible"},
        "dates": [],
    }
    base.update(over)
    return json.dumps(base, ensure_ascii=False)


def test_prompt_forbids_guessing_and_requires_explicit_states():
    p = USER_PROMPT.lower()
    assert "never infer" in p and "do not translate" in p
    assert '"unreadable"' in p and '"not_present"' in p and "[؟]" in USER_PROMPT
    assert {"hijri", "gregorian", "hebrew"} <= set(
        OUTPUT_SCHEMA["properties"]["dates"]["items"]["properties"]["calendar"]["enum"]
    )
    # The transcription comes before the derived fields (constrained-decoding order).
    assert list(OUTPUT_SCHEMA["properties"])[0] == "inscription"


def test_multiple_dates_and_calendars_are_kept_in_order():
    raw = _answer(
        dates=[
            {"role": "death", "calendar": "hijri", "text": "١٤٠٠ هـ", "state": "legible"},
            {"role": "death", "calendar": "gregorian", "text": "1980", "state": "legible"},
            {"role": "birth", "calendar": "hebrew", "text": 'תרצ"ה', "state": "legible"},
        ]
    )
    f = parse_extraction(raw)
    assert [d["calendar"] for d in f["dates"]] == ["hijri", "gregorian", "hebrew"]
    assert f["death_date"] == {
        "value": "١٤٠٠ هـ", "state": "legible", "calendar": "hijri", "source": "dates[0]"
    }
    assert f["birth_date"]["calendar"] == "hebrew" and f["birth_date"]["source"] == "dates[2]"


def test_missing_dates_become_not_present_claims_without_values():
    f = parse_extraction(_answer())
    assert f["birth_date"] == {"value": None, "state": "not_present", "calendar": "unknown"}
    assert f["dates"] == [] and f["warnings"] == []


def test_text_in_unreadable_field_is_discarded_with_warning():
    f = parse_extraction(_answer(full_name={"text": "ربما أحمد", "state": "unreadable"}))
    assert f["full_name"] == {"value": None, "state": "unreadable"}
    assert any("discarded" in w for w in f["warnings"])


def test_empty_text_in_legible_field_becomes_unreadable():
    f = parse_extraction(_answer(full_name={"text": "  ", "state": "legible"}))
    assert f["full_name"] == {"value": None, "state": "unreadable"}
    assert f["warnings"]


def test_illegible_marker_downgrades_legible_to_partial():
    f = parse_extraction(_answer(full_name={"text": "محمد [؟]", "state": "legible"}))
    assert f["full_name"]["state"] == "partially_legible"


def test_hebrew_and_mixed_language_and_unknown_values():
    f = parse_extraction(_answer(language="mixed", inscription={"text": "פה נקבר\nرحمه الله", "state": "legible"}))
    assert f["language"] == {"value": "mixed"}
    assert f["inscription"]["value"] == "פה נקבר\nرحمه الله"
    g = parse_extraction(_answer(language="latin"))
    assert g["language"] == {"value": "unknown"} and g["warnings"]


def test_wrappers_and_double_escaped_newlines_are_handled():
    raw = "```json\n" + _answer(inscription={"text": "سطر١\\nسطر٢", "state": "legible"}) + "\n```"
    assert parse_extraction(raw)["inscription"]["value"] == "سطر١\nسطر٢"
    think = "<think>\n</think>\n\n" + _answer()
    assert parse_extraction(think)["full_name"]["value"] == "محمد"


@pytest.mark.parametrize("raw", ["", "not json", '{"inscription": ', "[1, 2]"])
def test_unusable_output_raises_clear_error(raw):
    with pytest.raises(ExtractionParseError):
        parse_extraction(raw)


def test_text_is_nfc_normalised_but_not_altered():
    decomposed = "آ"  # alef + combining madda -> NFC "آ"
    f = parse_extraction(_answer(full_name={"text": decomposed + "منة", "state": "legible"}))
    assert f["full_name"]["value"] == "آمنة"


def test_repetition_loop_is_flagged():
    looped = "2019-01-26-1939-01-26-1939-01-26-1939-01-26-1939-01-26-1939"
    f = parse_extraction(_answer(dates=[{"role": "death", "calendar": "gregorian", "text": looped, "state": "legible"}]))
    assert any("repeats" in w and w.startswith("dates[0]") for w in f["warnings"])
    clean = parse_extraction(_answer(inscription={"text": "إنا لله وإنا إليه راجعون", "state": "legible"}))
    assert clean["warnings"] == []
