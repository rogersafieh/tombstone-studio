"""Consistency checks for legacy ground-truth records (pure functions, no database).

The legacy file is unverified metadata. These checks only *highlight* values that contradict
each other or are incomplete so a human looks twice; they never correct, drop or rewrite a value.
"""
from __future__ import annotations

import calendar
import datetime as dt
import re
import unicodedata
from dataclasses import dataclass

# ---- Hebrew calendar (Dershowitz & Reingold arithmetic; self-tested in the unit tests) -------
_H_EPOCH = -1373427
H_MONTHS = {  # Nisan=1 ... Elul=6, Tishri=7 ... Adar=12, Adar II=13
    "ניסן": 1, "אייר": 2, "איר": 2, "סיון": 3, "סיוון": 3, "תמוז": 4, "אב": 5, "מנחם אב": 5, "אלול": 6,
    "תשרי": 7, "חשוון": 8, "חשון": 8, "מרחשוון": 8, "מרחשון": 8, "כסלו": 9, "כסליו": 9, "טבת": 10,
    "שבט": 11, "אדר": 12, "אדר א": 12, "אדר ב": 13,
}
_LETTERS = dict(zip("אבגדהוזחטיכלמנסעפצקרשת",
                    [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 200, 300, 400]))
_LETTERS.update({"ך": 20, "ם": 40, "ן": 50, "ף": 80, "ץ": 90})


def _leap(y: int) -> bool:
    return (7 * y + 1) % 19 < 7


def _elapsed(y: int) -> int:
    me = (235 * y - 234) // 19
    d = 29 * me + (12084 + 13753 * me) // 25920
    return d + 1 if (3 * (d + 1)) % 7 < 3 else d


def _newyear(y: int) -> int:
    a, b, c = _elapsed(y - 1), _elapsed(y), _elapsed(y + 1)
    delay = 2 if c - b == 356 else (1 if b - a == 382 else 0)
    return _H_EPOCH + b + delay


def _days(y: int) -> int:
    return _newyear(y + 1) - _newyear(y)


def _last(y: int, m: int) -> int:
    if m in (2, 4, 6, 10, 13) or (m == 12 and not _leap(y)):
        return 29
    if m == 8 and _days(y) % 10 != 5:
        return 29
    if m == 9 and _days(y) % 10 == 3:
        return 29
    return 30


def hebrew_to_gregorian(year: int, month: int, day: int) -> dt.date:
    months = list(range(7, (13 if _leap(year) else 12) + 1)) + list(range(1, month)) if month < 7 \
        else list(range(7, month))
    return dt.date.fromordinal(_newyear(year) + day - 1 + sum(_last(year, k) for k in months))


def hebrew_number(text: str | None) -> int | None:
    """'כ"ה' -> 25, 'תשי' -> 710. None if the text is not a Hebrew numeral."""
    s = re.sub(r"[\"'׳״\s]", "", text or "")
    if not s or any(c not in _LETTERS for c in s):
        return None
    return sum(_LETTERS[c] for c in s)


# ---- script helpers ------------------------------------------------------------------------------
def scripts_of(s: str) -> set[str]:
    out = set()
    for ch in s:
        o = ord(ch)
        if 0x0600 <= o <= 0x06FF or 0x0750 <= o <= 0x077F or 0xFB50 <= o <= 0xFDFF or 0xFE70 <= o <= 0xFEFF:
            out.add("arabic")
        elif 0x0590 <= o <= 0x05FF:
            out.add("hebrew")
        elif ch.isalpha() and o < 0x250:
            out.add("latin")
    return out


_AR_DIAC = re.compile("[ً-ٰٟـ]")


def norm_name(s: str) -> str:
    s = _AR_DIAC.sub("", unicodedata.normalize("NFC", s or ""))
    for a in "أإآٱ":
        s = s.replace(a, "ا")
    s = s.replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip().casefold()


# ---- flags ---------------------------------------------------------------------------------------
@dataclass
class Flag:
    code: str
    severity: str  # contradiction | warning | info
    message: str
    keys: list[str]

    def as_dict(self) -> dict:
        return {"code": self.code, "severity": self.severity, "message": self.message, "keys": self.keys}


def _int(v: str | None) -> int | None:
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def check_record(fields: list[tuple[str, str | None]], catalogue_label: str = "") -> list[Flag]:
    """Flags for one legacy record. ``fields`` are (key, value) pairs in file order."""
    g: dict[str, str] = {}
    for k, v in fields:
        if v is not None and k not in g:
            g[k] = v.strip()
    flags: list[Flag] = []

    def add(code: str, sev: str, msg: str, *keys: str) -> None:
        flags.append(Flag(code, sev, msg, list(keys)))

    for k in ("firstName", "lastName", "fatherName", "motherName", "maidenName", "nickname"):
        if k in g and (len(scripts_of(g[k])) > 1 or re.search(r"[,;،]", g[k])):
            add("multi_script_name", "warning",
                f"{k} lists the name in several scripts ({g[k]}); only one script can match the stone.", k)
    statements = {k for k, v in fields if v is None}
    if "firstName" not in g and "does not contain text" not in statements:
        add("no_first_name", "warning", "The record has no first name.", "firstName")
    if "firstName" in g and "lastName" not in g:
        add("no_last_name", "info", "The record has a first name but no last name.", "lastName")

    nums = {k: _int(g.get(k)) for k in
            ("birthDay", "birthMonth", "birthYear", "deathDay", "deathMonth", "deathYear", "age")}
    for lbl in ("birth", "death"):
        d, m, y = nums[f"{lbl}Day"], nums[f"{lbl}Month"], nums[f"{lbl}Year"]
        keys = [f"{lbl}Day", f"{lbl}Month", f"{lbl}Year"]
        if m is not None and not 1 <= m <= 12:
            add("invalid_month", "contradiction", f"{lbl.capitalize()} month {m} is not a month.", *keys)
        if d is not None and not 1 <= d <= 31:
            add("invalid_day", "contradiction", f"{lbl.capitalize()} day {d} is not a day.", *keys)
        if d and m and y and 1 <= m <= 12 and 1 <= d <= 31 and 1 <= y <= 9999 and d > calendar.monthrange(y, m)[1]:
            add("impossible_date", "contradiction", f"{d}/{m}/{y} does not exist.", *keys)
        if d and not m:
            add("day_without_month", "warning", f"{lbl.capitalize()} day without a month.", *keys)
        if m and not y:
            add("month_without_year", "warning", f"{lbl.capitalize()} month without a year.", *keys)
        if y is not None and 1300 <= y <= 1500:
            add("year_looks_hijri", "warning",
                f"{lbl.capitalize()} year {y} looks like a Hijri year, but the file records no calendar.", *keys)
        elif y is not None and (y < 1700 or y > 2026):
            add("year_out_of_range", "warning", f"{lbl.capitalize()} year {y} is outside 1700-2026.", *keys)
    by, dy, age = nums["birthYear"], nums["deathYear"], nums["age"]
    if by and dy and dy < by:
        add("death_before_birth", "contradiction", f"Death year {dy} is before birth year {by}.",
            "birthYear", "deathYear")
    if age is not None and age > 115:
        add("implausible_age", "warning", f"Age {age} is implausible.", "age")
    if age is not None and by and dy and abs((dy - by) - age) > 1:
        add("age_mismatch", "contradiction",
            f"Age {age} does not fit {by}-{dy} (difference {dy - by}).", "age", "birthYear", "deathYear")

    # Hebrew date against Gregorian date
    for lbl, pre in (("death", "jewishDeath"), ("birth", "jewishBirth")):
        hd, hm, hy = hebrew_number(g.get(pre + "Day")), g.get(pre + "Month"), hebrew_number(g.get(pre + "Year"))
        keys = [pre + "Day", pre + "Month", pre + "Year", f"{lbl}Day", f"{lbl}Month", f"{lbl}Year"]
        if g.get(pre + "Year") and g.get(pre + "Month") is None:
            add("partial_hebrew_date", "warning", f"Hebrew {lbl} year without a month.", *keys[:3])
        if not (hd and hm and hy):
            continue
        name = re.sub(r"\s+", " ", re.sub(r"[\"'׳״]", "", hm)).strip()
        mnum = H_MONTHS.get(name) or (H_MONTHS.get(name[1:]) if name.startswith("ב") else None)
        if mnum is None:
            add("hebrew_month_unknown", "warning", f"Hebrew month '{hm}' is not recognised.", pre + "Month")
            continue
        yfull = hy + 5000 if hy < 1000 else hy
        cands = [mnum] if not (mnum == 12 and _leap(yfull)) else [12, 13]
        conv = []
        for mm in cands:
            try:
                conv.append(hebrew_to_gregorian(yfull, mm, hd))
            except (ValueError, OverflowError):
                pass
        if not conv:
            continue
        gd, gm, gy = nums[f"{lbl}Day"], nums[f"{lbl}Month"], nums[f"{lbl}Year"]
        if not (gd and gm and gy):
            continue
        try:
            gdate = dt.date(gy, gm, gd)
        except ValueError:
            continue
        if any(abs((gdate - c).days) <= 1 for c in conv):
            continue
        try:
            swapped = dt.date(gy, gd, gm)
        except ValueError:
            swapped = None
        shown = ", ".join(str(c) for c in conv)
        if swapped and any(abs((swapped - c).days) <= 1 for c in conv):
            add("day_month_swapped", "contradiction",
                f"The Hebrew {lbl} date corresponds to {shown}, but the record has day {gd} / month {gm} / {gy}. "
                "Swapping day and month agrees: probably entered in the wrong order.", *keys)
        else:
            add("hebrew_gregorian_mismatch", "contradiction",
                f"The Hebrew {lbl} date corresponds to {shown}; the record says {gy}-{gm:02d}-{gd:02d}.", *keys)

    if "epitaph" in g and len(scripts_of(g["epitaph"])) > 1:
        add("epitaph_mixed_scripts", "warning",
            "The epitaph mixes scripts: it probably contains translations or commentary besides the stone text.",
            "epitaph")
    for k in ("paintingOrSculptures", "symbols", "location"):
        v = g.get(k, "")
        if "arabic" in scripts_of(v) and len(v.split()) >= 3:
            add("description_holds_text", "warning",
                f"{k} contains an Arabic sentence that looks like inscription text.", k)

    # names identical to the catalogue label in the file name
    if catalogue_label and ("firstName" in g or "lastName" in g):
        gt = set(norm_name(f"{g.get('firstName', '')} {g.get('lastName', '')}").split())
        lab = set(norm_name(catalogue_label).split())
        if gt and gt == lab:
            add("name_equals_catalogue_label", "info",
                "The name is identical to the catalogue label in the file name. Check it against the stone: "
                "catalogue labels are not transcriptions.", "firstName", "lastName")
    return flags
