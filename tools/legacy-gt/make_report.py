"""Builds reports/legacy-gt/MATCHING_REPORT.md from legacy_gt_analysis.json (written by analyze.py).
Read-only with respect to the database and the photographs."""
from __future__ import annotations

import collections
import json
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "reports" / "legacy-gt"
d = json.loads((OUT / "legacy_gt_analysis.json").read_text(encoding="utf-8"))
S = d["summary"]
recs = d["records"]
matched = [r for r in recs if r["photo_id"]]

db = sqlite3.connect(f"file:{(ROOT / 'data' / 'tombstone_studio.db').as_posix()}?mode=ro", uri=True)
cem_of = {pid: name for pid, name in db.execute(
    "select p.id, c.name from photos p left join cemeteries c on c.id=p.cemetery_id")}
db_by_cem = collections.Counter(cem_of.values())
bench = {b["photo_id"]: b for b in d["benchmark"]}


def md_table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(x).replace("|", "\\|").replace("\n", " ") for x in r) + " |")
    return "\n".join(out)


def short(s, n=70):
    s = s.replace("\n", " ")
    return s if len(s) <= n else s[: n - 1] + "…"


# ---- per-cemetery table ----------------------------------------------------------------------
rec_cem = collections.Counter()
rec_unm = collections.Counter()
photo_cov = collections.defaultdict(set)
for r in recs:
    rec_cem[r["folder"]] += 1
    if r["photo_id"]:
        photo_cov[cem_of[r["photo_id"]]].add(r["photo_id"])
    else:
        rec_unm[r["folder"]] += 1
cem_names = sorted(set(db_by_cem) | set(rec_cem))
cem_rows = []
for c in cem_names:
    cem_rows.append([c, db_by_cem.get(c, 0), len(photo_cov.get(c, ())), rec_cem.get(c, 0), rec_unm.get(c, 0),
                     db_by_cem.get(c, 0) - len(photo_cov.get(c, ()))])
cem_rows.append(["**Total**", sum(db_by_cem.values()), S["distinct_photos_matched"], S["gt_records"],
                 S["unmatched"], S["db_photos_without_gt"]])

# ---- field availability per photo (union of its records) ---------------------------------------
union = collections.defaultdict(set)
for r in matched:
    union[r["photo_id"]] |= {k for k, _ in r["fields"]}
avail_photo = collections.Counter(k for ks in union.values() for k in ks)
no_death_year = sum(1 for ks in union.values() if 'deathYear' not in ks and 'jewishDeathYear' not in ks)
tax = d["taxonomy"]
FIELD_ORDER = ["firstName", "lastName", "fatherName", "motherName", "maidenName", "nickname", "birthDay", "birthMonth",
               "birthYear", "deathDay", "deathMonth", "deathYear", "age", "jewishBirthDay", "jewishBirthMonth",
               "jewishBirthYear", "jewishDeathDay", "jewishDeathMonth", "jewishDeathYear", "deathTextDay",
               "deathTextMonth", "deathTextYear", "epitaph", "secondaryGrave", "location", "locationBirth",
               "placeOfDeath", "deathCircumstances", "profession", "personalMemories", "paintingOrSculptures",
               "symbols", "immigrationYear", "immigrationMonth", "immigrationDay", "does not contain text"]
field_rows = []
for k in FIELD_ORDER:
    field_rows.append([f"`{k}`", d["field_availability_all"].get(k, 0), avail_photo.get(k, 0),
                       tax.get(k, "legacy flag: stone has no text (NOT `not_present`)")])

# ---- flags -------------------------------------------------------------------------------------
FL = d["flags"]


def flag_examples(code, n=4):
    return "; ".join(f"{x[0].split('/', 1)[-1][:34]} → {short(x[1], 60)}" for x in FL.get(code, [])[:n])


FLAG_MEANING = {
    "hebrew_vs_gregorian_DAY_MONTH_SWAPPED": ("CONTRADICTION", "Hebrew date converts to a Gregorian date that matches only if day and month are swapped"),
    "hebrew_vs_gregorian_INCONSISTENT": ("CONTRADICTION", "Hebrew date and Gregorian date denote different days"),
    "age_mismatch": ("CONTRADICTION", "stated age differs from death year minus birth year by more than 1"),
    "day_without_month": ("MISSING", "birth day present, birth month and year absent"),
    "month_without_year": ("MISSING", "month present but no year"),
    "no_first_name": ("MISSING", "no firstName (stone without text, or name not recorded)"),
    "no_last_name": ("MISSING", "no lastName"),
    "no_father_name": ("MISSING", "has firstName but no fatherName (often legitimately absent on the stone)"),
    "statement_no_value": ("LEGACY STATEMENT", "`does not contain text` (no key/value)"),
    "hebrew_month_unknown": ("PARSE", "Hebrew month spelling not in the lookup (resolved variants: מרחשון, בשבט)"),
    "multi_script_name": ("TRANSLATION", "name field contains more than one script"),
    "name_is_list_or_transliteration": ("TRANSLATION", "name field is a comma-separated list of the same name in several scripts"),
    "epitaph_mixes_scripts": ("TRANSLATION", "epitaph holds stone text plus translations in other scripts"),
    "epitaph_contains_translation_marker": ("TRANSLATION", "epitaph contains 'written on the stone' / 'This is the …'"),
    "descriptive_field_holds_text": ("MISPLACED", "Arabic sentence stored in a descriptive field (looks like inscription text)"),
    "location_holds_other_info": ("MISPLACED", "plot field also holds death details"),
    "hebrew_date_only_no_gregorian_info": ("INFO", "Hebrew-calendar year with no Gregorian counterpart in the record (normal for Sheikh Badr; cannot be cross-checked)"),
    "trailing_or_leading_space": ("FORMAT", "value has leading/trailing space (kept verbatim; normalise only for comparison)"),
    "double_space_inside": ("FORMAT", "value has a double space"),
    "duplicate_key": ("FORMAT", "key repeated inside one record"),
}
flag_rows = [[k, FLAG_MEANING.get(k, ("", ""))[0], len(v), FLAG_MEANING.get(k, ("", ""))[1]]
             for k, v in sorted(FL.items(), key=lambda kv: (FLAG_MEANING.get(kv[0], ("Z",))[0], kv[0]))]

# ---- benchmark table ----------------------------------------------------------------------------
bm_rows = []
for b in d["benchmark"]:
    gt = b["gt_fields"]
    keyf = [f"{k}={short(str(v), 18)}" for k, v in (gt.items() if isinstance(gt, dict) else []) if k in
            ("firstName", "lastName", "deathYear", "jewishDeathYear", "epitaph")]
    bm_rows.append([b["photo_id"], b["stratum"] + (" +cal" if b["multiple_calendars"] else ""), b["cemetery"],
                    short(b["file_name"], 28), "YES" if b["has_legacy_gt"] else "no",
                    len(b["gt_records"]) if b["has_legacy_gt"] else 0, b["db_annotation"],
                    ", ".join(keyf) if b["has_legacy_gt"] else "—"])

# ---- conflicts -----------------------------------------------------------------------------------
conf_blocks = []
for c in d["conflicts"]:
    rows = [[x["field"], " / ".join(short(v, 40) for v in x["values"][0]), " / ".join(short(v, 40) for v in x["values"][1])]
            for x in c["diffs"]]
    conf_blocks.append(f"**Photo {c['photo_id']}** ({cem_of[c['photo_id']]}): `{c['records'][0].split('/')[-1]}` vs "
                       f"`{c['records'][1].split('/')[-1]}`\n\n" + md_table(["field", "record A", "record B"], rows))

unm_rows = [[r["image_line"], r["image"].replace("arabic gravestones", "AG", 1)[:80], r["tier"] if r["tier"] != "none" else "no match",
             "yes" if r["on_disk"] else "no", (r["photo_id"] or "")] for r in recs if not r["photo_id"]]
sib = d["siblings"]
sib_rows = [[s["gt_image"].split("/", 1)[1][:60], s["primary_photo_id"],
             "identical" if s["diffs"] == [] else ("no primary" if s["diffs"] is None else f"{len(s['diffs'])} diffs")] for s in sib]
primary_to_bench = [s for s in sib if s["primary_photo_id"] in bench]

nm = collections.Counter(r["label_cmp"] for r in recs)
labelled_named = nm["name == catalogue label"] + nm["partial overlap"]

# epitaph structure
ep = d["epitaph_segments"]
ep_types = collections.Counter(tuple(e["scripts"]) for e in ep)

cat_counts = collections.Counter()
import csv  # noqa: E402
with (OUT / "gt_fields_long.csv").open(encoding="utf-8-sig") as fh:
    for row in csv.DictReader(fh):
        cat_counts[row["provenance_class"]] += 1
cls_rows = [[k, v] for k, v in cat_counts.most_common()]

mix_rows = []
for e in ep:
    if len(e["scripts"]) > 1:
        segs = " ‖ ".join(f"[{s['script']}] {short(s['text'], 30)}" for s in e["segments"])
        mix_rows.append([e["image"].split("/", 1)[1][:42], e["photo_id"] or "GT-only", segs])

dnct = d["does_not_contain"]

holdout = d["holdout_photo_ids"]
now = "2026-11-28"

report = f"""# Legacy ground truth: matching report

Generated {now} by `tools/legacy-gt/analyze.py` + `make_report.py`. **Read-only analysis.** The database was opened with
`mode=ro`, no photograph was opened, nothing was written to `data/`. Source: `arabic gravestones ground truth.txt`
(UTF-8 with BOM, 782 lines, 137,015 bytes).

## 1. Headline

| | |
|---|---|
| Records in the file | **{S['gt_records']}** (every record has an `image:` line and a `groundtruth:` line; 0 duplicate paths) |
| Matched to a library photo | **{S['matched']}** records, all by exact folder + file name (tier 1) → **{S['distinct_photos_matched']} distinct photos** |
| Unmatched records | **{S['unmatched']}**: all are `_2`…`_6` sibling files that do not exist in our library or on disk |
| Library photos with a legacy record | **{S['distinct_photos_matched']} of {S['db_photos']}**: every one of the 368 non-Nazareth photos |
| Library photos with **no** legacy record | **{S['db_photos_without_gt']}**: exactly the 118 Nazareth English Hospital photos (the file has no Nazareth folder) |
| Total fields in the file | {sum(len(r['fields']) for r in recs)} (all preserved verbatim in `gt_fields_long.csv`) |
| Photos with two legacy records (duplicate source files) | {S['photos_with_multiple_gt_records']}: all three have **conflicting** values (section 4) |
| Existing human annotations that could conflict | **0**. All 486 `annotations` rows are `pending` and empty; 0 `prediction_reviews`; 0 verified |
| Benchmark photos with legacy ground truth | **{S['benchmark_with_gt']} of 20** (the 6 Nazareth ones have none) |
| Records with ≥1 quality flag | {S['records_with_any_flag']} of {S['gt_records']} (most are cosmetic whitespace) |

### Six findings that matter for the research

1. **The file is a catalogue-derived metadata set, not a transcription set.** In {nm['name == catalogue label']} of the
   {labelled_named + 0} records whose file name carries a label, `firstName` + `lastName` are identical (after Arabic
   normalisation) to the catalogue label; 1 more overlaps partially. Our own rules say catalogue labels are *not* transcriptions,
   so these names cannot be assumed to have been read from the stone. The only record whose file name has no label but which
   has a name is `Uzair Rumana Rumat A-Heib/17009.jpg`, and its name (عزام) is in Arabic script and matches the Arabic text in
   its epitaph, which makes it the single clearly label-independent name in the file.
2. **Almost all names are Hebrew-letter renderings of Arabic names.** Daburiya 44/44, Beit Jann 54/54, Kfar Manda 37/37,
   Horfeish 17/17, Shfaram + Shfaram Muslim 24/25 (one record has no name) have names in Hebrew script. Only Maghar Mosque ({d['coverage_by_cemetery']['Maghar Mosque'].get('name_script:arabic', 0)}/19) has Arabic-script names, plus two single records (British Haifa, Uzair `17009`).
   **For Arabic OCR/VLM fine-tuning, this file provides almost no Arabic-script text.** It provides names, dates and facts.
3. **There is no `inscription` field.** The nearest is `epitaph` (65 records, 52 distinct values), 14 of which mix stone text
   with Hebrew and English translations in one string. Nothing in the file gives the full text of any stone line by line.
4. **No language, no calendar flag, no legibility state.** 1,376 numeric date/age fields carry no calendar. Year values such as
   1387 would be Hijri; none occurs in this file, but the schema cannot say so.
5. **Contradictions exist, including in one benchmark photo** (439: day and month swapped, section 7).
6. **Benchmark leakage is controllable**: 14 benchmark photos have legacy records. None of them has a GT-only sibling record or
   a duplicate source file, and all five same-grave links touching benchmark photos are decided `different`. A concrete rule set is
   in section 9.

## 2. Method

Matching tiers, applied in order; a record takes the first tier that yields exactly one photo:

| Tier | Rule | Records |
|---|---|---|
| T1 | normalised (NFC, case/whitespace-folded) cemetery folder + file name equals a `photo_sources.path` tail (all 496 source rows, so byte-identical duplicate copies and the `arabic gravestones extra` folder count) | {S['tiers'].get('T1 exact folder+file name', 0)} |
| T2 | same folder + stem, extension or whitespace differs | 0 |
| T3 | same folder + catalogue number only | 0 |
| T4 | catalogue number in another folder | 0 |
| none | no candidate | {S['unmatched']} |

No ambiguous match ({S['ambiguous']}). The GT folder equals the photo's assigned cemetery for all {S['matched']} matched records
(0 cemetery conflicts). The 118 `C:\\TombstoneAI\\photos final\\IMG_*.HEIC` photos cannot match by name: they sit in a folder the
file never mentions, and the file has no hashes. They stay unmatched on purpose. We do not infer a match from image content.

## 3. Match result per cemetery

{md_table(['Cemetery', 'Library photos', 'Photos with legacy record', 'GT records', 'GT unmatched', 'Photos without record'], cem_rows)}

(The Old Tiberias folder holds 36 GT records for 28 library photos because 8 records are `_2` siblings. See section 4.)

### Unmatched records ({S['unmatched']})

{md_table(['GT line', 'Path (AG = arabic gravestones)', 'Result', 'On disk in collection', 'Photo id'], unm_rows)}

Searched by exact name in `%USERPROFILE%\\Downloads` and `C:\\TombstoneAI`: **{len(d['found_elsewhere'])} found**. These photographs
were never in our collection copy. The 5 British Haifa `19200_2…_6` records live under `arabic gravestones extra/`; our collection holds only `19200` and `19223` for that cemetery.

## 4. Duplicate source files and conflicting records

### 4a. Three photos have two legacy records (byte-identical files under different catalogue names)

These are the three duplicate pairs already listed in CLAUDE.md. Each pair is a real conflict at record level:

{(chr(10)*2).join(conf_blocks)}

Reading of the conflicts (nothing is resolved or merged):
- **Beit Jann 16404/16419 (photo 126):** same person, spelling variant וסים/ואסים; each record holds facts the other lacks
  (`deathCircumstances` vs `locationBirth` + `paintingOrSculptures`). Complementary, not contradictory, apart from the spelling.
- **Kfar Manda 16869/16870 (photo 248):** two *different persons* (גאזי and חאלד; 16870's father is גאזי) are catalogued on one
  image. Either the stone names both, or one catalogue entry is wrong. Cannot be decided from the file.
- **Uzair 16989/17009 (photo 469, a benchmark photo):** Hebrew-letter record vs Arabic-script record of one person. The two agree
  on the dates (epitaph ٢٠٠٩/٧/٨ ↔ death 8/7/2009; birth ٦/٦/١٩٨٥ ↔ 6/6/1985) and the father (احمد ↔ אחמד).

### 4b. GT-only sibling records ({len(sib)})

{md_table(['GT record', 'Primary photo in library', 'vs primary record'], sib_rows)}

All {sum(1 for s in sib if s['diffs'] == [])} siblings carry values **identical** to their primary record. They add no information and
no conflict, but they show that these graves were photographed more than once. Siblings whose primary is a benchmark photo:
**{len(primary_to_bench)}**.

### 4c. Conflicts with our own data

- Human annotations: none exist, so nothing can conflict. CLAUDE.md says the original 118 annotations were "preserved". There
  was no annotation content in them to preserve (`status=pending`, all text and state fields empty).
- AI predictions (4, photos 60, 281, 122 ×2; informational only, all three photos are excluded from the benchmark): for
  **photo 281** (Maghar `13348`) the legacy record says death 16/12/1991, father محمد علي; the Qwen prediction read
  ١٧-١٢-١٩٩٦ plus 1956/1996. They disagree and **neither is verified**. For photo 122 (Degania A `14939`) the legacy record has the
  Hebrew date, parents and an epitaph that the model missed; 1939/2019 agree. Photo 60 has no legacy record.

## 5. Which fields are available

Count of records and of distinct photos (union over duplicate records) that have each field:

{md_table(['Field', 'Records (391)', 'Photos (368)', 'What kind of statement'], field_rows)}

### Missing relative to what the annotation schema needs

{chr(10).join('- ' + g for g in d['schema_gaps'])}

Records missing core fields (matched photos): no `fatherName` {len(FL.get('no_father_name', []))}, no `firstName` {len(FL.get('no_first_name', []))},
no `lastName` {len(FL.get('no_last_name', []))}. Death year is present for {avail_photo['deathYear']} photos and Hebrew death year for
{avail_photo['jewishDeathYear']}. {no_death_year} photos have neither a Gregorian nor a Hebrew death year (mostly the Old Tiberias stones without text).

**{len(dnct)} records say `does not contain text`** (16 Old Tiberias photos + the sibling `14809_2`). This is a legacy statement, not
a `not_present` state per field. It must not be translated into `inscription_state=not_present` automatically; a human decides.

## 6. Inscription text vs translation vs biography

The file has no markers for provenance, so classes below are **assigned by field type and script, as a labelling aid, not as a
finding about the stone**. Every one of the 3,531 fields is exported verbatim with its class in `gt_fields_long.csv`.

{md_table(['Class', 'Fields'], cls_rows)}

Rules applied:
- **Stone text candidates:** `epitaph` (single script), `secondaryGrave`. Unverified, but the only places where the stone's wording
  could be stored. The script of an epitaph is not proof of the stone's language: e.g. 123's Hebrew-letter epitaph is Arabic dialect, and some Hebrew-only epitaphs are commentary.
- **Translations / transliterations:** the second and later script segments of a mixed epitaph (Old Tiberias: Arabic stone text, then
  a Hebrew translation, then an English translation); names given as `Latin,Arabic,Hebrew` lists; every Hebrew-letter rendering of
  an Arabic name (assuming the stone carries the name in Arabic script; to be confirmed stone by stone).
- **Biographical / commentary (never on the stone):** `personalMemories`, `deathCircumstances`, `placeOfDeath`, `locationBirth`,
  `profession`, `nickname`, `immigration*`. Examples: "לא נמצאו בגוגל" ("not found on Google"), "היה מורה למופת…" (a memory of a teacher).
  Two epitaph-like Hebrew lines, "לקרוא את סורת אל-פאתחה על נשמתו" ("read Surat al-Fatiha for his soul"), are an instruction, and
  appear as `epitaph` in 17024/17026 but as `personalMemories` in 16989.
- **Visual description:** `symbols`, `paintingOrSculptures` (e.g. "פסל צבא ההגנה לישראל"). Exception: in the two Tiberias
  records for `14816`, `paintingOrSculptures` holds an Arabic sentence (تفحده الله في برِهِ ورضوانهِ) that is probably inscription text filed in the wrong field.
- **Plot/location:** `location` (mostly "חלקה …"). One record mixes a plot with an age and a month ("חלקה כ"ה נפטר בגיל ל' י אדר ב'").

Epitaph structure: {', '.join(f"{'+'.join(k)}: {v}" for k, v in ep_types.most_common())}.

Epitaphs mixing scripts ({len(mix_rows)}), segmented by script run:

{md_table(['Record', 'Photo', 'Segments (script-run) '], mix_rows)}

Segment 1 is presumed to be the stone's own text only because `כתוב על האבן` ("written on the stone") or the script of the stone
says so. For 17024/17026/16947 the Hebrew segments are *commentary*, not translations. This split is a heuristic and needs human confirmation per record.

## 7. Contradictions and data-quality flags

{md_table(['Check', 'Class', 'Records', 'Meaning'], flag_rows)}

Hebrew ↔ Gregorian cross-check: {d['summary']['checks'].get('hebrew_full_checked', 0)} complete Hebrew dates were converted with an
independently self-tested calendar routine (Rosh Hashana 5785/5760, 20 Nisan 5710, Purim 5784 all correct).
{d['summary']['checks'].get('hebrew_vs_gregorian_ok', 0)} agree with the recorded Gregorian date (±1 day), {d['summary']['checks'].get('hebrew_full_no_gregorian_day', 0)} have no Gregorian day to compare, 2 disagree:

- **Photo 439 (benchmark, Sheikh Badr `16346`)**: Hebrew death date כ ניסן תשי = **7 April 1950**, matching the stone as recorded in
  CLAUDE.md (7.4.1950). The record says `deathDay 4, deathMonth 7`, i.e. **day and month swapped**. Importing this verbatim would
  introduce a wrong date.
- **Sheikh Badr `16316`**: Hebrew כח טבת תשיא = 6 Jan 1951, recorded Gregorian 17/12/1950. Different days (17 Dec 1950 would be 8 Tevet 5711).
  Either the Hebrew or the Gregorian value is wrong, or the stone shows something else.
- `age_mismatch` (5): {flag_examples('age_mismatch', 5)}.
- Three Hebrew month spellings (`מרחשון`, `בשבט` ×2) were not in the first lookup; they were added, so no record is left unchecked for that reason.

## 8. The names equal the catalogue labels

{md_table(['File-name label vs GT name', 'Records'], [[k, v] for k, v in nm.items()])}

Because names equal the label in 366 of 367 comparable records, **importing legacy names as annotation values would be equivalent
to pre-filling annotations from file names**, which CLAUDE.md forbids. They are usable as a *hint for a human reviewer* only if the
research lead decides the file's authors read them from the stones (the file does not say who produced it, when, or how). The one partial overlap:
`Kfar Manda/16893 - דר מוחמד חוש` (the label includes a title, "Dr").

## 9. Benchmark overlap and leakage prevention

{md_table(['Photo', 'Stratum', 'Cemetery', 'File', 'Legacy GT', 'GT recs', 'DB annotation', 'Key legacy values'], bm_rows)}

- **{S['benchmark_with_gt']} of 20 benchmark photos have legacy records**: 123, 137, 171, 197, 209, 233, 270, 289, 293, 356, 439, 446, 467, 469.
  The 6 Nazareth HEIC photos (24, 39, 73, 109, 116, 117) have none.
- The three mixed-stratum photos 137, 171, 233 carry names only in Hebrew letters (no epitaph); 123 and 356 have long
  Hebrew-script epitaphs (123's is Arabic dialect written in Hebrew letters, i.e. a transliteration). Photo 469 is the only benchmark photo with an Arabic-script transcription (via its duplicate 17009).
- Same-grave links touching benchmark photos: 39↔60, 171↔172, 233↔241, 244↔270, 265↔270, all **decided `different`**
  by the annotator. Same-grave groups therefore add nothing: the held-out set stays {len(holdout)} photos ({', '.join(map(str, holdout))}).
- No GT-only sibling and no duplicate-source record attaches to a benchmark photo, except that 469 has *two* records (16989, 17009); both must be treated as test.
- No person occurs on two different photos (identical name + father + death date; checked for records that have first name, last name and a death year), so the file reveals no hidden second photo of a benchmark grave. Photos without such data could not be checked.

**Leakage rules to adopt before any import** (none are implemented yet):

1. Legacy records live in their own table (proposed `legacy_annotations`, with origin = file name + line + SHA-256 of the file,
   status `legacy_unreviewed`). They are never written to `annotations`, `predictions` or `benchmark_references`, and never exported by the existing exporters.
2. `split` of every legacy record is **derived from its photo**: all records attached to the 20 benchmark photos (including the second record of photo 469) and
   all photos of their grave groups are `test`. No flag can switch that off; the training export keeps `split=train` as default.
3. Legacy values of benchmark photos must not appear in the blind benchmark ZIP, in the benchmark annotation UI, in prompts or few-shot examples,
   or in prompt/model selection. Benchmark references come only from independent annotators.
4. A guard test runs at export time: it fails if any training row, or any photo whose SHA-256, duplicate source or catalogue-number sibling equals a benchmark photo, appears in a train set. Records without
   a library photo (the 20 siblings) inherit the split of their primary photo if a photo is ever imported.
5. The research lead should decide whether legacy values are shown to annotators at all (bias risk, section 8). Default proposal: hidden until the annotator has entered their own value.

## 10. Proposed next step (not executed)

A migration v5 would add `legacy_annotations(id, photo_id NULL, gt_image_path, gt_line, raw_text, fields_json, origin_sha256, import_batch, split_hint)`
and `legacy_import_batches`, plus the matching result as `match_tier`. The file's raw line would be stored unchanged. It requires a
pre-migration database backup, a migration test using `tests/legacy_schema_v1.py`, and your approval. Nothing has been changed in the database.

## 11. Questions for the research lead

1. Who produced this file, from what (the stones or the catalogue labels), and when? Without that, none of it can be treated as more than metadata.
2. Should legacy names ever be shown in the Annotate UI, or only used afterwards to flag disagreement with human values?
3. Photo 439: confirm the stone date (7 April 1950 per the Hebrew date) so the swapped day/month is not propagated.
4. Kfar Manda 16869/16870: one stone with two persons, or a catalogue error?
5. Are the 20 GT-only sibling photographs available? If they are imported later they must inherit their primary's split.

## 12. Files

All in `reports/legacy-gt/`: `MATCHING_REPORT.md` (this file), `gt_record_matches.csv` (one row per GT record), `gt_fields_long.csv` (every field verbatim + class),
`db_photos_without_gt.csv` (118), `legacy_gt_analysis.json` (everything). Reproduce with `backend\\.venv\\Scripts\\python.exe -I -X utf8 tools\\legacy-gt\\analyze.py` then `make_report.py`.
"""
(OUT / "MATCHING_REPORT.md").write_text(report, encoding="utf-8")
print("report written", len(report))
