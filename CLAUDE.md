# CLAUDE.md: Tombstone Studio

**Tombstone Studio** (renamed from "TombstoneAI Studio" on 2026-11-29; the folder `C:\TombstoneAI-Studio` and all paths
keep the old name) is a multi-user app for building a **verified ground-truth dataset of tombstone inscriptions**
(primary: Arabic; also Hebrew and mixed) for later fine-tuning of an open-weight vision-language model. It is an
academic research project. It runs locally today; remote hosting is planned in `docs/DEPLOYMENT.md` but is not deployed.

Stack: FastAPI + SQLite + Pillow/pillow-heif + OpenCV (`backend/`), React 19 + TypeScript + Vite + Tailwind 4
(`frontend/`), local VLM = Qwen3.5-4B Q4_K_M via llama.cpp `llama-server` (CPU). See `README.md` for architecture,
roles and the export format (v1.5, with `split`, `ai_assisted_fields`, `legacy_assisted_fields` and `verified_by`).
DB schema v7.

## Commands (PowerShell, from repo root)

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1   # venv + pip + npm install + build
powershell -ExecutionPolicy Bypass -File scripts\start.ps1   # http://127.0.0.1:8765 (serves built UI)
powershell -ExecutionPolicy Bypass -File scripts\dev.ps1     # API :8765 with reload + Vite :5173
powershell -ExecutionPolicy Bypass -File scripts\test.ps1    # pytest + tsc + vitest (must all pass)
powershell -ExecutionPolicy Bypass -File scripts\install-qwen.ps1  # pinned model + engine, SHA-256 verified (-VerifyOnly)
powershell -ExecutionPolicy Bypass -File scripts\build-qari.ps1    # PLAN ONLY; -Execute downloads ≈9.2 GB (ask first!)
powershell -ExecutionPolicy Bypass -File scripts\manage.ps1 list-users   # also create-user/reset-password/disable/backup
powershell -ExecutionPolicy Bypass -File scripts\restore-db.ps1 -Backup <file>   # server must be stopped
```

Rebuild the UI (`cd frontend; npm run build`) after frontend changes, because `start.ps1` serves `frontend/dist`.
To experiment without touching real data, run a second instance with `TOMBSTONE_DATA_DIR` pointing at a scratch
folder and `TOMBSTONE_WARM_CACHE=0` (e.g. on port 8766). It bootstraps its own `admin` account, and the one-time
password lands in `<scratch>/initial-admin-password.txt`.

Every API call needs a signed-in session. For `curl` against the real app, sign in with
`POST /api/auth/login` (keep the cookie jar) and send `X-CSRF-Token` from the response on POST/PUT/PATCH/DELETE. Use a
scratch instance with its own admin; never use or reset the research lead's account.

## Non-negotiable data rules

- **Never modify, move, rename or delete original photographs.** Open them read-only. Derived images go to
  `data/cache/` only. `POST /api/photos/integrity` re-hashes every original.
- **Never fabricate inscriptions, names or dates.** Fields marked `unreadable` / `not_present` must stay empty
  (the server enforces this). Catalogue labels in file names (e.g. `17026 - ג'סאן קנפאני.jpg`) are source metadata,
  **not** transcriptions. Never pre-fill annotations from them.
- **AI predictions are never ground truth.** They live in the `predictions` table. Exports read only `verified` rows
  of `annotations`. Never mark anything verified automatically. Exports list `ai_assisted_fields`. There are exactly
  two ways an AI value reaches `annotations`: (1) an explicit human decision on one value (`POST
  /api/predictions/{id}/review`, API only since 2026-12-01: the Annotate page no longer has an AI panel), audited in
  `prediction_reviews`; (2) the **administrator-started bulk AI transcription** (see the section below), which the
  research lead authorised explicitly on 2026-12-01. It writes only *drafts*: `in_progress`, never `verified`, only
  into completely empty annotations, with an append-only `ai_drafts` provenance row. Do not add a third path, do not
  widen (2) to non-empty, assigned, protected or verified annotations, and never start a job without being asked.
- **Inscription language is set manually** (`arabic` / `hebrew` / `mixed` / `unknown`) and is required for
  verification. Do not auto-classify it. The one exception is the bulk AI draft above, which proposes a language
  together with the other fields; a person still checks it before verifying.
- **The model never sees file names** (they carry catalogue labels). Only pixels are sent.
- **Do not automatically remove visual (near-)duplicates**, different-angle photos or iPhone edited copies. Only
  byte-identical files (same SHA-256) are deduplicated, and every location is still recorded in `photo_sources`.
- **Preserve existing annotations.** Schema changes go through versioned migrations in `backend/app/db.py`, which back
  up the database to `data/backups/` first. Add a migration test using `tests/legacy_schema_v1.py`.
- No paid services, no fine-tuning, and no further model downloads unless explicitly requested. Never enable billing
  for the Gemini key. External AI calls exist only in bulk AI transcription (Gemini via the official `google-genai`
  SDK, free tier), only when an **administrator** starts a job with the consent box ticked. Inventory scans must stay
  offline (there is a test that blocks sockets during a scan).
- **Never start a bulk transcription, send any photograph to Gemini or run the local model over the library without
  explicit instruction from the research lead**, not even as a "test". Tests use a mocked client only. Benchmark runs
  process only the frozen benchmark's photos and can never use Gemini (it is not in the provider registry).
- **The Gemini API key is secret.** Never print, log, echo, commit, copy or send it anywhere but to Google from
  `predictions/gemini.py`. It is found, in this order, in environment variables (`TOMBSTONE_GEMINI_API_KEY`,
  `GEMINI_API_KEY`, `GOOGLE_API_KEY`), in `data/secrets/gemini_api_key.txt` (written by the admin page, write-only) and
  in `.env` files (`<project>/.env`, `C:\TombstoneAI\.env`, or `TOMBSTONE_ENV_FILES`), read in place. Look at it only
  through code that reports "found / source", never its value. Error texts are scrubbed of it (`redact`). Tests clear
  the variables and use `env_files=()`.
- **Benchmark references are not annotations.** They live in `benchmark_references` (per annotator) and are never
  copied into `annotations`, and vice versa. Model outputs of benchmark runs stay in `predictions`.
- **Never let test graves leak into training.** All photos of a grave held out by a benchmark (**draft or frozen**),
  and their catalogue-number siblings, are `test`; the training export defaults to `split=train` and refuses (raises)
  to emit a benchmark photo as training data. Do not change that default or delete `grave_links` decisions.
- **Frozen benchmarks are immutable** (SQLite triggers). Never drop or bypass the triggers; make a new benchmark.
- **Same-grave decisions are human decisions** (logged under the annotator's name). Do not record `same` /
  `different` on the user's behalf; undecided suggestions conservatively count as the same grave.
- **Legacy ground truth is a fourth, separate kind of data** (see "Legacy ground truth"). It is never verified
  ground truth, never an AI prediction and never a benchmark reference. It lives in `legacy_*` tables (immutable
  originals, append-only `legacy_reviews`). The only path into `annotations` is an explicit human decision on one
  value (`POST /api/photos/{id}/legacy/review`: accepted / edited; rejected writes nothing), which uses the normal
  save path, can at most set `in_progress`, is refused (409) on verified annotations and asks before replacing a
  different value. Never apply it in bulk, never pre-fill the Annotate form from it, never set the language,
  `not_present` or `verified` from it. Its values must never reach benchmark annotators, the blind ZIP, prompts,
  few-shot examples, prediction providers or inference jobs (`tests/test_legacy.py` scans for this).
- **Multi-user rules (2026-11-29).** Permissions are enforced on the server (default-deny `authenticate` dependency on
  the whole app; `ANY_ROLE` / `STAFF` / `ADMIN` per router). Never add a public route other than login and health, and
  never weaken a guard to make the UI work. Annotators must never reach benchmark, legacy, AI/prediction, export,
  dashboard or admin data, file names (catalogue labels), paths or hashes. They see only their own assignments
  (`workflow.visible_photo_ids`). Benchmark photos (draft or frozen, with grave groups and siblings), verified photos
  and AI/legacy-assisted photos are never assignable to annotators. Only staff verify; approving means verifying;
  nobody approves their own submission. Never create, verify, approve, return or assign anything on the user's behalf,
  and never create or reset real accounts unless asked. `audit_log` is append-only (triggers): never drop or bypass
  them. Never log or store passwords or session tokens (only hashes).
- Tests never use the real model: the `settings` fixture sets `models_root` to a temp dir and
  `tests/fake_llama_server.py` stands in for llama-server. `tests/test_qwen_real.py` is opt-in
  (`TOMBSTONE_RUN_REAL_VLM=1`, `TOMBSTONE_REAL_VLM_IMAGE=<photo>`).

## Dataset decision: Nazareth cemetery and collection import (2026-11-26)

Sources:
- Multi-cemetery collection: `%USERPROFILE%\Downloads\arabic gravestones\arabic gravestones`
  (1,116 files, 2.20 GB; 624 photos / 614 unique; 24 cemeteries in 30 folders).
- Approved Nazareth set: `C:\TombstoneAI\photos final` (118 HEIC photos, previously filtered and reviewed).

Decision (by the research lead):
1. **The original Nazareth folder `Muslim cemetry nazareth near english hospital` (246 HEIC = 123 originals + 123
   iPhone `IMG_E*` edited copies, plus 246 `.MOV` and 246 `.AAE` sidecars) is completely excluded from import.**
   It is registered in the `import_exclusions` table, so the importer skips it for every import path (collection,
   selected folders, single folder), and the Collection page shows it as *Excluded*. Do not remove this exclusion
   or import that folder without explicit instruction.
2. The **118 approved photos from `C:\TombstoneAI\photos final`** are the Nazareth collection. They were already in
   the library (all 118 are byte-identical to originals in the excluded folder). They were **not re-imported**: they
   were assigned the cemetery **"Muslim cemetery Nazareth near English Hospital"** in place (link-only import with a
   fixed cemetery name). Their ids, paths, hashes and annotations were unchanged, as verified by an annotation
   fingerprint before and after.
3. **Only the other 23 cemeteries were imported: 368 unique photos.** Expected and actual library size: **486**.
4. The `arabic gravestones extra/` sub-folder duplicates 6 cemeteries. Its files are byte-identical copies and are
   recorded as extra sources, not new photos. Cemetery = the folder that directly contains the photo.
5. Exact duplicates with different catalogue names were kept as one photo with both names recorded, for manual
   review: Beit Jann `16404 - וסים קבלאן` = `16419 - ואסים קבלאן`; Kfar Manda `16869 - גאזי עודה` =
   `16870 - חאלד עודה`; Uzair Rumana `16989 - עזאם פלאח` = `17009`.
6. "Nazareth Old Muslim" (1 photo) is a **different** cemetery from the Nazareth English Hospital cemetery.

Import result (2026-11-26):

| | |
|---|---|
| Library total | 486 photos (118 HEIC + 368 JPEG data), 486 unique SHA-256 |
| Added in collection import | 368 (10 duplicate copies recorded as sources) |
| Excluded | 246 photos in the original Nazareth folder |
| Cemeteries | 24, none unassigned |
| Status | all 486 `pending`; annotations of the original 118 preserved |
| Integrity | 486/486 originals unchanged; no source file modified |
| DB backups | `data/backups/tombstone_studio_v1_*.db` (pre-migration), `tombstone_studio_pre_collection_import_*.db` |

Per cemetery: Nazareth (English Hospital) 118 · Sheikh Badr 112 · Beit Jann 53 · Daburiya 44 · Kfar Manda 36 ·
Old Tiberias Christian 28 · Maghar Mosque 19 · Uzair Rumana Rumat A-Heib 18 · Horfeish 17 · Shfaram 14 ·
Shfaram Muslim 11 · Majdal Shams 3 · British Haifa (Jaffa Road) 2 · 1 each: Akko, Degania A, Eilabun,
Halot Majdal Shams, Julis, Menahamia, Nazareth Old Muslim, Rosh Pinna, Silwan Martyrs, Unknown cemetery, Yarka.

## Phase 3: local VLM (2026-11-26)

- Model: `Qwen/Qwen3.5-4B` (Apache-2.0, image-text-to-text). GGUF from `ggml-org/Qwen3.5-4B-GGUF` @ `8d43d974`:
  `Qwen3.5-4B-Q4_K_M.gguf` (3.03 GB) + `mmproj-Qwen3.5-4B-BF16.gguf` (0.68 GB). Engine: llama.cpp `b12776`
  `llama-b12776-bin-win-cpu-x64.zip` (25 MB). Pinned with SHA-256 in `backend/app/predictions/qwen_manifest.json`.
  Compatibility was checked in the pinned source before downloading: `LLM_ARCH_QWEN35` and the `qwen3vl_merger`
  projector are both supported.
- Request: greedy (`temperature 0`, `top_k 1`), no repetition penalty (inscriptions repeat words), thinking off,
  JSON-schema-constrained output (`extraction.py`, prompt `tombstone-extract-v1`), image long side 1280 px (High detail
  = 1792), max 1500 tokens. The cache key includes image SHA, model/mmproj SHA, prompt version and all parameters.
- Measured on the i7-1255U (10 threads, CPU only): model load 3.4 to 6.5 s. Prompt (image) 16 to 20 tok/s, i.e. 86 to
  107 s for ~1,700 tokens at 1280 px and 212 s for 2,840 tokens at 1792 px. Generation 5.6 to 6.0 tok/s. About
  2 to 2.5 min per photo, so the full library would take roughly 18 h. Engine working set 5.7 to 5.8 GB, of which
  3.4 to 3.5 GB is private (the rest is the memory-mapped model). System free RAM dropped from 8.3 to 2.5 GB.
- Experiment, zero-shot. These are predictions only; nothing was accepted into ground truth.
  - id 60 (clear Arabic, Nazareth HEIC): name, both Gregorian dates and roles correct. Inscription errors: الفاقتة
    for الفاتحة, and إنا لله وإنا إليه راجعون replaced by an invented line. Everything was marked "legible", and it
    wrote جميلة where the stone has جميله (a silent spelling normalisation).
  - id 281 (weathered Arabic, Maghar): لروح المرحومة and فاطمة correct. The other lines are garbled but still marked
    "legible" (no `[؟]` used). The years 1956/1996 were labelled *Hijri* although they are Gregorian.
  - id 122 (Hebrew + Arabic, Degania A): failed. It read only "דר" for the name and the whole inscription, gave
    language "hebrew" (should be mixed), and missed the Hebrew-calendar date. 1939/2019 were correct. At 1792 px it
    fell into a repetition loop and fabricated "01-26" dates. The parser now flags such loops.
  - Conclusion: useful as a draft for clear Arabic stones; state labels are unreliable (overconfident); not usable for
    Hebrew/mixed stones zero-shot. Every value needs human review. This baseline motivates fine-tuning on verified
    data.

## Benchmark section (2026-11-26)

Models prioritised for the first benchmark (decision of the research lead): **Qwen3.5-4B** (integrated),
**Qari-OCR 0.4.0** and its base **Qwen3-VL-4B-Instruct** (the control). No additional model has been downloaded yet.

- Code: `backend/app/benchmark/` (service, graves, transfer, evaluation, scoring, provenance), `routers/benchmark.py`,
  `predictions/ocr_vlm.py`, `frontend/src/pages/BenchmarkPage.tsx`. Schema v4 (migration v3→v4 is additive).
- Lifecycle: draft (editable) → freeze (checks: target size, no unassigned stratum, ≥2 per stratum, ≥2 multi-calendar,
  no blocked or same-grave photos; re-hashes originals; seeded blind codes `BM-01…`; manifest + SHA-256) → blind ZIP
  for independent transcription → import verified references (JSON/CSV, all-or-nothing, manifest hash must match) →
  runs (only when every photo has a verified reference) → scores.
- Photos **60, 122, 281** (prompt development) are excluded by default, together with their grave groups.
- Same-grave detection (calibrated on this library, within one cemetery): dHash ≤6 or ≥200 ORB/RANSAC inliers ⇒
  automatic `same`; ≥16 inliers or dHash ≤20 ⇒ `suggested`. Same-template stones of different graves reach ~70
  inliers (Druze military stones especially), so suggestions need a human look. First library scan (17,061 pairs,
  20 s): 2 automatic `same`, 34 suggestions.
- Scoring: strict = NFC + collapsed whitespace; normalized = no diacritics/tatweel/punctuation, alef forms, ى→ي,
  ة→ه, ؤ→و, ئ→ي unified, Arabic-Indic → Western digits. `[؟]` is not scored. Hallucinated word = output word with
  normalized similarity <0.5 to every reference word; ≥3 in a row = invented passage. Text-only models are scored
  on names/dates found inside their transcription.
- Plain-OCR arms use the official Qari prompt `Free OCR.` (no system prompt, no JSON schema) for both Qari and the
  Qwen3-VL control; output is a text-only inscription with no state. The Annotate page ignores these predictions.
  Only one engine is loaded at a time (InferenceJobs unloads the others).

**Draft benchmark #1 "Pilot benchmark v1"** (created, NOT frozen; strata proposed by Claude from visual inspection,
to be checked by the research lead): clear Arabic 39, 109, 209, 469, 467, 270 · weathered Arabic 117, 73, 293, 289,
116 · calligraphy 24, 197, 446 · Hebrew 356, 439, 123 · mixed 137, 233, 171. Multiple calendars: 439 (Hebrew date +
7.4.1950), 116 (١٣٨٧ Hijri + 1967); the Druze stones' calendars are unconfirmed. Seed 20261126. Freeze is blocked
until the open same-grave suggestions are decided: 39↔60 (excluded photo), 171↔172, 233↔241, 270↔265, 270↔244. On
visual inspection all five look like different graves with the same stone template, but that is the user's call.

### Model provenance (Qari / Qwen3-VL)

Built from official weights only (`scripts/build-qari.ps1`, `tools/qari-build/`), never from third-party GGUFs:
- Adapter `NAMAA-Space/Qari-OCR-0.4.0-VL-4B-Instruct` @ `aa65b4a4…` (Apache-2.0; LoRA r=32, α=32, targets include
  the vision tower). `training_args.bin` is a pickle: never download or load it. The adapter's own tokenizer files
  are not used; both arms use the base tokenizer and chat template.
- Base `Qwen/Qwen3-VL-4B-Instruct` @ `ebb281ec…` (Apache-2.0, 8.28 GB). The adapter declares
  `unsloth/Qwen3-VL-4B-Instruct` as base; its weight shards have the **same SHA-256** as the official ones.
- Converter: llama.cpp `b12776` (`e38ea719…`) `convert_hf_to_gguf.py` + `conversion/` + `gguf-py` (156 files pinned
  by git blob SHA-1). Build env is a separate venv (torch 2.11.0+cpu, transformers 4.57.6, peft 0.17.1).
- Checks: every input by SHA-256 / blob SHA-1; merge verified by independent NumPy code (untouched tensors
  byte-identical, targeted tensors = W + (α/r)·B·A); output hashes in `models/<arm>/PROVENANCE.json`. The provider is
  available only if `all_checks_passed` and the files still match.
- Not yet run. Expected cost: ≈9.2 GB download, ≈30 GB peak disk, ≈10-12 GB RAM during the merge.

## Legacy ground truth (discovered 2026-11-28, integrated 2026-11-29)

### Phase 2 integration (2026-11-29): what exists now

- **Schema v5** (additive migration; backups `data/backups/tombstone_studio_v4_20261129_083049.db` from the migration,
  `..._pre_legacy_phase2_20261129_081948.db` taken by hand before any change and
  `..._pre_legacy_import_20261129_083059.db` taken by the importer). Tables: `legacy_batches`, `legacy_records` (raw line,
  file line numbers, match tier, matched source path), `legacy_fields` (every key/value in file order, `NULL` value =
  statement like `does not contain text`), `legacy_reviews` (append-only). SQLite triggers make fields/records
  immutable (only `photo_id` may be relinked) and reviews append-only. Never drop them.
- **Imported 2026-11-29 08:30 (batch 1, file SHA-256 `b5a332bb…`)**: 391 records, 3,531 fields, 371 matched
  (T1 exact folder + file name) to **368 photos**, 20 sibling records without a photo (kept, shown as a note on the
  primary photo). 486 photos, annotations, predictions and benchmark tables verified byte-identical before/after
  (fingerprint of every table). Re-importing the same file is a no-op (`already_imported`); a changed file becomes a new
  batch and the panel uses the newest batch.
- **Code:** `backend/app/services/legacy.py` (parse, import, panel items, review, protection, coverage),
  `legacy_checks.py` (Hebrew calendar converter + contradiction checks, unit-tested), `routers/legacy.py`
  (`POST /api/legacy/import`, `GET /api/legacy/summary`, `GET /api/photos/{id}/legacy`,
  `POST /api/photos/{id}/legacy/review`), `GET /api/photos?legacy=with|without`, `dashboard.legacy`,
  `frontend/src/components/LegacyPanel.tsx` (Annotate page), library filter, dashboard card `LegacyCoverage`.
  Tests: `backend/tests/test_legacy.py`, `frontend/src/components/LegacyPanel.test.tsx`, `pages/LegacyCoverage.test.tsx`.
- **Panel behaviour:** composed items (name = first + last; Gregorian-style dates `D/M/Y`, calendar unknown; Hebrew dates
  with calendar `hebrew`; epitaph → inscription; plot → grave id) plus single-field items (parents, places, symbols…) that
  can only be added to the notes. Each has Accept / Edit / Reject (+ Undo for a rejection) and a target selector.
  Contradictions (red), warnings (amber) and "records differ" are highlighted; a value that differs from the
  annotator's own is marked. Mixed-script epitaphs and multi-spelling names are refused as plain "accept" (422): they
  must be edited. The Hebrew date is offered as an additional date when a Gregorian one exists.
- **Benchmark safeguards (the five from the report):** (1) legacy lives in its own tables; (2) `protected_photos()` =
  every photo of any benchmark (draft or frozen) + its same-grave group (undecided suggestions count as same) + legacy
  catalogue-number siblings → `split: test` in the export, even for a *draft* benchmark; (3) for protected photos the
  API serves **no values** (only a count and the reason), refuses review (403), and the dashboard counts exclude them;
  `predictions/`, `benchmark/` (incl. the blind ZIP) and `services/inference.py` contain no reference to legacy data (test);
  (4) `verified_records` raises if a benchmark photo/SHA would be exported as `train`; (5) legacy values are visible in
  the panel for unprotected photos (the research lead asked for it) with a prominent "unverified · not AI" label; the
  panel can be collapsed. Live check: all 20 benchmark photos are walled off (14 have records behind the wall).
- **Export 1.4** adds `annotation.legacy_assisted_fields` (fields a human took from legacy data), next to
  `ai_assisted_fields`. Legacy values that were not accepted or edited never appear in an export.
- Contradictions currently visible on unprotected photos: 5 age mismatches (`16623`, `16711`, `16887`, `16935`, `16937`) and
  `16316` (Hebrew vs Gregorian). The swapped day/month of benchmark photo 439 is hidden with the rest of its record.
- Not done by Claude, on purpose: no value accepted, edited or rejected; no photo marked verified; no AI extraction,
  no model download, no fine-tuning. (The research lead has since accepted 2 legacy dates on photo 183 by hand.)

### Discovery report (2026-11-28)

File: `arabic gravestones ground truth.txt` (repo root; UTF-8 with BOM, 782 lines): **391 records**, each an `image:` path
(`arabic gravestones/<cemetery>/<file>`) plus a `groundtruth:` line of `key: value | key: value` pairs. 35 field names,
3,531 fields. Analysed read-only first; imported in Phase 2 (above). Full report:
`reports/legacy-gt/MATCHING_REPORT.md` (+ CSV/JSON there). Reproduce with
`backend\.venv\Scripts\python.exe -I -X utf8 tools\legacy-gt\analyze.py`, then `make_report.py` in the same folder.
Origin, author and method of the file are unknown (no provenance in it).

- **Matching:** 371 records match by exact cemetery folder + file name (no fuzzy tier was needed) to **368 distinct
  photos = every non-Nazareth photo**. The 118 Nazareth English Hospital photos have **no** record (the file has no such
  folder; no hashes, so no content matching). 20 records are `_2`…`_6` sibling files (14 Old Tiberias/Sheikh Badr/Daburiya/…
  `_2`, 5 British Haifa `19200_2…_6`, 1 Rosh Pinna) with no photo in our library or on this disk; each is identical to its
  primary record.
- **Duplicates/conflicts:** photos 126 (Beit Jann), 248 (Kfar Manda), 469 (Uzair) have two differing records each (the three
  byte-identical pairs above). Kept side by side, never merged. 248 looks like two different persons on one image.
- **Our data:** all 486 `annotations` rows are `pending` and empty (the 118 "preserved" annotations hold no content), 0
  verified, 0 prediction reviews. So nothing conflicts with human work. For photo 281 the legacy death date (16/12/1991)
  disagrees with the Qwen prediction (١٧-١٢-١٩٩٦); neither is verified.
- **Fields:** names (`firstName lastName fatherName motherName maidenName nickname`), numeric `birth/death Day/Month/Year`
  and `age` (no calendar recorded), Hebrew dates `jewish{Birth,Death}{Day,Month,Year}` (Hebrew letters, 116 records),
  `epitaph` (65), `secondaryGrave`, `location` (plot), and biographical/visual fields (`locationBirth placeOfDeath
  deathCircumstances profession personalMemories paintingOrSculptures symbols immigration*`). 17 records say only
  `does not contain text`; that is **not** `not_present`. Missing in the file: language, calendar flags, legibility states,
  a real inscription transcription, grave ids, annotator/provenance.
- **Not a transcription set:** in 366 of 367 comparable records `firstName`+`lastName` equal the catalogue label in the file name
  (the label rule above applies: do not treat them as read from the stone). Almost all names are Hebrew-letter renderings
  of Arabic names (Maghar Mosque is the only cemetery with Arabic-script names, plus 2 single records). Tiberias epitaphs
  mix Arabic stone text with Hebrew and English translations in one string; biography and commentary
  (`personalMemories`, `deathCircumstances`…) were never on the stone.
- **Contradictions found:** photo **439 (benchmark)**: Hebrew death date כ ניסן תשי = 7 April 1950 but the record has
  day 4, month 7 (swapped); Sheikh Badr `16316`: Hebrew 28 Tevet 5711 = 6 Jan 1951 vs recorded 17/12/1950; 5 age
  mismatches; 2 misplaced fields. Hebrew↔Gregorian check: 125 dates converted, 5 agree, 118 Hebrew-only, 2 disagree.
- **Benchmark overlap:** **14 of the 20 benchmark photos have legacy records**: 123, 137, 171, 197, 209, 233, 270, 289, 293,
  356, 439, 446, 467, 469 (469 has two). The 6 Nazareth benchmark photos (24, 39, 73, 109, 116, 117) have none. No benchmark
  photo has a GT-only sibling; all same-grave links on benchmark photos are decided `different`.
- **Leakage rules:** implemented in Phase 2 (see above).
- **Open questions for the research lead:** who produced the file and from what; confirm the stone date of photo 439; is
  `16869/16870` one stone with two persons; can the 20 sibling photographs be obtained (they must inherit their primary's split).
- Opening the WAL-mode DB read-only may leave empty `tombstone_studio.db-wal/-shm` files in `data/`; harmless.

## Multi-user collaboration (implemented 2026-11-29)

- **Schema v6** (additive migration `_migrate_v5_to_v6`; backups `data/backups/tombstone_studio_pre_phase3_multiuser_*.db`
  taken by hand and `tombstone_studio_v5_*.db` by the migration): `users`, `sessions`, `login_attempts`, `assignments`
  (partial unique index: one active assignment per photo), `annotation_locks`, `audit_log` (append-only triggers
  `trg_audit_no_update/_no_delete`); `annotation_revisions.user_id/username/action`; `annotations.verified_by`.
- **Code:** `app/security.py` (authenticate, CSRF + Origin, role guards, audit + header middleware),
  `services/auth.py` (scrypt, policy, sessions, rate limit, bootstrap), `services/workflow.py` (assignments,
  visibility, locks, submit/approve/return, progress), `services/backups.py`, `manage.py`, `routers/auth.py`,
  `routers/admin.py`, `routers/work.py`. Frontend: `auth.tsx`, `authTypes.ts`, `pages/LoginPage.tsx`, `MyWorkPage`,
  `ReviewPage`, `AccountPage`, `pages/admin/*`. AnnotatePage hides AI/legacy for annotators (and `useAiExtraction(id,
  false)` never calls them). Tests: `tests/test_auth.py` (every route 401 without a session; annotator 403 everywhere
  outside an allow-list; researcher 403 on admin routes; CSRF; rate limits; expiry; audit), `tests/test_workflow.py`
  (isolation, benchmark protection, locks, 409s, submit/return/approve, backups, CLI, migration),
  `src/pages/Collaboration.test.tsx`, `src/api.test.ts`.
- **Real data:** the first start on v6 (2026-11-29 10:37 local) created the administrator `admin` with a one-time
  password in `data/initial-admin-password.txt`. The file is deleted when that password is changed. No other account
  and no assignment were created by Claude. Before the migration, the research lead worked in the old app (08:13 to
  08:36 UTC): photos 179 to 182 were verified and 183 is in progress. There are 228 revisions, 1 accepted AI value
  (photo 180) and 2 accepted legacy dates (photo 183). All of it was carried into v6 unchanged (table-by-table
  comparison with `tombstone_studio_v5_20261129_103706.db`). These older revisions have no `username` (they predate
  accounts), and their annotator is `annotator`.
- **Not done, on purpose:** nothing deployed, no external account, no upload; no annotation accepted or verified; no
  model download or inference.

## Bulk AI transcription (implemented 2026-12-01)

The "AI Transcription" page (`/ai`, staff) drafts the annotation fields of the library with **Gemini 3.5 Flash Lite**
(`gemini-3.5-flash-lite`), **Gemini 3.6 Flash** (`gemini-3.6-flash`) or **Qwen3.5-4B Local**. Both Gemini IDs were
confirmed against `models.list` with the project's key (no photo sent). Free-tier limits come from the research
lead's AI Studio dashboard: 15/min and 500/day, 5/min and 20/day (per project; Google may change them; the page lets
an administrator override them per job).

- **Code:** `predictions/gemini.py` (SDK transcriber, key lookup, error classification, `GEMINI_MODELS`),
  `services/ai_bulk.py` (eligibility `survey/classify`, `apply_draft`, usage ledger, `BulkTranscription` worker),
  `routers/ai_bulk.py` (`/api/ai/bulk/*`), `frontend/src/pages/AiTranscriptionPage.tsx`, `bulkTypes.ts`. Schema v7
  (additive; backup `tombstone_studio_v6_*.db`): `ai_jobs` (one active job, enforced by a unique index),
  `ai_job_items`, `ai_usage` (every request: rate limit, daily quota, tokens), `ai_drafts` (append-only provenance).
  The prompt, JSON schema and parser are the local model's (`predictions/extraction.py`): copy exactly what is carved,
  never translate, `unreadable` / `not_present` stay empty, looping or unparsable answers are rejected.
- **What a draft is:** annotation `in_progress`, `annotator` = `AI draft (<model>)`, revision action `ai_draft`,
  fields language / full name / birth / death (with calendars) / inscription / additional dates (all other dates on
  the stone), Grave ID and notes untouched. The raw answer, model, parameters and token counts stay in `predictions`.
  The Annotate page shows an "AI draft" badge (staff) until verified, then "AI-assisted". Library filter
  `?ai=draft` = AI drafts awaiting verification. Export lists the drafted fields in `ai_assisted_fields` for good,
  even after a person corrected them. Photos with a draft are never assignable to annotators.
- **Eligibility** (checked at job creation, again right before each request, and inside the write transaction with
  the optimistic version check): completely empty annotation (`pending`, every field unset, no notes); not verified;
  no active assignment; not in `protected_photos` (benchmark, same-grave group, catalogue sibling); no earlier draft;
  original file present. An identical earlier answer (same image + model + prompt) is reused without a request.
- **Requests:** only pixels (decoded, resized to 2048 px, re-encoded JPEG: no EXIF/GPS, no file name, no reference
  data, no existing annotation). Sliding-window and even-spacing rate limit, daily budget by Pacific day, per-minute
  and daily 429 handling (daily = job parks in `quota_wait` and resumes by itself after the Pacific midnight reset),
  3 attempts with back-off for 5xx/timeouts, rejected key / unknown model pauses the job instead of failing photos.
  Cloud jobs and the key are administrator-only (researchers can watch and run the local model).
- **Persistence:** the worker is a server thread; every item is committed; after a restart in-flight items return to
  the queue and the job resumes (`TOMBSTONE_BULK_AUTORESUME=0` to wait for Resume). One job at a time. Stop is final;
  a new job picks up whatever still has no draft.
- **Tests:** `tests/test_bulk_ai.py` (mocked client, fake clock; the real thread only in one test) and
  `src/pages/AiTranscriptionPage.test.tsx`. `bulk_worker=False` in the test `settings` so tests drive `step()`.
- **Status:** built and tested, **no job has been started and no photograph was sent anywhere.** The first run needs
  the research lead's go-ahead (suggest a 5-photo test run first).
- **Grave ID is no longer collected** (2026-12-01): hidden in the editor, optional for verification (server and UI),
  and omitted from exports when unset (the exporter's "no unset field" guard skips it). Stored values are kept.

## Gotchas

- Install the SDK and the time zone data with the pinned requirements (`google-genai`, `tzdata`): Windows has no
  time zone database, and `zoneinfo` fails without `tzdata`.
- With `client` + `user_client` fixtures the app lifespan runs twice on the same app object and replaces
  `app.state.bulk`. The bulk tests build extra browsers with `TestClient(app)` (no `with`) via `Env.user()`.

- This FastAPI version keeps included routers un-flattened (`_IncludedRouter.original_router`). Walk them recursively
  when enumerating routes (see `tests/test_auth.py::_walk`).
- Test fixtures: `client` is a signed-in **admin** "tester"; `anon` has no session; `user_client(name, role)` signs in a
  new account. A custom `TestClient(create_app(s))` must call `add_user(...)` + `sign_in(...)` from `tests/conftest.py`,
  or every call returns 401. Fixtures use `password_hash_n=2**10` for speed.
- Each save takes the edit lock (423 for others; 120 s TTL, renewed by `POST /api/photos/{id}/lock` every 45 s from
  the UI). The version check (409) still applies on top.
- `backend/app/services/photos.py` is an empty stray file created by accident on 2026-11-29 (deleting it was blocked by
  the permission classifier). It is not imported. It can be deleted.

- llama-server defaults that matter on a 24 GB laptop: `--cache-ram` is 8 GB and `--ctx-checkpoints` is 32 by
  default; we pass `--cache-ram 0 --ctx-checkpoints 0`. Qwen3.5 thinks by default: `--reasoning off` plus
  `chat_template_kwargs.enable_thinking=false`.
- llama-server reports the whole image as one prompt-progress chunk, so the UI estimates progress from the measured
  prompt rate (`InferenceJobs.ms_per_prompt_token`).
- `llama-server --version` writes to stderr; in PowerShell 5.1 `2>&1` turns that into an error record.

- Git Bash mangles backslashes in `curl -d` JSON bodies. Use forward slashes in paths (the API accepts them and
  expands `%USERPROFILE%`).
- Bash heredocs containing JS template literals (backticks) break in this environment, and backslashes in them can
  turn into control characters (`\b` → backspace). Write patch scripts with the Write tool, or use `chr(92)`.
- `Unknown cemetery/16851.png` is JPEG data with a `.png` extension. Formats are detected from content.
- HEIC orientation is applied by pillow-heif (EXIF orientation is reset to 1), so don't rotate twice.
