# Legacy ground truth: matching report

Generated 2026-11-28 by `tools/legacy-gt/analyze.py` + `make_report.py`. **Read-only analysis.** The database was opened with
`mode=ro`, no photograph was opened, nothing was written to `data/`. Source: `arabic gravestones ground truth.txt`
(UTF-8 with BOM, 782 lines, 137,015 bytes).

## 1. Headline

| | |
|---|---|
| Records in the file | **391** (every record has an `image:` line and a `groundtruth:` line; 0 duplicate paths) |
| Matched to a library photo | **371** records, all by exact folder + file name (tier 1) → **368 distinct photos** |
| Unmatched records | **20**: all are `_2`…`_6` sibling files that do not exist in our library or on disk |
| Library photos with a legacy record | **368 of 486**: every one of the 368 non-Nazareth photos |
| Library photos with **no** legacy record | **118**: exactly the 118 Nazareth English Hospital photos (the file has no Nazareth folder) |
| Total fields in the file | 3531 (all preserved verbatim in `gt_fields_long.csv`) |
| Photos with two legacy records (duplicate source files) | 3: all three have **conflicting** values (section 4) |
| Existing human annotations that could conflict | **0**. All 486 `annotations` rows are `pending` and empty; 0 `prediction_reviews`; 0 verified |
| Benchmark photos with legacy ground truth | **14 of 20** (the 6 Nazareth ones have none) |
| Records with ≥1 quality flag | 270 of 391 (most are cosmetic whitespace) |

### Six findings that matter for the research

1. **The file is a catalogue-derived metadata set, not a transcription set.** In 366 of the
   367 records whose file name carries a label, `firstName` + `lastName` are identical (after Arabic
   normalisation) to the catalogue label; 1 more overlaps partially. Our own rules say catalogue labels are *not* transcriptions,
   so these names cannot be assumed to have been read from the stone. The only record whose file name has no label but which
   has a name is `Uzair Rumana Rumat A-Heib/17009.jpg`, and its name (عزام) is in Arabic script and matches the Arabic text in
   its epitaph, which makes it the single clearly label-independent name in the file.
2. **Almost all names are Hebrew-letter renderings of Arabic names.** Daburiya 44/44, Beit Jann 54/54, Kfar Manda 37/37,
   Horfeish 17/17, Shfaram + Shfaram Muslim 24/25 (one record has no name) have names in Hebrew script. Only Maghar Mosque (19/19) has Arabic-script names, plus two single records (British Haifa, Uzair `17009`).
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
| T1 | normalised (NFC, case/whitespace-folded) cemetery folder + file name equals a `photo_sources.path` tail (all 496 source rows, so byte-identical duplicate copies and the `arabic gravestones extra` folder count) | 371 |
| T2 | same folder + stem, extension or whitespace differs | 0 |
| T3 | same folder + catalogue number only | 0 |
| T4 | catalogue number in another folder | 0 |
| none | no candidate | 20 |

No ambiguous match (0). The GT folder equals the photo's assigned cemetery for all 371 matched records
(0 cemetery conflicts). The 118 `C:\TombstoneAI\photos final\IMG_*.HEIC` photos cannot match by name: they sit in a folder the
file never mentions, and the file has no hashes. They stay unmatched on purpose. We do not infer a match from image content.

## 3. Match result per cemetery

| Cemetery | Library photos | Photos with legacy record | GT records | GT unmatched | Photos without record |
|---|---|---|---|---|---|
| Akko | 1 | 1 | 1 | 0 | 0 |
| Beit Jann | 53 | 53 | 55 | 1 | 0 |
| British Haifa (Jaffa Road) Cemetery | 2 | 2 | 7 | 5 | 0 |
| Daburiya | 44 | 44 | 45 | 1 | 0 |
| Degania A | 1 | 1 | 1 | 0 | 0 |
| Eilabun | 1 | 1 | 1 | 0 | 0 |
| Halot Majdal Shams | 1 | 1 | 1 | 0 | 0 |
| Horfeish | 17 | 17 | 17 | 0 | 0 |
| Julis | 1 | 1 | 1 | 0 | 0 |
| Kfar Manda | 36 | 36 | 38 | 1 | 0 |
| Maghar Mosque | 19 | 19 | 19 | 0 | 0 |
| Majdal Shams | 3 | 3 | 3 | 0 | 0 |
| Menahamia | 1 | 1 | 1 | 0 | 0 |
| Muslim cemetery Nazareth near English Hospital | 118 | 0 | 0 | 0 | 118 |
| Nazareth Old Muslim | 1 | 1 | 1 | 0 | 0 |
| Old Tiberias Christian | 28 | 28 | 36 | 8 | 0 |
| Rosh Pinna | 1 | 1 | 2 | 1 | 0 |
| Sheikh Badr | 112 | 112 | 114 | 2 | 0 |
| Shfaram | 14 | 14 | 15 | 1 | 0 |
| Shfaram Muslim | 11 | 11 | 11 | 0 | 0 |
| Silwan Martyrs | 1 | 1 | 1 | 0 | 0 |
| Unknown cemetery | 1 | 1 | 1 | 0 | 0 |
| Uzair Rumana Rumat A-Heib | 18 | 18 | 19 | 0 | 0 |
| Yarka | 1 | 1 | 1 | 0 | 0 |
| **Total** | 486 | 368 | 391 | 20 | 118 |

(The Old Tiberias folder holds 36 GT records for 28 library photos because 8 records are `_2` siblings. See section 4.)

### Unmatched records (20)

| GT line | Path (AG = arabic gravestones) | Result | On disk in collection | Photo id |
|---|---|---|---|---|
| 82 | AG/Old Tiberias Christian/14801_2.jpg | no match | no |  |
| 94 | AG/Old Tiberias Christian/14804_2 - מרתא,مرتا،merta אלבולס،البولص،alboulos.jpg | no match | no |  |
| 109 | AG/Old Tiberias Christian/14808_2 - الياس,אלאיס,Elias جريس,גרייס,jeries.jpg | no match | no |  |
| 115 | AG/Old Tiberias Christian/14809_2.jpg | no match | no |  |
| 121 | AG/Old Tiberias Christian/14810_2 - סארא,SARA,سارا גהשאן,Jahshan,جهشان.jpg | no match | no |  |
| 142 | AG/Old Tiberias Christian/14816_2 - אליאס,Elias,الياس אלחדאד,Haddad,حداد.jpg | no match | no |  |
| 151 | AG/Old Tiberias Christian/14818_2 - Hane,حنى,חאני khoury,خوري ,חורי.jpg | no match | no |  |
| 160 | AG/Old Tiberias Christian/14820_2 - וליד،وليد.jpg | no match | no |  |
| 193 | AG/Sheikh Badr/16242_2 - שמואל אריה.jpg | no match | no |  |
| 295 | AG/Sheikh Badr/16277_2 - משה חי נחמה.jpg | no match | no |  |
| 637 | AG/Daburiya/16760_2 - חאלד ראשד.jpg | no match | no |  |
| 790 | AG/Beit Jann/16635_2 - סעיד קבלאן.jpg | no match | no |  |
| 895 | AG/Shfaram/16940_2 - עפאף עקול.jpeg | no match | no |  |
| 952 | AG/Kfar Manda/16866_2 - קאסם חלף.jpg | no match | no |  |
| 1141 | AG extra/Rosh Pinna/9709_2 - גרצונה מימון.jpg | no match | no |  |
| 1156 | AG extra/British Haifa (Jaffa Road) Cemetery/19200_2 - يوسف شيحا.jpg | no match | no |  |
| 1159 | AG extra/British Haifa (Jaffa Road) Cemetery/19200_3 - يوسف شيحا.jpg | no match | no |  |
| 1162 | AG extra/British Haifa (Jaffa Road) Cemetery/19200_4 - يوسف شيحا.jpg | no match | no |  |
| 1165 | AG extra/British Haifa (Jaffa Road) Cemetery/19200_5 - يوسف شيحا.jpg | no match | no |  |
| 1168 | AG extra/British Haifa (Jaffa Road) Cemetery/19200_6 - يوسف شيحا.jpg | no match | no |  |

Searched by exact name in `%USERPROFILE%\Downloads` and `C:\TombstoneAI`: **0 found**. These photographs
were never in our collection copy. The 5 British Haifa `19200_2…_6` records live under `arabic gravestones extra/`; our collection holds only `19200` and `19223` for that cemetery.

## 4. Duplicate source files and conflicting records

### 4a. Three photos have two legacy records (byte-identical files under different catalogue names)

These are the three duplicate pairs already listed in CLAUDE.md. Each pair is a real conflict at record level:

**Photo 126** (Beit Jann): `16404 - וסים קבלאן.jpg` vs `16419 - ואסים קבלאן.jpg`

| field | record A | record B |
|---|---|---|
| deathCircumstances | <absent> | נפל בעת מילוי תפקידו |
| fatherName | עאדל | עאדל  |
| firstName | וסים | ואסים |
| locationBirth | בית גן  | <absent> |
| paintingOrSculptures | פסל הצבא הישראלי | <absent> |

**Photo 248** (Kfar Manda): `16869 - גאזי עודה.jpg` vs `16870 - חאלד עודה.jpg`

| field | record A | record B |
|---|---|---|
| age | <absent> | 20 |
| birthDay | <absent> | 20 |
| birthMonth | <absent> | 11 |
| birthYear | <absent> | 1999 |
| deathCircumstances | <absent> | מחלה |
| deathDay | <absent> | 20 |
| deathMonth | <absent> | 12 |
| deathYear | <absent> | 2019 |
| fatherName | <absent> | גאזי |
| firstName | גאזי | חאלד |
| location | 3 | <absent> |
| locationBirth | <absent> | ישראל |
| motherName | <absent> | חנאן |
| placeOfDeath | <absent> | בבית |

**Photo 469** (Uzair Rumana Rumat A-Heib): `16989 - עזאם פלאח.jpg` vs `17009.jpg`

| field | record A | record B |
|---|---|---|
| age | 24 | <absent> |
| deathCircumstances | גופתו של הצעיר נמצאה במסילת המים בשדת א… | <absent> |
| epitaph | <absent> | الفاتحة المرحوم عزام احمد حسن فلاح ولد … |
| fatherName | אחמד | احمد |
| firstName | עזאם | عزام |
| lastName | פלאח | فلاح |
| locationBirth | רמת אל-הייב | <absent> |
| personalMemories | לקרוא את סורת אל-פאתחה על נשמתו | <absent> |
| placeOfDeath | שדת אל-בטוף | <absent> |

Reading of the conflicts (nothing is resolved or merged):
- **Beit Jann 16404/16419 (photo 126):** same person, spelling variant וסים/ואסים; each record holds facts the other lacks
  (`deathCircumstances` vs `locationBirth` + `paintingOrSculptures`). Complementary, not contradictory, apart from the spelling.
- **Kfar Manda 16869/16870 (photo 248):** two *different persons* (גאזי and חאלד; 16870's father is גאזי) are catalogued on one
  image. Either the stone names both, or one catalogue entry is wrong. Cannot be decided from the file.
- **Uzair 16989/17009 (photo 469, a benchmark photo):** Hebrew-letter record vs Arabic-script record of one person. The two agree
  on the dates (epitaph ٢٠٠٩/٧/٨ ↔ death 8/7/2009; birth ٦/٦/١٩٨٥ ↔ 6/6/1985) and the father (احمد ↔ אחמד).

### 4b. GT-only sibling records (20)

| GT record | Primary photo in library | vs primary record |
|---|---|---|
| Old Tiberias Christian/14801_2.jpg | 309 | identical |
| Old Tiberias Christian/14804_2 - מרתא,مرتا،merta אלבולס،البو | 312 | identical |
| Old Tiberias Christian/14808_2 - الياس,אלאיס,Elias جريس,גריי | 316 | identical |
| Old Tiberias Christian/14809_2.jpg | 317 | identical |
| Old Tiberias Christian/14810_2 - סארא,SARA,سارا גהשאן,Jahsha | 318 | identical |
| Old Tiberias Christian/14816_2 - אליאס,Elias,الياس אלחדאד,Ha | 324 | identical |
| Old Tiberias Christian/14818_2 - Hane,حنى,חאני khoury,خوري , | 326 | identical |
| Old Tiberias Christian/14820_2 - וליד،وليد.jpg | 328 | identical |
| Sheikh Badr/16242_2 - שמואל אריה.jpg | 338 | identical |
| Sheikh Badr/16277_2 - משה חי נחמה.jpg | 371 | identical |
| Daburiya/16760_2 - חאלד ראשד.jpg | 221 | identical |
| Beit Jann/16635_2 - סעיד קבלאן.jpg | 173 | identical |
| Shfaram/16940_2 - עפאף עקול.jpeg | 464 | identical |
| Kfar Manda/16866_2 - קאסם חלף.jpg | 247 | identical |
| Rosh Pinna/9709_2 - גרצונה מימון.jpg | 124 | identical |
| British Haifa (Jaffa Road) Cemetery/19200_2 - يوسف شيحا.jpg | 120 | identical |
| British Haifa (Jaffa Road) Cemetery/19200_3 - يوسف شيحا.jpg | 120 | identical |
| British Haifa (Jaffa Road) Cemetery/19200_4 - يوسف شيحا.jpg | 120 | identical |
| British Haifa (Jaffa Road) Cemetery/19200_5 - يوسف شيحا.jpg | 120 | identical |
| British Haifa (Jaffa Road) Cemetery/19200_6 - يوسف شيحا.jpg | 120 | identical |

All 20 siblings carry values **identical** to their primary record. They add no information and
no conflict, but they show that these graves were photographed more than once. Siblings whose primary is a benchmark photo:
**0**.

### 4c. Conflicts with our own data

- Human annotations: none exist, so nothing can conflict. CLAUDE.md says the original 118 annotations were "preserved". There
  was no annotation content in them to preserve (`status=pending`, all text and state fields empty).
- AI predictions (4, photos 60, 281, 122 ×2; informational only, all three photos are excluded from the benchmark): for
  **photo 281** (Maghar `13348`) the legacy record says death 16/12/1991, father محمد علي; the Qwen prediction read
  ١٧-١٢-١٩٩٦ plus 1956/1996. They disagree and **neither is verified**. For photo 122 (Degania A `14939`) the legacy record has the
  Hebrew date, parents and an epitaph that the model missed; 1939/2019 agree. Photo 60 has no legacy record.

## 5. Which fields are available

Count of records and of distinct photos (union over duplicate records) that have each field:

| Field | Records (391) | Photos (368) | What kind of statement |
|---|---|---|---|
| `firstName` | 368 | 347 | name (person) |
| `lastName` | 360 | 340 | name (person) |
| `fatherName` | 314 | 297 | name (person) |
| `motherName` | 108 | 105 | name (person) |
| `maidenName` | 31 | 30 | name (person) |
| `nickname` | 23 | 22 | name (person) |
| `birthDay` | 131 | 127 | date (numeric, Gregorian-style; calendar NOT recorded) |
| `birthMonth` | 133 | 129 | date (numeric, Gregorian-style; calendar NOT recorded) |
| `birthYear` | 217 | 202 | date (numeric, Gregorian-style; calendar NOT recorded) |
| `deathDay` | 228 | 214 | date (numeric, Gregorian-style; calendar NOT recorded) |
| `deathMonth` | 229 | 215 | date (numeric, Gregorian-style; calendar NOT recorded) |
| `deathYear` | 248 | 230 | date (numeric, Gregorian-style; calendar NOT recorded) |
| `age` | 190 | 179 | age (stated or derived; provenance unknown) |
| `jewishBirthDay` | 10 | 10 | date (Hebrew calendar, Hebrew letters) |
| `jewishBirthMonth` | 11 | 11 | date (Hebrew calendar, Hebrew letters) |
| `jewishBirthYear` | 11 | 11 | date (Hebrew calendar, Hebrew letters) |
| `jewishDeathDay` | 115 | 112 | date (Hebrew calendar, Hebrew letters) |
| `jewishDeathMonth` | 116 | 113 | date (Hebrew calendar, Hebrew letters) |
| `jewishDeathYear` | 116 | 113 | date (Hebrew calendar, Hebrew letters) |
| `deathTextDay` | 1 | 1 | date written in words on the stone (Hebrew) |
| `deathTextMonth` | 1 | 1 | date written in words on the stone (Hebrew) |
| `deathTextYear` | 1 | 1 | date written in words on the stone (Hebrew) |
| `epitaph` | 65 | 52 | free text: stone text AND translations mixed in one value |
| `secondaryGrave` | 4 | 3 | free text: memorial for another person (stone text? unverified) |
| `location` | 99 | 97 | cemetery plot / section (register info or stone? unverified) |
| `locationBirth` | 96 | 95 | biographical (place of birth) |
| `placeOfDeath` | 35 | 34 | biographical (place of death) |
| `deathCircumstances` | 94 | 92 | biographical (cause of death) |
| `profession` | 24 | 22 | biographical (profession / title) |
| `personalMemories` | 30 | 24 | biographical / commentary (not on the stone) |
| `paintingOrSculptures` | 64 | 61 | visual description of ornament (may contain stone text) |
| `symbols` | 33 | 22 | visual description of symbols |
| `immigrationYear` | 6 | 5 | biographical |
| `immigrationMonth` | 1 | 1 | biographical |
| `immigrationDay` | 1 | 1 | biographical |
| `does not contain text` | 17 | 16 | legacy flag: stone has no text (NOT `not_present`) |

### Missing relative to what the annotation schema needs

- language (arabic/hebrew/mixed) - no such field in the file
- calendar of each date (hijri/gregorian/hebrew) - no such field; Hebrew dates are separate jewish* fields, but Gregorian-looking numbers may be Hijri
- inscription transcription - only `epitaph` (65 records), mixed with translations
- per-field legibility state (legible / partially_legible / unreadable / not_present)
- grave_id (plot number is only free text in `location`)
- annotator, timestamp, verification (no provenance for who produced the file)

Records missing core fields (matched photos): no `fatherName` 54, no `firstName` 6,
no `lastName` 8. Death year is present for 230 photos and Hebrew death year for
113. 33 photos have neither a Gregorian nor a Hebrew death year (mostly the Old Tiberias stones without text).

**17 records say `does not contain text`** (16 Old Tiberias photos + the sibling `14809_2`). This is a legacy statement, not
a `not_present` state per field. It must not be translated into `inscription_state=not_present` automatically; a human decides.

## 6. Inscription text vs translation vs biography

The file has no markers for provenance, so classes below are **assigned by field type and script, as a labelling aid, not as a
finding about the stone**. Every one of the 3,531 fields is exported verbatim with its class in `gt_fields_long.csv`.

| Class | Fields |
|---|---|
| DATE/AGE (calendar not recorded) | 1376 |
| NAME | 1170 |
| DATE (Hebrew calendar) | 382 |
| BIOGRAPHICAL / COMMENTARY (not on the stone) | 287 |
| PLOT / LOCATION | 99 |
| VISUAL DESCRIPTION | 97 |
| EPITAPH (single script; stone text candidate) | 51 |
| NAME (multi-script transliteration list) | 34 |
| STATEMENT (legacy flag, not a transcription) | 17 |
| EPITAPH MIXED (stone text + translation) | 14 |
| STONE TEXT CANDIDATE (secondary memorial) | 4 |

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

Epitaph structure: hebrew: 40, arabic: 10, arabic+hebrew+latin: 9, arabic+hebrew: 5, latin: 1.

Epitaphs mixing scripts (14), segmented by script run:

| Record | Photo | Segments (script-run)  |
|---|---|---|
| Old Tiberias Christian/14804 - מרתא,مرتا،m | 312 | [hebrew] כתוב על האבן: ‖ [arabic] هنا راقدة بالرّب المرحومة مرت… ‖ [hebrew] כאן שוכבת מרתה בת יוסף אל-בול… |
| Old Tiberias Christian/14804_2 - מרתא,مرتا | GT-only | [hebrew] כתוב על האבן: ‖ [arabic] هنا راقدة بالرّب المرحومة مرت… ‖ [hebrew] כאן שוכבת מרתה בת יוסף אל-בול… |
| Old Tiberias Christian/14808 - الياس,אלאיס | 316 | [arabic] هذا قبر الفقير الياس الجريس ت… ‖ [hebrew] זהו קברו של אליאס אל-ג'ריס המ… ‖ [latin] This is the grave of the poor… |
| Old Tiberias Christian/14808_2 - الياس,אלא | GT-only | [arabic] هذا قبر الفقير الياس الجريس ت… ‖ [hebrew] זהו קברו של אליאס אל-ג'ריס המ… ‖ [latin] This is the grave of the poor… |
| Old Tiberias Christian/14810 - סארא,SARA,س | 318 | [arabic] هذا ضريح المرحوم ساره اسكندر … ‖ [hebrew] זהו קברו של הנפטר שרה איסקנדר… ‖ [latin] This is the tomb of the decea… |
| Old Tiberias Christian/14810_2 - סארא,SARA | GT-only | [arabic] هذا ضريح المرحوم ساره اسكندر … ‖ [hebrew] זהו קברו של הנפטר שרה איסקנדר… ‖ [latin] This is the tomb of the decea… |
| Old Tiberias Christian/14812 - חליל,khalil | 320 | [arabic] خليل سليمان ريثوني ولد في صفد… ‖ [hebrew] הוא נולד בצפת בשנה 1860 נפטר … ‖ [latin] He was born in Safed in the y… |
| Old Tiberias Christian/14816 - אליאס,Elias | 324 | [arabic] هذا خير المرحوم الياس الحداد … ‖ [hebrew] זהו הטוב שבנפטר אליאס אל-חדד,… ‖ [latin] This is the best of the decea… |
| Old Tiberias Christian/14816_2 - אליאס,Eli | GT-only | [arabic] هذا خير المرحوم الياس الحداد … ‖ [hebrew] זהו הטוב שבנפטר אליאס אל-חדד,… ‖ [latin] This is the best of the decea… |
| Old Tiberias Christian/14818 - Hane,حنى,חא | 326 | [arabic] هنا ترقد بالرٌب حنى شكر الخور… ‖ [hebrew] כאן שוכבת חאני שקר חורי נולדה… ‖ [latin] Here lies Hani shakr Khoury B… |
| Old Tiberias Christian/14818_2 - Hane,حنى, | GT-only | [arabic] هنا ترقد بالرٌب حنى شكر الخور… ‖ [hebrew] כאן שוכבת חאני שקר חורי נולדה… ‖ [latin] Here lies Hani shakr Khoury B… |
| Halot Majdal Shams/16947 - סעיד אלספדי.jpe | 224 | [hebrew] הגופה נטמנה במקום בו מתפללים … ‖ [mixed] "خلوة/חלוה" |
| Uzair Rumana Rumat A-Heib/17024 - מרעי פלא | 483 | [arabic] الله يرحمك.. ‖ [hebrew] לקרוא את סורת אל-פאתחה על נשמ… |
| Akko/17026 - ג'סאן קנפאני.jpg | 119 | [hebrew] לקרוא את סורת אל-פאתחה על נשמ… ‖ [arabic] الله يرحمك.. |

Segment 1 is presumed to be the stone's own text only because `כתוב על האבן` ("written on the stone") or the script of the stone
says so. For 17024/17026/16947 the Hebrew segments are *commentary*, not translations. This split is a heuristic and needs human confirmation per record.

## 7. Contradictions and data-quality flags

| Check | Class | Records | Meaning |
|---|---|---|---|
| age_mismatch | CONTRADICTION | 5 | stated age differs from death year minus birth year by more than 1 |
| hebrew_vs_gregorian_DAY_MONTH_SWAPPED | CONTRADICTION | 1 | Hebrew date converts to a Gregorian date that matches only if day and month are swapped |
| hebrew_vs_gregorian_INCONSISTENT | CONTRADICTION | 1 | Hebrew date and Gregorian date denote different days |
| double_space_inside | FORMAT | 7 | value has a double space |
| trailing_or_leading_space | FORMAT | 326 | value has leading/trailing space (kept verbatim; normalise only for comparison) |
| hebrew_date_only_no_gregorian_info | INFO | 117 | Hebrew-calendar year with no Gregorian counterpart in the record (normal for Sheikh Badr; cannot be cross-checked) |
| statement_no_value | LEGACY STATEMENT | 17 | `does not contain text` (no key/value) |
| descriptive_field_holds_text | MISPLACED | 2 | Arabic sentence stored in a descriptive field (looks like inscription text) |
| location_holds_other_info | MISPLACED | 1 | plot field also holds death details |
| day_without_month | MISSING | 1 | birth day present, birth month and year absent |
| month_without_year | MISSING | 2 | month present but no year |
| no_father_name | MISSING | 54 | has firstName but no fatherName (often legitimately absent on the stone) |
| no_first_name | MISSING | 6 | no firstName (stone without text, or name not recorded) |
| no_last_name | MISSING | 8 | no lastName |
| epitaph_contains_translation_marker | TRANSLATION | 8 | epitaph contains 'written on the stone' / 'This is the …' |
| epitaph_mixes_scripts | TRANSLATION | 14 | epitaph holds stone text plus translations in other scripts |
| multi_script_name | TRANSLATION | 34 | name field contains more than one script |
| name_is_list_or_transliteration | TRANSLATION | 30 | name field is a comma-separated list of the same name in several scripts |

Hebrew ↔ Gregorian cross-check: 125 complete Hebrew dates were converted with an
independently self-tested calendar routine (Rosh Hashana 5785/5760, 20 Nisan 5710, Purim 5784 all correct).
5 agree with the recorded Gregorian date (±1 day), 118 have no Gregorian day to compare, 2 disagree:

- **Photo 439 (benchmark, Sheikh Badr `16346`)**: Hebrew death date כ ניסן תשי = **7 April 1950**, matching the stone as recorded in
  CLAUDE.md (7.4.1950). The record says `deathDay 4, deathMonth 7`, i.e. **day and month swapped**. Importing this verbatim would
  introduce a wrong date.
- **Sheikh Badr `16316`**: Hebrew כח טבת תשיא = 6 Jan 1951, recorded Gregorian 17/12/1950. Different days (17 Dec 1950 would be 8 Tevet 5711).
  Either the Hebrew or the Gregorian value is wrong, or the stone shows something else.
- `age_mismatch` (5): Daburiya/16711 - גמיל מסאלחה.jpeg → age=79 but 2012-1937=75; Beit Jann/16623 - סמיר אסעד.jpg → age=30 but 1983-1961=22; Shfaram/16935 - אחמד אלוני.jpeg → age=50 but 1981-1929=52; Shfaram/16937 - אחמד אבו עטיה.jpeg → age=76 but 2018-1949=69; Kfar Manda/16887 - אבראהים סיף.jpg → age=80 but 2016-1938=78.
- Three Hebrew month spellings (`מרחשון`, `בשבט` ×2) were not in the first lookup; they were added, so no record is left unchecked for that reason.

## 8. The names equal the catalogue labels

| File-name label vs GT name | Records |
|---|---|
| name == catalogue label | 366 |
| no label in file name | 24 |
| partial overlap | 1 |

Because names equal the label in 366 of 367 comparable records, **importing legacy names as annotation values would be equivalent
to pre-filling annotations from file names**, which CLAUDE.md forbids. They are usable as a *hint for a human reviewer* only if the
research lead decides the file's authors read them from the stones (the file does not say who produced it, when, or how). The one partial overlap:
`Kfar Manda/16893 - דר מוחמד חוש` (the label includes a title, "Dr").

## 9. Benchmark overlap and leakage prevention

| Photo | Stratum | Cemetery | File | Legacy GT | GT recs | DB annotation | Key legacy values |
|---|---|---|---|---|---|---|---|
| 24 | calligraphy | Muslim cemetery Nazareth near English Hospital | IMG_6389.HEIC | no | 0 | pending (empty) | — |
| 39 | clear_arabic | Muslim cemetery Nazareth near English Hospital | IMG_6404.HEIC | no | 0 | pending (empty) | — |
| 73 | weathered_arabic | Muslim cemetery Nazareth near English Hospital | IMG_6438.HEIC | no | 0 | pending (empty) | — |
| 109 | clear_arabic | Muslim cemetery Nazareth near English Hospital | IMG_6597.HEIC | no | 0 | pending (empty) | — |
| 116 | weathered_arabic +cal | Muslim cemetery Nazareth near English Hospital | IMG_6614.HEIC | no | 0 | pending (empty) | — |
| 117 | weathered_arabic | Muslim cemetery Nazareth near English Hospital | IMG_6616.HEIC | no | 0 | pending (empty) | — |
| 123 | hebrew | Menahamia | 9554 - פלורה מאיר.jpg | YES | 1 | pending (empty) | firstName=פלורה, lastName=מאיר, jewishDeathYear=תשעד, epitaph=אמא זכרך לא ימוש … |
| 137 | mixed | Beit Jann | 16514 - סאלח חמוד.jpg | YES | 1 | pending (empty) | firstName=סאלח, lastName=חמוד , deathYear=2014 |
| 171 | mixed | Beit Jann | 16630 - חסן סעד.jpg | YES | 1 | pending (empty) | firstName=חסן, lastName=סעד , deathYear=1983 |
| 197 | calligraphy | Daburiya | 16386 - מוחמד עזאיזה.jpg | YES | 1 | pending (empty) | firstName=מוחמד, lastName=עזאיזה, deathYear=2011 |
| 209 | clear_arabic | Daburiya | 16401 - חמדה אטרש.jpg | YES | 1 | pending (empty) | firstName=חמדה, lastName=אטרש, deathYear=2017 |
| 233 | mixed | Horfeish | 16668 - סעיד  שרף.jpg | YES | 1 | pending (empty) | firstName=סעיד , lastName=שרף , deathYear=1982 |
| 270 | clear_arabic | Kfar Manda | 16920 - סבחה זערורה.jpg | YES | 1 | pending (empty) | firstName=סבחה, lastName=זערורה, deathYear=2020 |
| 289 | weathered_arabic | Maghar Mosque | 13356 - صالح عايدي.jpeg | YES | 1 | pending (empty) | firstName=صالح, lastName=عايدي, deathYear=1990 |
| 293 | weathered_arabic | Maghar Mosque | 13360 - اسعد  عبد الرحمن.jp… | YES | 1 | pending (empty) | firstName=اسعد , lastName=عبد الرحمن, deathYear=1999 |
| 356 | hebrew | Sheikh Badr | 16260 - מרים סטרנה רייזה.jpg | YES | 1 | pending (empty) | firstName=מרים סטרנה, lastName=רייזה, jewishDeathYear=תשי, epitaph=פנ (פה נקברה) האש… |
| 439 | hebrew +cal | Sheikh Badr | 16346 - יוסף שרביט.jpg | YES | 1 | pending (empty) | firstName=יוסף, lastName=שרביט, deathYear=1950, jewishDeathYear=תשי, epitaph=הילד |
| 446 | calligraphy | Shfaram Muslim | 16694 - חאלד זיוד.jpeg | YES | 1 | pending (empty) | firstName=חאלד, lastName=זיוד, deathYear=2010 |
| 467 | clear_arabic | Silwan Martyrs | 17003 - מחמד אלעבאסי.jpg | YES | 1 | pending (empty) | firstName=מחמד, lastName=אלעבאסי, deathYear=1972 |
| 469 | clear_arabic | Uzair Rumana Rumat A-Heib | 16989 - עזאם פלאח.jpg | YES | 2 | pending (empty) | firstName=עזאם, lastName=פלאח, deathYear=2009 |

- **14 of 20 benchmark photos have legacy records**: 123, 137, 171, 197, 209, 233, 270, 289, 293, 356, 439, 446, 467, 469.
  The 6 Nazareth HEIC photos (24, 39, 73, 109, 116, 117) have none.
- The three mixed-stratum photos 137, 171, 233 carry names only in Hebrew letters (no epitaph); 123 and 356 have long
  Hebrew-script epitaphs (123's is Arabic dialect written in Hebrew letters, i.e. a transliteration). Photo 469 is the only benchmark photo with an Arabic-script transcription (via its duplicate 17009).
- Same-grave links touching benchmark photos: 39↔60, 171↔172, 233↔241, 244↔270, 265↔270, all **decided `different`**
  by the annotator. Same-grave groups therefore add nothing: the held-out set stays 20 photos (24, 39, 73, 109, 116, 117, 123, 137, 171, 197, 209, 233, 270, 289, 293, 356, 439, 446, 467, 469).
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
`db_photos_without_gt.csv` (118), `legacy_gt_analysis.json` (everything). Reproduce with `backend\.venv\Scripts\python.exe -I -X utf8 tools\legacy-gt\analyze.py` then `make_report.py`.
