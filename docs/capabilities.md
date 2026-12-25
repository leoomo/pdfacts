# Capabilities

What the library can do today, and what is known about the engines it builds
on. Three states are used throughout:

| State | Meaning |
| --- | --- |
| proven | implemented and covered by a test or a recorded run |
| planned | designed, not implemented |
| unknown | not examined |

## Library

| Capability | State | Evidence |
| --- | --- | --- |
| Engine identity (`engine_info`) | proven | `tests/test_engine_info.py` |
| Import boundaries | proven | `tests/test_architecture.py`; the tests fail when the checker is disabled |
| Error types, values that are unknown, the capability table (`PdfactsError`, `Unknown`, `capabilities()`, `require()`) | proven | `tests/test_errors.py`, `tests/test_values.py`, `tests/test_capabilities.py` |
| Fonts installed on the host are ignored (`FONT_POLICY_EMBEDDED_ONLY`) | proven | `tests/test_runtime.py`; the M1 gate: the glyph data of all 104 corpus files identical on macOS arm64, Linux arm64 and Linux x86_64 |
| Opening a document, classification of the input, limits (`open`, `Document`, `Limits`) | proven | `tests/test_open.py`, `tests/test_limits.py`; all 104 corpus files open |
| Page geometry (`PAGE_GEOMETRY`) | proven | `tests/test_pages.py`, including where PDFium draws a rectangle of known position |
| Object numbers of pages (`OBJECT_NUMBERS`), `UserUnit` (`USER_UNIT`) | proven | `tests/test_pages.py`; on the corpus, the pages of both engines correspond on all 467 pages (visible box and rotation). Both values are QPDF's: PDFium exposes neither |
| Rendering a page or a region (`RENDERING`) | proven | `tests/test_render.py`; the first pages of five corpus files gave the same bytes on macOS arm64, Linux arm64 and Linux x86_64 |
| Form fields and widgets (`FORMS`) | proven | `tests/test_forms.py`; on the corpus, 7934 widgets in 75 files with the run-time check passing on all of them, and 6960 terminal fields in 75 files; the M2 gate |
| Paths and images (`GRAPHICS`) | proven | `tests/test_graphics_reader.py`, `tests/test_graphics_shapes.py`, `tests/test_graphics_cases.py`; on the corpus, 63472 paths and 1884 images on 467 pages, their numbers equal to PDFium's own for every page's content and every annotation's appearance; the M3 gate |
| Text: glyphs, words and lines (`TEXT`), by `rules` the glyph source and the grouping: `TextRules.V1` (default), `V2` the codes the content shows, `V3` with the rotated ones | proven | `tests/test_text_rules.py`, `tests/test_text_rules_v2.py`, `tests/test_text_lines_v2.py`, `tests/test_text_lines_v3.py`, `tests/test_text_reader.py`, `tests/test_text_cases.py`, `tests/test_text_angles.py`; on the corpus, V1: 1103908 glyphs, 154208 words and 32496 lines on 467 pages, the glyphs holding PDFium's characters in 104 of 104 files, every value identical on macOS arm64, Linux arm64 and Linux x86_64; the M4a gate; V2: 1139030 glyphs, 155329 words, 31950 lines, the M4b gate; V3: 155720 words, 32099 lines, the rotated glyphs among them (#141's run); every value identical on macOS arm64, Linux arm64 and Linux x86_64; the M5b gate. Each `TextRules.V2` and `V3` glyph's `font_name` and `fill_colour`: `tests/test_text_font_and_colour.py`, `tests/test_gate_m4b.py` |
| Recovering a damaged file (`RECOVERY`) | proven | `tests/test_recovery.py`. Every corpus file with its end damaged six ways (`%%EOF` removed, its last byte cut, cut right after the offset of its last `startxref`, junk, Ctrl-Z or a vertical tab appended) recovered with the geometry of the original. The 32 files with an incremental update, cut 200 bytes into it: 30 refused as ending inside an update; two updates were shorter. Five corpus forms cut at 70 % and 95 %: one of the ten recovered, with the geometry and the form fields of the original; two refused as ending inside an update; seven refused, QPDF finding no `/Kids` in the root of the page tree. All five keep objects in object streams |
| Inspecting a file's structure, encryption and active content (`INSPECTION`) | proven | `tests/test_inspection.py`, `tests/test_inspection_checks.py`, `tests/test_backend_qpdf_structure.py`, `tests/test_backend_qpdf_active_content.py`; on the corpus, the `/Contents` of each of 467 pages as pikepdf reads it apart from pdfacts, its streams and its array, 7 of them indirect arrays, and each of 1287 actions, 1258 entries that name them, 38 XFA streams and 2 embedded files in the object the report names; every value identical on macOS arm64, Linux arm64 and Linux x86_64; the M5a gate |
| Decrypting a file (`DECRYPTION`) | proven | `tests/test_decryption.py`, `tests/test_passwords.py`; the 14 encrypted corpus files decrypted to the same bytes on three platforms, and read by pypdf and by PyMuPDF with the field names and rectangles of the original, 1038 widgets, on each page as many as pikepdf finds, and by pypdf with the 1020 names of the field trees, also after each wrote the file anew; in the 13 with a text field, a value set and read back by each; 82 faults introduced into the results, each refused, and the right result returned, also when written anew by pikepdf; the M5a gate |
| Annotations other than widgets (`ANNOTATIONS`) | proven | `tests/test_annotations.py`; on the corpus, the 118 annotations other than widgets on 81 pages of 55 files — 112 `/Link`, 3 `/Highlight`, 3 `/Popup` — each with its `/Rect`, `/F`, `/Contents`, `/C` colour and the appearance its `/AP` selects, 4 colours, 65 contents and 3 appearances among them, the page's annotation count compared between the engines and held to `max_items_per_page` (#139's run); every value identical on macOS arm64, Linux arm64 and Linux x86_64; the M5b gate |
| Appearance streams of annotations under a byte bound (`appearances()`) | proven | `tests/test_appearance_streams.py`, `tests/test_backend_qpdf_appearances.py`; constructed files, no corpus run recorded (#192) |
| Scripts under a byte bound (`scripts()`) | proven | `tests/test_inspection_actions.py`; on the corpus, compared with what pikepdf reads for the same actions in the 160 forms and general files that open: 754 scripts, 13 `/Fields`, 13 `/Flags`, all equal (PR #232, one platform, not a three-platform gate); `bench/gates/damage.py` calls it on files made from 51 corpus files |
| The edit session (`EditSession`) | proven | `tests/test_edit_session.py`, `tests/test_gate_m5b.py`; on the corpus, the session's equivalence with `decrypt()` and `recover()` in 104 of 104 files (the M5b gate, below) |
| Everything else | planned | [ROADMAP.md](../ROADMAP.md) |

## Milestone M0: install gate

Run on 2026-09-27 with the wheel `pdfacts-0.0.1-py3-none-any.whl`, installed
into an empty environment, followed by `import pdfacts; pdfacts.engine_info()`.

| Platform | Python | Result |
| --- | --- | --- |
| macOS arm64 | 3.13.5 | installed, engines reported |
| Linux x86_64, container `python:3.13-slim`, emulated on an arm64 host | 3.13.15 | installed, engines reported |
| Linux arm64, container `python:3.13-slim` | 3.13.15 | installed, engines reported |
| Linux x86_64, container `python:3.11-slim`, emulated on an arm64 host | 3.11.16 | installed, engines reported |

All four reported pypdfium2 5.13.0, PDFium 153.0.7999.0, pikepdf 10.14.0 and
QPDF 12.4.1.

Not run: Windows, musl-based Linux, native x86_64 hardware.

The minimum Python version was raised to 3.13 after this run. The 3.11 row is
kept as a record of what was run.

## Milestone M1: gate

Run on 2026-09-29 with `bench/gates/run.py` on commit `46f27c6db8fe880fb830ca972b8c0f4a7d1f34b3`, over the 104
files of `bench/corpus/manifest.csv`: glyph data read through PDFium after the
font policy was installed, and page geometry read through `pdfacts.open`.
Every platform reported pypdfium2 5.13.0, PDFium 153.0.7999.0, pikepdf 10.14.0,
QPDF 12.4.1 and the font policy embedded-only.

| Platform | `uname -m` | Python | Files read | Pages | Glyphs | Seconds |
| --- | --- | --- | --- | --- | --- | --- |
| macOS arm64, natively | arm64 | 3.13.5 | 104 | 467 | 1104117 | 13.1 |
| Linux arm64, container `python:3.13.5-slim` | aarch64 | 3.13.5 | 104 | 467 | 1104117 | 19.0 |
| Linux x86_64, container `python:3.13.5-slim`, emulated on an arm64 host | x86_64 | 3.13.5 | 104 | 467 | 1104117 | 25.0 |

| Compared on all three platforms | Files identical |
| --- | --- |
| page geometry | 104 of 104 |
| glyph data, unrounded | 104 of 104 |

No file failed, and no page failed the check that both engines describe it
alike. Glyphs are those the engine did not generate itself. Seconds are the
time the gate script took to read the corpus.

The other parts of the gate are shown by tests on constructed files and by the
architecture check. They ran with `python3 tools/checks.py --all` on commit
`4c91929eda644f66d28107546a182e442b325acd`, the merge of #41 and the last
change to the code of M1. Every check passed: 1218 tests on macOS arm64, and
1217 on Linux arm64 and on Linux x86_64, where one test that needs macOS is
skipped.

| Part of the gate in `ROADMAP.md` | Shown by |
| --- | --- |
| constructed geometry cases | `tests/test_pages.py`, `test_the_geometry_of_every_geometry_case` over the 23 cases of `cases.GEOMETRY`: a plain page, and the same page with its rectangle red; rotation 0, 90, 180 and 270, and -90, 450 and 45 as written; a crop box inside the media box, also rotated, and one larger than it; a media box with a shifted origin and one with reversed corners; the media box, alone and with the rotation, inherited from the root of the page tree; no media box; UserUnit 2, 2.5 and three invalid values; three pages. The value of UserUnit: `test_a_user_unit_that_is_absent_or_a_number_above_zero` and `test_a_user_unit_that_is_not_a_number_above_zero_is_invalid`, and `test_user_unit_does_not_scale_display_space` in `tests/test_geometry.py`. `test_the_ink_is_where_the_geometry_says` checks where PDFium draws; `tests/test_geometry.py` the transforms. An inherited crop box, and values inherited from further up than the parent, are tested on the QPDF side only, in `tests/test_backend_qpdf.py` |
| glyph data identical on three platforms for every corpus file | the run above: 104 of 104 files |
| unrounded digests compared on three platforms, the result deciding the digest | the run above: identical, so exact values are hashed (`docs/conventions.md`, "Digest") |
| invalid input maps to a specific error | `tests/test_open.py`: empty input `EmptyInputError`; a header only `DamagedFileError`; garbage `NotPdfError`, and after a header `DamagedFileError`; a user password not given or wrong `PasswordRequiredError` |
| a truncated file is reported as damaged by `open` and is readable after explicit recovery; a failed recovery is a failure | `tests/test_open.py`: six truncated files, each `DamagedFileError`. `tests/test_recovery.py`: four of them recovered with the pages they kept, each result opening with every page passing the cross-check; a fifth, a rotated page with a crop box, recovered with its geometry (`test_the_geometry_survives_recovery`); the sixth, cut inside the catalog, and a header alone fail with `RecoveryFailedError`; a rewritten file without pages is a `RecoveryFailedError`, not an empty result (`test_the_verification_catches_a_result_without_pages`) |
| the architecture check passes | the step "architecture check" of that run |

A gap found after the gate was set: a file whose last whole revision is
followed by part of a revision opens with the pages of that last whole
revision, without a warning. #32 closed the gap in M2 (#43).

## Milestone M2: gate

Run on 2026-09-30 with `bench/gates/m2.py` on commit `2cb16f131acb9a87e1bf536292bbe6346fac669a`, over the 104
files of `bench/corpus/manifest.csv`: every widget of every file read twice
through `pdfacts.widgets` and once by a referee, a reading of the
dictionaries with pikepdf, independent of pdfacts, and the terminal fields
read twice through `pdfacts.fields`, compared with the referee's count. The referee was
written clean-room, from the texts of issues #36, #38, #39 and #40,
`docs/conventions.md` and `tests/synthetic`, by an author who had not read the
source of pdfacts. pypdfium2 5.13.0, PDFium 153.0.7999.0, pikepdf 10.14.0,
QPDF 12.4.1.

```
104 files, 7934 widgets compared, 0 differences
equal per fact: object 7934, rect 7934, annotation_flags 7934, field_ref 7934, name 7934, partial_names 7934, type 7934, field_flags 7934, label 7934, value 7934, default_value 7934, options 7934, in_form 7934, states 7934, state 7934, export_value 7934, border_colour 7934, background_colour 7934, border 7934
known object 7934, rect 7934, annotation_flags 7934, field_ref 7934, name 7934, partial_names 7934, type 7934, field_flags 7934, label 6517, value 509, default_value 38, options 5, in_form 7934, states 2840, state 2845, export_value 811, border_colour 3918, background_colour 3943, border 3308; in_form true 7934
buttons: checkbox 1665, radio 1180; states equal 2845, state equal 2845, export_value equal 2845
choice fields: 5; options equal 5
unknown: value invalid-in-file 61 (checkbox 54, pushbutton 7)
stable: 104 of 104 files
fields: 6960 in 75 files, equal to the referee's count in 104 of 104 files, 0 differing from a widget's field
```

| Part of the gate in `ROADMAP.md` | Shown by |
| --- | --- |
| widget rectangle, name, type, flags and label equal the file content for every widget in the corpus | the run above, "equal per fact": `rect`, `name`, `type`, `annotation_flags`, `field_flags` and `label` equal the referee's for 7934 of 7934 widgets |
| options and states of radio buttons and check boxes equal the file content | the run above, "buttons": `states`, `state` and `export_value`, the entry of `/Opt` for the widget, equal for 2845 of 2845 radio buttons and check boxes; the options of the 5 choice fields equal as well |
| object references are stable across repeated reads | the run above, "stable": both reads of `widgets()` and of `fields()` equal in 104 of 104 files; `object` and `field_ref` equal the referee's for 7934 of 7934 widgets |

The library under `src/` last changed with #52; the gate's code last changed
on `2cb16f1`, the commit the gate ran on. The merge of #53, `ee420b1`, has the
tree of `fa685c5`, which differs from `2cb16f1` only in the commit named in
the record above. `python3 tools/checks.py --all` passed on `fa685c5`: 1592
tests on macOS arm64, and 1591 on Linux arm64 and on Linux x86_64, where one
test that needs macOS is skipped.

## Milestone M3: gate

Run on 2026-10-01 with `bench/gates/m3.py` on commit
`24caf1e784e0221f709a55a17939a9aaf82eefb8`, on macOS arm64, over the 104 files of
`bench/corpus/manifest.csv`: the paths and images of every page read twice
through `pdfacts.paths` and `pdfacts.images`, each time from the file opened
anew, and their numbers compared, for each page's content and each
annotation's appearance, with PDFium's own count of path and image objects,
forms expanded, read with pypdfium2 apart from pdfacts. pypdfium2 5.13.0,
PDFium 153.0.7999.0, pikepdf 10.14.0, QPDF 12.4.1.

```
104 files, 467 pages, 2960 annotations with facts
page: paths 58665, images 1884, line 12965, rectangle 43204, quad 119, polyline 1461, curves 8401
appearance: paths 4807, images 0, line 47, rectangle 2988, quad 0, polyline 800, curves 1019
unknown: appearance line_width unreadable 99, page fill_colour unreadable 638, page line_width unreadable 4, page stroke_colour unreadable 11
stable: 104 of 104 files
PDFium's own count: equal in 104 of 104 files; not compared: 0 pages, 0 annotations
```

The annotations with facts are those whose appearance holds a path or an
image; PDFium gives objects for 2972 annotations, 12 of them text alone. The
unknown values are those that "Paths and images" in `docs/conventions.md`
names, as their details say: the 649 colours, "a pattern colour or colour space
is set here, and PDFium reports a colour of its own", and the 103 line widths,
"the transform scales the line width unevenly". Since the colours are judged
path by path (2026-10-06), 5 fill colours of the corpus are unknown, "a
pattern colour is set here, and QPDF does not confirm the colour PDFium
reports for the fill", and no stroke colour (measured).

| Part of the gate in `ROADMAP.md` | Shown by |
| --- | --- |
| the rules that turn path segments into lines, rectangles, quads and curves are documented | `docs/conventions.md`, "Paths and images": the five shapes, the first rule that applies, the four corners, and when two numbers are one |
| and covered by constructed cases | `tests/test_graphics_shapes.py`, 34 tests of the rules on segments as given, the tolerance on both sides of it and growing with the numbers among them. `tests/test_graphics_cases.py`, `test_what_every_graphics_case_draws` over the 15 shape cases of `cases.GRAPHICS`, each drawn by a content stream and read through PDFium: `re`, `m l l l h` and `m l l l l h`, each a rectangle; a line; a rectangle turned by 90 degrees, still a rectangle, and a sheared one, a quad; a trapezoid; a corner 2^-11 off, still a rectangle, and 2^-6 off, a quad; an L and an open polyline; curves drawn with `c`, `v` and `y`; two rectangles in one path |
| constructed cases with nested transforms are correct | the same test over four cases: forms nested two deep, each with its `/Matrix` and a `cm` before it; one form drawn twice, the state restored in between; an appearance that draws a form, placed on its `/Rect`; an appearance turned by its `/Matrix` and placed unevenly. The points are the construction's, put into user space by hand |
| constructed cases with repeated images are correct | the same test over five cases: one image placed three times, scaled, turned and mirrored; one image in a form drawn twice; an inline image; an image in an appearance; paths and images in one drawing order, an appearance's last |
| checked apart from pdfacts | `test_the_ink_lies_where_the_case_says`: each of the 19 cases filled in black, rendered by PDFium, has its ink in the box of the points the case gives, within a pixel |

The tests ran with `python3 tools/checks.py --all` on `24caf1e`, the commit
the gate ran on: 2053 tests on macOS arm64, and 2052 on Linux arm64 and on
Linux x86_64, where one test that needs macOS is skipped. The commit that
records the run changes documents only.

### Cost of `written_as` on `paths()` in round 5, measured (2026-12-24, commit `4dc04c8`)

Round 5 replaces deeper reference/generation verification with bounded refusals
(Lead's refuse-over-verify decision). **Lead's cost decision (round 6, 2026-12-24):**
the reviewer profiled this code and found no simple, safe way down to about 1.48×
(the time is in operand checks and token handling), so Lead accepts **about 1.7
times `main` for `paths()`** as the documented price of `written_as`, with
considerable per-file variation (per-file numbers and profile figures below).
No further optimization is pursued on this branch. Measured aggregate ratios
below were 1.61–1.63 by the paired doc command and 1.67 from the simultaneous
three-way means on a shared loaded host (round 4 measured 1.63–1.65 on the same
command).
Baselines pinned by literal commit: current `origin/main`
`bfcf512afede54828c1063269b55a662ead7da92` (which commit
`4dc04c890caa4d48640fedab9bfe811e1894bf1b` contains via merge `cec6409`) and
round 3 `9c6e7fcdd4f0fcf6bfbe91659a6099a7a068ab1b` (`9c6e7fc`), plus round 4
`0af342a` in the `written_as` loss count. Engine pins identical on all
worktrees: pikepdf 10.19.0 (QPDF 12.4.4), pypdfium2 5.16.0 (PDFium
`161.0.8216.0`). Host: Mac16,12, Apple M4, 10 logical cores, macOS 27.2.1,
Python 3.13.5, macOS arm64, **shared and loaded** (see `uptime`/`load1`).
Files: the same 171 files (all 171 SHA-256 verified against manifests, 168 open,
1,566 pages). Timer: identical per-page `process_time()` around `paths(d, i)`
after geometry as below.

Price of the round-5 refusals on the corpus and fields actually compared: on
the corpus (`main` `bfcf512` vs branch), the fields compared for equality were
`paths` (all fields other than `written_as`), `images`, `glyphs` with V1, V2 and
V3, `annotations`, `widgets` (per page), `fields`, `document.warnings` and
Python warnings — **0 differences on those fields** (all 171 files, 168 open,
and input SHA-256 hashes checked against the manifests). `written_as` was
compared separately on all subpaths with **`Unknown` by reason only** (known
values by their `SubpathSource` value; `Unknown` detail strings not compared):
0 known values became `Unknown` because of rule (1) and 0 because of rule (2)
(0 on the forms corpus, 0 on the general corpus; also checked with only one of
(1)/(2) active). `written_as` counts by reason/value were unchanged from
`9c6e7fc` and `0af342a`: forms `rectangle-operator` 38,017, `segments` 32,499,
`unreadable` 488; general `rectangle-operator` 10,928, `segments` 24,873,
`unreadable` 8,604, `engines-disagree` 22. On the 22,000 seeded fuzz page
contents (4,400 constructed files, fresh child processes), the fields compared
were `paths` (fields other than `written_as`), `images`, `glyphs` V2 and
warnings — **0 differences on those fields** from `main` (input hashes matched)
— and `written_as` labels (again with `Unknown` by reason alone) were identical
to `0af342a` (0 known→Unknown, 0 Unknown→known, 0 known→different-known).

**Round-6 corpus check** (the object-stream-container filter refusal added in
round 6, measured on the same 171 hash-verified files): 0 differences on those
pre-existing fields from `main` `bfcf512` or from round-5 commit `f13e4a1`, and
0 `written_as` label changes from round 5 (0 known→Unknown on either corpus; all
`written_as` counts above unchanged).

**Round-7 corpus check** (matching `/Filter` and `/DecodeParms` shape rule and
wholesale refusal when any object stream container fails its direct check,
compared with round-6 commit `2445c1f`'s `src` extracted to a separate path):
all 171 files SHA-256 verified, 104 forms and 64 general files opened (1,566
pages). `written_as` counts by reason/value are unchanged: forms
`rectangle-operator` 38,017, `segments` 32,499, `unreadable` 488; general
`rectangle-operator` 10,928, `segments` 24,873, `unreadable` 8,604,
`engines-disagree` 22. Per-subpath label comparison (`Unknown` by reason only)
shows 0 known→Unknown, 0 Unknown→known and 0 known→different-known changes on
either corpus.

**Round-8 corpus check** (byte-0 PDF header origin required for `written_as`,
`/Filter` and `/DecodeParms` key presence identical in raw and QPDF
dictionaries, and numeric tokens of at most 10 bytes in `/Filter` and
`/DecodeParms`, compared with round-6 commit `2445c1f`'s `src`): all 171 files
SHA-256 verified, 104 forms and 64 general files opened. `written_as` counts
by reason/value are unchanged: forms `rectangle-operator` 38,017, `segments`
32,499, `unreadable` 488; general `rectangle-operator` 10,928, `segments`
24,873, `unreadable` 8,604, `engines-disagree` 22. Per-subpath label comparison
(`Unknown` by reason only) shows 0 known→Unknown, 0 Unknown→known and 0
known→different-known changes on either corpus.

**Round-9 corpus check** (`_HEADER` matching `%PDF-x.y` at byte 0, strict
10-byte integer token reader on all object-stream header number/offset pairs
at container precheck and on `/Contents` values, indirect array bodies and
members bound to their streams, compared with round-8 commit `7e18ac6`'s
`src`): all 171 files SHA-256 verified, 104 forms and 64 general files opened.
`written_as` counts by reason/value are unchanged: forms `rectangle-operator`
38,017, `segments` 32,499, `unreadable` 488; general `rectangle-operator`
10,928, `segments` 24,873, `unreadable` 8,604, `engines-disagree` 22.
Per-subpath label comparison (`Unknown` by reason only) shows 0 known→Unknown,
0 Unknown→known and 0 known→different-known changes vs round 8. Full suite
on round 9's final tree: 7,001 passed.

**Round-10 integration with main `0a0f168` (#220 rule A merged)** (review 200
closure): main `0a0f168` merged into `paths/written-as`, preserving #276's
operand scan and graphics reader and #220's rule A verdict; no separate
identity scan added. Two review-200 regression tests added (`/Kids` and
`/Pages` references of 257 digits give #220's document-wide
`Unknown(ENGINES_DISAGREE)` on `paths()`; short controls keep their exact
`rectangle-operator`/`segments` labels). Conventions strict-integer wording
corrected to review 200's suggested text (main's own conventions lines all
kept, 0 removed lines). Both corpora vs main `0a0f168` (171 SHA-256 verified,
168 files opening on both): **0 differing files** in pre-existing path facts
(every field except `written_as`) and **0 differing files** in warnings after
`open()` or at the end. `written_as` label counts identical to round 9 on both
corpora (forms 38,017 / 32,499 / `unreadable` 488; general 10,928 / 24,873 /
`unreadable` 8,604 / `engines-disagree` 22). Paired `paths()` CPU on both
corpora (5 interleaved alternating rounds × 12 slices, `time.process_time()`
around per-page `paths()` after touching geometry, sequential child processes):
median per-round branch/main ratio **1.47** (1.459 forms, 1.457 general; five
per-round ratios 1.47, 1.52, 1.42, 1.65, 1.45; ratio of median round sums
1.65). Full suite on this round-10 tree: **8,064 passed**.

Per-file variation and profile (reviewer task-156 measurements on
`bfcf512` → `f13e4a1`, five-run median of the summed per-page `process_time`
around `paths()` after geometry for each file):
- Form `53_Buergergeld_Arbeitsbescheinigung.pdf` (6 pages): **56.57 → 95.42 ms**
  (56.6 → 95.4 ms, about 1.69×). A separate `cProfile` run attributed about
  56 ms to page walks and about 25 ms to 121 appearance walks, including about
  32 ms in `_rawvalue`.
- General file `tex-1301.3781v3.pdf` (12 pages): **42.53 → 88.80 ms**
  (42.5 → 88.8 ms, about 2.09×). 64 of 67 profiled walk ms were in
  `_paint_subpaths`, chiefly token handling and operand checks; fresh view
  opening took under 1 ms per file.
The reviewer tried an in-memory fast path for ordinary references with fallback
and hoisting object type constants, with no material gain over eight paired
runs — hence Lead's decision above to document ~1.7× and stop optimizing.

The exact command for the first two runs (`BASE_SRC` set to the pinned
`main` worktree's `src`; `NEW_SRC` set to this branch's `src`; the same command
with `BASE_SRC` set to `9c6e7fc`'s `src` gave `round5 / round3`). Here
`GENERAL_DIR` is the **parent directory that holds `general.csv` and `general/`**
(the script opens `<GENERAL_DIR>/general.csv` and files under `<GENERAL_DIR>/general/`),
and `FORMS_DIR` is the directory holding the 104 forms PDFs:

```bash
BASE_SRC=<main-worktree>/src \
NEW_SRC=<branch-worktree>/src \
FORMS_DIR=<forms-directory> \
GENERAL_DIR=<parent-directory-of-general.csv-and-general> \
uv run python - <<'EOF'
import csv
import importlib.metadata
import json
import os
import pathlib
import platform
import subprocess
import sys
import time

BASE_SRC = os.environ["BASE_SRC"]
NEW_SRC = os.environ["NEW_SRC"]
forms = pathlib.Path(os.environ["FORMS_DIR"])
gdir = pathlib.Path(os.environ["GENERAL_DIR"])
files = [{"path": str(p.resolve()), "password": ""} for p in sorted(forms.glob("*.pdf"))]
for row in csv.DictReader((gdir / "general.csv").open()):
    files.append({"path": str((gdir / "general" / row["file"]).resolve()), "password": row.get("password") or ""})

CHILD = r"""
import json, sys, time
import pdfacts
src = sys.argv[1]
assert pdfacts.__file__.startswith(src), (pdfacts.__file__, src)
files = json.load(sys.stdin)
cpu = 0.0
for item in files:
    data = open(item["path"], "rb").read()
    try:
        d = pdfacts.open(data, password=item["password"] or None)
    except pdfacts.PdfactsError:
        continue
    with d:
        for i in range(len(d.pages)):
            try:
                _ = d.pages[i].geometry
            except pdfacts.PdfactsError:
                pass
            t0 = time.process_time()
            try:
                pdfacts.paths(d, i)
            except pdfacts.PdfactsError:
                pass
            cpu += time.process_time() - t0
print(f"{cpu:.6f}")
"""

N = 12
slices = [files[i::N] for i in range(N)]


def run(label_src, sl):
    env = dict(os.environ, PYTHONPATH=label_src, PYTHONHASHSEED="0")
    r = subprocess.run(
        [sys.executable, "-c", CHILD, label_src],
        input=json.dumps(sl), text=True, capture_output=True, check=True, env=env, timeout=180,
    )
    return float(r.stdout.strip())


for src in (BASE_SRC, NEW_SRC):
    run(src, slices[0])  # warm OS file cache once, untimed

print("files listed:", len(files), "platform:", platform.platform(), "python:", platform.python_version(),
      "pikepdf:", importlib.metadata.version("pikepdf"), "pypdfium2:", importlib.metadata.version("pypdfium2"))
print("uptime before:", subprocess.run(["uptime"], capture_output=True, text=True).stdout.strip())
totals = []
for rnd in range(4):
    t = {"base": 0.0, "new": 0.0}
    for s in range(N):
        order = ("base", "new") if (s + rnd) % 2 == 0 else ("new", "base")
        for label in order:
            t[label] += run(BASE_SRC if label == "base" else NEW_SRC, slices[s])
    totals.append((t["base"], t["new"]))
    print(f"pass {rnd}: base={t['base']:.3f}s new={t['new']:.3f}s ratio={t['new']/t['base']:.4f} load1={os.getloadavg()[0]:.2f}", flush=True)
print("uptime after:", subprocess.run(["uptime"], capture_output=True, text=True).stdout.strip())
ratios = [b / a for a, b in totals]
print("mean base s:", round(sum(a for a, _ in totals) / 4, 3), "mean new s:", round(sum(b for _, b in totals) / 4, 3),
      "mean ratio:", round(sum(ratios) / 4, 4))
EOF
```

Verbatim output of `r5/main` run 1 (mean ratio **1.6135**):

```
files listed: 171 platform: macOS-27.2.1-arm64-arm-64bit-Mach-O python: 3.13.5 pikepdf: 10.19.0 pypdfium2: 5.16.0
uptime before: 7:38  up 12:24, 1 user, load averages: 9.61 8.53 6.51
pass 0: base=16.906s new=25.577s ratio=1.5129 load1=6.18
pass 1: base=16.028s new=25.990s ratio=1.6215 load1=4.83
pass 2: base=15.695s new=26.109s ratio=1.6635 load1=5.28
pass 3: base=13.604s new=22.531s ratio=1.6562 load1=4.23
uptime after: 7:41  up 12:28, 1 user, load averages: 4.23 6.42 6.04
mean base s: 15.558 mean new s: 25.052 mean ratio: 1.6135
```

Verbatim output of `r5/main` run 2 (mean ratio **1.6324**):

```
files listed: 171 platform: macOS-27.2.1-arm64-arm-64bit-Mach-O python: 3.13.5 pikepdf: 10.19.0 pypdfium2: 5.16.0
uptime before: 7:41  up 12:28, 1 user, load averages: 4.13 6.36 6.02
pass 0: base=13.707s new=22.106s ratio=1.6128 load1=3.95
pass 1: base=13.573s new=22.041s ratio=1.6238 load1=3.48
pass 2: base=13.595s new=21.941s ratio=1.6138 load1=3.50
pass 3: base=13.017s new=21.857s ratio=1.6791 load1=3.13
uptime after: 7:44  up 12:31, 1 user, load averages: 3.13 4.90 5.47
mean base s: 13.473 mean new s: 21.986 mean ratio: 1.6324
```

Verbatim output of `r5/r3` with the same command (`base` in this run is `9c6e7fc`,
`new` is `4dc04c8`; mean ratio **1.0845**):

```
files listed: 171 platform: macOS-27.2.1-arm64-arm-64bit-Mach-O python: 3.13.5 pikepdf: 10.19.0 pypdfium2: 5.16.0
uptime before: 7:44  up 12:31, 1 user, load averages: 3.12 4.87 5.46
pass 0: base=21.096s new=23.308s ratio=1.1049 load1=3.29
pass 1: base=23.050s new=25.011s ratio=1.0851 load1=4.03
pass 2: base=23.300s new=23.928s ratio=1.0269 load1=4.12
pass 3: base=21.766s new=24.405s ratio=1.1213 load1=3.99
uptime after: 7:48  up 12:35, 1 user, load averages: 3.99 4.46 5.13
mean base s: 22.303 mean new s: 24.163 mean ratio: 1.0845
```

Simultaneous three-way interleaved run (same files and timer, 12 strided
slices in child processes, 3 passes with Latin-square order rotation of
`main` (`bfcf512`), `r3` (`9c6e7fc`) and `r5` (`4dc04c8`)) — verbatim output:

```
3-way files: 171 engine pins: 10.19.0 5.16.0
uptime before: 7:49  up 12:36, 1 user, load averages: 4.01 4.42 5.09
pass 0: main=14.126s r3=21.575s r5=23.338s r5/main=1.6522 r5/r3=1.0817 r3/main=1.5273 load1=3.85
pass 1: main=14.055s r3=21.928s r5=23.419s r5/main=1.6662 r5/r3=1.0680 r3/main=1.5602 load1=3.93
pass 2: main=15.067s r3=22.649s r5=25.396s r5/main=1.6856 r5/r3=1.1213 r3/main=1.5032 load1=4.00
uptime after: 7:53  up 12:39, 1 user, load averages: 4.00 4.19 4.82
mean main s: 14.416 mean r3 s: 22.051 mean r5 s: 24.051
from means: r3/main=1.5296 r5/main=1.6684 r5/r3=1.0907
```

Summary of these runs: `round5 / main` is 1.61–1.63 by the paired doc command
(1.668 from the simultaneous three-way means), `round5 / round3` is 1.084 by
the paired doc command (1.091 from the simultaneous three-way means), and
`round3 / main` is 1.530 from the three-way means. Round 5 is about level with
round 4 and ~8–9% above round 3 on this shared, loaded host. The refusals in
(1)/(2) avoid following references in `/Filter`/`/DecodeParms`, but on the
corpus neither rule fires (0 `written_as` changes), so there is little corpus
work for them to remove over round 4's checks, while the walks' structural and
raw-reference checks from rounds 3–4 remain. Reviewer task 139 had measured
round 4 at 1.68–1.74× its `8c53953` main and 1.09× round 3. The reviewer's
optional cross-view xref-index sharing optimization was left out (round-4
per-view xref caching already gives one xref lookup per clean walk view;
reviewer measured ~3.5% upside on real corpus walks for extra shared-index state).

### Cost of `written_as` on `paths()`, measured (2026-12-24)

`Subpath.written_as` (#169) adds QPDF subpath walks after colours and the
pattern check, made for page content and each drawn appearance that has paths.
`images()` runs none of these walks. Lead's decision (round 6, 2026-12-24)
accepts **about 1.7 times `main`** for `paths()` as the documented price of
`written_as` (see the round-5 section above for ratios, per-file variation and
profile breakdown). Below are the historical round-4 measured runs (measured at
about 1.63 to 1.65 times `main` on this shared, loaded host at that time).
No check was dropped to lower it; correctness stayed first.

Measured on branch commit `1b052850f065e416c26d06364484137ee01e74a0`
(`paths/written-as`, working tree clean before and after each run) against
`origin/main` pinned at `8c539533489e737a8444f5aa96fcbd54aaaaa54a` (a detached
baseline worktree at that literal commit, so the baseline could not drift
while remote `main` advanced; `1b05285` contains `8c53953` through a merge).
`pyproject.toml` and `uv.lock` engine pins are identical on both: pikepdf
10.19.0 (QPDF 12.4.4), pypdfium2 5.16.0 (PDFium `161.0.8216.0` in pdfacts and
`161.0.8216.0@sourcebuild-toolchained` in pypdfium2, as in the versions table
above). Host: Mac16,12, Apple M4, 10 logical cores, macOS 27.2.1, Python 3.13.5,
macOS arm64. **The host was shared and loaded while other team jobs ran** (see
`uptime` and `load1` lines below; these are not idle-machine numbers). Files:
the 104 forms of `bench/corpus/manifest.csv` and the 67 files of the general
corpus's `general.csv` (171 files listed; all 171 SHA-256 hashes checked
against manifests; 168 open, 1,566 pages, and general files 58, 66 and 67 raise
`DamagedFileError` from `open()` on both versions). The timer is per-page
`time.process_time()` around `pdfacts.paths(d, i)` only: `open()` and
`d.pages[i].geometry` run before it, and pages raising `PdfactsError` in
`paths()` are caught with their time kept. Each of four passes runs 12 strided
slices in child processes, baseline and branch alternating order per slice
and pass, over the same 171 files.

The exact command run, with `BASE_SRC`, `NEW_SRC`, `FORMS_DIR` and `GENERAL_DIR`
set in the environment before `uv run python -` (paths outside the repository
or its git-ignored output directories are placeholders here; nothing private
is written into the repository):

```bash
BASE_SRC=<main-worktree>/src \
NEW_SRC=<branch-worktree>/src \
FORMS_DIR=<forms-directory> \
GENERAL_DIR=<parent-directory-of-general.csv-and-general> \
uv run python - <<'EOF'
import csv
import importlib.metadata
import json
import os
import pathlib
import platform
import subprocess
import sys
import time

BASE_SRC = os.environ["BASE_SRC"]
NEW_SRC = os.environ["NEW_SRC"]
forms = pathlib.Path(os.environ["FORMS_DIR"])
gdir = pathlib.Path(os.environ["GENERAL_DIR"])
files = [{"path": str(p.resolve()), "password": ""} for p in sorted(forms.glob("*.pdf"))]
for row in csv.DictReader((gdir / "general.csv").open()):
    files.append({"path": str((gdir / "general" / row["file"]).resolve()), "password": row.get("password") or ""})

CHILD = r"""
import json, sys, time
import pdfacts
src = sys.argv[1]
assert pdfacts.__file__.startswith(src), (pdfacts.__file__, src)
files = json.load(sys.stdin)
cpu = 0.0
for item in files:
    data = open(item["path"], "rb").read()
    try:
        d = pdfacts.open(data, password=item["password"] or None)
    except pdfacts.PdfactsError:
        continue
    with d:
        for i in range(len(d.pages)):
            try:
                _ = d.pages[i].geometry
            except pdfacts.PdfactsError:
                pass
            t0 = time.process_time()
            try:
                pdfacts.paths(d, i)
            except pdfacts.PdfactsError:
                pass
            cpu += time.process_time() - t0
print(f"{cpu:.6f}")
"""

N = 12
slices = [files[i::N] for i in range(N)]


def run(label_src, sl):
    env = dict(os.environ, PYTHONPATH=label_src, PYTHONHASHSEED="0")
    r = subprocess.run(
        [sys.executable, "-c", CHILD, label_src],
        input=json.dumps(sl), text=True, capture_output=True, check=True, env=env, timeout=180,
    )
    return float(r.stdout.strip())


for src in (BASE_SRC, NEW_SRC):
    run(src, slices[0])  # warm OS file cache once, untimed

print("files listed:", len(files), "platform:", platform.platform(), "python:", platform.python_version(),
      "pikepdf:", importlib.metadata.version("pikepdf"), "pypdfium2:", importlib.metadata.version("pypdfium2"))
print("uptime before:", subprocess.run(["uptime"], capture_output=True, text=True).stdout.strip())
totals = []
for rnd in range(4):
    t = {"base": 0.0, "new": 0.0}
    for s in range(N):
        order = ("base", "new") if (s + rnd) % 2 == 0 else ("new", "base")
        for label in order:
            t[label] += run(BASE_SRC if label == "base" else NEW_SRC, slices[s])
    totals.append((t["base"], t["new"]))
    print(f"pass {rnd}: base={t['base']:.3f}s new={t['new']:.3f}s ratio={t['new']/t['base']:.4f} load1={os.getloadavg()[0]:.2f}", flush=True)
print("uptime after:", subprocess.run(["uptime"], capture_output=True, text=True).stdout.strip())
ratios = [b / a for a, b in totals]
print("mean base s:", round(sum(a for a, _ in totals) / 4, 3), "mean new s:", round(sum(b for _, b in totals) / 4, 3),
      "mean ratio:", round(sum(ratios) / 4, 4))
EOF
```


Verbatim output of run 1 (mean ratio **1.6265**; `uptime` lines from the run):

```
files listed: 171 platform: macOS-27.2.1-arm64-arm-64bit-Mach-O python: 3.13.5 pikepdf: 10.19.0 pypdfium2: 5.16.0
uptime before: 6:09  up 10:56, 1 user, load averages: 6.38 4.85 4.01
pass 0: base=13.717s new=21.532s ratio=1.5697 load1=5.14
pass 1: base=14.493s new=24.096s ratio=1.6627 load1=4.53
pass 2: base=13.455s new=22.728s ratio=1.6892 load1=3.71
pass 3: base=16.155s new=25.598s ratio=1.5845 load1=3.84
uptime after: 6:12  up 10:59, 1 user, load averages: 3.84 4.33 3.96
mean base s: 14.455 mean new s: 23.489 mean ratio: 1.6265
```

Verbatim output of run 2 on the same commit and baseline immediately after
(mean ratio **1.6505**):

```
files listed: 171 platform: macOS-27.2.1-arm64-arm-64bit-Mach-O python: 3.13.5 pikepdf: 10.19.0 pypdfium2: 5.16.0
uptime before: 6:12  up 10:59, 1 user, load averages: 3.77 4.31 3.96
pass 0: base=15.534s new=25.484s ratio=1.6406 load1=4.18
pass 1: base=14.341s new=24.316s ratio=1.6956 load1=3.76
pass 2: base=15.714s new=24.531s ratio=1.5610 load1=3.81
pass 3: base=14.356s new=24.472s ratio=1.7046 load1=4.01
uptime after: 6:16  up 11:03, 1 user, load averages: 4.01 4.13 3.95
mean base s: 14.986 mean new s: 24.701 mean ratio: 1.6505
```

Context runs with the same timer and files on this host:

- Earlier the same day on this shared host, before round 4's checks, `9c6e7fc`
  (round 3) against this branch's earlier `main` run gave mean ratios
  1.5135 and 1.5069; measured again side-by-side just before these runs,
  `prev` `9c6e7fc` as `NEW_SRC` gave mean `main` 12.027 s and `prev` 17.957 s,
  mean ratio **1.4934** (`uptime` before `load averages: 3.13 3.20 3.46`, after
  `2.71 2.94 3.29`).
- To separate host-load drift from code change, one simultaneous three-way
  interleaved run put `main` (`8c53953`), `prev` (`9c6e7fc`) and this commit
  (`1b05285`) into the **same passes and slices** (3 passes, 12 strided slices,
  rotating order of the three labels). Mean CPU seconds: `main` 15.564,
  `prev` 23.766, this commit 25.481. Mean ratios computed from those means:
  `prev`/`main` **1.527**, this commit/`main` **1.637**, this commit/`prev`
  **1.072** (per-pass this commit/`main`: 1.6346, 1.5998, 1.6771). `uptime`
  before `3.48 3.99 3.90`, after `4.57 4.19 4.01`. So on this loaded host
  round 4 adds about **7%** CPU over round 3's walk, and `main`/`prev` ratios
  sit around 1.49 to 1.53 while round 4's sit around 1.63 to 1.65.
- Equality on these same runs: on both corpora, all 171 files (`0` differing
  pages or files on `paths()` without `written_as`, `images()`, `glyphs` with
  `TextRules.V2`, `d.warnings`, Python warnings in order or open exceptions)
  matched pinned `main` `8c53953` **0** differences, and `written_as` rates
  matched round 3 (`9c6e7fc`) with **0** changed files (forms: rectangle 38,017,
  segments 32,499, unreadable 488; general: rectangle 10,928, segments 24,873,
  unreadable 8,604, engines-disagree 22). A 22,000-page seeded content fuzz
  matched `main` `8c53953` with **0** differences on all fields.

## Milestone M4a: gate

Run on 2026-10-02 with `bench/gates/run.py m4a` on commit
`f36993a2c4c3898b2b30ffbdfa4bf9fed5c09951`, over the 104 files of
`bench/corpus/manifest.csv`: the glyphs, words and lines of every page read
through `pdfacts.glyphs`, `pdfacts.words` and `pdfacts.lines` after the
runtime installed the font policy, every value of every fact put into a
digest of each, and the characters the glyphs hold compared with PDFium's
own, read with pypdfium2 apart from pdfacts. Every platform reported
pypdfium2 5.13.0, PDFium 153.0.7999.0, pikepdf 10.14.0, QPDF 12.4.1 and the
font policy embedded-only.

| Platform | `uname -m` | Python | Files read | Pages | Glyphs | Words | Lines | Seconds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| macOS arm64, natively | arm64 | 3.13.5 | 104 | 467 | 1103908 | 154208 | 32496 | 74.7 |
| Linux arm64, container `python:3.13.5-slim` | aarch64 | 3.13.5 | 104 | 467 | 1103908 | 154208 | 32496 | 88.3 |
| Linux x86_64, container `python:3.13.5-slim`, emulated on an arm64 host | x86_64 | 3.13.5 | 104 | 467 | 1103908 | 154208 | 32496 | 178.3 |

| Compared on all three platforms | Files identical |
| --- | --- |
| glyphs, every value of every glyph | 104 of 104 |
| words | 104 of 104 |
| lines | 104 of 104 |
| the gate's tallies | 104 of 104 |

The gate printed these lines on every platform:

```
104 files, 467 pages: 1103908 glyphs, 154208 words, 32496 lines
unknown: none
not given: glyphs not upright 2522 in 37 files, annotations with text in their appearance 48 in 19 files
left out by PDFium as drawn again: text objects 49 in 1 files, over invisible text 0 in 0 files
new lines inside one text object: after white space, forward 656 in 29 files, back 8 in 2 files; after another glyph, forward 280 in 11 files, back 0 in 0 files
PDFium's own count of characters: equal in 104 of 104 files; not compared: 0 pages
```

No file failed. On every page the glyphs hold PDFium's characters one after
another, and none is left over; no value of a glyph is unknown. Seconds are
the time the gate script took to read the corpus.

A run on three platforms before (#78) found one glyph whose direction
differed in its last bit between macOS and Linux: it came from the C
library's `atan2`. Since then a glyph's direction, and the vector along it
that words and lines take, are computed in decimal arithmetic and rounded
once, the same on every platform; with that, the directions of two other
glyphs changed by a bit on every platform, and no word or line changed.

### What the rule set is known to get wrong, counted on the corpus

The kinds are those that "Glyphs, words and lines" in
`docs/conventions.md` names under "Known to go wrong" and "Not given". The
new lines are counted where they begin inside one text object, PDFium's, one
for each operator that shows text, which draws one run along one baseline. The gate does not tell a line split wrongly
from a column set apart rightly, so each count of new lines is the most that
can be wrong inside one text object; new lines between two text objects are
not counted.

| Known to go wrong, or not given | Counted on the corpus |
| --- | --- |
| a space that `Tw` widens by 0.8 of the size or more; a run of spaces PDFium gives as one character, with a gap as wide after it; words a `TJ` spaces as far apart after a space | new lines inside one text object after white space, forward: 656 in 29 files |
| a space 0.8 of the size wide or more at the next character's origin | new lines inside one text object after white space, back: 8 in 2 files |
| letters that `Tc` spaces by 0.8 of the size or more; words a `TJ` spaces as far apart | new lines inside one text object after another glyph, forward: 280 in 11 files; after another glyph, back: none |
| text drawn again where PDFium leaves it out | 49 text objects that paint, in 1 file, none of them over invisible text. Characters left out of a text object that keeps others are not counted: PDFium gives no count of a text object's characters |
| not given: words and lines of text that is not upright | 2522 glyphs in 37 files |
| not given: text in annotation appearances | 48 annotations in 19 files |
| right-to-left text: V1 reverses each of the constructed runs of Arabic and splits it into words and lines of one letter; text of mixed directions, digits and presentation forms can be grouped otherwise. PDFium can put a space of its own in the place of one drawn between two runs: V1 gives neither, V2 the drawn one | constructed runs in `tests/test_backend_pdfium_text.py` and `tests/test_text_reader.py` (AGENTS.md, rule 2); five rtl files, 12 pages, all read with the default rules (#210) |

What makes the gaps was measured with the scripts of #76 (third comment).
With every `Tw` set to 0, 579 of the 656 new lines after white space,
forward, remain; with the numbers of every `TJ` dropped, 551; with `Tw` and
`Tc` at 0 and the numbers of `TJ` dropped, 366. 298 of the 656 gaps are a
whole number of the white space's width. Of the 280 new lines after another
glyph, forward, 1 remains with the numbers of every `TJ` dropped. Looked at
by eye, these lines hold words of justified paragraphs, and fields and
columns of forms set apart.

| Part of the gate in `ROADMAP.md` | Shown by |
| --- | --- |
| constructed cases pin every rule of the rule set | `tests/test_text_rules.py`, every rule and threshold of "Glyphs, words and lines" on characters given directly. `tests/test_text_cases.py`, `test_what_every_text_case_holds` over the 31 cases of `cases.TEXT`, each drawn by a content stream and read through PDFium: PDFium's own space, content order, a ligature, a line-end hyphen; a gap of 0.1375 and of 0.15, of 0.7875 and of 0.8; a step back of 0.7875 and of 0.8; a baseline 0.7875 up and down, and 0.8 up and down; a step along and a step across in units of the later glyph's size; a space that ends a word and moves the pen; horizontal scaling; a glyph not upright passed over; upright within one degree and as the page is shown; invisible text; a line of white space alone; text off the page; and what is known to go wrong, with what is right beside it: a space `Tw` widens by 0.9 and by 0.7, a wide space at the next origin, letters `Tc` spaces by 0.8 and by 0.7, words a `TJ` spaces by 0.8, a run of spaces |
| checked apart from pdfacts | `test_the_ink_lies_in_the_words`: in 26 of the cases every glyph that paints is in a word; rendered by PDFium, every dark pixel lies in a word's box, within a pixel, and every word's box holds one |
| glyph, word and line facts of every corpus file identical on three platforms | the run above: 104 of 104 files for glyphs, words and lines, and for the gate's counts; `tests/test_text_angles.py` for the angles, worked out apart from pdfacts with exact rational arithmetic |
| what the rule set is known to get wrong, listed with counts from the corpus | the table above |

The tests ran with `python3 tools/checks.py --all` on `f36993a`, the commit
the gate ran on: 2376 tests on macOS arm64, and 2375 on Linux arm64
and on Linux x86_64, where one test that needs macOS is skipped. The commit
that records the run changes documents only.

## Milestone M5a: gate

Run on 2026-10-05 with `bench/gates/run.py m5a` on commit
`8703d77e037f6d1817e77fb2ae96535501c3cbc3`, over the 104 files of
`bench/corpus/manifest.csv`, after the runtime installed the font policy.
Every platform reported pypdfium2 5.13.0, PDFium 153.0.7999.0, pikepdf
10.14.0, QPDF 12.4.1 and the font policy embedded-only, and of the
dependency group `bench`, pypdf 6.19.0 and PyMuPDF 1.28.2.

| Platform | `uname -m` | Python | Files read | Pages | Findings | Faults | Seconds |
| --- | --- | --- | --- | --- | --- | --- | --- |
| macOS arm64, natively | arm64 | 3.13.5 | 104 | 467 | 2585 | 352 | 44.5 |
| Linux arm64, container `python:3.13.5-slim` | aarch64 | 3.13.5 | 104 | 467 | 2585 | 352 | 44.5 |
| Linux x86_64, container `python:3.13.5-slim`, emulated on an arm64 host | x86_64 | 3.13.5 | 104 | 467 | 2585 | 352 | 78.2 |

| Compared on all three platforms | Files identical |
| --- | --- |
| inspection: every value `pdfacts.inspect()` gives, the forms of `/Contents` and the findings counted | 104 of 104 |
| decryption: for the 14 encrypted files, the SHA-256 of what `pdfacts.decrypt()` wrote and what each library read; for the others, that they are not encrypted | 104 of 104 |
| recovery: for the 90 files not encrypted, the SHA-256 of what `pdfacts.recover()` wrote; for the others, that they are encrypted | 104 of 104 |
| faults: the outcome of each fault introduced | 104 of 104 |

The gate printed these lines on every platform:

```
104 files, 467 pages; 14 files encrypted, 14 of them with an owner password that is not the empty one
/Contents: stream 379, array 81, indirect-array 7, absent 0, other 0; as pikepdf reads them on 467 of 467 pages
active content: actions 1287, triggers 1258, xfa streams 38, embedded files 2; in the object named: 2585 of 2585
pypdf: 1038 widgets, as many on each page as pikepdf finds in 14 files, 1020 fields in the field tree; field names and rectangles equal after decryption in 14 files, after writing in 14; encrypted before and not after in 14; a value set and read back in 13, no text field in 1
pymupdf: 1038 widgets, as many on each page as pikepdf finds in 14 files; field names and rectangles equal after decryption in 14 files, after writing in 14; encrypted before and not after in 14; a value set and read back in 13, no text field in 1
decrypt(), faults refused: a widget moved 13 of 13, a stroke added 14 of 14, a page removed 14 of 14, a field left out 13 of 13, still encrypted 14 of 14, a warning 14 of 14; the right result returned in 14 of 14, written anew by pikepdf in 14 of 14
recover(), faults refused: a page removed 90 of 90, no /Size 90 of 90, cut short 90 of 90; the right result returned in 90 of 90, written anew by pikepdf in 90 of 90
files that failed a condition: 0
```

| Part of the gate in `ROADMAP.md` | Shown by |
| --- | --- |
| owner-password-protected corpus files are readable and writable by a third-party library after decryption, with field names and rectangles equal to those of the original file | `pdfacts.decrypt()`, given no password, wrote anew the 14 encrypted files, those pikepdf reads as encrypted, each with an owner password that is not the empty one. pypdf and PyMuPDF each read the field name and the rectangle of every widget, page by page: 1038 in the originals, on each page as many as pikepdf finds in its `/Annots`, and the same in the decrypted files and in the files each wrote anew from them; pypdf also read the same 1020 names of the field trees in each. Each read the originals as encrypted, and the decrypted files and its own as not. Each set the value of the first text field, wrote the file and read the value back, in the 13 files where pikepdf finds one; the fourteenth, `06`, has no widget |
| a page `/Contents` entry that is an indirect array is handled | `pdfacts.inspect()` gave the `/Contents` of all 467 pages: 379 streams, 81 arrays and 7 indirect arrays. pikepdf, read apart from pdfacts, found on each page the same form, the same streams, as many other entries and the same array |
| the verification inside each function detects a deliberately introduced fault | the QPDF backend's writing replaced by one that returns a result made wrong on purpose. `decrypt()` refused with `DecryptionFailedError` each of six faults on each encrypted file: a widget moved by one point and the last field of `/Fields` left out (neither in `06`, which has no widget and no field), a stroke added to the first page, the last page removed, the input returned still encrypted, a warning reported. `recover()` refused with `RecoveryFailedError` each of three on each of the 90 other files: the last page removed with the page count kept, the last `/Size` taken out, the file cut to half its length. `recover()` keeps a file's encryption, and what it writes for an encrypted file differs from one call to the next, so its faults go to the files not encrypted. Given the right result unchanged, and written anew by pikepdf as the faults that edit it are, each function returned it in every file |
| the active content report names the object in which each finding was made | pikepdf found each finding in the object the report names: the 1258 entries, each at its key in its owner, naming a value of its own of the kind of its action, written in the action's object; the 1287 actions, each found by an entry or by a `/Next` that names it in its order, or, where nothing names it, as a dictionary of its kind; the 38 XFA streams, where `/XFA` names them, in order; and the 2 embedded files, each a file specification with the streams its `/EF` names |

No file failed a condition, and none raised an error. Seconds are the time
the gate script took over the corpus, its decryptions, recoveries and faults
included.

`decrypt()` compares the fields as QPDF reads them since #102 (F7): a
result whose `/Fields` lost its last field is one of the faults it refused.

The tests ran with `python3 tools/checks.py --all` on `8703d77`, the commit
the gate ran on: 3224 tests on macOS arm64, and 3223 on Linux arm64 and on
Linux x86_64, where one test that needs macOS is skipped. The commit that
records the run changes documents only.

## Milestone M4b: gate

Run on 2026-10-09 with `bench/gates/run.py m4b` on commit
`58cca132df38cbbde5edd91fb63b0b50b1b28dda`, over the 104 files of
`bench/corpus/manifest.csv`, after the runtime installed the font policy.
Every platform reported pypdfium2 5.13.0, PDFium 153.0.7999.0, pikepdf
10.14.0, QPDF 12.4.1 and the font policy embedded-only. The gate reads the
glyphs, words and lines of `TextRules.V2` of every page through
`pdfacts.glyphs`, `pdfacts.words` and `pdfacts.lines`, looks PDFium's
characters up among the glyphs, and renders each page's text alone to check
the word boxes against its ink, for the boxes of `TextRules.V2` and for the
font descriptor's unscaled heights.

| Platform | `uname -m` | Python | Files read | Pages | Glyphs | Words | Lines | Seconds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| macOS arm64, natively | arm64 | 3.13.5 | 104 | 467 | 1139030 | 155329 | 31950 | 100.8 |
| Linux arm64, container `python:3.13.5-slim` | aarch64 | 3.13.5 | 104 | 467 | 1139030 | 155329 | 31950 | 114.0 |
| Linux x86_64, container `python:3.13.5-slim`, emulated on an arm64 host | x86_64 | 3.13.5 | 104 | 467 | 1139030 | 155329 | 31950 | 196.8 |

| Compared on all three platforms | Files identical |
| --- | --- |
| glyphs, every value of every glyph | 104 of 104 |
| words | 104 of 104 |
| lines | 104 of 104 |
| the agreement of PDFium's characters with the glyphs | 104 of 104 |
| the word boxes judged against the rendering | 104 of 104 |

The gate printed these lines on every platform:

```
104 files, 467 pages: 1139030 glyphs, 155329 words, 31950 lines
unknown: glyph text unreadable 10, line text unreadable 7, word text unreadable 10
pages unknown as a whole: 0 in 0 files
PDFium's characters, among the glyphs of V2: same text 1101606, line-end hyphen marker 2162, soft hyphen read as a hyphen 71, same text under NFKC 57, V2 text unknown 10, same first character 2, other text at the place 0, no glyph at the place 0
glyphs of V2 that are no white space: a PDFium character at the place 993465, drawn again 0, invisible 43, other 12
counted apart: PDFium: text unknown 0, PDFium: origin unknown 0, V2: white space 145500, V2: origin unknown 0, pages without PDFium's characters 0, V2: text unknown unreadable 10
pages measured 467, pages not mapped 0, pages where D groups otherwise 0
word boxes of V2, one em at the least: 155329 words, 30 not horizontal, 6 outside the page, 155293 measured; 3829 all invisible, not judged; judged 151464: correct 151332, without ink of their own 30, failing vertically 47, failing horizontally 65, into another line 1173; unattributed ink: 2322 components, 273449 pixels
word boxes of D, the descriptor's height: 155329 words, 30 not horizontal, 6 outside the page, 155293 measured; 3829 all invisible, not judged; judged 151464: correct 151297, without ink of their own 30, failing vertically 82, failing horizontally 65, into another line 1170; unattributed ink: 2322 components, 273449 pixels
good in V2 and not in D: 35, good in D and not in V2: 3
word boxes correct: 151332 of 151464 (99.91%), at least 99%: yes
the descriptor's height does better: no
```

No file failed, no page was unknown as a whole, and none of PDFium's
characters was at a place where V2 has no glyph. Seconds are the time the
gate script took over the corpus.

The time gate, `bench/gates/m4b_time.py`, run on the host on the same
commit over the same corpus, gave a median of 0.0455 s per file for the
reference engine (PyMuPDF), 0.0645 for `TextRules.V2` and 0.0909 for
`TextRules.V1`: the ratio of the medians for V2 is 1.418, at most the 1.5
the gate allows, the median of the ratios per file 1.612. It was run immediately
after the three-platform run, OrbStack still up and its containers idle;
on a quiet machine the same method gave 1.398 and 1.404 (F5, #132), and
1.474 and 1.481 before it.

### What does not agree with PDFium, by category

PDFium's characters are looked up among the glyphs of V2 at the same
origin, within 0.01 pt, and the categories are those of the gate. The
glyphs V2 has and PDFium does not give are counted apart, white space
among them: PDFium's text interface leaves out about 12% of the space
glyphs ("What the engines provide"), which is why the second rule set
exists.

| Category | Counted on the corpus |
| --- | --- |
| the same text at the same origin | 1101606 characters in 103 files |
| PDFium's U+0002, the marker it gives for a line-end hyphen, where V2's glyph is `-` or a soft hyphen | 2162 characters in 66 files |
| a soft hyphen, U+00AD, where PDFium reads `-` | 71 characters in 5 files |
| the same text once composed (NFKC), ligatures among them | 57 characters in 5 files |
| the glyph's text unknown where the character's is read | 10 characters in 1 file, the font mapping their codes to no text |
| the first character of the glyph's text alone where PDFium expanded a ligature into several at one origin | 2 characters in 1 file |
| another text at the place; no glyph at the place; the character's or the glyph's origin unknown | none |
| of the glyphs of V2 that are no white space: a character of PDFium at the place | 993465 glyphs |
| of the glyphs of V2 that are no white space: invisible text | 43 glyphs in 1 file |
| of the glyphs of V2 that are no white space: drawn again where PDFium leaves it out | none |
| of the glyphs of V2 that are no white space: other | 12 glyphs in 2 files |
| white space glyphs of V2, counted apart | 145500 |
| glyphs of V2 whose text is unknown, unreadable, counted apart | 10 in 1 file |

### The words whose boxes fail the rendering

Of the 155329 words, 30 are not horizontal and 6 lie outside the page, so
their ink cannot be measured; 3829 hold invisible glyphs only and are not
judged. Of the 151464 judged: 151332 are correct, their own ink reaching
out of their box by no more than 0.1 em on every side; 30 words of visible
glyphs have no ink of their own, and are judged and not correct; 47 fail
across the baseline, 65 along it, and 1173 hold the ink of another line
deeper than 0.1 em, which the gate counts apart. The boxes of the font
descriptor's unscaled heights judged the same words 151297 correct, 82
failing across the baseline: 35 words are good in V2 and not with them,
3 the other way, so the descriptor's height does not do better. 2322
components of ink, 273449 pixels, belong to no measured word. The receipts of the run, `bench/out/m4b-*.json`, name the files
whose words fail and how many each way; the words themselves the corpus
alone can name.

| Part of the gate in `ROADMAP.md` | Shown by |
| --- | --- |
| word boxes checked against rendering correct for at least 99% of words | 151332 of 151464 (99.91%) on every platform; the boxes of the descriptor's unscaled heights do not do better (151297 of 151464), so the question of ROADMAP.md does not go back to the maintainer |
| median time per file at most 1.5 times the reference engine's | `bench/gates/m4b_time.py`: the ratio of the medians 1.418 (1.398 and 1.404 on a quiet machine, F5); the median of the ratios per file 1.612. `TextRules.V1` took 2.000 for the same corpus, read as the ratio of the medians |
| PDFium's characters found among V2's glyphs, what does not agree listed by category | the table above: every character of PDFium was found, none at a place where V2 has no glyph and none with another text there; 2162 line-end hyphen markers, 71 soft hyphens and 57 NFKC differences among them |
| glyph, word and line facts of V2 identical on three platforms | the run above: 104 of 104 files for glyphs, words and lines, for the agreement and for the word boxes judged |

The tests ran with `python3 tools/checks.py --all` twice: on `de82c99`,
whose tree is that of `58cca13`, the commit the gate ran on, and on
`6b742ee`, the commit that records the run, which differs from it in
documents only. Each gave 3920 tests on macOS arm64, and 3919 on Linux
arm64 and on Linux x86_64, where one test that needs macOS is skipped.

## Milestone M5b: verification

Run on 2026-10-10 with `bench/gates/run.py m5b` on commit
`5bc607594fdffce3d78da5d63f0093e3c8ef244d`, over the 104 files of
`bench/corpus/manifest.csv`, after the runtime installed the font policy.
Every platform reported pypdfium2 5.13.0, PDFium 153.0.7999.0, pikepdf
10.14.0, QPDF 12.4.1 and the font policy embedded-only. The gate reads the
annotations other than widgets and the words and lines of `TextRules.V3` of
every page, digests each fact kind over the file — the digests hold no value
and no text of a document — and applies to each file one `EditSession`:
`Decrypt` alone to the 14 encrypted files, `Rewrite` alone to the other 90,
comparing each with the function it replaces. This closes the gap the M5b record left when B1 to B4
were merged on one platform's runs (#146): the three-platform identity of
the new facts, proven the way M4b proved V2's.

| Platform | `uname -m` | Python | Files read | Pages | Annotations | Words | Lines | Seconds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| macOS arm64, natively | arm64 | 3.13.5 | 104 | 467 | 118 | 155720 | 32099 | 25.7 |
| Linux arm64, container `python:3.13.5-slim` | aarch64 | 3.13.5 | 104 | 467 | 118 | 155720 | 32099 | 27.9 |
| Linux x86_64, container `python:3.13.5-slim`, emulated on an arm64 host | x86_64 | 3.13.5 | 104 | 467 | 118 | 155720 | 32099 | 51.7 |

| Compared on all three platforms | Files identical |
| --- | --- |
| annotations, every value of every annotation | 104 of 104 |
| words of `TextRules.V3` | 104 of 104 |
| lines of `TextRules.V3` | 104 of 104 |
| the edit session's equivalence with `decrypt()` and `recover()` | 104 of 104 |

The gate printed this line on every platform:

```
104 files, 467 pages: 118 annotation, 155720 word, 32099 line, 0 pages unknown; the session as decrypt() in 14 files, as recover() in 90
```

No file failed, no page's facts were unknown as a whole. On each platform
the 14 encrypted files were decrypted by the session to the bytes
`decrypt()` writes, with the same page count, and the other 90 rewritten by
the session to the bytes `recover()` writes; an encrypted write is never the
same twice, so the rewrite is not compared where the file is encrypted.
Seconds are the time the gate script took over the corpus.

## Release 0.3.0: the gates again

Run on 2026-12-24 with `bench/gates/run.py` on commit
`d92004147fa053f60022073d8810076f9dd5f17d`, over the 104 files of
`bench/corpus/manifest.csv`, with the engines of the release: pypdfium2 5.16.0,
PDFium 161.0.8216.0, pikepdf 10.19.0, QPDF 12.4.4. The platforms are those of the
gates above.

| Gate | Pages | Counted, the same on every platform | Identical on all three | Errors |
| --- | --- | --- | --- | --- |
| m1 | 467 | 1104117 characters of PDFium | geometry, glyphs: 104 of 104 | 0 |
| m4a | 467 | 1103908 glyphs, 154208 words, 32496 lines of `TextRules.V1` | glyphs, words, lines, tallies: 104 of 104 | 0 |
| m4b | 467 | 1139030 glyphs, 155329 words, 31950 lines of `TextRules.V2` | glyphs, words, lines, agreement, rendering: 104 of 104 | 0 |
| m5a | 467 | 2585 findings of active content, 352 faults introduced | inspection, decryption, recovery, faults: 104 of 104 | 0 |
| m5b | 467 | 118 annotations, 155720 words, 32099 lines of `TextRules.V3` | annotations, words, lines, session: 104 of 104 | 0 |

The counts of m4b and m5b match those of October, with the engines of that time. No
page was unknown as a whole. Against the same sources with QPDF 12.4.1, every fact
the gates compare is the same; what `recover()` and `decrypt()` write differs in 25 files, those with a
stream whose `/Filter` is an array of one `/FlateDecode`, which QPDF 12.4.4 leaves as
it is.

The time gate, `bench/gates/m4b_time.py`, on the same commit, on the host alone with
5 rounds: a median of 0.0598 s per file for the reference engine (PyMuPDF 1.28.2),
0.0685 for `TextRules.V2` and 0.1053 for `TextRules.V1`. The ratio of the medians for
V2 is 1.146, at most the 1.5 the gate allows, the median of the ratios per file 1.430.
The first run, on f8a6b19, gave 1.580 and failed; #234 took out work that was done for
each glyph and is the same for all glyphs of a string.

## Damaged files: gate

Run on 2026-12-24 with `bench/gates/run.py damage` on commit
`cb2b1baa3e7c4e50b7d80e8facfbe31bc4f59212`, seed 1, with the engines of release
0.3.0. 600 files were made from 126 sources: the 51 corpus files of at most
300 KB and twelve constructed ones, each as it is and with its streams written
out. Each file is opened without limits and with small ones, and given to
`recover()`, `decrypt()` and an edit session. Where it opens, the document's
readers run, and on each of its first two pages that loads, every reader of a
page, each rule set of the text, and `render()`. After a deadline has passed,
page access, the document's readers and those of the first page run again,
without `render()`. 305 files did not open without limits, so on them only
`open()`, `recover()`, `decrypt()` and the session ran: 22,297 calls on every
platform. These files are synthetic test inputs, made by the gate; they stand
in for no real document.

| Check | Result |
| --- | --- |
| calls that raised what is not a `PdfactsError` | none on any platform |
| readers that answered after their deadline, opens a deadline changed | none |
| children ended by a signal, over 120 s on a file, over 2 GiB | none |
| files opened | 295 of 600 |
| the answers | 11,976 given; 6,468 `LimitExceededError`, 1,523 `DamagedFileError`, 452 `RecoveryFailedError`, 260 `NotEncryptedError`, 101 `DecryptionFailedError`, 55 `LimitUncheckedError`; 954 unknown `unreadable`, 484 `invalid-in-file`, 24 `not-read` |
| the same counts on all three platforms | yes |
| seconds | 50.0 macOS arm64, 60.0 Linux arm64, 138.4 Linux x86_64 |

| Compared on all three platforms | Sources identical |
| --- | --- |
| the files made | 126 of 126 |
| what was read | 125 of 126 |
| the pixels rendered | 123 of 126 |

What was read differs for one decompressed form, whose damage replaced the
`/Subtype /TrueType` of a font by `/Subtype [0]`; PDFium reads a font of a
subtype it does not know as Type 1. The pixels rendered differ for that form
and two others ("Across platforms" below). A pass says that these files found no fault,
not that none exists.

## What the engines provide

Measured before the first implementation, on 109 files (104 official German
forms plus five test files; 474 pages, 7935 widgets, about one million
glyphs). These are findings about the engines, not features of pdfacts.

### PDFium through pypdfium2

| Topic | Finding |
| --- | --- |
| Glyphs | character, origin, tight and loose box, font size, font ascent and descent |
| Words and lines | not provided; they have to be built from glyphs |
| Space glyphs | about 12% are omitted |
| Hyphen at the end of a line | returned as U+0002 |
| Ligatures | expanded into several characters at one origin |
| Character angle | sign is opposite to the writing direction |
| Paths | segments, draw mode, colours, stroke width; nested form XObjects are reachable |
| Path operators | `re`, `m l l l h` and `m l l l l h` cannot be told apart |
| Widget appearance streams | objects are reachable through the annotation interface |
| Widgets | name, alternate name, type, flags including inherited ones, value, options, export value, checked state |
| Object numbers | not exposed |
| Page boxes | `FPDF_GetPageBoundingBox` resolves inheritance; `FPDFPage_GetMediaBox` does not |
| UserUnit | no accessor |
| Fonts that are not embedded | taken from the host unless a font handler is installed that ignores it |
| The two variable fonts that stand in for others (2026-12-24) | shared by the process and left with the weight and width of the glyph drawn last, which changes the boxes read afterwards, and the widths of a font without `/Widths`: a 24 pt `H` in Verdana, not embedded, was 14.83 pt wide in a new process and 14.40 to 21.24 pt after other files were rendered. pdfacts measures them before each page (0.07 ms) and sets them back where they changed, but for `N` and `Ñ` of the font without serifs, whose widths stay a thousandth of the font size below those of a new process where the font has no `/Widths`. PDFium keeps one more outline each time they are set, while a font that uses it is open: in 15,000 page loads after one rendering they were set once, and the resident size stayed the same. Text drawn inside a tiling pattern in such a font is measured during the drawing: two renderings of one page in one process gave 3,422 other pixels (review of #241) |
| Truncated files | fail to load |
| Saving | keeps encryption; not usable for repair |
| Threads | calls must not run concurrently |

### QPDF through pikepdf

| Topic | Finding |
| --- | --- |
| Object access | dictionaries, arrays and streams with object numbers |
| Object count | trailer `/Size` |
| Rewrite | produces a file that other libraries can read and write |
| Decryption | removes owner-password encryption on save |
| Truncated files | recovered |
| Rewriting a rebuilt file (2026-09-28) | when QPDF could not read the damaged file's trailer, it writes a trailer without `/Size`: the result opens only with recovery on, with warnings. With `/Size` set before saving, the result opens with recovery off and without warnings |
| Object streams in a rebuilt file (2026-09-28) | generated without `/Size` set, the result does not open even with recovery on; with `/Size` set, it opens as the others do |
| Encryption on save (2026-09-28) | `save()` drops encryption, a user password's too, unless `encryption=True`, which keeps it; an encrypted result differs from run to run |
| `/ID` on save (2026-09-28) | made from the current second, so the same document saved in two different seconds gives other bytes; `deterministic_id=True` makes it from the content, and cannot be used with encryption |
| An object at the end of a cut file (2026-09-28) | dropped when only white space follows its `endobj` to the end ("EOF after endobj"); a comment after it keeps it |
| Where QPDF looks for `startxref` (2026-09-28) | in the last 1054 bytes: one that begins 1054 bytes before the end is found; one that begins 1055 bytes before is not, and QPDF rebuilds the table, reading through that `startxref` where it follows the last object and warning that it was more than 1024 bytes before the end. It passes over a `startxref` without an offset, one glued to its offset and one whose offset other characters follow, for the one before, without a warning; a comment or a sign before the offset is taken |
| A header after other bytes (2026-09-28) | offsets count from the header: QPDF with recovery off, and PDFium, read such a file as written (review, round 6). QPDF takes the first `%PDF-` that a version follows; PDFium takes the first `%PDF-`, and after a `%PDF-` without a version it has to rebuild its table (review, round 7) |
| White space and comments QPDF reads (2026-09-28) | a vertical tab as white space around a `startxref`'s offset and inside an object header, and a comment or a plus sign inside an object header (`4 0 %c` and a line end before `obj`, `4 +0 obj`), with recovery off and no warning; PDFium reads the comment and the plus sign, and has to rebuild its table for the vertical tab (reviews, rounds 8 and 9) |
| An offset QPDF cannot hold (2026-09-28) | a `startxref` offset of 2^63 or more fails QPDF's reading, recovery on, with `overflow/underflow converting ... to 64-bit integer`; when it rebuilds a file, QPDF passes over such a `startxref` (review, round 7) |
| A file cut after an earlier `%%EOF` (2026-09-28) | read through the earlier revision's `startxref` when it lies within those 1054 bytes, without a warning; with a longer comment appended, the file is rebuilt from its objects, the later object of each number counting, a broken later copy too |
| Rebuilding from the objects (2026-09-28) | QPDF reads through a `startxref` that follows the last object, warning that `startxref` was more than 1024 bytes before the end of the file, where the table its offset names leads to a page tree: an offset cut short can name an earlier table. It places objects in object streams only through a cross-reference stream: of 20 corpus updates with object streams, cut before their cross-reference stream, 6 came back as the latest revision and 14 as neither revision, and a constructed page moved into a new object stream came back with its earlier media box (review, round 5). Fails for an encrypted file whose objects are in object streams: "root of pages tree has no /Kids array" |
| A file whose trailer is lost (2026-09-28) | rebuilt as unencrypted, the encryption dictionary no longer named: encrypted strings and streams stay as they are |
| Warnings while saving (2026-09-28) | a stream object is parsed when it is first used, at the latest when it is written: a wrong `/Length` can be reported by `save()` |
| XMP metadata on save (2026-09-28) | pikepdf writes the XMP anew to set the PDF version in it (`fix_metadata_version`, on by default): its bytes change in every corpus file with XMP, XMP it cannot parse becomes an empty packet, and a metadata stream it cannot decode fails the save (review, round 5). With the option off, the metadata keeps its content; QPDF writes a metadata stream without a filter |
| Page attributes | inherited attributes are pushed onto the pages |
| Incremental save | not available; every save rewrites the file |
| Minimum Python version | 3.11 for pikepdf 10.19.0 |

### QPDF warnings and byte 0x0B: what makes text or colours unknown after #195

By the maintainer's consent of 2026-12-23 (recorded in issue #195; rules in
`docs/conventions.md` "Limits", "Glyphs, words and lines" and "Paths and
images"), narrowed in the reviews of #195 to an allowlist of values both engines
represent identically:

| Fact | Relaxed (no longer makes it unknown by itself) | Still makes it unknown |
| --- | --- | --- |
| Text `glyphs()`, `words()`, `lines()` of `TextRules.V2` and `V3` | QPDF's whole-sentence object-form duplicate-key warnings `(object N G, offset O)` meeting the narrow general-48 shape on an **uncompressed (type-1) object of a file whose `%PDF-` header starts at byte 0**: exact `N G obj` at the xref offset (no search), warned dictionary inside the verified `_value_at` value span with nesting depth at most 32, one identical non-empty plain raw key spelling of 1 to 84 bytes after `/` (bytes `0x21..0x7E`, no `#`), and both duplicated values plain integers of at most 7 digits with an optional `-` (no `+`, no real, no `N G R` refs). On `/Encrypt`'s own uncompressed object at header byte 0 the key set is exactly `/R`, `/P`, `/Length` and `/Filter`, and the integer value rule means `/R`, `/P` and `/Length` relax while `/Filter` (name values) does not. | Other object mis-read warnings, including `expected endstream` and `stream dictionary lacks /Length key`; objects inside object streams (type-2 xref entries), any file with a prefix before its PDF header; any duplicate-key warning in a content stream (`BDC` property lists or inline dictionaries); values that are not plain small integers (names, booleans, null, strings of any kind, arrays, dictionaries, reals, 8+ digit numbers, `+` signs, references at any depth); empty (`/`) keys, any `#` escape or name over 84 bytes in the key, bracket nesting depth over 32, differently spelled keys, unparseable dictionaries, `/O`, `/U`, `/V`, `/StmF`, `/StrF`, `/CFM` or other keys outside the four-key set on `/Encrypt`, and `QPDFFakeN` warnings. The token's text and width rules themselves do not change (`0x0B` inside a string still has its existing per-glyph or width behaviour in text). |
| Path colours (`paths()`, `images()`) | The relaxed duplicate-key warnings above no longer make colours unknown through the mis-read or object-warning checks; and a raw `0x0B` byte inside a string token's span (literal with nested parentheses/escapes or hex outside inline images, in page content, joined `/Contents` or a drawn form stream) no longer makes QPDF refuse its path-by-path colour reading. | `0x0B` outside a string token's span (also next to delimiters where engines read alike, inside `%` comments and inside inline image data or header strings); inline images themselves, including an unfinished `BI` without `ID`/`EI` where `0x0B` is present; pattern colours whose PDFium value QPDF cannot confirm; content-stream duplicate-key warnings (`BDC` property lists included), object-stream duplicate-key warnings, wrong/null `/Length` companion warnings and `QPDFFakeN` warnings. |

A relaxed object-form warning given in the document's main QPDF views is kept in
`Document.warnings` (each distinct message once) — warnings of quiet per-value
views and `inspect()`'s warnings in `Inspection.warnings` are separate lists
and stay there. Otherwise `Document.warnings` is collected as it was before
#195 (joined scratch content warnings are not newly moved into it). `recover()` rejects any
rebuilt file with warnings, relaxed ones included. The places PDFium was
blind to (`/Pages` inheritance of a page written inline in `/Kids`, indirect
annotation `/Subtype`, inline field dictionaries, trailer `/Size`) differ with
one key already and keep their existing handling.

### Across platforms

| Topic | Finding |
| --- | --- |
| Paths and widgets | identical on macOS arm64, Linux arm64 and Linux x86_64 for all 104 forms |
| Glyphs with host fonts in use | different for the 28 forms that contain fonts which are not embedded |
| Glyphs with host fonts ignored | identical for all 104 forms, compared at 0.001 pt |
| Unrounded values, Linux arm64 against Linux x86_64 | glyph, path and widget digests identical for all 104 forms |
| Unrounded values, macOS against Linux | paths and widgets identical for all 104 forms; glyphs, with host fonts ignored, identical for all 104 forms (M1 gate, 2026-09-29) |
| A font declared Type 1 whose program is TrueType (2026-12-24) | `TextRules.V1` gives other boxes on macOS than on Linux. PDFium reads a font as Type 1 whatever its `/Subtype` is unless it is `/TrueType`, `/Type3` or `/Type0`. Measured on a corpus form with `/Subtype /TrueType` written as `/Type1` or `/MMType1`: 60 of the 676 glyphs of page 1 differ, the left edge of a space by 0.001 em; the origins are the same, Linux arm64 and Linux x86_64 agree, `TextRules.V2` is not affected. The rendering of that page differs in 191 of 31,439 pixels, by up to 93 of 255. Found by the damage gate, where the damage made the `/Subtype` of that form's font `[0]`; there `TextRules.V2` reads nothing of the page ("pdfacts does not read a font of subtype none") |
| Rendering at a low resolution, Linux arm64 against Linux x86_64 (2026-12-24) | the pixels of two damaged forms of the damage gate differ, the facts do not: on page 1 of one, 20 of 31,439 pixels by at most 24 of 255 |

## Corpus

`bench/corpus/manifest.csv` lists 104 forms with size and SHA-256. The files
themselves are not part of the repository.

| Check | Result on 2026-09-27 |
| --- | --- |
| all 104 local files match the manifest | yes |
| every source downloaded and compared with the manifest | 98 served exactly the listed bytes |
| sources that serve other bytes now | 5: entries 35, 61, 70, 71, 77b |
| entries without any published source | 1: entry 01; the local file is a re-saved copy of the published form and differs from it in size and hash |

Notes on the sources

| Observation | Entries |
| --- | --- |
| the address needs its query string; without it the host answers with a web page | 07, 35 to 43, 70, 78, 97 |
| the host that serves the listed bytes is not the publisher of the form | 03b, 11 |
| the edition printed on the form is several years old | 03b (November 2019), 11 (January 2018) |
| one host answered with status 429 when asked every 1.5 seconds and served every file when asked every 15 seconds | entries on `berlin.de` |

A corpus that depends on addresses stays reproducible only as long as the
publishers keep the files. Five entries were lost that way between collection
and this check. The durable copy of the corpus is kept privately by the
maintainer.

## The general corpus: what pdfacts gives beyond official German forms

The second corpus is `bench/corpus/general.csv`, public files from outside
official German forms in the nine categories of issue #194. Each row names
its size, SHA-256, page count, the licence or terms its publisher's page
states and that page, the password where the source publishes one, and the
whole-file error the file is expected to give (`expect`). Files are fetched
with `fetch.py --manifest bench/corpus/general.csv` into
`bench/corpus/general/` and never committed. The gate, `bench/gates/
general.py`, reads each file in a process of its own with a wall time limit
that ends a child that hangs (120 s plus 3 s per page, the same on every
platform) and a memory limit, and receipts are compared with
`bench/gates/general_compare.py`; how to run it on the three platforms is
in [bench/README.md](../bench/README.md#the-general-gate).

What V1 leaves out beside V2 is tracked in
[#211](https://github.com/leoomo/pdfacts/issues/211) and is not described
here. The table below is written by `bench/gates/general_table.py` from the
manifest and the receipts of a run, so no number is copied by hand.

<!-- general-corpus-table:start -->
| Category | Listed | Read | Bytes listed | Pages | Glyphs V2 | Words V2 | Lines V2 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| forms of other countries | 8 | 8 | 904,367 | 16 | 54,731 | 12,565 | 5,722 |
| scientific papers made with TeX | 8 | 8 | 6,151,375 | 156 | 524,445 | 99,439 | 15,215 |
| Chinese, Japanese and Korean | 5 | 5 | 340,044 | 9 | 2,039 | 102 | 83 |
| Arabic | 5 | 5 | 329,740 | 12 | 23,964 | 4,732 | 1,817 |
| Greek and Cyrillic | 5 | 5 | 1,117,462 | 25 | 69,645 | 13,453 | 4,815 |
| scans | 13 | 13 | 24,239,773 | 355 | 350,674 | 65,322 | 19,497 |
| slides and drawings with many paths | 7 | 7 | 12,863,523 | 135 | 39,172 | 6,582 | 3,003 |
| tagged reports with annotations and links | 5 | 5 | 10,731,085 | 383 | 1,001,798 | 152,002 | 20,476 |
| encrypted, damaged or unusual files of public test suites | 11 | 8 | 159,861 | 8 | 170 | 26 | 9 |
| together | 67 | 64 | 56,837,230 | 1,099 | 2,066,638 | 354,223 | 70,637 |

### Pages whose V2 text is unknown

Counted once per function; glyphs, words and lines of `TextRules.V2` told apart:

| Reason and detail | Pages (glyphs V2) | Pages (words V2) | Pages (lines V2) |
| --- | --- | --- | --- |
| unreadable QPDF warns that it mis-read an object of the file | 16 | 16 | 16 |
| not-read pdfacts does not read the CMap /Identity-V | 2 | 2 | 2 |
| not-read pdfacts does not read the CMap /UniJIS-UCS2-H | 1 | 1 | 1 |
| not-read pdfacts does not read the CMap /UniJIS-UTF16-V | 1 | 1 | 1 |

Files that gave their expected whole-file error:

- `test-encrypted-attachment.pdf`: `DamagedFileError` (expected: `DamagedFileError`)
- `test-scan-bad.pdf`: `DamagedFileError` (expected: `DamagedFileError`)
- `test-xref-missing.pdf`: `DamagedFileError` (expected: `DamagedFileError`)
<!-- general-corpus-table:end -->

### Cost of `paths()` and `images()` after sharing view preparation (#277, measured 2026-12-25)

Branch `graphics/fresh-view-preparation` at code commit `e472f48` (round 3;
main `296e04f` merged into the branch; comparison baseline is `main` `296e04f`).
Round 3 records the page-tree load order during `open()`'s single Python
page-tree pass (`_page_objects_as_written`) instead of walking the page tree a
second time for the plan, and hands open-time warnings to the document in
this order: the walked view's warnings first, then the unwalked view's.
Method for corpus CPU: file
bytes read before opening, per-page `time.process_time()` around
`pdfacts.open(data)` and separately around `pdfacts.paths(d, i)` and
`pdfacts.images(d, i)` after touching `d.pages[i].geometry`, run in sequential
child processes (one Python process at a time) from `git archive 296e04f src`
vs branch `src` (`pdfacts.__file__` asserted). Host: shared and loaded (load1
median 8.92, range 6.80–13.03 across the 120 paired child runs), so absolute
CPU seconds varied run to run; only interleaved ratios are meaningful.

- 5 alternating rounds × 12 slices (168 files that open):
  - `open()` CPU branch/main ratio of medians **1.0108** overall (1.848 vs 1.829 s;
    forms 1.0115, general 1.0501 — sub-0.05 s sums), i.e. back at `main` parity
    (round 2's second page-tree walk had made `open()` ~1.5× `main`).
  - `paths()` CPU ratio **0.7879** (28.149 vs 35.725 s), `images()` **0.7870**
    (27.945 vs 35.508 s), combined `paths`+`images` **0.7875**; forms combined
    0.9193, general combined 0.7211.
- 20,000-page synthetic PDF (built by code, classic xref, 20,000 `/Page`
  objects, one shared content stream), strictly interleaved A/B sequential
  child processes (`time.process_time()`), 6 pairs × 4 opens inside each:
  - `open()` CPU median `main` **1.4022 s** vs branch **1.3953 s**, ratio
    **0.9950** (parity); single-page `paths()` on the first and last page
    combined median `main` 2.0718 s vs branch 0.4246 s, ratio **0.2049**.

Equality with `main` `296e04f` and order independence on all 171
SHA-256-verified-manifest corpus files (104 forms opened 104, 67 general
opened 64; `PYTHONHASHSEED=0`, separate sequential processes):

- `paths()` and `images()` on every page: branch PI vs `main` PI: **0 differing
  files**; branch IP vs `main` IP: **0**; branch PI vs branch IP: **0**; `main`
  PI vs `main` IP: **0**. `Document.warnings` read immediately after `open()`
  (order included, before any reader) is identical to `main`'s on all 168
  files that open (0 differing files).
- Every public reader (`paths`, `images`, `glyphs` V1/V2/V3, `words` V1/V2,
  `lines` V1, `annotations`, `widgets`, `fields`, `inspect`, `trailer_size`)
  on page 0 of every file plus document readers, in orders A, reversed B and
  rotated C on one shared document per order: `main` vs branch is **0
  differing files in every order** (`main_A=br_A`, `main_B=br_B`, `main_C=br_C`),
  and `br_A` vs `br_B` and `main_A` vs `main_B` are also **0 differing files**
  on this `main` (the order quirk seen on older `main` `0780a8b` general id 48
  no longer reproduces on `296e04f`). Post-open `Document.warnings` order is
  identical across A and B (0 differing files).
- Round-3 tests (`tests/test_fresh_view_preparation.py`) pin exact `Document.warnings`
  tuple order after `open()` on a constructed file where `walked` and
  `unwalked` both warn with disjoint messages (red before fix), the unchanged
  zero-warning plan gate for #195 relaxed duplicate-key warnings, and the
  construction-derived recorded `tree_order` with a single page-tree pass at
  open. Full suite on code commit `e472f48` gave 7,537 passes. `ruff check`, `ruff format --check`,
  `check_architecture.py` and `reference.py --check` all clean.
