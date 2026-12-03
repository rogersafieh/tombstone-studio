"""Read-only analysis of the legacy ground-truth text file against the library database.

Opens the SQLite database with mode=ro and never writes to it. Writes only into the report directory.
Run:  backend\\.venv\\Scripts\\python.exe -I -X utf8 tools\\legacy-gt\\analyze.py
"""
from __future__ import annotations

import calendar
import collections
import csv
import json
import re
import sqlite3
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GT_FILE = ROOT / "arabic gravestones ground truth.txt"
DB_FILE = ROOT / "data" / "tombstone_studio.db"
OUT = ROOT / "reports" / "legacy-gt"
BS = chr(92)

# ----------------------------------------------------------------------------------------------
# Field taxonomy. Nothing in the legacy file is verified; this only says what KIND of statement a
# field is, so that nothing descriptive or translated is ever mistaken for a transcription.
# ----------------------------------------------------------------------------------------------
NAME_FIELDS = ["firstName", "lastName", "fatherName", "motherName", "maidenName", "nickname"]
GREG_DATE = ["birthDay", "birthMonth", "birthYear", "deathDay", "deathMonth", "deathYear"]
HEB_DATE = ["jewishBirthDay", "jewishBirthMonth", "jewishBirthYear", "jewishDeathDay", "jewishDeathMonth",
            "jewishDeathYear"]
DEATH_TEXT = ["deathTextDay", "deathTextMonth", "deathTextYear"]
TAXONOMY = {
    **{f: "name (person)" for f in NAME_FIELDS},
    **{f: "date (numeric, Gregorian-style; calendar NOT recorded)" for f in GREG_DATE},
    **{f: "date (Hebrew calendar, Hebrew letters)" for f in HEB_DATE},
    **{f: "date written in words on the stone (Hebrew)" for f in DEATH_TEXT},
    "age": "age (stated or derived; provenance unknown)",
    "epitaph": "free text: stone text AND translations mixed in one value",
    "secondaryGrave": "free text: memorial for another person (stone text? unverified)",
    "location": "cemetery plot / section (register info or stone? unverified)",
    "locationBirth": "biographical (place of birth)",
    "placeOfDeath": "biographical (place of death)",
    "deathCircumstances": "biographical (cause of death)",
    "profession": "biographical (profession / title)",
    "personalMemories": "biographical / commentary (not on the stone)",
    "paintingOrSculptures": "visual description of ornament (may contain stone text)",
    "symbols": "visual description of symbols",
    "immigrationYear": "biographical", "immigrationMonth": "biographical", "immigrationDay": "biographical",
}
BIOGRAPHICAL = {f for f, t in TAXONOMY.items() if t.startswith(("biographical", "visual"))}


# --- Hebrew calendar (Dershowitz & Reingold arithmetic); self-checked in selftest() -------------
import datetime as _dt

_H_EPOCH = -1373427
_H_MONTHS = {  # Nisan=1 ... Elul=6, Tishri=7 ... Adar=12, Adar II=13 (Reingold numbering)
    "ניסן": 1, "אייר": 2, "איר": 2, "סיון": 3, "סיוון": 3, "תמוז": 4, "אב": 5, "מנחם אב": 5, "אלול": 6,
    "תשרי": 7, "חשוון": 8, "חשון": 8, "מרחשוון": 8, "מרחשון": 8, "כסלו": 9, "כסליו": 9, "טבת": 10, "שבט": 11,
    "אדר": 12, "אדר א": 12, "אדר ב": 13,
}


def _h_leap(y): return (7 * y + 1) % 19 < 7
def _h_months(y): return 13 if _h_leap(y) else 12


def _h_elapsed(y):
    me = (235 * y - 234) // 19
    pe = 12084 + 13753 * me
    d = 29 * me + pe // 25920
    return d + 1 if (3 * (d + 1)) % 7 < 3 else d


def _h_delay2(y):
    a, b, c = _h_elapsed(y - 1), _h_elapsed(y), _h_elapsed(y + 1)
    return 2 if c - b == 356 else (1 if b - a == 382 else 0)


def _h_newyear(y): return _H_EPOCH + _h_elapsed(y) + _h_delay2(y)
def _h_days(y): return _h_newyear(y + 1) - _h_newyear(y)


def _h_last(y, m):
    if m in (2, 4, 6, 10, 13) or (m == 12 and not _h_leap(y)):
        return 29
    if m == 8 and _h_days(y) % 10 != 5:
        return 29
    if m == 9 and _h_days(y) % 10 == 3:
        return 29
    return 30


def hebrew_to_gregorian(y, m, d):
    ms = list(range(7, _h_months(y) + 1)) + list(range(1, m)) if m < 7 else list(range(7, m))
    fixed = _h_newyear(y) + d - 1 + sum(_h_last(y, k) for k in ms)
    return _dt.date.fromordinal(fixed)


def selftest():
    assert hebrew_to_gregorian(5785, 7, 1) == _dt.date(2024, 10, 3)   # Rosh Hashana 5785
    assert hebrew_to_gregorian(5760, 7, 1) == _dt.date(1999, 9, 11)   # Rosh Hashana 5760
    assert hebrew_to_gregorian(5710, 1, 20) == _dt.date(1950, 4, 7)   # 20 Nisan 5710
    assert hebrew_to_gregorian(5784, 13, 14) == _dt.date(2024, 3, 24)  # Purim 5784 (Adar II)


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def norm_path(s: str) -> str:
    s = nfc(s).replace(BS, "/")
    s = re.sub(r"\s+", " ", s).strip().casefold()
    return s


AR_DIAC = re.compile("[ً-ٰٟـ]")


def norm_ar(s: str) -> str:
    s = nfc(s or "")
    s = AR_DIAC.sub("", s)
    for a in "أإآٱ":
        s = s.replace(a, "ا")
    s = s.replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip().casefold()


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


# ----------------------------------------------------------------------------------------------
def parse_gt():
    text = GT_FILE.read_text(encoding="utf-8-sig").replace("\r", "")
    lines = text.split("\n")
    recs = []
    for i, l in enumerate(lines):
        if not l.startswith("image:"):
            continue
        img = l[len("image:"):].strip()
        j = i + 1
        while j < len(lines) and not lines[j].strip():
            j += 1
        raw, gl = None, None
        if j < len(lines) and lines[j].startswith("groundtruth:"):
            raw = lines[j][len("groundtruth:"):].lstrip(" ")
            gl = j + 1
        fields = []
        if raw is not None:
            for part in raw.split(" | "):
                if not part.strip():
                    continue
                if ":" in part:
                    k, v = part.split(":", 1)
                    fields.append([k.strip(), v[1:] if v.startswith(" ") else v])  # verbatim (keep trailing spaces)
                else:
                    fields.append([part.strip(), None])  # flag-style statement e.g. "does not contain text"
        recs.append({"image_line": i + 1, "gt_line": gl, "image": img, "raw": raw, "fields": fields})
    return recs


def cat_key(name: str):
    """catalogue number + optional _n suffix, from a file name."""
    m = re.match(r"^\s*(\d+)(?:_(\d+))?", name)
    return (m.group(1), m.group(2) or "") if m else None


def stem_of(name: str) -> str:
    return re.sub(r"\.[A-Za-z0-9]+$", "", name)


def label_of(name: str) -> str:
    s = stem_of(name)
    return s.split(" - ", 1)[1] if " - " in s else ""


def main():
    selftest()
    stats = collections.Counter()
    OUT.mkdir(parents=True, exist_ok=True)
    recs = parse_gt()
    db = sqlite3.connect(f"file:{DB_FILE.as_posix()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row

    photos = {r["id"]: dict(r) for r in db.execute("select * from photos")}
    cem = {r["id"]: r["name"] for r in db.execute("select id,name from cemeteries")}
    ann = {r["photo_id"]: dict(r) for r in db.execute("select * from annotations")}
    sources = [dict(r) for r in db.execute("select * from photo_sources")]
    bench = [dict(r) for r in db.execute(
        "select bi.*, b.name bname, b.status bstatus from benchmark_items bi join benchmarks b on b.id=bi.benchmark_id")]
    bench_ids = {b["photo_id"] for b in bench}
    bench_by_id = {b["photo_id"]: b for b in bench}
    preds = [dict(r) for r in db.execute("select id,photo_id,provider,model,fields_json from predictions")]
    links = [dict(r) for r in db.execute("select * from grave_links")]
    reviews = db.execute("select count(*) from prediction_reviews").fetchone()[0]

    # --- index DB sources -----------------------------------------------------------------
    for s in sources:
        parts = s["path"].replace(BS, "/").split("/")
        s["folder"] = parts[-2]
        s["is_extra"] = "arabic gravestones extra" in [p.casefold() for p in parts]
        s["key_exact"] = norm_path(f'{parts[-2]}/{parts[-1]}')
        s["key_stem"] = norm_path(f'{parts[-2]}/{stem_of(parts[-1])}').replace(" ", "")
        s["cat"] = cat_key(parts[-1])
    by_exact = collections.defaultdict(list)
    by_stem = collections.defaultdict(list)
    by_cat_folder = collections.defaultdict(list)
    by_cat = collections.defaultdict(list)
    for s in sources:
        by_exact[s["key_exact"]].append(s)
        by_stem[s["key_stem"]].append(s)
        if s["cat"]:
            by_cat_folder[(norm_path(s["folder"]), s["cat"])].append(s)
            by_cat[s["cat"]].append(s)

    # --- match ----------------------------------------------------------------------------
    gt_dupes = collections.Counter(norm_path(r["image"]) for r in recs)
    for r in recs:
        parts = r["image"].replace(BS, "/").split("/")
        r["folder"] = parts[1] if len(parts) >= 3 else ""
        r["file"] = parts[-1]
        r["cat"] = cat_key(r["file"])
        r["gt_dupe_path"] = gt_dupes[norm_path(r["image"])] > 1
        gk = norm_path(f'{r["folder"]}/{r["file"]}')
        gstem = norm_path(f'{r["folder"]}/{stem_of(r["file"])}').replace(" ", "")
        cands, tier = [], "none"
        if gk in by_exact:
            cands, tier = by_exact[gk], "T1 exact folder+file name"
        elif gstem in by_stem:
            cands, tier = by_stem[gstem], "T2 folder+name, extension/whitespace differs"
        elif r["cat"] and (norm_path(r["folder"]), r["cat"]) in by_cat_folder:
            cands, tier = by_cat_folder[(norm_path(r["folder"]), r["cat"])], "T3 folder+catalogue number only"
        elif r["cat"] and r["cat"] in by_cat:
            cands, tier = by_cat[r["cat"]], "T4 catalogue number in OTHER folder"
        pids = sorted({c["photo_id"] for c in cands})
        r["tier"] = tier
        r["photo_ids"] = pids
        r["photo_id"] = pids[0] if len(pids) == 1 else None
        r["ambiguous"] = len(pids) > 1
        r["matched_sources"] = [c["path"] for c in cands]

    matched = [r for r in recs if r["photo_id"]]
    unmatched = [r for r in recs if not r["photo_id"]]

    # --- on-disk check for unmatched (existence only; nothing is opened) --------------------
    coll = None
    for s in sources:
        p = s["path"].replace(BS, "/")
        i = p.casefold().find("/arabic gravestones/arabic gravestones/")
        if i >= 0:
            coll = Path(p[: i + len("/arabic gravestones/arabic gravestones")])
            break
    disk_names = {}
    if coll and coll.exists():
        for f in coll.rglob("*"):
            if f.is_file():
                disk_names.setdefault(f.parent.name.casefold(), set()).add(nfc(f.name).casefold())
    for r in unmatched:
        r["on_disk"] = bool(coll) and nfc(r["file"]).casefold() in disk_names.get(nfc(r["folder"]).casefold(), set())
        r["cat_on_disk_other_name"] = []
        if r["cat"]:
            for fn in disk_names.get(nfc(r["folder"]).casefold(), set()):
                if cat_key(fn) == r["cat"]:
                    r["cat_on_disk_other_name"].append(fn)

    # --- group GT records per photo (duplicate source files / conflicting annotations) -----
    per_photo = collections.defaultdict(list)
    for r in matched:
        per_photo[r["photo_id"]].append(r)

    def fmap(r):
        d = collections.OrderedDict()
        for k, v in r["fields"]:
            d.setdefault(k, []).append(v)
        return d

    conflicts = []  # per photo with >1 GT record
    for pid, rs in per_photo.items():
        if len(rs) < 2:
            continue
        maps = [fmap(r) for r in rs]
        keys = sorted(set().union(*[m.keys() for m in maps]))
        diffs = []
        for k in keys:
            vals = [tuple(m.get(k, ["<absent>"])) for m in maps]
            if len(set(vals)) > 1:
                diffs.append({"field": k, "values": [list(v) for v in vals]})
        conflicts.append({"photo_id": pid, "records": [r["image"] for r in rs], "identical": not diffs, "diffs": diffs})

    # --- per-record internal checks ----------------------------------------------------------
    HEB_LET = {c: v for c, v in zip("אבגדהוזחטיכלמנסעפצקרשת", [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 200, 300, 400])}
    HEB_LET.update({"ך": 20, "ם": 40, "ן": 50, "ף": 80, "ץ": 90})

    def heb_num(s: str):
        s = re.sub(r"[\"'׳״\s]", "", s or "")
        if not s or any(c not in HEB_LET for c in s):
            return None
        return sum(HEB_LET[c] for c in s)

    def as_int(v):
        try:
            return int(str(v).strip())
        except Exception:
            return None

    flags_by_rec = {}
    all_flags = collections.defaultdict(list)

    def flag(r, code, msg):
        all_flags[code].append((r["image"], msg))
        flags_by_rec.setdefault(r["image"], []).append(code)

    NAMEISH = NAME_FIELDS
    for r in recs:
        m = fmap(r)
        g = {k: v[0] for k, v in m.items() if v and v[0] is not None}
        # duplicate keys inside a record
        for k, v in m.items():
            if len(v) > 1:
                flag(r, "duplicate_key", f"{k} appears {len(v)}x: {v}")
        # statements without value
        for k, v in r["fields"]:
            if v is None:
                flag(r, "statement_no_value", k)
            elif not v.strip():
                flag(r, "empty_value", k)
            else:
                if v != v.strip():
                    flag(r, "trailing_or_leading_space", f"{k}={v!r}")
                if "  " in v.strip():
                    flag(r, "double_space_inside", f"{k}={v!r}")
        # names
        for k in NAMEISH:
            if k in g and len(scripts_of(g[k])) > 1:
                flag(r, "multi_script_name", f"{k}={g[k]!r}")
            if k in g and re.search(r"[,;]", g[k]):
                flag(r, "name_is_list_or_transliteration", f"{k}={g[k]!r}")
        if "firstName" not in g and r["raw"] and "does not contain text" not in r["raw"]:
            flag(r, "no_first_name", "")
        if "lastName" not in g and "firstName" in g:
            flag(r, "no_last_name", "")
        if "fatherName" not in g and "firstName" in g:
            flag(r, "no_father_name", "")
        # numeric dates
        bd, bm, by = (as_int(g.get(k)) for k in ("birthDay", "birthMonth", "birthYear"))
        dd, dm, dy = (as_int(g.get(k)) for k in ("deathDay", "deathMonth", "deathYear"))
        for k in GREG_DATE + ["age"]:
            if k in g and as_int(g[k]) is None:
                flag(r, "non_numeric_date_field", f"{k}={g[k]!r}")
        for lbl, (d, mo, y) in (("birth", (bd, bm, by)), ("death", (dd, dm, dy))):
            if mo is not None and not 1 <= mo <= 12:
                flag(r, "invalid_month", f"{lbl}Month={mo}")
            if d is not None and not 1 <= d <= 31:
                flag(r, "invalid_day", f"{lbl}Day={d}")
            if d and mo and y and 1 <= mo <= 12 and d > calendar.monthrange(y, mo)[1]:
                flag(r, "impossible_date", f"{lbl} {d}/{mo}/{y}")
            if d and not mo:
                flag(r, "day_without_month", lbl)
            if mo and not y:
                flag(r, "month_without_year", lbl)
            if y is not None:
                if 1300 <= y <= 1500:
                    flag(r, "year_looks_hijri", f"{lbl}Year={y}")
                elif y < 1700 or y > 2026:
                    flag(r, "year_out_of_range", f"{lbl}Year={y}")
        if by and dy and dy < by:
            flag(r, "death_before_birth", f"{by}>{dy}")
        age = as_int(g.get("age"))
        if age is not None:
            if age > 115:
                flag(r, "implausible_age", str(age))
            if by and dy and abs((dy - by) - age) > 1:
                flag(r, "age_mismatch", f"age={age} but {dy}-{by}={dy - by}")
            if not by and "age" in g and dy:
                pass
        # Hebrew-calendar year vs Gregorian year
        for lbl, gy, hy in (("death", dy, g.get("jewishDeathYear")), ("birth", by, g.get("jewishBirthYear"))):
            if hy:
                hv = heb_num(hy)
                if hv is None:
                    flag(r, "hebrew_year_unparsed", f"{lbl}: {hy!r}")
                elif gy:
                    h_full = hv + 5000 if hv < 1000 else hv
                    if h_full - gy not in (3760, 3761):
                        flag(r, "hebrew_vs_gregorian_year", f"{lbl}: {hy} = {h_full} vs {gy} (diff {h_full - gy}, expected 3760/3761)")
                else:
                    flag(r, "hebrew_date_only_no_gregorian_info", f"{lbl}: {hy}")
        # full Hebrew date vs full Gregorian date (day-level; tolerance +-1 day because the Hebrew day starts at sunset)
        for lbl, pre, (gd, gm_, gy_) in (("death", "jewishDeath", (dd, dm, dy)), ("birth", "jewishBirth", (bd, bm, by))):
            hd, hm, hy = heb_num(g.get(pre + "Day", "")), g.get(pre + "Month"), heb_num(g.get(pre + "Year", ""))
            if not (hd and hm and hy):
                continue
            hmn = re.sub(r"[\"'׳״]", "", hm).strip()
            hmn = re.sub(r"\s+", " ", hmn)
            hyf = hy + 5000 if hy < 1000 else hy
            mnum = _H_MONTHS.get(hmn) or (_H_MONTHS.get(hmn[1:]) if hmn.startswith("ב") else None)
            if mnum is None:
                flag(r, "hebrew_month_unknown", f"{lbl}: {hm!r}")
                continue
            cands = [mnum] if mnum != 12 or not _h_leap(hyf) else [12, 13]
            conv = []
            for mm in cands:
                try:
                    conv.append(hebrew_to_gregorian(hyf, mm, hd))
                except Exception:
                    pass
            if not conv:
                flag(r, "hebrew_date_invalid", f"{lbl}: {hd} {hm} {hyf}")
                continue
            stats["hebrew_full_checked"] += 1
            if not (gd and gm_ and gy_):
                stats["hebrew_full_no_gregorian_day"] += 1
                continue
            try:
                gdate = _dt.date(gy_, gm_, gd)
            except ValueError:
                continue
            if any(abs((gdate - c).days) <= 1 for c in conv):
                stats["hebrew_vs_gregorian_ok"] += 1
                continue
            try:
                swapped = _dt.date(gy_, gd, gm_)
            except ValueError:
                swapped = None
            if swapped and any(abs((swapped - c).days) <= 1 for c in conv):
                flag(r, "hebrew_vs_gregorian_DAY_MONTH_SWAPPED",
                     f"{lbl}: Hebrew {g.get(pre + 'Day')} {hm} {g.get(pre + 'Year')} = {conv[0]} but GT Gregorian is "
                     f"day={gd} month={gm_} year={gy_}; swapping day/month agrees")
            else:
                flag(r, "hebrew_vs_gregorian_INCONSISTENT",
                     f"{lbl}: Hebrew {g.get(pre + 'Day')} {hm} {g.get(pre + 'Year')} = {', '.join(map(str, conv))} vs GT "
                     f"{gy_}-{gm_:02d}-{gd:02d}")
        if "jewishDeathYear" in g and "jewishDeathMonth" not in g:
            flag(r, "partial_hebrew_date", "death: year without month")
        if "jewishDeathMonth" in g and "jewishDeathYear" not in g:
            flag(r, "partial_hebrew_date", "death: month without year")
        if "jewishDeathDay" in g and "jewishDeathMonth" not in g:
            flag(r, "partial_hebrew_date", "death: day without month")
        # descriptive fields with stone-like text
        for k in ("paintingOrSculptures", "symbols", "location"):
            v = g.get(k, "")
            if "arabic" in scripts_of(v) and len(v.split()) >= 3:
                flag(r, "descriptive_field_holds_text", f"{k}={v[:80]!r}")
        if "location" in g and re.search(r"(נפטר|בן|בת|\bי\b|אדר|טבת)", g["location"]) and len(g["location"].split()) > 3:
            flag(r, "location_holds_other_info", f"location={g['location']!r}")
        # epitaph script mix
        if "epitaph" in g:
            sc = scripts_of(g["epitaph"])
            if len(sc) > 1:
                flag(r, "epitaph_mixes_scripts", "+".join(sorted(sc)))
            if re.search(r"(כתוב על האבן|This is|translation|תרגום)", g["epitaph"], re.I):
                flag(r, "epitaph_contains_translation_marker", g["epitaph"][:60])
        # Gregorian number sanity inside Hijri/Gregorian: death day/month present w/o year etc handled above

    # --- catalogue-label comparison (is GT independent of the catalogue label?) --------------
    label_cmp = collections.Counter()
    label_rows = []
    for r in recs:
        g = {k: v for k, v in r["fields"] if v is not None}
        lab = label_of(r["file"])
        if not lab:
            r["label_cmp"] = "no label in file name"
        elif "firstName" not in g and "lastName" not in g:
            r["label_cmp"] = "GT has no name"
        else:
            gt_name = norm_ar(f'{g.get("firstName", "")} {g.get("lastName", "")}')
            lab_n = norm_ar(lab)
            gt_t, lab_t = set(gt_name.split()), set(lab_n.split())
            if gt_t == lab_t and gt_t:
                r["label_cmp"] = "name == catalogue label"
            elif gt_t and gt_t <= lab_t:
                r["label_cmp"] = "GT name tokens subset of label"
            elif gt_t & lab_t:
                r["label_cmp"] = "partial overlap"
            else:
                r["label_cmp"] = "DIFFERENT from label"
        label_cmp[r["label_cmp"]] += 1

    # --- DB-side facts for matched photos --------------------------------------------------
    def ann_state(pid):
        a = ann.get(pid)
        if not a:
            return "no annotation row"
        has = any(a[k] for k in ("full_name", "birth_date", "death_date", "inscription", "grave_id", "notes")) or \
            a["language"] != "unset" or a["additional_dates"] not in ("", "[]") or any(
                a[k] != "unset" for k in ("full_name_state", "birth_date_state", "death_date_state",
                                          "inscription_state", "grave_id_state"))
        return f'{a["status"]}{"+content" if has else " (empty)"}'

    pred_by_photo = collections.defaultdict(list)
    for p in preds:
        pred_by_photo[p["photo_id"]].append(p)

    # grave groups (undecided suggestions count as the same grave)
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for l in links:
        if l["status"] in ("same", "suggested"):
            parent[find(l["photo_a"])] = find(l["photo_b"])
    groups = collections.defaultdict(set)
    for pid in list(parent):
        groups[find(pid)].add(pid)
    group_of = {pid: frozenset(g) for g in groups.values() for pid in g}

    # GT-derived candidate same-grave sets: records sharing catalogue number base in one folder ( _2 etc.)
    base_sets = collections.defaultdict(list)
    for r in matched:
        if r["cat"]:
            base_sets[(r["folder"], r["cat"][0])].append(r)
    gt_same_candidates = []
    for (folder, base), rs in base_sets.items():
        pids = sorted({r["photo_id"] for r in rs})
        if len(pids) > 1:
            gt_same_candidates.append({"folder": folder, "catalogue": base, "photo_ids": pids,
                                       "files": [r["file"] for r in rs]})

    # --- benchmark overlap -----------------------------------------------------------------
    bench_rows = []
    for pid in sorted(bench_ids):
        ph = photos[pid]
        rs = per_photo.get(pid, [])
        grp = sorted(group_of.get(pid, {pid}) - {pid})
        grp_gt = [x for x in grp if x in per_photo]
        bench_rows.append({
            "photo_id": pid, "file_name": ph["file_name"], "source_folder": ph["source_folder"],
            "cemetery": cem.get(ph["cemetery_id"]), "stratum": bench_by_id[pid]["stratum"],
            "multiple_calendars": bench_by_id[pid]["multiple_calendars"],
            "excluded_dev": pid in (60, 122, 281),
            "has_legacy_gt": bool(rs), "gt_records": [r["image"] for r in rs],
            "gt_fields": {k: v for r in rs[:1] for k, v in r["fields"]} if rs else {},
            "same_grave_group_other_photos": grp, "group_members_with_gt": grp_gt,
            "db_annotation": ann_state(pid), "predictions": [p["id"] for p in pred_by_photo.get(pid, [])],
        })

    # Photos that must be held out of training because of a benchmark photo (group rule + GT-derived
    # catalogue base sets). Stated as a proposal; nothing is written.
    holdout = set(bench_ids)
    for pid in bench_ids:
        holdout |= set(group_of.get(pid, {pid}))
    for c in gt_same_candidates:
        if set(c["photo_ids"]) & bench_ids:
            holdout |= set(c["photo_ids"])
    holdout_gt = sorted(p for p in holdout if p in per_photo)

    # --- photos without GT ------------------------------------------------------------------
    no_gt = [p for p in photos.values() if p["id"] not in per_photo]
    no_gt_by_cem = collections.Counter(cem.get(p["cemetery_id"], "?") for p in no_gt)
    gt_by_cem = collections.Counter(cem.get(photos[pid]["cemetery_id"], "?") for pid in per_photo)

    # folder vs assigned cemetery agreement
    cem_conflicts = []
    for r in matched:
        pc = cem.get(photos[r["photo_id"]]["cemetery_id"])
        if norm_path(pc or "") != norm_path(r["folder"]):
            cem_conflicts.append({"image": r["image"], "gt_folder": r["folder"], "photo_cemetery": pc,
                                  "photo_id": r["photo_id"]})

    # --- field availability ------------------------------------------------------------------
    avail = collections.Counter()
    for r in recs:
        for k in {k for k, _ in r["fields"]}:
            avail[k] += 1
    avail_matched = collections.Counter()
    for r in matched:
        for k in {k for k, _ in r["fields"]}:
            avail_matched[k] += 1
    # fields the DB schema wants that GT can never provide
    schema_gaps = [
        "language (arabic/hebrew/mixed) - no such field in the file",
        "calendar of each date (hijri/gregorian/hebrew) - no such field; Hebrew dates are separate jewish* fields, but "
        "Gregorian-looking numbers may be Hijri",
        "inscription transcription - only `epitaph` (65 records), mixed with translations",
        "per-field legibility state (legible / partially_legible / unreadable / not_present)",
        "grave_id (plot number is only free text in `location`)",
        "annotator, timestamp, verification (no provenance for who produced the file)",
    ]

    # --- prediction vs GT (informational only) -----------------------------------------------
    pred_vs_gt = []
    for p in preds:
        rs = per_photo.get(p["photo_id"], [])
        pred_vs_gt.append({"prediction_id": p["id"], "photo_id": p["photo_id"], "has_gt": bool(rs),
                           "gt": {k: v for r in rs[:1] for k, v in r["fields"]} if rs else None,
                           "prediction_fields": json.loads(p["fields_json"]) if p["fields_json"] else None})

    # --- GT-only sibling records (_2.._6 with no photo in the library) vs their primary --------
    rec_by_key = {(r["folder"], r["cat"]): r for r in recs if r["cat"]}
    siblings = []
    for r in unmatched:
        base = rec_by_key.get((r["folder"], (r["cat"][0], ""))) if r["cat"] else None
        row = {"gt_image": r["image"], "primary_image": base["image"] if base else None,
               "primary_photo_id": base["photo_id"] if base else None, "diffs": None}
        if base:
            a, b = fmap(r), fmap(base)
            diffs = []
            for k in sorted(set(a) | set(b)):
                va, vb = tuple(a.get(k, ["<absent>"])), tuple(b.get(k, ["<absent>"]))
                if va != vb:
                    diffs.append({"field": k, "sibling": list(va), "primary": list(vb)})
            row["diffs"] = diffs
        siblings.append(row)

    # extended on-disk search for GT-only file names (existence check only)
    search_roots = [Path.home() / "Downloads", Path("C:/TombstoneAI")]
    wanted = {nfc(r["file"]).casefold(): r["image"] for r in unmatched}
    found_elsewhere = {}
    import os
    for root in search_roots:
        if root.exists():
            for dp, dn, fns in os.walk(root, onerror=lambda e: None):
                dn[:] = [d for d in dn if d not in ("node_modules", ".git", ".venv")]
                for fn in fns:
                    if nfc(fn).casefold() in wanted:
                        found_elsewhere.setdefault(wanted[nfc(fn).casefold()], []).append(os.path.join(dp, fn))

    # --- per-cemetery field coverage + name-script statistics (descriptive; NOT a language call) --
    cov = collections.defaultdict(lambda: collections.Counter())
    for r in matched:
        c = cem.get(photos[r["photo_id"]]["cemetery_id"], "?")
        ks = {k for k, _ in r["fields"]}
        cov[c]["records"] += 1
        for k in ("firstName", "lastName", "fatherName", "motherName", "deathYear", "deathMonth", "deathDay",
                  "birthYear", "age", "epitaph", "jewishDeathYear", "location", "symbols"):
            if k in ks:
                cov[c][k] += 1
        if "does not contain text" in (r["raw"] or ""):
            cov[c]["does_not_contain_text"] += 1
        fn = next((v for k, v in r["fields"] if k == "firstName" and v), "")
        sc = scripts_of(fn)
        cov[c]["name_script:" + ("+".join(sorted(sc)) or "none")] += 1
    # names not derivable from the catalogue label (file name has no label but GT has a name)
    independent_names = [r["image"] for r in matched
                         if r["label_cmp"] == "GT has no name" or False]
    no_label_with_name = [r["image"] for r in recs
                          if not label_of(r["file"]) and any(k == "firstName" and v for k, v in r["fields"])]
    partial_label = [r["image"] for r in recs if r["label_cmp"] == "partial overlap"]
    does_not_contain = [{"image": r["image"], "photo_id": r["photo_id"]} for r in recs
                        if "does not contain text" in (r["raw"] or "")]

    # same person recorded on different photos (identical name + father + death date) - possible same grave
    pk = collections.defaultdict(set)
    for r in matched:
        g = {k: (v or "").strip() for k, v in r["fields"]}
        if g.get("firstName") and g.get("lastName") and (g.get("deathYear") or g.get("jewishDeathYear")):
            key = (norm_ar(g["firstName"]), norm_ar(g["lastName"]), norm_ar(g.get("fatherName", "")),
                   g.get("deathYear", ""), g.get("deathMonth", ""), g.get("deathDay", ""), g.get("jewishDeathYear", ""))
            pk[key].add(r["photo_id"])
    same_person = [{"key": list(k), "photo_ids": sorted(v)} for k, v in pk.items() if len(v) > 1]

    # ============================================================================================
    summary = {
        "gt_records": len(recs), "gt_with_groundtruth_line": sum(1 for r in recs if r["raw"] is not None),
        "gt_duplicate_paths": sum(1 for r in recs if r["gt_dupe_path"]),
        "matched": len(matched), "unmatched": len(unmatched), "ambiguous": sum(1 for r in recs if r["ambiguous"]),
        "tiers": dict(collections.Counter(r["tier"] for r in recs)),
        "distinct_photos_matched": len(per_photo), "db_photos": len(photos), "db_photos_without_gt": len(no_gt),
        "photos_with_multiple_gt_records": len(conflicts),
        "multi_record_identical": sum(1 for c in conflicts if c["identical"]),
        "multi_record_conflicting": sum(1 for c in conflicts if not c["identical"]),
        "db_annotation_states": dict(collections.Counter(ann_state(pid) for pid in per_photo)),
        "db_prediction_reviews": reviews, "label_vs_gt": dict(label_cmp),
        "benchmark_photos": len(bench_ids), "benchmark_with_gt": sum(1 for b in bench_rows if b["has_legacy_gt"]),
        "holdout_photos_total": len(holdout), "holdout_photos_with_gt": len(holdout_gt),
        "flag_counts": {k: len(v) for k, v in sorted(all_flags.items())}, "checks": dict(stats),
        "same_person_multi_photo": same_person,
        "records_with_any_flag": len(flags_by_rec),
    }

    data = {
        "summary": summary, "records": recs, "unmatched": unmatched, "conflicts": conflicts,
        "benchmark": bench_rows, "holdout_photo_ids": sorted(holdout), "holdout_with_gt": holdout_gt,
        "flags": {k: v for k, v in all_flags.items()}, "gt_same_candidates": gt_same_candidates,
        "cemetery_conflicts": cem_conflicts, "no_gt_by_cemetery": dict(no_gt_by_cem), "gt_by_cemetery": dict(gt_by_cem),
        "field_availability_all": dict(avail), "field_availability_matched": dict(avail_matched),
        "schema_gaps": schema_gaps, "pred_vs_gt": pred_vs_gt, "taxonomy": TAXONOMY,
        "siblings": siblings, "found_elsewhere": found_elsewhere,
        "coverage_by_cemetery": {k: dict(v) for k, v in cov.items()},
        "no_label_with_name": no_label_with_name, "partial_label": partial_label, "does_not_contain": does_not_contain,
    }
    (OUT / "legacy_gt_analysis.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    with (OUT / "gt_record_matches.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["gt_line", "gt_image", "gt_folder", "match_tier", "photo_id", "db_cemetery", "db_annotation",
                    "in_benchmark", "stratum", "ambiguous", "n_gt_for_photo", "label_vs_gt", "flags", "field_names"])
        for r in recs:
            pid = r["photo_id"]
            w.writerow([r["image_line"], r["image"], r["folder"], r["tier"], pid or "",
                        cem.get(photos[pid]["cemetery_id"], "") if pid else "", ann_state(pid) if pid else "",
                        "yes" if pid in bench_ids else "", bench_by_id[pid]["stratum"] if pid in bench_ids else "",
                        "yes" if r["ambiguous"] else "", len(per_photo[pid]) if pid else "", r["label_cmp"],
                        ";".join(sorted(set(flags_by_rec.get(r["image"], [])))), ";".join(k for k, _ in r["fields"])])
    with (OUT / "db_photos_without_gt.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["photo_id", "cemetery", "file_name", "in_benchmark"])
        for p in sorted(no_gt, key=lambda p: p["id"]):
            w.writerow([p["id"], cem.get(p["cemetery_id"], ""), p["file_name"], "yes" if p["id"] in bench_ids else ""])
    # --- lossless long table: every original field verbatim + provenance class --------------------
    def segments(text):
        out, cur, buf = [], None, []
        for tok in text.split():
            sc = scripts_of(tok)
            sc = next(iter(sc)) if len(sc) == 1 else ("mixed" if sc else None)
            if sc is None:
                buf.append(tok)
                continue
            if cur is None or sc == cur:
                cur = sc
                buf.append(tok)
            else:
                out.append((cur, " ".join(buf)))
                cur, buf = sc, [tok]
        if buf:
            out.append((cur or "none", " ".join(buf)))
        return out

    epitaphs = []
    with (OUT / "gt_fields_long.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["gt_line", "gt_image", "photo_id", "in_benchmark", "field_order", "field", "value_verbatim",
                    "scripts", "provenance_class", "note"])
        for r in recs:
            for n, (k, v) in enumerate(r["fields"], 1):
                if v is None:
                    cls, note = "STATEMENT (legacy flag, not a transcription)", "'does not contain text' is NOT the same as not_present"
                elif k in NAME_FIELDS:
                    cls = "NAME"
                    note = ""
                    if k in ("firstName", "lastName") and r["label_cmp"] == "name == catalogue label":
                        note = "identical to catalogue label in file name; independence from the label unproven"
                    if len(scripts_of(v)) > 1 or re.search(r"[,;،]", v):
                        cls, note = "NAME (multi-script transliteration list)", "same name in several scripts; one is not a transcription"
                    elif scripts_of(v) == {"hebrew"} and "arabic" in scripts_of(r["image"]):
                        note = (note + "; " if note else "") + "Hebrew-letter rendering of an Arabic file label"
                elif k in GREG_DATE or k == "age":
                    cls, note = "DATE/AGE (calendar not recorded)", ""
                elif k in HEB_DATE or k in DEATH_TEXT:
                    cls, note = "DATE (Hebrew calendar)", ""
                elif k == "epitaph":
                    sc = scripts_of(v)
                    if len(sc) > 1:
                        cls, note = "EPITAPH MIXED (stone text + translation)", "see epitaph_segments in legacy_gt_analysis.json"
                    else:
                        cls, note = "EPITAPH (single script; stone text candidate)", "unverified"
                elif k == "secondaryGrave":
                    cls, note = "STONE TEXT CANDIDATE (secondary memorial)", "unverified"
                elif k in ("location",):
                    cls, note = "PLOT / LOCATION", "register info or stone: unknown"
                elif k in ("symbols", "paintingOrSculptures"):
                    cls = "VISUAL DESCRIPTION"
                    note = "contains Arabic text (probably an inscription)" if (k == "paintingOrSculptures" and len(v.split()) >= 3 and "arabic" in scripts_of(v)) else ""
                else:
                    cls, note = "BIOGRAPHICAL / COMMENTARY (not on the stone)", ""
                w.writerow([r["gt_line"], r["image"], r["photo_id"] or "", "yes" if r["photo_id"] in bench_ids else "",
                            n, k, "" if v is None else v, "+".join(sorted(scripts_of(v or ""))), cls, note])
                if k == "epitaph":
                    epitaphs.append({"image": r["image"], "photo_id": r["photo_id"],
                                     "scripts": sorted(scripts_of(v)), "segments": [{"script": a, "text": b} for a, b in segments(v)]})
    data["epitaph_segments"] = epitaphs
    (OUT / "legacy_gt_analysis.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    sys.exit(main())
