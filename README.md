# Tombstone Studio

Application for building a verified **ground-truth dataset of Arabic (and Hebrew / mixed) tombstone inscriptions**,
the foundation for later fine-tuning an open-weight vision-language model. (Formerly "TombstoneAI Studio"; the
folder name `C:\TombstoneAI-Studio` is unchanged.)

Phase 1: ground-truth annotation tool. Phase 2: multi-cemetery collections. Phase 3: local, CPU-only AI
assistance with Qwen3.5-4B (suggestions only; humans accept, correct and verify). **Multi-user collaboration:**
sign-in, three roles, photo assignments, autosave to the central database, submit → review → approve, edit locks,
an audit trail and backups (see *Accounts, roles and review*). No model is fine-tuned and no paid service or external
API is used.

## Quick start (Windows, PowerShell)

Requirements: Python 3.12, Node.js 20+ (tested with 3.12.10 and Node 24.16).

```powershell
cd C:\TombstoneAI-Studio
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1     # once: venv, pip, npm install, build
powershell -ExecutionPolicy Bypass -File scripts\start.ps1     # launch -> http://127.0.0.1:8765
```

Or double-click **`Start Tombstone Studio.bat`** (the old `Start TombstoneAI Studio.bat` still works). Stop with
`Ctrl+C`.

**First sign-in:** on the first start with no accounts, the server creates the administrator `admin` and writes a
one-time password to `data\initial-admin-password.txt`. Sign in with it and choose your own password. The file is
deleted automatically once you have. There is no public registration: create every other account on
*Administration → Accounts*.

| Task | Command |
|---|---|
| Run all tests | `powershell -ExecutionPolicy Bypass -File scripts\test.ps1` |
| Dev mode (hot reload, http://localhost:5173) | `powershell -ExecutionPolicy Bypass -File scripts\dev.ps1` |
| Different port | `scripts\start.ps1 -Port 9000` |
| Accounts / backups from the command line | `scripts\manage.ps1 list-users`, `create-user <name> --role annotator --name "…"`, `reset-password <name>`, `disable <name>`, `backup`, `list-backups`, `verify-backup <file>` |
| Restore a backup (server stopped) | `scripts\restore-db.ps1 -Backup <file name>` |

Remote access for external annotators needs HTTPS and is **not** set up yet. See `docs\DEPLOYMENT.md` for the
recommended zero-cost architecture.

First use: open **Collection**, click **Scan inventory** (read-only), review the per-cemetery report, tick the
cemeteries to import, then **Import selected**. A single flat folder can still be imported under *Import a single
folder*.

## Accounts, roles and review

| Role | Can |
|---|---|
| **Administrator** | everything: accounts, assignments, collection import, integrity check, export, backups, activity log, plus all research functions |
| **Researcher** | library, annotate any photo, AI assistance, legacy panel, benchmark, export, **review** (approve / return) |
| **Annotator** | only the photographs assigned to them: view (zoom, rotate, brightness, contrast, enhancements), transcribe, submit. Nothing else. |

Permissions are enforced on the server. Every `/api` route needs a session (default-deny) except sign-in and
`/api/health`; photograph URLs included. Annotators get **403** on benchmark, legacy, AI, prediction, export,
dashboard and administration routes, and **404** for any photo not assigned to them. They see `Photo 123` instead of
the file name (file names carry catalogue labels = names), and no paths, hashes, sources or edited-copy links.

**Assignments** (*Administration → Team & assignments*): assign specific photos (`12, 15, 40-55`) or the next *N*
photos (optionally of one cemetery). Each photo has at most one active assignment. Annotators **never** receive:
photos of a benchmark (draft or frozen) with their same-grave groups and catalogue siblings; verified photos; photos
whose annotation already contains AI- or legacy-derived values. If a photo later joins a benchmark, it disappears from
the annotator's view at once. AI and legacy values cannot be applied to a photo that is assigned to an annotator.

**Workflow per assignment:** `assigned` → (first autosave) `in_progress` → **Submit** (completeness checked) →
`submitted` (read-only for the annotator) → a reviewer **Approves** (= verifies; `verified_by` is recorded) or
**Returns** it with a note → `returned` (editable again, note shown) → resubmit. Nobody can approve their own submission.
A photo that is assigned and not yet submitted cannot be verified directly. Administrators can **revoke** an
assignment; the work done is kept.

**Autosave and concurrency:** edits are saved to the central database 0.7 s after typing stops. The panel shows
*Unsaved changes*, *Saving…*, *Saved* (with time) and *Save failed* / *Not saved: conflict* / *Not saved: locked*.
Network errors are retried automatically. If the session ends, a sign-in dialog appears over the page; the edits stay
and are saved after signing in again. Each save takes a 2-minute **edit lock** (renewed while the page is open); others
see "X is editing" and a read-only form. Every save also carries the expected version, so a stale window gets a
**409** instead of overwriting newer work. Every revision records **who** saved it, when and how (`save`, `ai_review`,
`legacy_review`, `verify`, `reopen`).

**Security:** passwords are hashed with scrypt (salted, N=2^15). The policy requires at least 10 characters, not
containing the user name, and not a common password. New and reset accounts get a one-time password that must be changed.
Sessions use an HttpOnly, SameSite=Strict cookie; only its SHA-256 is stored. They expire after 120 min idle or 12 h
at the latest, and are revoked on logout, password change, disable or role change. CSRF is blocked by a per-session
token header plus an Origin check. Sign-in is rate-limited: 5 failures per account or 30 per address in 15 min give
429 with Retry-After; a password reset lifts an account lockout. Errors are generic. The server sends security headers
(CSP, frame denial, nosniff, no-store on the API, HSTS with `TOMBSTONE_COOKIE_SECURE=1`) and an optional host
allow-list. API docs are off (`TOMBSTONE_API_DOCS=1` to enable). Server errors return only a reference id.

**Audit trail** (`audit_log`, append-only by trigger; *Administration → Activity log*): sign-ins and failures, refused
requests (403), account changes, assignments, submissions, reviews, exports, the blind ZIP, backup downloads and all
other changes. Per-photo history shows every revision with its author.

Settings: `TOMBSTONE_SESSION_IDLE_MINUTES` (120), `TOMBSTONE_SESSION_MAX_HOURS` (12), `TOMBSTONE_COOKIE_SECURE`,
`TOMBSTONE_LOGIN_MAX_FAILURES` (5), `TOMBSTONE_ALLOWED_HOSTS`, `TOMBSTONE_TRUST_PROXY`, `TOMBSTONE_BOOTSTRAP_ADMIN`,
`TOMBSTONE_API_DOCS`, `TOMBSTONE_BACKUP_INTERVAL_HOURS` (24), `TOMBSTONE_BACKUP_KEEP` (14).

## Multi-cemetery collections

* **Inventory scan** (read-only, offline): counts photos, formats, non-photo files (e.g. iPhone `.AAE` / `.MOV`
  sidecars) and storage per cemetery. It also finds exact duplicates by SHA-256 (flagging identical images saved under
  different names), iPhone original/edited pairs (`IMG_1234` / `IMG_E1234`), and photos already in the library. Each
  scan is saved in `inventory_scans`.
* **Cemetery = the folder that directly contains the photo**, so `extra/Akko/x.jpg` and `Akko/x.jpg` belong to the same
  cemetery. Cemeteries can be renamed, and renaming one to an existing name merges the two. A photo's cemetery can be
  changed on the Annotate page.
* **No double imports.** Each image is stored once (by SHA-256). Every further location of the same bytes is recorded
  in `photo_sources`.
* **Link existing photos only** attaches cemetery names and source paths to photos already in the library without
  adding any new ones. Use this, for example, to give the original 118 photos their Nazareth cemetery while keeping
  your earlier selection.
* **Import exclusions:** a folder can be marked *never import* (the Ban icon on the Collection page, or
  `POST /api/exclusions`). The importer enforces this for every import path. See `CLAUDE.md` for the excluded
  original Nazareth folder.
* **Nothing is discarded automatically.** iPhone edited copies and different-angle photos are kept as separate photos.
  Edited copies are labelled, linked to their original, and can be hidden in the Library.
* **Inscription language** (`arabic`, `hebrew`, `mixed`, `unknown`) is set manually per photo and is required for
  verification. It is never auto-classified. Arabic, Hebrew and mixed text are all edited right-to-left with the correct
  `lang` tag. Dates support Hijri, Gregorian and Hebrew calendars.
* **Library filters:** cemetery, language, status, and hiding edited copies. Previous/next in the annotator follows the
  active cemetery/language filter.

## AI-assisted annotation (Phase 3, local Qwen3.5-4B)

One-time install (~3.7 GB, every file pinned and verified by SHA-256; no account or API key):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install-qwen.ps1     # add -VerifyOnly to re-check files
```

| | |
|---|---|
| Model | `Qwen/Qwen3.5-4B` (Apache-2.0), GGUF by `ggml-org/Qwen3.5-4B-GGUF` |
| Quantization | `Q4_K_M` 4-bit language model (3.03 GB) + `BF16` vision projector (0.68 GB) |
| Engine | llama.cpp `llama-server` build `b12776`, Windows x64 CPU build (25 MB) |
| Where | `models\qwen3.5-4b\`, `engines\llama.cpp-b12776\` (git-ignored) |

The Annotate page has **no AI panel**. AI work happens on the **AI Transcription** page (next section), which can
use this local model too. The **AI models** page shows its status and RAM and has Load / Unload buttons.

* Every AI answer is stored untouched in `predictions` (raw answer, model, parameters, timings). The one-value-at-a-time
  review endpoint (`POST /api/predictions/{id}/review`: accepted / corrected / rejected, audited in
  `prediction_reviews`) still exists in the API; it is refused (409) on verified annotations and never verifies.
* The model is told to transcribe exactly, to mark unreadable or missing text explicitly, and never to guess. The
  server also discards any text the model puts in a field it marked unreadable.
* The model sees only pixels. File names (which carry catalogue labels) are never sent.
* Results are cached per image + model + prompt + parameters.
* The model loads on first use (≈7 s), uses about 5.5 GB RAM while loaded, and unloads after 15 idle minutes.

Settings (env vars): `TOMBSTONE_VLM_THREADS`, `TOMBSTONE_VLM_MAX_SIDE` (default 1280), `TOMBSTONE_VLM_CTX`,
`TOMBSTONE_VLM_IDLE_UNLOAD_S`, `TOMBSTONE_VLM_MIN_FREE_RAM_GB`, `TOMBSTONE_MODELS_ROOT`.

## AI Transcription (bulk drafts with Gemini or the local model)

**AI Transcription** in the sidebar (staff) runs one persistent background job that drafts the annotation fields of
the whole library. Pick a model:

| Model | ID | Where it runs | Free-tier limits (your AI Studio dashboard) |
|---|---|---|---|
| Gemini 3.5 Flash Lite | `gemini-3.5-flash-lite` | Google Gemini API | 15 requests/min, 500/day |
| Gemini 3.6 Flash | `gemini-3.6-flash` | Google Gemini API | 5 requests/min, 20/day |
| Qwen3.5-4B Local | `qwen3_5_4b_local` | this computer (≈2 min per photo) | none |

Both Gemini IDs were checked against the API's model list with the project's key. The official Google Gen AI SDK
(`google-genai`) is used. **Start**, **Pause**, **Resume**, **Stop** and **Retry failed** control the job; the page shows
successful / failed / skipped / remaining photographs, elapsed and estimated time, and API usage (requests today and in the
last minute, tokens, when the daily quota resets). A *small test run* option processes only the first N photographs.

* **Drafts, never ground truth.** Each result is saved at once into the empty annotation as **In progress** (language, full
  name, birth and death date with their calendars, complete inscription, additional dates, readability states), marked
  **AI draft** in the Annotate header and the library, and listed in `ai_assisted_fields` of the export. Open the photograph,
  correct the fields, click **Verify & next**. The library filter *AI drafts awaiting verification* is your work queue.
  Text is copied as carved: never translated, never completed; unreadable and missing stay empty.
* **Provenance** is kept separately: the original answer, model ID, SDK version, prompt version, parameters and token
  counts in `predictions`; what was written where in the append-only `ai_drafts`; revisions are tagged `ai_draft`.
* **Protected work is never touched.** Only completely empty annotations are drafted. Verified, human-edited, assigned
  (to anyone) and benchmark-protected photographs (benchmark photos, same-grave groups, catalogue siblings) are skipped, as
  are photographs that already have a draft. This is re-checked just before each request and inside the write. A person
  who types while a request is in flight always wins. Photographs with a draft are never assigned to annotators.
* **What is sent to Google:** pixels only (resized to 2048 px, re-encoded without EXIF/GPS). No file names, reference
  (legacy) data, existing annotations or paths.
* **Quota and reliability.** Requests are spaced to the per-minute limit; every request is written to a ledger. When the
  daily quota is used up (or Google says so) the job waits and resumes by itself after the reset (midnight Pacific time);
  temporary errors are retried (3 attempts with back-off); a rejected key pauses the job. The job runs in the server:
  closing the browser changes nothing, progress is saved after every photograph, and after a restart the job continues
  (`TOMBSTONE_BULK_AUTORESUME=0` to wait for **Resume**). No billing is ever enabled by the application.
* **Authorisation.** Anything that uses Gemini (start, pause, resume, stop, retry, the key) needs an **administrator** and an
  explicit consent tick: under Google's terms for unpaid use, submitted content may be used to improve its products and
  reviewed by people, so check this is acceptable for these photographs. Researchers can watch and run the local model.
* **The API key** is never shown, logged or sent to the browser. It is read, in this order, from `TOMBSTONE_GEMINI_API_KEY` /
  `GEMINI_API_KEY` / `GOOGLE_API_KEY`, from `data\secrets\gemini_api_key.txt` (the page's write-only field), or from a `.env`
  file (`<project>\.env`, `C:\TombstoneAI\.env`, or the paths in `TOMBSTONE_ENV_FILES`). `.env` files are read in place, never
  copied.

Grave ID is no longer collected (almost no stone has one): the field is hidden, optional for verification, and left out of
exports when unset; values entered earlier are kept.

## Legacy ground truth (an external, unverified file)

`arabic gravestones ground truth.txt` (391 records) is imported into its own tables (`legacy_batches`, `legacy_records`,
`legacy_fields`, `legacy_reviews`; schema v5). Every record and field is stored verbatim with its source line, and the
rows are immutable (SQLite triggers). It is **not** verified ground truth, **not** an AI prediction and **not** a
benchmark reference.

* **Import:** *Dashboard → Import legacy file* (or `POST /api/legacy/import`). Idempotent per file content; a database
  backup `data\backups\*_pre_legacy_import_*.db` is written first. Matching is by cemetery folder + file name.
* **Annotate page:** a *Legacy ground truth* panel next to the photo shows the names, dates, Hebrew dates, epitaph and
  other information, highlights contradictions (for example a Hebrew date that disagrees with the Gregorian date, or
  swapped day and month) and photos with several records. Each value can be **accepted**, **edited** or **rejected**
  individually. Applying goes through the normal save path (version check, revision history), can at most set
  *In progress*, is refused on a verified annotation, asks before replacing a different value, and is audited in
  `legacy_reviews`. Mixed-script epitaphs and multi-spelling names must be edited down before they are applied.
  Nothing is ever marked verified automatically, and the inscription language is never set from legacy data.
* **Library:** filter *With / Without legacy annotations*. **Dashboard:** legacy coverage card.
* **Benchmark safeguards:** photos of any benchmark (draft or frozen), their same-grave groups and their
  catalogue-number siblings are `split: test`. Their legacy values are neither shown nor applicable, the blind ZIP,
  the prediction providers and the inference jobs never read legacy data (a test enforces it), and the export refuses
  to emit a benchmark photo as training data.

## Benchmark (model comparison on a frozen test set)

The **Benchmark** page builds a small, frozen evaluation set and compares local models on it against independent,
manually verified transcriptions. Benchmark data never touches the training ground truth.

1. **Select (draft).** Add photo ids per stratum (clear Arabic, weathered Arabic, calligraphy, Hebrew, mixed) and
   tag photos with more than one calendar. *Suggest* fills open places spread across cemeteries. Photos 60, 122 and
   281 (used to develop the prompts) are excluded by default. Every change is allowed until freezing.
2. **Same-grave guard.** *Check same graves* compares photos within a cemetery offline (dHash + ORB/RANSAC). Near-
   identical retakes are linked automatically; weaker matches are *suggestions* shown side by side for a human
   decision. Undecided suggestions count as the same grave. A benchmark cannot contain two photos of one grave, or a
   photo of the same grave as an excluded photo.
3. **Freeze.** Requires the target size, no unassigned stratum, ≥2 photos per stratum and ≥2 with multiple
   calendars. Freezing re-hashes the originals, assigns blind codes `BM-01…` in seeded random order and stores a
   manifest with its SHA-256. SQLite triggers then make the benchmark immutable. *Verify integrity* re-checks both.
4. **Transcribe.** *Download ZIP*: `images/BM-xx.jpg` (re-encoded, no EXIF/GPS), `transcriptions.json` and `.csv`
   templates, `README.txt` with the transcription rules, `manifest.json`. No file names, catalogue labels, cemeteries
   or strata are included. Originals can be added optionally.
5. **Import references.** The filled JSON or CSV is validated with the same rules as annotations (all-or-nothing,
   manifest hash must match; only items marked verified are taken) and stored per annotator in
   `benchmark_references`. *Use verified app annotations* snapshots this app's verified annotations as `app:<name>`.
6. **Run and score.** Model runs are allowed only when every photo has a verified reference, process only the
   benchmark photos, and store outputs in `predictions`. Scores: CER and WER (strict and normalized; micro-average,
   median, bootstrap 95% CI), exact-name accuracy, date recall/precision, calendar and role accuracy, invented dates,
   hallucinated words and invented passages, repetition loops, overconfident fields, inference time and engine RAM,
   overall, per stratum and for multi-calendar photos. Two annotators can be compared (inter-annotator agreement).

**Train/test separation.** Every photo of a grave held out by a frozen benchmark (including retakes that are not in
the benchmark) is *test* data. The training export marks each record with `split` and exports only `train` records
by default (`/api/export?split=train|test|all`).

### Benchmark models built from official weights

`scripts\build-qari.ps1` builds **Qari-OCR 0.4.0** (official NAMAA-Space LoRA merged into official
Qwen/Qwen3-VL-4B-Instruct) and the **Qwen3-VL-4B** control from pinned commits, instead of trusting a third-party GGUF.
Without `-Execute` it only prints the plan. With `-Execute` it creates an isolated build venv, downloads every pinned
file and checks it (SHA-256 / git blob SHA-1, `tools\qari-build\build_manifest.json`), merges with peft, verifies the
merge independently with NumPy (`python -m app.benchmark.provenance verify-merge`), converts with llama.cpp b12776's
own `convert_hf_to_gguf.py`, quantizes to Q4_K_M and writes `PROVENANCE.json`. The app offers a built model only if
that record says every check passed and the files still match its hashes. Download ≈9.2 GB; peak disk ≈30 GB.

## Data integrity rules

* **Originals are never modified, moved or copied.** They are opened read-only, identified by SHA-256, and every
  derived image (thumbnail, preview, full-res JPEG, enhanced view) is written to `data\cache\`. *Import → Verify
  originals* re-hashes all files to prove they are unchanged.
* **Enhancements are non-destructive.** Brightness, contrast, rotation, zoom and invert are CSS view transforms.
  OpenCV enhancements (CLAHE, grayscale + CLAHE, sharpen, emboss, adaptive threshold) produce cached derivative images.
* **No fabricated data.** Each field has an explicit state: `legible`, `partially_legible` (mark illegible segments
  with `[؟]`), `unreadable` or `not_present`. The server rejects text in fields marked unreadable or not present, and
  a photo cannot be verified while any field is unresolved.
* **Ground truth is separate from AI output.** Manual annotations live in `annotations` and model outputs go into
  `predictions`. A value moves from a prediction into an annotation only through an explicit, audited human decision.
  Exports read only verified rows from `annotations`.
* **Audit trail.** Every save is recorded in `annotation_revisions`. Editing a verified record automatically returns it
  to *In progress*. Optimistic versioning prevents two windows from overwriting each other.

## Workflow

`pending` → (first edit, autosaved after 0.7 s) → `in_progress` → **Verify** (researcher/admin) → `verified`.
For assigned photos: … `in_progress` → **Submit** → review → **Approve** (= verify) or **Return** (see *Accounts, roles
and review*).

Shortcuts on the Annotate page: `Alt+←/→` previous/next · `Ctrl+S` save now · `Ctrl+Enter` verify & next (annotators:
submit & next; reviewers: approve) ·
viewer: `+`/`-` zoom, `0` fit, `R` / `Shift+R` rotate, scroll to zoom, drag to pan. Zooming past 160 % loads the
full-resolution image.

## Export format

**Export** downloads verified records as JSONL (one per line) or JSON (with dataset metadata) and saves a copy to
`data\exports\`, optionally filtered by language or cemetery. Absolute local paths are never exported. Each record:

```jsonc
{
  "id": "033240326d0c8668",            // first 16 hex chars of the image SHA-256 (unique across cemeteries)
  "schema_version": "1.5", "source": "manual_ground_truth",
  "split": "train",                    // "test" for every photo of a benchmark (draft or frozen) and its graves
  "cemetery": "Sheikh Badr", "language": "arabic",
  "image": { "file_name": "...", "relative_path": "...", "sha256": "...", "width": 4284, "height": 5712, "format": "HEIF",
             "iphone_variant": null, "duplicate_file_names": [] },
  "ground_truth": {
    "full_name":   { "value": "…", "state": "legible" },
    "birth_date":  { "value": null, "state": "unreadable", "calendar": "unknown" },
    "death_date":  { "value": "…", "state": "legible", "calendar": "hijri" },
    "inscription": { "value": "…\n…", "state": "partially_legible" },
    // "grave_id" appears only for records where it was entered; it is no longer collected
    "grave_id":    { "value": null, "state": "not_present" },
    "additional_dates": [ { "role": "death", "calendar": "gregorian", "value": "…", "state": "legible" } ]
  },
  "notes": null,
  "annotation": { "annotator": "aya", "verified_by": "rana", "version": 3, "verified_at": "…",  // transcriber / reviewer
                  "ai_assisted_fields": ["death_date"],    // fields that came from an AI draft or an accepted/corrected AI suggestion
                  "legacy_assisted_fields": ["full_name"] } // fields a human took (accepted/edited) from the legacy file
}
```

Arabic text is stored exactly as typed. The only normalisation is Unicode NFC and trimming trailing whitespace.

## Architecture

```
backend/                     FastAPI + SQLite + Pillow/pillow-heif + OpenCV
  app/main.py                app factory (default-deny auth dependency, audit + security-header middleware,
                             admin bootstrap, automatic backups), serves the built frontend
  app/security.py            authenticate (session cookie, CSRF, Origin), role guards, audit & header middleware
  app/services/auth.py       scrypt passwords, policy, accounts, sessions, rate limiting, audit writer, bootstrap
  app/services/workflow.py   assignments, visibility rules, edit locks, submit / approve / return, progress
  app/services/backups.py    online backup + integrity check + SHA-256, list, prune, restore
  app/manage.py              command-line administration (scripts\manage.ps1, scripts\restore-db.ps1)
  app/config.py              paths & settings (env overrides: TOMBSTONE_DATA_DIR, TOMBSTONE_PHOTO_DIR, TOMBSTONE_COLLECTION_DIR,
                             TOMBSTONE_WARM_CACHE, and the security settings above)
  app/db.py                  schema v7 + in-place migrations (DB backed up to data/backups first):
                             ai_jobs, ai_job_items, ai_usage, ai_drafts (append-only),
                             users, sessions, login_attempts, assignments, annotation_locks, audit_log (append-only),
                             cemeteries, photos, photo_sources, annotations (+language, +additional_dates),
                             annotation_revisions, predictions (+cache key, stats), prediction_reviews,
                             inventory_scans, import_exclusions, benchmarks, benchmark_items (frozen ⇒ immutable
                             via triggers), benchmark_imports, benchmark_references, benchmark_runs, grave_links,
                             legacy_batches / legacy_records / legacy_fields (immutable) / legacy_reviews (append-only)
  app/services/legacy.py     legacy import, panel data, per-field review, benchmark protection, coverage
  app/services/inventory.py  read-only collection inventory (counts, duplicates, iPhone pairs)
  app/schemas.py             Pydantic models + field-state integrity rules
  app/services/importer.py   folder scan, SHA-256, metadata probe, relink moved folders
  app/services/imaging.py    HEIC/JPG/PNG decode, derived-image cache, OpenCV enhancements
  app/services/annotations.py  save / verify / reopen / revisions (status lifecycle)
  app/services/export.py     JSON / JSONL of verified ground truth only
  app/services/warmer.py     background thumbnail/preview generation
  app/predictions/           provider interface + registry; qwen_local.py (Qwen3.5-4B provider),
                             llama_server.py (engine process, streaming, cancel, RAM), extraction.py
                             (prompt, JSON schema, parser), qwen_manifest.json (pinned files + SHA-256)
  app/benchmark/             service.py (select, freeze, verify), graves.py (same-grave detection, train/test split),
                             transfer.py (blind ZIP, reference import), evaluation.py (runs, scoring), scoring.py
                             (CER/WER, names, dates, hallucination), provenance.py (file + LoRA-merge verification)
  app/predictions/ocr_vlm.py plain-OCR benchmark arms (Qari-OCR 0.4.0, Qwen3-VL-4B), gated on PROVENANCE.json
  app/services/inference.py  single-photo background extraction jobs (local model; used by benchmark runs)
  app/services/reviews.py    accept / reject / correct one predicted value (audited, never on verified)
  app/services/ai_bulk.py    bulk AI transcription: eligibility, draft writing, quota ledger, persistent job worker
  app/predictions/gemini.py  Gemini transcriber (official google-genai SDK), key lookup, error classification
  app/routers/ai_bulk.py     /api/ai/bulk/* (overview, preview, jobs, pause / resume / stop / retry, key)
  app/routers/               REST API (/api/...): auth, admin, work (my work, locks, submit, review), photos,
                             dashboard, ai, benchmark, legacy. Interactive docs only with TOMBSTONE_API_DOCS=1.
  tests/                     pytest suite (synthetic HEIC/JPG/PNG fixtures + read-only real-photo smoke test;
                             test_auth.py and test_workflow.py cover security, isolation and the review workflow)
frontend/                    React 19 + TypeScript + Vite + Tailwind 4
  src/pages/                 Login, Dashboard / My work, Library, Annotate, Review, Collection, Export, Benchmark,
                             AI models, Account, admin/ (Team & assignments, Accounts, Activity log, Backups)
  src/auth.tsx, api.ts       session state, CSRF header, sign-in-again dialog on 401
  src/components/            ImageViewer, FieldEditor (RTL), Layout/sidebar (role-filtered), Toast, StatusBadge
  src/hooks/useAnnotationEditor.ts  debounced, serialised, version-checked autosave (lock, retry, read-only)
  src/lib/annotation.ts      field rules shared by UI and tests
data/                        (git-ignored) tombstone_studio.db, cache/, exports/, backups/
scripts/                     setup.ps1, start.ps1, dev.ps1, test.ps1, manage.ps1, restore-db.ps1, install-qwen.ps1, build-qari.ps1
docs/DEPLOYMENT.md           hosting options, costs and the recommended zero-cost architecture
tools/qari-build/            pinned build manifest, requirements and merge script for the benchmark models
```

### Adding a model

Implement `app.predictions.PredictionProvider` (`is_available()`, `predict(image_path, ctx, options)`, optional
`cache_key()`) and call `registry.register(...)`. `POST /api/photos/{id}/extract {"provider": ...}` runs it as a
background job and stores the result in `predictions`, never in `annotations`.

## Backups

All annotation work, accounts, assignments and the audit log are in `data\tombstone_studio.db`. Photographs are not in
the database and are never modified.

* **Automatic:** every 24 h while the server runs, `data\backups\tombstone_studio_auto_*.db`. It is made with SQLite's online
  backup API (safe while people work), checked with `PRAGMA integrity_check`, and has a `.sha256` sidecar. The newest 14 are kept.
  Manual, migration and pre-restore backups are never pruned.
* **Manual:** *Administration → Backups → Back up now* (also download there), or `scripts\manage.ps1 backup`.
* **Restore:** stop the server, then `scripts\restore-db.ps1 -Backup <file>`. It refuses while the server answers, checks
  the backup, saves the current database as `*_pre_restore_*.db` first, then migrates the restored copy to the current
  schema. Not possible from the browser on purpose.
* **Off-site:** keep an encrypted copy elsewhere (see `docs\DEPLOYMENT.md`). Backups contain password hashes and all
  research data.

The cache can be deleted at any time and is regenerated on demand.
