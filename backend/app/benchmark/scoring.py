"""Transcription metrics: CER / WER (strict and normalized), names, dates, hallucinations.

Pure functions, no database access. All metrics compare a *reference* (an independent, manually
verified transcription) with a *hypothesis* (model output, or a second annotator).

Text variants
-------------
strict      Unicode NFC, whitespace runs (including line breaks) collapsed to one space. Every
            letter, diacritic, hamza form, ta marbuta and digit form counts. Catches silent
            "corrections" such as جميله -> جميلة.
normalized  Additionally: Arabic and Hebrew diacritics, tatweel and punctuation removed; alef
            variants -> ا, ى -> ي, ة -> ه, ؤ -> و, ئ -> ي; Arabic-Indic digits -> 0-9; Latin
            case-folded. Measures whether the *reading* is right regardless of spelling variants.

The illegible marker ``[؟]`` is removed from both sides before scoring: text a human could not
read is not scored either way.

Edit distance is plain Levenshtein; CER = edits / reference characters, WER = edits / reference
words. Both can exceed 1 when the hypothesis is much longer than the reference.
"""
from __future__ import annotations

import re
import statistics
import unicodedata
from dataclasses import dataclass

ILLEGIBLE = "[؟]"

_AR_DIACRITICS = re.compile("[ؐ-ًؚ-ٰٟۖ-ۭ]")
_HE_POINTS = re.compile("[֑-ׇֽֿׁׂׅׄ]")
_TATWEEL = "ـ"
_PUNCT = re.compile(r"[^\w\s]|_", re.UNICODE)
_SPACES = re.compile(r"\s+")
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_LETTERS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})


def strict(text: str | None) -> str:
    s = unicodedata.normalize("NFC", text or "").replace(ILLEGIBLE, " ")
    return _SPACES.sub(" ", s).strip()


def normalized(text: str | None) -> str:
    s = unicodedata.normalize("NFKC", text or "").replace(ILLEGIBLE, " ")
    s = _AR_DIACRITICS.sub("", s)
    s = _HE_POINTS.sub("", s).replace(_TATWEEL, "")
    s = s.translate(_DIGITS).translate(_LETTERS).casefold()
    s = _PUNCT.sub(" ", s)
    return _SPACES.sub(" ", s).strip()


def levenshtein(a: list | str, b: list | str) -> int:
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def similarity(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    return 1 - levenshtein(a, b) / max(len(a), len(b))


@dataclass
class ErrorRate:
    edits: int
    ref_len: int
    hyp_len: int

    @property
    def rate(self) -> float | None:
        return self.edits / self.ref_len if self.ref_len else None

    def as_dict(self) -> dict:
        return {"edits": self.edits, "ref_len": self.ref_len, "hyp_len": self.hyp_len,
                "rate": None if self.rate is None else round(self.rate, 4)}


def cer(ref: str, hyp: str) -> ErrorRate:
    return ErrorRate(levenshtein(ref, hyp), len(ref), len(hyp))


def wer(ref: str, hyp: str) -> ErrorRate:
    r, h = ref.split(), hyp.split()
    return ErrorRate(levenshtein(r, h), len(r), len(h))


def text_metrics(ref: str | None, hyp: str | None) -> dict:
    out = {}
    for variant, fn in (("strict", strict), ("normalized", normalized)):
        r, h = fn(ref), fn(hyp)
        out[variant] = {"cer": cer(r, h).as_dict(), "wer": wer(r, h).as_dict()}
    return out


# -- hallucination --------------------------------------------------------------------------

def _align_words(ref: list[str], hyp: list[str]) -> list[tuple[str, int | None, int | None]]:
    """Levenshtein alignment: ('ok'|'sub'|'ins'|'del', ref index, hyp index)."""
    n, m = len(ref), len(hyp)
    d = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        d[i][0] = i
    for j in range(m + 1):
        d[0][j] = j
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]))
    ops = []
    i, j = n, m
    while i or j:
        if i and j and d[i][j] == d[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]):
            ops.append(("ok" if ref[i - 1] == hyp[j - 1] else "sub", i - 1, j - 1))
            i, j = i - 1, j - 1
        elif j and d[i][j] == d[i][j - 1] + 1:
            ops.append(("ins", None, j - 1))
            j -= 1
        else:
            ops.append(("del", i - 1, None))
            i -= 1
    return ops[::-1]


def hallucinations(ref: str | None, hyp: str | None, threshold: float = 0.5) -> dict:
    """Words in the output that are not on the stone.

    A hypothesis word is *hallucinated* when it was inserted or substituted by the alignment and
    no reference word resembles it (normalized character similarity below ``threshold``).
    Misreadings of a real word (الفاقتة for الفاتحة) therefore count as errors, not
    hallucinations; invented words and lines do. Runs of 3+ hallucinated words are reported as
    invented passages.
    """
    r, h = normalized(ref).split(), normalized(hyp).split()
    ref_set = set(r)
    flagged: list[int] = []
    for op, _, j in _align_words(r, h):
        if op in ("ins", "sub"):
            w = h[j]
            if w in ref_set:
                continue
            best = max((similarity(w, x) for x in ref_set), default=0.0)
            if best < threshold:
                flagged.append(j)
    runs, cur = [], []
    for j in flagged:
        if cur and j == cur[-1] + 1:
            cur.append(j)
        else:
            if len(cur) >= 3:
                runs.append(cur)
            cur = [j]
    if len(cur) >= 3:
        runs.append(cur)
    return {
        "hyp_words": len(h),
        "hallucinated_words": len(flagged),
        "rate": round(len(flagged) / len(h), 4) if h else None,
        "examples": [h[j] for j in flagged[:12]],
        "invented_passages": [" ".join(h[j] for j in run) for run in runs],
    }


# -- dates ------------------------------------------------------------------------------------

_NUM = re.compile(r"\d+")


def date_key(text: str | None) -> str:
    """Comparable form of a date as carved: its digit groups (1/4/1941 -> '1 4 1941'), or, for
    dates written in letters (Hebrew-calendar dates such as ה' באייר תשע"ט), the normalized text
    without punctuation."""
    s = normalized(text)
    nums = _NUM.findall(s)
    if nums:
        return " ".join(str(int(n)) for n in nums)
    return s.replace(" ", "")


def text_dates(text: str | None) -> list[str]:
    """Numeric dates/years appearing anywhere in a transcription (for text-only models)."""
    s = (text or "").translate(_DIGITS)
    found = re.findall(r"\d{1,4}\s*[/.\-]\s*\d{1,2}\s*[/.\-]\s*\d{1,4}|\b\d{4}\b", s)
    return [date_key(x) for x in found]


def ref_dates(ref: dict) -> list[dict]:
    out = []
    for role, key in (("birth", "birth_date"), ("death", "death_date")):
        f = ref.get(key) or {}
        if f.get("state") in ("legible", "partially_legible") and f.get("value"):
            out.append({"role": role, "calendar": f.get("calendar", "unknown"), "value": f["value"]})
    for d in ref.get("additional_dates") or []:
        if d.get("state") != "unreadable" and d.get("value"):
            out.append({"role": d.get("role", "other"), "calendar": d.get("calendar", "unknown"),
                        "value": d["value"]})
    return out


def date_metrics(ref: dict, pred: dict) -> dict:
    refs = ref_dates(ref)
    structured = pred.get("dates")
    if structured is not None:
        preds = [d for d in structured if d.get("value")]
        pkeys = [date_key(d["value"]) for d in preds]
    else:  # text-only model: dates found in its transcription
        preds = None
        pkeys = text_dates((pred.get("inscription") or {}).get("value"))
    used: set[int] = set()
    matched = calendar_ok = role_ok = 0
    details = []
    for r in refs:
        k = date_key(r["value"])
        hit = next((i for i, pk in enumerate(pkeys) if pk == k and i not in used), None)
        if hit is None and preds is None:  # a full date may be split; accept the year alone
            hit = next((i for i, pk in enumerate(pkeys) if i not in used and pk and pk in k.split()), None)
        entry = {"reference": r["value"], "calendar": r["calendar"], "role": r["role"], "found": hit is not None}
        if hit is not None:
            used.add(hit)
            matched += 1
            if preds is not None:
                p = preds[hit]
                entry["calendar_correct"] = p.get("calendar") == r["calendar"]
                entry["role_correct"] = p.get("role") == r["role"]
                calendar_ok += entry["calendar_correct"]
                role_ok += entry["role_correct"]
        details.append(entry)
    ref_keys = {date_key(r["value"]) for r in refs}
    ref_numbers = {n for k in ref_keys for n in k.split()}
    invented = [
        pk for i, pk in enumerate(pkeys)
        if i not in used and pk not in ref_keys and not set(pk.split()) <= ref_numbers
    ]
    return {
        "reference_dates": len(refs),
        "predicted_dates": len(pkeys),
        "matched": matched,
        "recall": round(matched / len(refs), 4) if refs else None,
        "precision": round(len(used) / len(pkeys), 4) if pkeys else None,
        "calendar_correct": calendar_ok if preds is not None else None,
        "role_correct": role_ok if preds is not None else None,
        "invented_dates": invented,
        "structured": preds is not None,
        "details": details,
    }


# -- names ------------------------------------------------------------------------------------

def name_metrics(ref: dict, pred: dict) -> dict:
    rf = ref.get("full_name") or {}
    ref_name = rf.get("value") if rf.get("state") in ("legible", "partially_legible") else None
    pf = pred.get("full_name")
    if pf is not None:  # structured model
        hyp = pf.get("value")
        out = {
            "structured": True,
            "reference": ref_name,
            "predicted": hyp,
            "exact_strict": bool(ref_name) and strict(ref_name) == strict(hyp),
            "exact_normalized": bool(ref_name) and normalized(ref_name) == normalized(hyp),
            "cer_normalized": cer(normalized(ref_name), normalized(hyp)).as_dict() if ref_name else None,
            # A name given where the reference has none (unreadable / not carved) is invented.
            "invented": not ref_name and bool(hyp),
        }
    else:  # text-only model: is the verified name present verbatim in the transcription?
        text = (pred.get("inscription") or {}).get("value")
        out = {
            "structured": False,
            "reference": ref_name,
            "predicted": None,
            "exact_strict": bool(ref_name) and strict(ref_name) in strict(text),
            "exact_normalized": bool(ref_name) and normalized(ref_name) in normalized(text),
            "cer_normalized": None,
            "invented": False,
        }
    out["applicable"] = bool(ref_name)
    return out


# -- one photo ----------------------------------------------------------------------------------

_LOOP = re.compile(r"(.{4,}?)\1{3,}", re.S)


def score_photo(ref: dict, pred: dict | None, stats: dict | None = None) -> dict:
    """Score one model prediction (or a second human reference) against a reference.

    ``ref`` uses ground-truth field shapes (value/state); ``pred`` uses prediction field shapes
    (``predictions.fields_json``). A missing prediction (model failed) scores as empty output.
    """
    pred = pred or {}
    ri = ref.get("inscription") or {}
    ref_text = ri.get("value") if ri.get("state") in ("legible", "partially_legible") else ""
    hyp_text = (pred.get("inscription") or {}).get("value") or ""
    lang_ref = ref.get("language")
    lang_pred = (pred.get("language") or {}).get("value") if isinstance(pred.get("language"), dict) else pred.get("language")
    overconfident = []
    for key in ("inscription", "full_name"):
        p, r = pred.get(key) or {}, ref.get(key) or {}
        if p.get("state") == "legible" and p.get("value"):
            rv = r.get("value") if r.get("state") in ("legible", "partially_legible") else ""
            rate = cer(normalized(rv), normalized(p["value"])).rate
            if rate is None or rate > 0.3:
                overconfident.append(key)
    stats = stats or {}
    return {
        "inscription": text_metrics(ref_text, hyp_text),
        "name": name_metrics(ref, pred),
        "dates": date_metrics(ref, pred),
        "hallucination": hallucinations(ref_text, hyp_text),
        "language": {
            "reference": lang_ref,
            "predicted": lang_pred,
            "correct": None if lang_pred is None else lang_pred == lang_ref,
        },
        "overconfident_fields": overconfident,
        "repetition_loop": bool(_LOOP.search(hyp_text)),
        "empty_output": not hyp_text.strip(),
        "time": {
            "total_seconds": stats.get("inference_seconds"),
            "prompt_seconds": stats.get("prompt_seconds"),
            "generation_seconds": stats.get("generation_seconds"),
            "model_load_seconds": stats.get("model_load_seconds"),
        },
        "ram": {
            "engine_peak_working_set_gb": stats.get("engine_peak_working_set_gb"),
            "engine_private_gb": stats.get("engine_private_gb"),
        },
    }


# -- aggregation --------------------------------------------------------------------------------

def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 4)


def _micro(rows: list[dict], variant: str, metric: str) -> dict:
    ers = [r["inscription"][variant][metric] for r in rows if r["inscription"][variant][metric]["ref_len"]]
    edits = sum(e["edits"] for e in ers)
    total = sum(e["ref_len"] for e in ers)
    per = [e["rate"] for e in ers]
    return {
        "micro": round(edits / total, 4) if total else None,
        "median": _pct(per, 0.5),
        "mean": round(statistics.fmean(per), 4) if per else None,
        "ci95": _bootstrap(ers),
        "n": len(ers),
    }


def _bootstrap(ers: list[dict], iterations: int = 2000, seed: int = 12345) -> list[float] | None:
    """Percentile bootstrap (resampling photos) of the micro-averaged error rate."""
    if len(ers) < 3:
        return None
    import random

    rng = random.Random(seed)
    vals = []
    for _ in range(iterations):
        sample = [ers[rng.randrange(len(ers))] for _ in ers]
        total = sum(e["ref_len"] for e in sample)
        if total:
            vals.append(sum(e["edits"] for e in sample) / total)
    return [_pct(vals, 0.025), _pct(vals, 0.975)]


def summarize(rows: list[dict]) -> dict:
    """Aggregate per-photo scores (rows from ``score_photo``)."""
    if not rows:
        return {"photos": 0}
    names = [r["name"] for r in rows if r["name"]["applicable"]]
    dates = [r["dates"] for r in rows]
    ref_dates_n = sum(d["reference_dates"] for d in dates)
    pred_dates_n = sum(d["predicted_dates"] for d in dates)
    matched = sum(d["matched"] for d in dates)
    structured = [d for d in dates if d["structured"]]
    hall = [r["hallucination"] for r in rows]
    hyp_words = sum(h["hyp_words"] for h in hall)
    times = [r["time"]["total_seconds"] for r in rows if r["time"]["total_seconds"] is not None]
    ram = [r["ram"]["engine_peak_working_set_gb"] for r in rows if r["ram"]["engine_peak_working_set_gb"]]
    priv = [r["ram"]["engine_private_gb"] for r in rows if r["ram"]["engine_private_gb"]]
    langs = [r["language"]["correct"] for r in rows if r["language"]["correct"] is not None]
    return {
        "photos": len(rows),
        "cer": {v: _micro(rows, v, "cer") for v in ("strict", "normalized")},
        "wer": {v: _micro(rows, v, "wer") for v in ("strict", "normalized")},
        "name": {
            "n": len(names),
            "exact_strict": round(sum(n["exact_strict"] for n in names) / len(names), 4) if names else None,
            "exact_normalized": round(sum(n["exact_normalized"] for n in names) / len(names), 4) if names else None,
            "invented": sum(r["name"]["invented"] for r in rows),
        },
        "dates": {
            "reference": ref_dates_n,
            "predicted": pred_dates_n,
            "recall": round(matched / ref_dates_n, 4) if ref_dates_n else None,
            "precision": round(sum(d["matched"] for d in dates) / pred_dates_n, 4) if pred_dates_n else None,
            "calendar_accuracy": (
                round(sum(d["calendar_correct"] for d in structured) / max(1, sum(d["matched"] for d in structured)), 4)
                if structured else None
            ),
            "role_accuracy": (
                round(sum(d["role_correct"] for d in structured) / max(1, sum(d["matched"] for d in structured)), 4)
                if structured else None
            ),
            "invented": sum(len(d["invented_dates"]) for d in dates),
        },
        "hallucination": {
            "hallucinated_words": sum(h["hallucinated_words"] for h in hall),
            "output_words": hyp_words,
            "rate": round(sum(h["hallucinated_words"] for h in hall) / hyp_words, 4) if hyp_words else None,
            "invented_passages": sum(len(h["invented_passages"]) for h in hall),
            "photos_with_invented_passage": sum(bool(h["invented_passages"]) for h in hall),
            "repetition_loops": sum(r["repetition_loop"] for r in rows),
            "empty_outputs": sum(r["empty_output"] for r in rows),
            "overconfident_fields": sum(len(r["overconfident_fields"]) for r in rows),
        },
        "language_accuracy": round(sum(langs) / len(langs), 4) if langs else None,
        "time_seconds": {"median": _pct(times, 0.5), "p90": _pct(times, 0.9), "n": len(times)},
        "ram_gb": {
            "engine_peak_working_set_max": max(ram) if ram else None,
            "engine_private_max": max(priv) if priv else None,
        },
    }
