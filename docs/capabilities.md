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
| Checking and clearing AcroForm checkboxes (`FILL_CHECKBOXES`) | proven | `tests/test_fill_checkboxes.py` and the [checkbox round trips](#checkbox-round-trips) below |
| Setting, replacing and clearing single-line AcroForm text (`FILL_TEXT`) | proven within the [text filling rules](conventions.md#filling-text) | `tests/test_fill_text.py` and the [text round trips](#text-round-trips) below |
| Explicit standard faces and caller-supplied static TrueType programs (`FILL_TEXT`) | proven within the [font selection rules](conventions.md#choosing-a-font), TrueType requires the `fonts` extra | `tests/test_fill_fonts.py` and the [font selection checks](#font-selection-checks) below |
| Opt-in TrueType subsets (`FILL_TEXT`) | proven within the [subsetting rules](conventions.md#subsetting-a-font) with the `fonts` extra | `tests/test_fill_font_subsets.py` and the [subset comparison](#subset-comparison) below |
| Plain multiline AcroForm text and wrapping (`FILL_TEXT`) | proven within the [multiline rules](conventions.md#filling-multiline-text) | `tests/test_fill_multiline.py` and the [multiline checks](#multiline-checks) below |
| Selecting, switching and clearing AcroForm radio buttons (`FILL_RADIO`) | proven within the [radio rules](conventions.md#filling-radio-buttons) | `tests/test_fill_radio.py` and the [radio round trips](#radio-round-trips) below |
| Combo boxes and single- or multi-select lists (`FILL_CHOICES`) | proven within the [choice rules](conventions.md#filling-combo-boxes-and-lists) | `tests/test_fill_choices.py` and the [choice round trips](#choice-round-trips) below |
| Whole-form flattening (`FLATTEN_FORMS`) | proven within the [flattening rules](conventions.md#flattening-forms) | `tests/test_flatten_forms.py` and the [flattening checks](#flattening-checks) below |
| Retaining tagged widget associations (`FLATTEN_FORMS`) | proven within the [tagged form rules](conventions.md#flattening-tagged-forms) | `tests/test_flatten_tagged.py` and the [tagged form checks](#tagged-form-checks) below |
| Flattening blank text fields (`FLATTEN_FORMS`) | proven on constructed inputs within the [blank field rules](conventions.md#flattening-blank-text-fields) | `tests/test_flatten_blank.py` and the [blank field checks](#blank-field-checks) below |
| Drawing a missing unchecked checkbox (`FLATTEN_FORMS`) | proven on constructed inputs within [compatible flattening](conventions.md#compatible-flattening) | `tests/test_flatten_compatible.py` and the [compatible flattening checks](#compatible-flattening-checks) below |
| Retaining a structure-only strikeout (`FLATTEN_FORMS`) | proven for the [compatible strikeout case](conventions.md#structure-only-strikeout) | `tests/test_flatten_strikeout.py` and the [strikeout checks](#structure-only-strikeout-checks) below |
| Static copies with separate fields and unlinked widgets (`FLATTEN_FORMS`) | proven within the [static plan rules](conventions.md#static-field-and-page-plans) | `tests/test_static_pipeline.py` and the [static plan checks](#static-plan-checks) below |
| Static navigation and linked widgets | within the [navigation rules](conventions.md#navigation-and-marked-content-in-static-copies) | `tests/test_static_navigation.py` and the [navigation checks](#static-navigation-checks) below |
| Form copy coverage | measured on the fixed set of eligible inputs | [Mode overlap, display and print, receipts and limits](#form-copy-coverage-on-the-fixed-corpus) |
| Everything else | planned | [ROADMAP.md](../ROADMAP.md) |

## Checkbox round trips

In 0.4.0 (#348), QPDF can set a checkbox's
`/V` and each widget's `/AS` without regenerating the appearances. The
constructed tests cover shared fields, inherited flags, object renumbering,
escaped delimiters and names in UTF-8 and Latin-1. With PDFium's form
environment enabled, the centre pixel of a synthetic white box with a black
mark is 255, 0, 255 in grey before checking, after checking and after
clearing it. The library's ordinary rendering leaves the pixel white.
The tests also supply wrong results to the verifier, including a missed
widget, swapped streams, changed defaults and an unrelated field change.

On 2026-12-26 on macOS arm64, all 104 form corpus files matched their
manifest hashes. Of the 60 containing checkboxes, 42 had at least one
candidate with a writable field flag, indirect references and a common
pair of state names including `Off`. Each candidate file was tried in
memory with the first such field and again with all such fields together.
In 37 files both runs checked and then cleared the boxes, reading fresh
references for the second save. The batch runs covered 794 fields and
806 widgets. For 708 fields the on name differed from `Yes`. Reversing the
order of the check requests gave identical bytes in all 37 files.

For the other 18 files with checkboxes the first checkbox was tried.
Across the 60 files, the first reported reasons for the 23 refusals were
encryption (11), signature indicators (3), a missing state pair (7),
incompatible states across widgets (1) and widget flags (1). These counts
describe the requests tried. They do not classify every field in a file.

## Text round trips

In the original #350 trial, pdfacts built a normal
appearance for each text widget. QPDF saved it together with the field
value and any checkbox changes. The default path used standard Latin
fonts with known metrics and did not embed a font or rely on viewer
generation. The explicit font trials below cover additional choices.

On constructed files, PDFium with widgets enabled draws ink on both
pages after setting and replacing text and none in the text interior
after clearing it. The dots of `ü` add ink above the height of `u`.
The tests also check the emitted character codes, alignment, colour,
shared decoration and defaults, and reject a result with an altered
font encoding even when the value and text commands are correct.

On 2026-12-26 on macOS arm64, all 104 form corpus files matched their
manifest hashes. The 75 containing text fields had 4,885 such fields.
Each trial wrote `Müller` in memory, reopened the result, took fresh
references, cleared the same fields and reopened again. Checks included
the field values, each widget's selected stream and the presence and
removal of the text commands. There were two selections of targets.

- **One field per file.** Prefer indirect fields with compatible writable
  flags, otherwise consider all text fields. Choose the largest widget
  area with height capped at 20 units, breaking ties in field order.
  In 16 of 75 files both saves succeeded, covering 18 widgets. The first
  refusal in each of the other 59 files concerned fonts or custom metrics
  (38), encryption (13), signatures (3), XFA (2), widget flags (1),
  insufficient space (1) or field flags (1). No clear failed after a
  successful write.
- **Batches.** Exclude encrypted files and those with XFA, signature
  indicators or a request for viewer regeneration. Select indirect text
  fields with compatible flags, visible writable widgets at least 48 by
  14 units, room for six characters under any length limit and a default
  appearance beginning with a font name resolving to Helvetica,
  Times-Roman or Courier. This selected 997 fields across 20 files.
  In 15 files the whole batch succeeded in both directions, covering
  727 fields and 756 widgets. Five batches failed on unsupported normal
  appearances (2), font or metric restrictions (1), field entries on
  a separate widget (1) or ambiguous widget text settings (1).

These are overlapping trials of specific requests. In particular a
refused batch says nothing about each field in isolation. Unembedded
nonstandard fonts such as Roboto cannot establish glyph coverage from
the name and widths alone. The default Latin path is limited to the supported WinAnsi mapping.
An explicit supported static TrueType program can extend coverage with
the fonts extra, subject to glyph availability and embedding permissions.
Subsetting also requires permission. These choices do not provide general
text shaping. See [Font selection checks](#font-selection-checks) and
[Subset comparison](#subset-comparison).

## Font selection checks

On 2026-12-26 on macOS arm64, #352 repeated the one-field trial above
with the same selection and input for both choices. All 104 files
matched the manifest hashes. The 75 containing text fields were tried
in memory with `Müller`, then with an empty string after reading fresh
references. Each result was reopened to check the value and the
selected appearance of each linked widget.

| Choice | Files written and cleared | Widgets | First writes refused | Clears refused after a write |
| --- | ---: | ---: | ---: | ---: |
| Original defaults | 16 | 18 | 59 | 0 |
| Explicit Helvetica | 51 | 53 | 24 | 0 |

All 16 default successes passed with the override. Of the 38 refusals
for font or metrics, 35 passed with explicit Helvetica. One each then
failed on an unsupported normal appearance, border style or named
border layout. Both runs refused the same 21 other requests for
encryption (13), signatures (3), XFA (2), widget flags (1), field
flags (1) or fit (1). The explicit option includes the additional
named border layout. These counts do not measure other fields or fonts.

The synthetic TrueType tests construct the outlines, code map, widths
and permissions. They check CID ordering, placement and different
painted shapes, sharing across fields and edits, refusal of altered
maps, widths, program bytes and profile data, and mixed batches in
either order. In an isolated install without fontTools, default and
explicit Latin writes succeeded and a program request raised
`FillFailedError` with the extra to install.

An independent display check used a synthetic form with a checkbox and
the external [Ma Shan Zheng Regular](https://github.com/google/fonts/tree/main/ofl/mashanzheng)
static font (SHA-256 `6d2546bb189c732a8ca29af9e22457b152387d158aa459e4ac2ce1e51788b7fb`).
With PDFium 161.0.8216.0 drawing widgets at scale 3, the interior had
2,201 grey samples below 170 for `张三`, 2,141 after replacement by
`李四`, 4,822 for `北京A123` and zero after clearing. The six Han
characters gave six distinct masks. The checked box had 483 dark
samples inside, dropping to zero when cleared. Reversing the operations
gave identical bytes each time. The nonempty results contained one
copy of the program and the clear contained none. The font lacks
`ü`, which was refused.

## Subset comparison

On 2026-12-26 on macOS arm64, #354 compared the two embedding modes on
the same synthetic form with two single-line text fields and a checkbox,
using the Ma Shan Zheng Regular program identified above. Both fields
used the same font. Each nonempty batch contained eight distinct
characters across Chinese and Latin text. The next edit reopened the
previous result and used the original font bytes again.

| Edit | Full PDF bytes | Subset PDF bytes | Full font bytes | Subset font bytes | Different pixels |
| --- | ---: | ---: | ---: | ---: | ---: |
| Fill both and check the box | 5,867,326 | 13,947 | 5,857,936 | 4,544 | 0 |
| Replace both | 5,867,326 | 14,143 | 5,857,936 | 4,740 | 0 |
| Clear both | 7,768 | 7,768 | 0 | 0 | 0 |

PDFium 161.0.8216.0 drew widgets at scale 2. All 660,960 RGB pixels
agreed at each step. The field values, checked state and selected
appearances read back without warnings. The two text streams had
identical commands across modes. Reversing the operations gave identical
PDF bytes within each mode. A nonempty save contained one program with
7,017 glyphs and 7,015 Unicode mappings in full mode, or nine glyphs
and eight mappings in subset mode. The CID-to-glyph maps used the IDs
in the respective programs, with the same widths and Unicode values.

Constructed fonts also test nested components without Unicode entries,
permission bits, tag collisions, preservation of earlier shared subsets
and refusal of changed outlines, names, maps, rights or program bytes.

## Multiline checks

Constructed files for #356 check inherited flags, exact CR, LF and CRLF
values, repeated spaces, blank lines, mixed Han and Latin text, per-line
alignment, fixed and automatic sizes, and different widths on two pages.
They also check refusal before writing on overflow in one widget and
refusal on reopen after changing only the second displayed line.

On 2026-12-26 on macOS arm64, a synthetic form used the Ma Shan Zheng
Regular program identified above for a Chinese address and mixed-language
notes, alongside a checkbox. The saved address had two explicit lines.
The notes wrapped to three displayed lines from two explicit lines.
Both values read back exactly, including their different line endings
and repeated spaces. The checkbox remained checked. Reversing the
operations gave identical bytes within each embedding mode.

| Edit | Full PDF bytes | Subset PDF bytes | Subset font bytes | Dark pixels in address | Dark pixels in notes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Fill | 5,869,462 | 45,965 | 34,424 | 7,789 | 12,656 |
| Replace | 5,869,234 | 39,809 | 28,496 | 6,876 | 10,952 |
| Clear | 8,180 | 8,180 | 0 | 0 | 0 |

PDFium 161.0.8216.0 with widgets enabled at scale 2 produced identical
1080 by 1072 RGB pixels across modes at each step. Pixels with all
three channels below 170 formed two bands in the address and three
in the notes on both nonempty saves. Each save embedded one shared
program until both fields were cleared. Repeating the initial notes
three times failed the session in both modes.

### Multiline fields in the forms corpus

On the same platform and date, all 104 original files matched their
manifest hashes. Of 4,885 text fields, 257 had the effective Multiline
flag across 38 files. Excluding seven read-only fields left 250 indirect
fields with compatible flags. Each was tried separately in memory on its
original file, once with the form's font and once with an explicit
Helvetica override. There was no document-level preselection.

Each trial set `A1\nB2`, replaced it with `C3\r\nD4` and cleared it,
reopening after each save and using fresh references. Checks included
the exact value, widget links, selected normal stream, displayed codes
and removal of text on clear. Each successful trial covered one widget.
All refusals occurred on the first write.

| Result per field | Form font | Explicit Helvetica |
| --- | ---: | ---: |
| All three writes verified | 16 | 122 |
| Unsupported font or custom metrics | 113 | 0 |
| Encrypted input | 64 | 64 |
| Signature indicators | 46 | 46 |
| Unsupported border | 0 | 6 |
| Read-only, locked or unknown widget flags | 4 | 4 |
| Ambiguous widget settings | 3 | 3 |
| XFA | 2 | 2 |
| Insufficient space | 2 | 2 |
| Unsupported named border | 0 | 1 |

At least one field completed the trial in four files with the form
font and in 22 with Helvetica. The two columns cover the same fields.
These results measure short, explicit lines. The synthetic checks above
cover automatic wrapping and Chinese display.

## Radio round trips

Constructed files for #358 put the widgets on one or two pages in the
reverse of their `/Kids` order. They cover inherited flags and values,
distinct state bytes that decode to the same text, repeated or absent
export strings, reselection, permitted clearing and NoToggleToOff.
Tests also check atomic mixed sessions and refusal on changes to saved
state, child order, defaults, exports and nested appearance resources.

On 2026-12-26 on macOS arm64, a synthetic form with three radio options,
a text field and a checkbox was rendered with PDFium 161.0.8216.0,
widgets enabled at scale 2. Selecting the first option set its centre
to the constructed ink colour. Switching to the second changed 1,044
pixels in each of those two options. Clearing changed 1,044 pixels in
the second. Neither step changed any other pixel, including in the text
and checked box. Repeating the selection gave identical saved bytes.

All 104 forms corpus files matched their manifest hashes. The 40 with
radio buttons contained 564 groups and 1,180 widgets. All groups had
NoToggleToOff, 17 also had Required, and 396 had export strings. Each
group was tried separately in memory on its original file using an
existing on name, preferring a different one from the current value.
After each success the file was reopened and the group switched to
another on name where available, using fresh references.

| Result | With export strings | Without | Total |
| --- | ---: | ---: | ---: |
| First write verified | 324 | 62 | 386 |
| Encrypted input refused | 72 | 106 | 178 |
| Second write switched and verified | 324 | 61 | 385 |

The 385 switches cover every successful group with a second option.
One successful group had a single widget. Both steps succeeded in 35
files and all refusals occurred at the first write. Verification covered
the field values and defaults, widget links and states, export strings,
flags and selected normal streams. The corpus contained no cross-page
group and no group permitting an explicit clear. The constructed cases
cover both.

## Choice round trips

Constructed files for #359 cover single strings and export/label pairs,
inherited values, sorted selections, scrolling in widgets of different
heights, changing and clearing, mixed batches and form-enabled rendering.
Tests introduce faults in the saved options, defaults, export bytes,
indices, top row, label commands, highlight colour and font resources.

On 2026-12-26 on macOS arm64, a separate synthetic workshop form used
the Ma Shan Zheng Regular program identified above. It combined a
Chinese name, a combo box and a four-row multi-select list with Chinese
labels and distinct ASCII exports, a radio group and a checkbox. PDFium
161.0.8216.0 with widgets enabled at scale 2 produced identical 1080 by
1232 RGB pixels with the full font and with subsets at every step.

| Edit | Full PDF bytes | Subset PDF bytes | Highlighted indices | Dark pixels in combo |
| --- | ---: | ---: | --- | ---: |
| Select | 5,866,176 | 23,655 | 0 and 2 | 843 |
| Switch | 5,867,667 | 39,580 | 1 and 3 | 791 |
| Clear | 5,867,417 | 38,186 | none | 0 |

Dark pixels have all three channels below 150. The saved label codes
decoded through the embedded maps to the constructed text. The first
save shared a single 15,400-byte subset. Later edits retained that
subset for the unchanged name. Neither switch nor clear changed a pixel
outside the choice widgets. Clearing left all four list labels visible.

All 104 forms corpus files matched their manifest hashes. Five files
had one combo box each. None had a list box. On each original the first
two nonblank options differing from the original value were selected
in turn, followed by clearing. Each successful step reopened in memory
and used fresh references for the next. Checks covered field values,
defaults, options, original export bytes, indices and the selected
normal stream's displayed codes. All refusals occurred on the first
write. Both columns cover the same five fields.

| Result | Form font | Explicit Helvetica |
| --- | ---: | ---: |
| Select, switch and clear verified | 1 | 2 |
| Encrypted input | 3 | 3 |
| Unsupported font or custom metrics | 1 | 0 |

## Flattening checks

Constructed files for #362 cover transformed appearance boxes, page
rotation and cropping, a trailing transform and clip, inherited
resources with name collisions, nested artwork, retained links, mixed
controls and widgets on different pages. Tests also change the saved
placement, resource call, matrix, artwork, original content, page
rotation and annotation after writing. Each change fails verification.

On 2026-12-26 on macOS arm64, the three synthetic subset PDFs from
the [choice comparison](#choice-round-trips) each reopened with all
five fields and six widgets removed. Each copy had six vector Form
calls and no images. The table counts RGB pixels with any channel
different between PDFium 161.0.8216.0 with widgets and annotations
enabled before flattening and both disabled afterwards.

| State | Copy bytes | Scale 1 | Scale 1.5 | Scale 2 | Scale 3 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Selected | 22,324 | 4,914 | 8,064 | 11,015 | 0 |
| Switched | 38,249 | 4,961 | 8,176 | 11,166 | 0 |
| Cleared | 36,903 | 4,466 | 7,305 | 9,947 | 0 |

The page measures 540 by 616 pixels at scale 1. All differences were
inside the name, combo and list rectangles. The largest channel
difference was 82 out of 255. The ordinary `Page.render()` RGB pixels
of each copy agreed exactly with the corresponding direct PDFium
render at all four scales. Pixel identity with an interactive viewer
at every scale is not guaranteed.

Separately, all 104 original forms corpus files matched their manifest
hashes. One complete document passed the in-memory rewrite and reopen
checks (4 pages, 159 fields and 193 widgets). At scale 1 the same
rendering comparison differed at 343 of 2,003,960 pixels across two
pages. The other two pages matched exactly. The table counts each
refused document once, by the first reason reported.

| Refusal | Files |
| --- | ---: |
| No verifiable AcroForm fields | 28 |
| Tagged document | 25 |
| No verified normal appearance | 23 |
| Encrypted input | 14 |
| Hidden, nonprinting or unsupported widget flags | 4 |
| Unsupported field type or signature | 4 |
| Unverifiable field tree or value | 2 |
| Incompatible checkbox states | 1 |
| Unsupported form field or action | 1 |
| Overlapping annotations | 1 |

## Tagged form checks

The #364 tests construct two pages sharing resources, artwork and
existing marked content. The logical positions of the Form elements
run counter to page order. Checks cover both number tree layouts,
empty array slots, a retained tagged link and PDFium's view of the
resulting structure. Changing reading order, an ID, an association,
alternative text or the document language after saving fails verification.
The README example also runs on a tagged input.

A separate synthetic Chinese workshop form supplied six widget
references, six labels and an existing paragraph with ID 0. The
25,355-byte filled file became a 23,894-byte copy. PDFium 161.0.8216.0
read the paragraph followed by all six labelled Form elements with
IDs 1 through 6. With widgets on before and annotations and widgets
off afterwards, the numbers of different pixels at scales 1, 1.5, 2
and 3 were 4,914, 8,064, 11,015 and zero. All differences were inside
widget rectangles. The three original untagged workshop controls
produced the same PDF and PNG bytes as in the earlier flattening checks.

On macOS arm64 all 104 original forms matched their manifest hashes.
Against #363 the original successful copy was byte-identical and
78 refusals retained their reasons, including all 23 cases lacking
a verified normal appearance. The 25 previous tagged-document
refusals had the following results, counting the first refusal only.

| Result for a previously refused tagged document | Files |
| --- | ---: |
| Verified copy | 9 |
| Unsupported document actions | 8 |
| Missing structure child or object reference | 4 |
| Unverifiable page resources or layering | 1 |
| Unclaimed parent tree entry | 1 |
| Unlinked widget | 1 |
| Inconsistent field and widget ownership | 1 |

This brings complete conversions to 10 of 104 files. The nine added
documents had seven flat and two branching parent trees. Across their
28 pages they contained 446 fields, 520 widgets and 16 other annotations.
The copies had 520 new marked content references and retained the
16 other annotation mappings. At scale 1, 27 pages matched exactly.
One pixel out of 14,051,296 differed, inside a widget rectangle.
Ordinary `Page.render()` RGB output matched PDFium with annotations
and widgets disabled on every converted page. These checks cover
associations and rendering. They do not establish PDF/UA conformance.

## Blank field checks

The #365 tests build empty text fields beside coloured page content,
a link and a button. They also cover inherited values and defaults,
widgets on different pages, malformed appearances, decoration,
ambiguous names, tagged associations and a changed page after saving.
With a shared name PDFium can draw text in a field that has neither
a value nor an appearance. With only an on stream it can draw a
visible outline on an unchecked box, even with zero border width.

In a separate synthetic workshop form, the page supplied the tinted
notes area. The empty text field supplied no artwork. Both the selected
and unchecked copies contained exactly the corresponding button
appearance and no notes drawing. PDFium 161.0.8216.0 with forms and
annotations enabled before flattening and both disabled afterwards,
and ordinary RGB `Page.render()` afterwards, matched pixel for pixel
at scales 1, 1.5, 2 and 3. Removing the unchecked appearance instead
produced a refused input with 320 changed pixels near the box at
scale 2 when switching interactive display on.

All 104 original forms matched their manifest hashes. Compared by
input with #364, all 10 successful copies were byte-identical.
No additional document passed. The other 71 refusals outside the
23 below retained their reasons. The following table counts only the
first refusal among files previously stopped by a missing verified
normal appearance.

| First refusal after #365 | Files |
| --- | ---: |
| No verified normal appearance | 6 |
| Overlapping annotations | 6 |
| Document actions | 5 |
| Field or field action | 2 |
| Ambiguous field names | 1 |
| Widget visibility or flags | 1 |
| Unlinked tagged widget | 1 |
| Unsupported graphics state | 1 |

Across those 23 files, switching annotations and forms on at scale 1
changed pixels inside all 428 checkbox rectangles with a missing
`Off` stream. Of 1,428 text rectangles without `/AP`, one had 11
changed pixels with three nearby checkboxes. Rectangles can overlap,
so this measures regions without attributing the ink to a control.
In the graphics state refusal, separate checks passed for all 63
empty text widgets and 11 selected button streams. The untagged
pages used `/SMask /None`, still outside the untagged rules.

The 10 successes covered 32 pages, 605 fields and 713 widgets.
At scale 1 the before and after comparison differed at 344 of
16,055,256 pixels across three pages, all inside widget rectangles.
Ordinary `Page.render()` matched PDFium with annotations and widgets
disabled on every output page.

## Disabled soft masks in form flattening

The #368 tests cover inherited resources, nested Form streams, tagged
and untagged pages, blank text, ambiguous keys and changed output.
On constructed inputs, the nested artwork and the separate blank-text
and button example rendered identically before and after flattening at
scales 1, 1.5, 2 and 3.

All 104 original forms matched their manifest hashes. Compared with
#367, 10 successful copies were byte-identical and 93 refusals kept
their reasons. The new success has two pages with 63 blank text
widgets and 11 painted button appearances. At the same four scales,
comparing PDFium with widgets and annotations enabled on input and
both disabled on output gave 9, 15, 15 and 23 different RGB pixels.
All were inside painted widgets. No channel changed by more than one
level. Ordinary RGB `Page.render()` matched the output at each scale.

## Local opening views in form flattening

The #369 tests construct two-page forms with direct and indirect
destinations, tagged controls and changed output. Switching the saved
target, replacing null with zero, altering a parameter, changing the
view or removing the action fails verification. Synthetic `Fit`, `FitV`
and `XYZ` controls matched pixel for pixel at scales 1, 1.5, 2 and 3.

All 104 original forms matched their manifest hashes. Compared with
#368, 11 earlier copies were byte-identical. Of 13 document action
refusals, seven became verified copies, five had further action or
script exclusions and one failed page resource or layering checks.
The other 80 files kept their refusal reasons.

The seven new tagged copies preserved six `XYZ` views and one `FitV`
view. All seven target page objects were renumbered. Across 26 pages
with 422 fields, the copies retained 13 other annotations and had
483 marked content references for 483 widgets. At the four scales above,
form-enabled PDFium on the original and ordinary rendering on the copy
differed at 4, 129, 225 and 285 pixels. All were inside painted widgets,
with a maximum channel difference of one. Public RGB `Page.render()`
matched PDFium with annotations and widgets disabled on every copy.

## Overlapping blank text widgets

The #370 tests construct two blank text widgets over coloured page
art with a black stripe, two painted controls and a retained link.
They check both annotation orders, identical and intersecting rectangles,
a shared field, the syntax budget and changed output. Four constructed
examples rendered exactly like an independent control without the blank
widgets at scales 1, 1.5, 2 and 3. Their ordinary flattened renderings
also matched the interactive originals at all four scales.

All 104 original forms matched their manifest hashes. Compared with
#369, the same 18 files succeeded with byte-identical copies. Of the
seven earlier overlap refusals, one still had overlaps between painted
widgets. Four stopped at additional actions, one at an unverified normal
appearance and one at incompatible checkbox states. The other 79
refusals kept their reasons.

The six files with overlaps only between text widgets lacking `/AP`
had 86 intersecting pairs involving 94 widgets. Switching forms and
annotations on in the originals changed no pixels in the union of those
rectangles at any of the four scales. This observation does not establish
the blank field proof or remove other restrictions.

Across all 60 pages of the 18 existing successes, the same four scales
gave 357, 1,148, 1,448 and 2,834 changed RGB pixels between interactive
input and ordinary output, all inside painted widgets. The largest
channel difference was 84. Public RGB `Page.render()` matched PDFium
with forms and annotations disabled on every copy.

**Explicit Off and compatibility sections (#374)**

The constructed two-page case checks distinct coloured Off streams,
repeated declarations on children in reverse page order, inherited
shading resources and tagged placements. Tests also isolate the three
exceptions, reject conflicting or incomplete evidence, and detect
changed shading coordinates in the saved copy. Both synthetic pages
matched exactly at scales 1, 1.5, 2 and 3.

All 104 original forms matched their manifest hashes. Compared with
#373, 18 existing successes kept identical output hashes and 85 refusals
kept their first reasons. One previous incompatible checkbox refusal
succeeded. Its five pages kept their geometry and one other annotation.
All 69 fields and 94 widgets were absent on reopen. Each placement had
its expected marked content reference and parent slot.

At scales 1, 1.5, 2 and 3 respectively, 2, 239, 13 and 490 RGB pixels
differed between that interactive original and the ordinary flattened
copy. All differences were inside painted widgets, with a maximum
channel change of one. Public RGB `Page.render()` agreed exactly with
PDFium with forms and annotations disabled.

**First refusal details (#375)**

Constructed tests check the original annotation index, explicit Off
versus uncertain or unreadable artwork, additional actions, script
indicators and opening destinations. They also distinguish unclaimed
keys, unlinked widgets, unmatched annotation references and missing
logical children. Cases with several obstacles check priority. The
expected messages omit the supplied names, payloads and URLs.

All 104 original forms matched their manifest hashes. Compared with
#374, all 19 successful copies were byte-identical and all 85 refusals
remained refusals. Of those, 59 messages stayed identical. The other
26 kept the previous reason and added context. Seven identified
checkboxes with no matching Off state. Nine identified an `/AA` entry
during the opening view check and three identified field `/AA` entries.
Four identified missing logical children, two located unlinked widgets
and one identified an unclaimed parent key.

All 65 successful pages kept their geometry on reopen. The checks
covered 1,097 marked content references and 30 other annotations.
At scales 1, 1.5, 2 and 3, interactive originals and ordinary copies
differed by 359, 1,387, 1,461 and 3,324 RGB pixels respectively, all
inside painted widgets. The largest channel difference was 84.
Public RGB rendering matched PDFium with forms and annotations disabled.

**Page group and profile preservation (#378)**

Constructed tests check placement over existing artwork, colour and
graphics state scope, shared Forms under different profiles, a direct
nonpainting group and changes to saved bindings, group and stream bytes.
Both pages of a synthetic tagged form matched at scales 1, 1.5, 2 and 3.
In separate synthetic input comparisons at scale 1, switching to Multiply
changed 2,400 RGB pixels. Changing fill opacity to 0.4 changed 864 and
changing stroke opacity to 0.4 changed 1,536. Enabling overprint changed
no pixels in this RGB comparison. It cannot establish equivalence for
colour separations. All four settings were refused.

All 104 original forms matched their manifest hashes. Compared with
#377, 19 earlier successes kept identical output hashes and 83 refusals
kept their reasons. Of the two previous page group refusals, one still
failed because the artwork enabled overprint. The other succeeded,
bringing the total to 20. The five new pages kept their geometry and
two other annotations. The copy had no fields or widgets, with all
82 marked content references verified. On the grouped page all 19
placed Forms and the nonpainting Form used the same profile stream
as the page. Both stored and decoded profile bytes were unchanged.

Comparing interactive input and ordinary output for those five pages
gave 0, 0, 0 and 24 changed RGB pixels at the four scales respectively.
All differences were inside painted widgets. The largest channel
difference was one. Public RGB rendering matched PDFium with forms
and annotations disabled throughout.

**Pressed checkbox diagnostics (#379)**

Constructed inputs distinguish a blue normal Off drawing, a yellow
pressed Off drawing and the cyan page underneath. An apparently blank
widget with missing normal artwork still fails. Tests cover invalid,
damaged, over-budget and unrelated entries, shared streams, neighbouring
widgets, other field types and a single bounded appearance read.

All 104 original forms matched their manifest hashes. Compared with
#378, all 20 successful outputs were byte-identical. All 84 refusals
remained refusals. Seven gained the pressed-state note and 77 kept the
same detail. Reopening the 70 successful pages verified geometry,
32 retained annotations, 1,179 marked content references and seven
local opening views. Interactive originals and ordinary output at
scales 1, 1.5, 2 and 3 differed by 359, 1,387, 1,461 and 3,348 RGB
pixels, all in painted widgets. The largest channel change was 84.
Public RGB rendering matched PDFium with forms and annotations disabled.

The seven affected refusals had 428 checkboxes on 40 pages with a
readable pressed Off stream and no matching normal state. A separate
in-memory experiment compared interactive rendering of the originals,
an unchanged rewrite and a rewrite using those pressed streams as
normal appearances. Neither rewrite counted as a conversion.

| Scale | Pixels changed by unchanged rewrite | Pixels changed by substitution versus rewrite | Outside the rectangle union |
| --- | ---: | ---: | ---: |
| 1 | 0 | 83,254 | 11,554 |
| 1.5 | 0 | 169,699 | 15,864 |
| 2 | 0 | 288,041 | 21,721 |
| 3 | 0 | 615,839 | 30,846 |

At every scale the largest channel change was 191 and 427 of 428
widget rectangles intersected a changed pixel. The comparison rounds
display rectangles outwards to bitmap pixels. All substitutions were
made together, so intersection alone cannot establish the cause of an
individual difference.

## Compatible flattening checks

In 0.4.0 (#382), constructed tests cover
both modes, ordered references to input widgets, reversed child order
across tagged pages, existing and generated drawings together, an
absent field value, explicit decoration and malformed declarations.
They also check byte limits and damage to the drawing before and
after the writer fingerprints the planned resources.

On a synthetic cyan page a 20 by 20 unchecked square without normal
Off artwork showed a faint outline in PDFium with widgets enabled.
Compared with the bare page, 160, 240, 320 and 480 pixels changed at
scales 1, 1.5, 2 and 3. The outline straddled the rectangle edge.
A string caption for the on state gave the same result. The generated
frame stays inside the box and scales with the page.

A separate synthetic page had a saved tick, a plain unchecked box and
an unchecked box with an explicit border and background. A coloured
line crossed each square. PDFium showed two faint frames on the input.
In the copy the line still crossed the plain centre and the declared
background covered the line in the third square. Comparing interactive
input with ordinary output gave the following RGB pixel counts.

| Scale | Changed | Inside saved tick | Outside rounded widget rectangles | More than one pixel outside |
| --- | ---: | ---: | ---: | ---: |
| 1 | 1,568 | 0 | 280 | 0 |
| 1.5 | 3,309 | 0 | 312 | 0 |
| 2 | 5,704 | 0 | 552 | 0 |
| 3 | 12,416 | 0 | 824 | 0 |

All 104 original forms matched their manifest hashes. The default and
explicit strict calls reproduced all 20 successful output hashes and
all 84 refusal details from #379. Compatible mode kept every successful
hash, generated no artwork on those 20 files and converted no additional
file. Of the 84 refusals, 77 kept the same reason. The seven forms with
428 missing Off states each reached a different first obstacle.

| First obstacle in compatible mode | Forms |
| --- | ---: |
| Overlapping annotations | 1 |
| Mixed present and absent text appearances | 1 |
| Signature restriction | 1 |
| Unlinked tagged widget | 1 |
| Widget `/A` entry | 1 |
| Field `/AA` entry | 1 |
| On name of 120 bytes, above the 85-byte limit | 1 |

The 70 successful pages kept their geometry, 32 other annotations,
1,179 marked content references and seven local opening views.
Interactive input and ordinary copies differed by 359, 1,387, 1,461
and 3,348 pixels at those scales, all within painted widgets. The
largest channel difference was 84. On both the synthetic comparison
and these copies, public RGB rendering matched PDFium with forms and
annotations disabled at every scale.

## Structure-only strikeout checks

In 0.4.0 (#384), constructed tagged forms
exercise direct and branching number trees, compressed objects,
an existing marked span, the reciprocal popup, unrelated page links
and saved drawing bytes. Tests also cover hidden entries, actions,
extra references, changed logical order, a popup added to a page after
writing, and graph and stream limits. Both pages of a synthetic example
matched pixel for pixel at scales 1, 1.5, 2 and 3.

All 104 original forms matched their manifest hashes. Compared with
#383, the default and explicit strict calls kept all 20 successful
hashes and all 84 refusal details. Compatible mode kept the 20 hashes
and 83 refusal details. One additional form completed, bringing the
total to 21. No generated appearances were reported.

The six new pages kept their geometry. All 121 widget references became
marked content at their original logical positions, with unchanged
stored and decoded appearance bytes. An independent comparison checked
535 structure nodes including the root, 331 original integer children
and 1,291 original parent array slots. The 128 parent keys became seven,
one per page and one for the strikeout. Its metadata, original marked
span, drawing and closed popup survived object renumbering. Neither
annotation occurred in any page annotation array before or after.

| Scale | RGB pixels compared | Changed within widgets | Changed elsewhere | Largest channel change |
| --- | ---: | ---: | ---: | ---: |
| 1 | 3,010,992 | 0 | 0 | 0 |
| 1.5 | 6,767,154 | 9 | 0 | 1 |
| 2 | 12,033,864 | 3 | 0 | 1 |
| 3 | 27,068,616 | 43 | 0 | 1 |

These counts compare PDFium with widgets and annotations enabled on
the input against ordinary output with both disabled. Public RGB
`Page.render()` agreed exactly with that ordinary output throughout.
Neither the strikeout nor the popup rectangle contained a changed
pixel. Enabling annotations and forms on the saved copy changed no
pixels on any page at any of the four scales.

## Form copy coverage on the fixed corpus

On 2026-12-29 the development branch at `57019402` (#619)
passed the [offline snapshot gate](../bench/README.md#the-form-snapshot-acceptance-gate)
on macOS arm64. All four calls ran on each of the 104 original files.
The denominator stays at 62 unencrypted originals with fields and
widgets. The other 42 comprise 14 encrypted files and 28 without
fields. Constructed tests and modified inputs contribute no successes.

| Call | At #389 | At #598 | At #619 | Share of 62 at #619 |
| --- | ---: | ---: | ---: | ---: |
| Default | 20 | 20 | 20 | 32.3% |
| Explicit strict | 20 | 20 | 20 | 32.3% |
| Compatible | 21 | 21 | 21 | 33.9% |
| Static | 4 | 49 | 50 | 80.6% |
| At least one call | 24 | 50 | 51 | 82.3% |

Default, strict and compatible kept every output hash and refusal
detail from #389. Static kept all four earlier output hashes.
Of the 51 distinct successes, 19 worked in every mode, 30 only in
static, one in all modes except static and one in compatible and static.
The 110 successful calls before integration kept their output hashes.

One more eight-page original passed in static mode. The copy kept all
six listed link annotations and their reading positions. Three lost
their click actions because the stored addresses lacked a scheme.
The writer neither inferred a destination nor visited one. Address
text may still be visible. Two independent parent index entries were
removed with two empty title records and one unlisted link. One
paragraph kept its layout outside the reading order. An assistive
reader may skip it.

The [single-copy review](../bench/README.md#review-one-static-copy)
independently reproduced the 50 static outputs. Their page counts,
loss counts and comparisons in both views agreed with the batch run.

Each mode makes a different commitment about artwork and interaction.
A caller must choose which losses it accepts.

### Display and print

All 111 successful calls repeated deterministically and reopened with
the original page geometry and no remaining form or widgets. The gate
compared 51 pairs of inert controls and checked the public RGB renderer
on 70 distinct outputs. The ordinary modes retain one known discrepancy
in saved artwork. Its eight observations cover four scales and two views
of one input, with a peak channel change of 84.

The 50 static copies contain 204 pages. Display and PDFium print
comparisons gave the same totals below, counted once per view.
The largest static change was one RGB channel level out of 255.

| Scale | Pixels per view | Changed in saved artwork | Changed in generated outlines | Changed in blank or shared regions | Changed outside widgets |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 102,382,072 | 73 | 0 | 0 | 0 |
| 1.5 | 230,113,434 | 1,705 | 0 | 0 | 0 |
| 2 | 409,176,475 | 1,765 | 24 | 0 | 0 |
| 3 | 920,393,326 | 4,413 | 289 | 0 | 0 |

Hiding the 917 verified omissions in 21 separate input controls changed
no pixels in either view. Four screen-only placements use a layer that
a printer or viewer may ignore. These measurements cover the pinned
renderer. Check the intended print path before distribution.

### What the static receipts recorded

The copies removed 4,194 terminal fields and 4,716 widgets. They
retained 62 links and 327 bookmarks. A total of 837 widgets had no
logical position on tagged pages. The copies preserve that limitation.

- The writer generated 170 checkbox outlines and added a Form subtype
  to nine nonpainting markers and one drawing of a single space.
  Four overlapping markers retained separate drawing calls. A saved
  appearance can differ from a stored value. The gate checks the saved
  drawing.
- The copies lost 3,701 live alternate names, 38 separate field
  triggers and 519 widget script triggers, including one focus event.
  Eleven click bindings lost 34 hide or show instructions. Twelve
  reset clicks with a total of 512 field exclusions and one document
  script were removed. The saved view can differ from a view after
  scripts run. No action was run.
- Other receipts account for 14 obsolete bookmarks, three unused
  field descriptions with three labels, two unused widget lists and
  one empty form extension removed. Two widget modification dates were
  discarded. The copies preserve two isolated text positions and 26
  numbered decorations without a place in the reading order.
  One other text position is marked as an artifact on the page and
  claimed by the reading tree. The copy preserves both declarations.
- Two copies each kept an indexed attachment. The checks compared the
  stored bytes, metadata and references before and after the write.
  Rendering controls excluded attachments. No attachment was opened,
  executed or assessed for safety.
- One copy kept a structure-only strikeout and its closed popup. A
  different copy retained 12 checkbox outlines with verified overprint
  settings, ten on a grouped page and two on an ungrouped page.
  Four radio buttons in that copy retained the same stroke settings.
  The overprint list covers checkboxes only.

### Limits on this corpus

Static mode refused 12 eligible originals. The first reason reported
for each falls into one of these groups.

| First static refusal | Originals |
| --- | ---: |
| Web capture index | 1 |
| Pushbutton | 2 |
| Signature field | 2 |
| Ambiguous stacking of overlapping annotations | 2 |
| Unverified field tree or value | 2 |
| No matching normal checkbox appearance | 1 |
| Hidden widget | 1 |
| Locked widget | 1 |

All four calls refused 11 eligible originals. Nine distinct inputs
meet independent exclusion conditions under the current rules. Three
have usage rights signatures, two have empty signature fields, two
exceed object or cross-reference limits, one has locked widgets and
one has hidden populated widgets. These counts come from a separate
read-only inventory. The three usage rights declarations contain
signature dictionaries with contents and byte ranges. This inventory
does not validate the signatures. Two of those forms also contain XFA.
The first refusal can occur earlier in planning.

Even if both remaining inputs passed, the ceiling under those exclusions
would be 53/62 (85.5%). Reaching 90% would require at least 56. This
bound applies to this corpus and these protections.

Both remaining originals have screen-only buttons with visible
lettering. The diagnostic controls below show why preserving those
drawings has yet to meet the display limit.

One original passed the three ordinary calls but static mode refused
its web capture index. Its ordinary copies also account for the eight
saved-artwork observations above. A separate diagnostic that removed
field export names while preserving the source indexes reproduced
those differences. It contributes no static success.

### What to check before distribution

Keep the original and save the copy separately. The
[flattening example](../README.md#flattening-forms)
shows how to read the result. Positions in the receipt refer to the
original file. Use `--create` to write a verified copy to a new path.
Omit that flag to check an existing copy without writing.

- **Attachments.** If `retained_embedded_files` is nonzero, recipients
  can access the file and its metadata. Review the attachment separately
  before sharing. A successful visual comparison cannot establish that
  it is safe to distribute.
- **Saved values.** Check the displayed text and selected buttons
  against the intended result. Review `removed_actions`, `field_actions`
  and `discarded_document_scripts` for lost behaviour. The copy shows
  saved artwork, which can differ from a value formatted by a script.
  A removed `Fo` event means that focusing the original widget could
  have changed its displayed content.
- **Privacy.** A nonzero `retained_strikeouts` count means the file
  still carries review information, potentially including text and
  author details invisible in a preview. Links and bookmarks can
  remain active. `discarded_link_actions` counts retained links whose
  click actions were removed. The address can remain in page or
  annotation text. Flattening provides no redaction.
- **Reading order.** Review `unlinked_widgets` and `unowned_artifacts`.
  Keeping the page appearance cannot supply missing reading positions
  or restore the field labels counted by `alternate_names`.
  If `logical_artifacts` is nonzero, a reader may skip text that the
  structure tree includes. Check the copy with the intended reader.
  A nonzero `detached_layout_paragraphs` count identifies paragraphs
  with layout attributes that remain outside that order. Assistive
  readers may skip them. A zero count cannot establish accessibility.
  Keep the original for independent records removed from the parent
  index. `discarded_parent_entries` counts the entries. Their empty title
  records and unlisted links are counted in `discarded_structure_titles`
  and `discarded_unlisted_links` respectively.
- **Print.** Check generated outlines and verify that the printer
  respects the layer used by `screen_only_widgets`. For positions in
  `cmyk_hairlines`, proof line widths and separations on the intended
  device. The preview cannot predict physical line width. Proof colour
  separations for each entry in `overprint_widgets`. An incorrect
  setting can look identical in a preview. An empty list does not
  rule out overprint in other artwork.

For an unsupported form, ask its author for a print-ready export or
a corrected source with saved appearances. Check any replacement
separately from the fixed cohort. Keep signed originals for signature
verification.

### Separate diagnostic controls

Five saved screen-only button drawings were each placed on a synthetic
blank page at the original page dimensions and widget position. The
controls carried no original page contents or actions. At all four
scales the screen layer kept the button off paper, and nothing changed
outside its rectangle. With the lettering present, every display
comparison exceeded the one-level threshold. The largest RGB channel
changes ranged from 63 to 74. Removing text on both sides for diagnosis
left at most one level of difference. Omitting that text from a copy
would lose visible information.

An additional check on these five controls bounded the error for
adjustments that preserve the channel order of the paint. The background
was neutral under the lettering. Every paint colour satisfied R ≥ G ≥ B,
as did every pixel of the page drawings. Mixing those colours with the
same coverage for all three channels preserves that order. The original
widget overlay reversed it at some letter edges.

For example, if the overlay has B greater than R by 100 levels, moving
both channels by at most 49 cannot produce R ≥ B. For each pixel the
largest of G − R, B − G, B − R and zero therefore gives a lower bound
on twice the largest absolute channel error of an ordered replacement.
Across the 20 display comparisons the largest reversal per comparison
ranged from 101 to 142 levels. The corresponding lower bounds were 51
to 71 levels, well above the one-level limit. In total 9,175 pixel
observations exceeded a reversal of two levels.

This rules out a placement adjustment alone while that colour ordering
holds. In a separate diagnostic, enabling LCD text on the page copy
reduced the peak to at most one in all 20 comparisons. A PDF cannot
rely on the recipient selecting that renderer setting. The default
checks and the pushbutton refusal remain unchanged.

A separate two-page synthetic form combined a hidden note and saved
checkbox outlines. All four combinations of page grouping and overprint
matched exactly at the four display and print scales. Making the note
visible or widening the stroke changed pixels at every scale. Disabling
overprint alone changed no preview pixels. The verifier also checks
the actual graphics states, the profile and their shared references.
Neither experiment contributes to the corpus totals.

## Static form copy checks

In 0.4.0 (#386), byte-built forms exercise
filled and empty fields, reversed field and page order, checkbox siblings
and deterministic per-trigger receipts. Tests cover ambiguous ownership,
unsupported events, hidden references, chained actions, inconsistent
declarations, limits, changed saves and disagreement with the independent
action walk. The README example prints the original widget positions,
events and action kinds before previewing the copy.

All 104 forms matched the original manifest hashes. Compared with #385,
default and explicit strict calls each kept all 20 successful output
hashes and all 84 refusal details. Compatible mode kept 21 successful
hashes and 83 refusal details. Static mode has separate, narrower
requirements. One of 104 files completed and 103 were refused.

Of the 14 forms whose first compatible refusal concerned actions, one
completed. Eleven lacked saved text artwork, including nine with an
opening view and additional actions. Two lacked a matching normal
checkbox Off state. Pressed artwork was never substituted. The successful
eight-page copy preserved 233 selected drawings and reported 21
keystroke and 21 format bindings on 21 widgets. Another 32 action
definitions had no incoming references. The copy contained no widgets,
fields, triggers or action definitions.

For comparison, only the field action dictionaries were removed from
the interactive form in memory. The reachable catalog graph, including
all surviving widget data, page resources and stored appearance bytes,
was checked across renumbering. Strict flattening of this action-free
control yielded the same bytes as the static copy. All selected streams
in the copy matched the originals in both stored and decoded form.

| Scale | RGB pixels compared | Changed within widgets | Changed elsewhere | Largest channel change |
| --- | ---: | ---: | ---: | ---: |
| 1 | 4,014,656 | 0 | 0 | 0 |
| 1.5 | 9,022,872 | 35 | 0 | 1 |
| 2 | 16,045,152 | 55 | 0 | 1 |
| 3 | 36,091,488 | 70 | 0 | 1 |

PDFium rendered the verified action-free control with forms and
annotations enabled and the static copy with both disabled. Public
`Page.render()` agreed exactly with ordinary output on every page at
all four scales. No action ran. This measures the saved artwork only.
It cannot establish how a viewer would format a value after running
a script.

## Blank text in static copies

In 0.4.0 (#388), constructed examples cover
blank and painted neighbours, all-blank pages, direct alternate names,
nonempty values and defaults, action ownership, decoded limits, changed
saves and membership in ordinary and split cross-reference streams.
The executable static example runs with both saved and absent artwork.

All 104 original forms matched their manifest hashes. Compared with
#387, default and explicit strict calls each kept 20 successful output
hashes and 84 refusal details. Compatible mode kept 21 hashes and 83
refusals. Static mode kept the previous successful bytes and all 42
receipt entries. Three more files completed, bringing the static total
to four. Of the 15 previous missing-text-artwork refusals, nine still
failed on additional actions with an opening view. One each failed on
ambiguous names, separate fields and widgets, and checkbox states.
The other 88 static outcomes were unchanged.

The three new copies cover ten pages. They omitted 137 blank text
drawings and preserved all 64 selected checkbox appearances, including
their stored and decoded bytes. The conventional form contributed 63
blanks and 11 checkboxes without actions. The two packed forms added
68 and six blanks, 51 and two checkboxes, and 46 and two removed
triggers respectively. All 48 bindings belonged to blank widgets.
All 127 widgets in the packed forms had alternate names. The copies
lose these tooltips and field accessibility labels.

| Scale | RGB pixels | Within blank rectangles | Changed there | Changed on saved artwork | Changed elsewhere | Largest channel change |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 5,019,512 | 418,750 | 0 | 9 | 0 | 1 |
| 1.5 | 11,282,904 | 925,454 | 0 | 15 | 0 | 1 |
| 2 | 20,062,192 | 1,627,325 | 0 | 34 | 0 | 1 |
| 3 | 45,122,986 | 3,626,480 | 0 | 23 | 0 | 1 |

These counts compare PDFium with widgets and annotations enabled on
verified action-free controls against ordinary output with both disabled.
The in-memory controls removed only field action bindings from the
reachable catalog graph. Checks covered the surviving graph and artwork
across renumbering. Static copies from these controls matched the three
outputs byte for byte. Enabling forms on the controls changed no pixel
inside the blank rectangles. Public RGB `Page.render()` matched ordinary
output exactly. No script ran. This comparison says nothing about a
viewer's formatting after executing an action.

## Static plan checks

The constructed cases in `tests/test_static_pipeline.py` exercise
inherited values and comb limits, reversed child order, radio and
choice states, input-relative receipts for separate owners, shared
bindings, local opening views, layout attributes and tagged pages.
They include packed objects, malformed links, altered saves and an
independent action walk that disagrees with the plan. The README
example also runs on a separate field with two children.

The implementation of #390 was compared with #389 on
104 originals verified against the manifest. Default and explicit
strict each kept all 20 successful output hashes and 84 refusal
details. Compatible kept 21 hashes and 83 refusal details. Static
kept its four successful outputs and all 90 previous widget triggers,
and completed three more files. Across the four calls, 27 of the
fixed 62 eligible files succeeded in at least one mode, up from 24.
The remaining files include unsupported artwork, visibility, field
types, structure links, packed histories and navigation.

The three new copies kept six tagged pages and three local opening
views. Checks on reopening compared geometry, original page streams,
logical structure, marks, page destinations and resources across
renumbering. All 31 selected appearances kept their stored and decoded
bytes. These included 26 buttons and five text widgets. Another 107
text widgets were verified blank. The receipts counted 127 fields,
138 unlinked widgets, 127 lost alternate names, 55 widget triggers
and eight triggers on separate fields.

| Scale | RGB pixels | Changed on saved artwork | Changed in blank rectangles | Changed outside widgets | Largest channel change |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 3,010,992 | 0 | 0 | 0 | 0 |
| 1.5 | 6,767,154 | 36 | 0 | 0 | 1 |
| 2 | 12,033,864 | 0 | 0 | 0 | 0 |
| 3 | 27,068,616 | 30 | 0 | 0 | 1 |

Rendering used **action-free controls on both sides**. In memory, the
input control omitted field action bindings and the opening action.
The output control omitted the opening action. Each surviving catalog
graph was compared across the control rewrite, including all artwork.
Independent checks found no remaining actions before rendering.
PDFium showed widgets and annotations on the input control and neither
on the output control. Public RGB `Page.render()` matched the ordinary
output control exactly. Enabling forms changed no pixel in the blank
rectangles. No script ran. This measures saved appearance fidelity
and says nothing about scripted formatting or accessibility.

## Static navigation checks

The synthetic PDFs in `tests/test_static_navigation.py` exercise renamed
page objects, a link between two widgets, nested and obsolete bookmarks,
literal and named destinations and linked widgets. Negative controls
change a title, target, trigger or mark independently. These cases are
separate from the measurements below.

The #392 revision walk added one static success to the seven reported
for #390. On the same 104 originals, #393 then raised static from 8 to
20. The eight earlier static outputs kept their hashes. Thirteen static
refusals changed detail. Default and strict each kept 20 successes and
compatible kept 21. All three kept the same successful bytes and refusal
details as #389. Nine of the twelve additional static successes were
already covered by another mode. The union rose from 28 to 31 of the
fixed 62 eligible files. The other 42 originals still participated in
the comparison.

The twelve new static copies covered 45 pages, 961 fields and 1,062
widgets. They lost 961 alternate names and five unreachable bookmark
entries. They retained 117 live bookmarks, 21 web links and five local
opening actions. Reopening checked page geometry, widget and field
removal, saved placements, structure and resources. The independent
navigation comparison checked actual destinations by page index.

| Scale | RGB pixels | Changed inside widgets | Changed outside | Largest channel change |
| --- | ---: | ---: | ---: | ---: |
| 1 | 22,582,440 | 4 | 0 | 1 |
| 1.5 | 50,753,655 | 133 | 0 | 1 |
| 2 | 90,253,980 | 815 | 0 | 1 |
| 3 | 203,014,620 | 371 | 0 | 1 |

Only verified action-free controls were rendered. Both sides retained
the link annotations and their rectangles. The viewer drew form widgets
on the input side. The output control's graph also matched the graph
made by flattening the input control. No action was followed. The
measurement covers these saved appearances, without testing a viewer's
response to a click, an accessibility tool or a printer.

### Reading positions in static copies (#399)

Constructed tests cover page, field and logical orders that differ,
two pages sharing a Form element, and a swap of two saved references
that still resolve to the same parent. A separate action-free synthetic
control with two blank widgets and a painted choice had zero changed
pixels inside or outside the widgets at 1, 1.5, 2 and 3 times scale.

Across 104 original inputs the additional layout attributes let one
more file use static mode, taking it from 20 to 21. This file already
passed strict mode. The union stayed at 31 of 62 eligible originals.
Default, strict and compatible retained 20, 20 and 21 successes with
identical bytes and refusals. The previous 20 static copies kept their
hashes. Two remaining static refusals changed detail. No new real
conversion is attributed to the handling of linked blanks.

The additional two-page copy removed 14 fields, 19 widgets and 14
alternate names. It retained eight bookmarks and two web links.
Verified inert controls gave 0, 0, 6 and 9 changed pixels inside
widgets at the four scales, with a largest channel difference of
one and no differences outside. No link was followed.

### Editing defaults on text widgets (#400)

In a read-only inventory of the 62 eligible originals, 13 had local
editing defaults on 480 widgets. Of these, 464 had typed text markers
with only a PDF procedure set in the appearance resources. The rest
included missing, untyped or other appearances. These counts describe
the declarations, not the number of files that can be flattened.
A document can fail a separate check, including the colour space of
a transparency group or the normal state of another widget.

Separately, constructed tests cover shared fonts and encodings, packed
inputs, shadowed values and malformed resource bindings. Two synthetic
action-free controls used the same defaults, one without an appearance
and one with a saved text marker. Each had zero changed pixels inside
and outside widgets at 1, 1.5, 2 and 3 times scale.

### DeviceRGB page groups in static copies (#402)

On all 104 original inputs #400 kept the results of #399 with one
changed static refusal. At #402 this file passed. Static now covers 22
of the fixed 62, and the union rose from 31 to 32. Default and strict
each kept 20 successes and compatible kept 21. Every other outcome,
including the successful bytes and refusal details, matched #400.

The additional page kept its original group, page stream, structure
and 16 selected normal Forms. The 20 widgets lost their alternate
names. Four were blank and 11 had empty text markers. Five used saved
black and white path artwork. After confirming the absence of actions
on both sides, the original was rendered with forms enabled. The
copy also matched the public RGB renderer at every scale.

| Scale | RGB pixels | Changes inside path artwork | In blanks or markers | Outside widgets | Largest channel change |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 501,832 | 2 | 0 | 0 | 1 |
| 1.5 | 1,127,859 | 0 | 0 | 0 | 0 |
| 2 | 2,005,644 | 33 | 0 | 0 | 1 |
| 3 | 4,511,436 | 0 | 0 | 0 | 0 |

Separately, a constructed page left a red stroke and a translated
coordinate system in effect before the widgets. The black stroke and
white fill of the original checkbox stayed in place. There were no
changed pixels at any of the four scales. These comparisons do not
establish colour fidelity on other devices or a printer.

## Static appearance checks

The synthetic cases in `tests/test_static_appearances.py` cover empty
markers in conventional, packed and incremental inputs, inherited values
and defaults, two children in reverse logical order, a saved page jump
and visible background controls. The tests reject other operators,
extra compressed data, aliases, changed resources, changed output bytes,
misplaced artwork and incorrect receipts.

On the same 104 originals, the #396 static pass preserved the 20 outputs
from #397 and added one. Default and strict each kept 20 successes and
compatible kept 21. Across the four calls, 32 of the 62 eligible files
worked in at least one mode, up from 31 at #397 and 24 at #389. The 28
files without fields and 14 encrypted files stayed in the comparison.
Every successful output from both earlier revisions kept its hash and
previous receipt entries. The three ordinary modes kept their refusal
details as well. Of the 100 static refusals at #389, 17 now succeed,
64 have the same detail and 19 have a different detail. All 83 remaining
static refusals match #397. All 21 static rewrites repeated exactly.

The additional copy covered four tagged pages with 79 fields and 83
independently unlinked widgets. It kept the local opening view, page
tags, four original page streams and 14 normal drawings. It preserved
the stored bytes and placement of two empty markers and omitted 67
verified blanks. The receipt reported both markers, 79 lost alternate
names and 102 removed widget triggers. Reopening confirmed geometry,
resources, page contents, navigation and removal of fields and widgets.

For pixel comparisons, separate in-memory controls on both sides
excluded actions and navigation. The comparison checked the surviving
graphs and the absence of actions before enabling PDFium forms on the
input control. The output control used ordinary rendering with widgets
and annotations disabled. `Page.render` agreed with that output at
every scale. The blank and marker areas also matched the input control
with widgets disabled. Areas use outward-rounded widget rectangles.

| Scale | RGB pixels | Blank area | Marker area | Changed inside widgets | Changed outside |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 2,007,328 | 120,981 | 2,223 | 0 | 0 |
| 1.5 | 4,511,436 | 267,570 | 4,915 | 0 | 0 |
| 2 | 8,022,576 | 468,484 | 8,661 | 0 | 0 |
| 3 | 18,045,744 | 1,044,662 | 18,940 | 0 | 0 |

**Why #396 left missing normal Off unsupported**

Of the 31 previously uncovered files, 19 lacked signature indicators
and visibility restrictions. In this diagnostic group, five files had
ten untyped appearances, nine of which were empty text markers. Six
files had 388 unchecked buttons with one normal On state and a pressed
Off stream. One file belonged to both groups. The comparison used
verified action-free controls with the original state dictionaries and
separate copies given a nonpainting normal Off. At every scale, pixels
changed in 387 of 388 rectangles. No change extended two pixels into
the interior. Changes also occurred **outside** the rectangles.

| Scale | Changed inside | Changed outside | Synthetic viewer vs compatible |
| --- | ---: | ---: | ---: |
| 1 | 26,054 | 10,951 | 160 |
| 1.5 | 40,620 | 14,850 | 348 |
| 2 | 53,489 | 20,369 | 468 |
| 3 | 82,770 | 28,853 | 928 |

The last column is a separate synthetic 20 by 20 point checkbox on
cyan. PDFium drew an edge across the boundary even when only a check
caption was present. The compatible vector outline differs at each
scale. Neither a blank nor that outline reproduces this display
reliably. These measurements do not identify a normal drawing from
pressed artwork or predict results for other viewers.

### Saved checkbox overprint (#566)

The byte-built cases in `tests/test_static_ink_bindings.py` give the
page and the checkbox opposite bindings under the same two names.
The tests check the original widget positions for shared and separate
drawings across pages. They exercise altered settings, cloned bindings,
substituted profiles, extra operations and missing or incorrect reports.
The independent placement check derives the two paint operations and
local state bindings from the input and compares the retained graph
through renumbering. A matching RGB preview alone cannot establish
overprint preservation or the result on a particular press.

### Static checkbox hairlines (#482)

The later [hairline rule](conventions.md#checkbox-hairlines-in-static-copies)
allows a verified explicit Off with no normal Off artwork or custom
decoration. Inspect `Edited.generated_appearances` even when the
result lists removed text triggers. The operation retains every
selected saved drawing in the supported group.

The byte-built controls in `test_static_hairline.py` and
`test_gate_hairline.py` cover packed fields, mixed saved and generated
siblings, reading positions, graphics isolation, omitted text, screen
layers, actions and incorrect receipts. The offline check reconstructs
each stroke from the original rectangle at its exact slot. The ordinary
output and PDFium's inert widget overlay on a synthetic 20 by 20 checkbox
with fractional coordinates agreed at all four scales, separately for
display and print. The table counts changed pixels inside and outside
the widget when just that stroke was altered. Each view gave the same
counts. The fixed stroke was one user unit wide.

| Scale | Missing, inside / outside | Shifted right one unit | Fixed width |
| --- | ---: | ---: | ---: |
| 1 | 99 / 65 | 84 / 50 | 95 / 64 |
| 1.5 | 177 / 63 | 155 / 99 | 228 / 128 |
| 2 | 237 / 83 | 205 / 129 | 308 / 168 |
| 3 | 357 / 123 | 306 / 194 | 581 / 375 |

These are synthetic checks with PDFium's print flag. A physical
printer determines the actual hairline width.

## Combined static appearance and page checks

These are separate integration results for #396 with #404. The
construction tests in `tests/test_static_marker_integration.py` combine
linked blanks, empty markers and drawings in different logical and page
orders. The editing font and the appearance font share a name but have
different bindings. Tests change a saved font or logical slot and check
that a missing Form subtype still fails on both DeviceRGB and ICC group
pages. Sibling widgets with mixed presence of normal artwork still fail.

All 104 original hashes matched. Default and strict each kept 20
successes and compatible kept 21. Across all comparisons those three
calls kept their successful bytes and refusal details. The table counts
static outcomes relative to each earlier version. The union counts
files with at least one successful call among the fixed 62 eligible
originals.

| Earlier version | Static hashes retained | New static copies | Same refusals | Changed refusal details | Earlier union |
| --- | ---: | ---: | ---: | ---: | ---: |
| #389 | 4 | 19 | 64 | 17 | 24 |
| #397 | 20 | 3 | 80 | 1 | 31 |
| #404 | 22 | 1 | 81 | 0 | 32 |
| #396 before integration | 21 | 2 | 80 | 1 | 32 |

Combined, 23 static copies succeeded and 33 files worked in at least
one mode. All 23 repeated exactly. All earlier receipt entries matched.
One refusal now identifies a detached page mark after passing the
widget association check, as it did in #404. Missing normal Off remains
a refusal. All 84 successful calls reopened with the expected geometry,
remaining annotation counts and no fields or widgets.

The three additional static copies over #397 covered seven tagged pages
and 113 fields. Of 122 widgets, 71 were verified blanks, 20 were empty
markers and 31 had other saved drawings. Two of the 20 markers gained
a Form subtype. This comparison counts all exact empty markers,
including those already typed. The checks compared the original page
streams and selected appearance bytes, placements, 19 logical slots,
103 independently unlinked widgets, eight bookmarks, two links and
one opening view. The receipts accounted for 113 lost alternate names
and 102 removed widget triggers.

Only verified action-free controls were rendered. The surviving graph
of each output control matched a separate snapshot of the input
control. The public renderer agreed with ordinary PDFium output. The
blank and marker areas also matched the input page with widgets off.

| Scale | RGB pixels | Changes in drawings | In blanks | In markers | Outside widgets | Largest channel change |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 3,512,824 | 2 | 0 | 0 | 0 | 1 |
| 1.5 | 7,895,013 | 0 | 0 | 0 | 0 | 0 |
| 2 | 14,039,508 | 39 | 0 | 0 | 0 | 1 |
| 3 | 31,580,052 | 9 | 0 | 0 | 0 | 1 |

### Unreferenced lists in static copies (#405)

Across the same 104 originals, the two additional static copies
raised static coverage from 22 to 24 of the fixed 62. One already
worked in another mode. Distinct successes rose from 32 to 33.
Default and strict each retained 20 successes and compatible kept
21. All prior successful bytes and all other refusal details
matched #402.

Two originals contained an indirect array with no incoming references
and a separate live array with the same widgets in page order. One
duplicate had 14 entries and the other 22. Each receipt reports one
discarded list. The copies preserved all five original page streams,
60 selected normal appearances, two opening views, three links and
ten bookmarks. The 44 logically linked widgets kept their original
positions. The other 43 had no such links and gained none.

The 78 terminal fields and 87 widgets are no longer interactive.
The receipts also account for 78 alternate names, ten removed widget
triggers and 27 verified blanks. No script ran. Controls for the
visual checks excluded actions on both sides. The blank regions
matched the page background at all four scales.

| Scale | RGB pixels | Changes inside saved artwork | In blanks | Outside widgets | Largest channel change |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 2,509,160 | 12 | 0 | 0 | 1 |
| 1.5 | 5,639,295 | 33 | 0 | 0 | 1 |
| 2 | 10,028,220 | 195 | 0 | 0 | 1 |
| 3 | 22,557,180 | 125 | 0 | 0 | 1 |

A separate constructed page with two widgets and a duplicate list
had zero changed pixels at all four scales.

### Stored Off appearances in static copies (#408)

Across 104 original files, 62 were unencrypted with widgets.
Of those 62, default and strict each converted 20, compatible
converted 21 and static rose from 25 to 26. The combined count
remained 34. All earlier copies were byte-identical to their
counterparts before this change. Earlier static loss reports and
all refusal details in the other modes matched as well.

One four-page original already supported in ordinary modes also
worked in static mode. The copy preserved all four page streams,
77 saved normal appearances and their original reading positions,
eight bookmarks, two links and a local opening view. Its 68 terminal
fields, 77 widgets and 68 alternate names no longer serve as form
data. There were no field or widget actions to remove. The test
disabled navigation on both controls before rendering.

| Scale | RGB pixels | Changes inside artwork | Outside widgets | Largest channel change |
| --- | ---: | ---: | ---: | ---: |
| 1 | 2,007,328 | 0 | 0 | 0 |
| 1.5 | 4,511,436 | 2 | 0 | 1 |
| 2 | 8,022,576 | 0 | 0 | 0 |
| 3 | 18,045,744 | 2 | 0 | 1 |

Two other originals still failed. One has an unsupported action
definition and the other has a name tree for appearances. Neither
entered the success count. A nonpainting fallback for missing Off
artwork remains outside this rule.

Separately, four constructed checkbox and radio examples matched
pixel for pixel at every scale. The down appearance in each case
used different artwork from the selected normal appearance.

### Detached marked text in static copies (#411)

Two of 104 original files reached a later check on navigation.
Both still failed. One page had five physical paragraph marks in
three separate trees outside the reading order. Another had two
parent slots with no corresponding page marks. Neither file
contributed a successful copy. Of the 62 unencrypted originals
with widgets, default and strict each converted 20, compatible
converted 21 and static converted 26. The combined count remained
34. All prior copies and loss reports matched.

Separately, constructed two-page inputs with ordinary and packed
objects preserved four text slots, their child order, a detached
figure and both logical widget positions. Action-free controls
matched at every pixel inside and outside the widgets at scales
1, 1.5, 2 and 3. A missing physical mark stopped the copy.

### Paragraph layout outside the reading order (#613)

On synthetic two-page forms, static copies preserve the paragraph's
indirect layout, the page-bound span and its existing mark without
inserting a logical child. The tests cover ordinary and packed objects,
two distinct paragraphs with equal layout values, and a class on the
span. The independent check matches the original positions on reopening
and rejects a changed line height, a changed mark or an incorrect count.
These are construction tests. They do not add a file to the fixed cohort.

### Mapped paragraph layout outside the reading order (#616)

Byte-built tests cover a single mapping to a paragraph, a separately
mapped section, escaped names and mixed literal and mapped paragraphs
in one branch. The writer and independent check reject a shared map,
a chain or a substituted binding, even when the paragraph count stays
the same. The same warning applies to both kinds of paragraph. No role
names or page text appear in the report.

### Validation and streamed text events (#413)

All 104 original hashes matched. The 62 unencrypted originals with
widgets yielded 20 default, 20 strict, 21 compatible and 27 static
copies. The union rose from 34 at #412 to 35. The other modes kept
their exact results against both #389 and #412, including refusals.
All 26 earlier static copies kept their bytes and loss receipts.
The other 77 static refusals stayed identical to #412. All successes
reopened with matching page geometry and no form fields or widgets.
Repeated static operations gave the same bytes and receipts.

The additional two-page original had 79 fields, 79 alternate names and
90 widgets without logical links. The copy kept its local opening view,
structure and nine page streams. It reused 38 selected drawings and
one empty marker and left 51 blanks unpainted. It lost 52 widget
bindings (26 keystroke, 25 format, one validation) and six bindings
on separate fields (three keystroke and three format). The validation
action had its own compressed script stream. Neither the action nor
that payload survived. No script ran.

Only verified action-free controls reached form rendering. Flattening
the input control gave the same catalog graph as removing navigation
from the copy. Public RGB rendering matched ordinary PDFium rendering.
Each changed pixel was inside saved artwork. No blank or empty marker
differed from the page underneath.

| Scale | RGB pixels | Changes inside drawings | Outside widgets | Largest channel change |
| --- | ---: | ---: | ---: | ---: |
| 1 | 1,003,664 | 12 | 0 | 1 |
| 1.5 | 2,255,718 | 15 | 0 | 1 |
| 2 | 4,011,288 | 63 | 0 | 1 |
| 3 | 9,022,872 | 30 | 0 | 1 |

Separate byte-built tests cover receipt order, validation without a
formatter, ownership, decoding limits, revisions and changed copies.
Plain and packed synthetic controls matched exactly inside and outside
the widget rectangles at all four scales.

## Passive indexes and bookmarks in static copies

The synthetic byte-built cases in `tests/test_static_passive_indexes.py`
exercise the same key in two collections, packed and conventional inputs,
renumbered targets, styled bookmarks and unreachable sibling lists.
They reject aliases, extra actions, invalid colours, incomplete lists
and changed saved keys, resources, stream bytes or style. In a separate
action-free synthetic control, an unused red drawing stayed in the
catalog. The selected blue drawing and the blank background matched
at all four scales. No named appearance supplied widget artwork.

On all 104 original hashes, #409 kept 20 default, 20 strict and 21
compatible successes. Each of these calls kept its bytes and refusal
details against #389 and #410. Static copies increased from 26 at
#410 to 28. Both gains already worked in another mode, so the union
stayed at 34 of 62 eligible files. The 14 encrypted files and 28
without fields remained in the comparison. All 28 static copies
repeated exactly. All earlier successes kept their bytes and existing
receipt entries.

| Static baseline | Same successful bytes | New successes | Same refusals | Changed refusal details |
| --- | ---: | ---: | ---: | ---: |
| #389 | 4 | 24 | 63 | 13 |
| #410 | 26 | 2 | 75 | 1 |

The changed refusal against #410 reached the existing revision check.
An earlier cross-reference stream lacked the required catalog reference.
This input had a named appearance collection. No real conversion is
attributed to that collection. Four navigation refusals remain, covering
other index types, an embedded file collection and unsupported structure
associations on bookmarks.

The two additional static copies kept 12 original page streams,
59 selected drawings and their logical positions across five pages.
The checks covered all 14 live bookmarks, including five with explicit
presentation, the local page bindings and three web links. One old
sibling list, including its descendant, accounted for seven discarded
bookmarks. The copies lost 55 editable fields, 59 widgets and 55 alternate
names. Neither input had a field or widget trigger to remove.

Only verified action-free controls were rendered. A separate snapshot
of each input control matched the surviving graph of its output control.
Public RGB rendering matched ordinary PDFium output. The additional
copies had no blank or empty-marker rectangles to measure.

| Scale | RGB pixels | Changes inside drawings | Outside widgets | Largest channel change |
| --- | ---: | ---: | ---: | ---: |
| 1 | 2,509,160 | 0 | 0 | 0 |
| 1.5 | 5,639,295 | 0 | 0 | 0 |
| 2 | 10,028,220 | 1 | 0 | 1 |
| 3 | 22,557,180 | 0 | 0 | 0 |

### Custom text roles with spaces (#417)

Six of the 62 eligible originals had spaces in custom role names.
Two reached the name check. One still failed on field declarations.
The other already worked in the ordinary modes. Static coverage rose
from 29 to 30. The union stayed at 35. Across all 104 original hashes,
default and strict each kept 20 successes and compatible kept 21.
Every earlier success retained its bytes and receipt.

The additional three-page copy kept four such definitions with
22 uses, ten page streams, five local bookmarks and all 40 widget
drawings in their logical positions. It removed 27 editable fields,
40 widgets and 27 alternate names. There were no field or widget
events, blank rectangles or empty markers. On verified inert controls
the public RGB output matched ordinary PDFium rendering. All pixel
differences occurred inside drawings.

| Scale | RGB pixels | Changes inside drawings | Outside widgets | Largest channel change |
| --- | ---: | ---: | ---: | ---: |
| 1 | 1,505,496 | 0 | 0 | 0 |
| 1.5 | 3,383,577 | 366 | 0 | 1 |
| 2 | 6,016,932 | 15 | 0 | 1 |
| 3 | 13,534,308 | 767 | 0 | 1 |

Separately, plain and packed constructed forms matched exactly at
all four scales.

### Parent declarations in static copies (#418)

Across the 62 eligible originals, four documents had 11 non-widget
parents repeating the print flag of 39 immediate widget children.
One input reached the grouped artwork overprint check and still
failed there. The other three stopped at earlier checks.

The four calls on each of 104 original hashes yielded the same 91
successful copies as #417 across 313 page instances. The bytes and
receipts were identical. Default and strict each covered 20 originals,
compatible 21 and static 30. The union stayed at 35 of 62. The only
change was the one later refusal. No new real copy required rendering.

Separately, three constructed controls covered a group of merged
fields in plain and compressed objects and a nested form with blank
text widgets. After removing actions from the controls, all three
matched their static copies inside and outside the widgets at 1, 1.5,
2 and 3 times scale.

### Split initial cross-reference streams in static copies

The byte-built inputs in `tests/test_static_split_identity.py` (#416)
distinguish a complementary pair of streams in one save from a later
revision. They cover direct identifiers in different string encodings,
packed metadata, a replacement widget and a changed second identifier.
The refusal cases include incomplete or conflicting identity, missing
or overlapping rows, misplaced stream records, external references,
skipped saves and protection indicators.

A separate synthetic form had a blue drawing, a blank widget on cyan
paper and an unused red drawing in the catalog. Both documents passed
the action-free checks before rendering. At 1, 1.5, 2 and 3 times scale,
all 81,250 RGB pixels matched between the interactive input and ordinary
output, including both widget rectangles and the surrounding page.
Public rendering matched ordinary PDFium output. The red drawing stayed
in the index and never appeared on the page.

Before integration with #419 and #420, the 104 original hashes
yielded 20 default, 20 strict and 21 compatible successes. All three
modes kept every refusal detail against both baselines.
All earlier successes kept their bytes and existing receipts.
All 29 static results repeated exactly. Reopening checked page geometry
and removal of the interactive form for all 90 successful calls.

| Static baseline | Same successful bytes | New successes | Same refusals | Changed refusal details | Union over 62 at baseline |
| --- | ---: | ---: | ---: | ---: | ---: |
| #389 | 4 | 25 | 63 | 12 | 24 |
| #414 | 29 | 0 | 74 | 1 | 35 |

The union remained 35 of 62. The stream mentioned under #409 belongs
to the same initial save as the primary trailer. The input now reaches
the object stream extension check. An `/Extends` reference points
forward to a stream stored later in the file. The other input with this
split still fails the widget visibility check. Both remain refused.
There was no new real output for a rendering comparison.

### Obsolete bookmarks between live siblings (#423)

Among 62 eligible originals, four had obsolete bookmarks. Two had
obsolete entries pointing into a gap between consecutive live
siblings. One of those files failed before the navigation check.
The other had two separate old entries between the same neighbours.
It passed the outline check and still failed on a role name in a
superseded object.

Across all 104 original hashes the default, strict, compatible and
static calls kept 20, 20, 21 and 30 successes respectively. The union
stayed at 35 of 62. All 91 earlier copies kept their bytes and receipts
against #422. One refusal changed detail. No real output changed.

Separately, four byte-built controls covered plain and packed storage
and runs under open and closed parents. The verified inert controls
matched inside and outside the widgets at 1, 1.5, 2 and 3 times scale
across 650,000 pixels.

### Structure roles across saves (#424)

In one original, nine earlier element dictionaries referred to the
same page and the same mapped role as their current versions. Their
former parents differed. These entries now pass the history check.
The current structure still refers to missing marked content, so
the conversion stops.

Across 104 originals the default, strict, compatible and static modes
kept 20, 20, 21 and 30 successes, with 35 distinct successes among
62 eligible inputs. Against #423, all 91 earlier copies kept identical
bytes and receipts. One refusal changed detail. No real output changed.

In a separate construction test, four inert controls with two updates
covered ordinary objects and object streams. All 325,000 pixels matched
inside and outside the widgets at 1, 1.5, 2 and 3 times scale.

### Empty private form declarations in static copies (#421)

`tests/test_static_form_declarations.py` builds direct and indirect
forms in conventional, packed and incremental files. It checks the
active declaration count, including replacements, as well as blanks,
markers and painted widgets. It exercises ambiguous owners, malformed
names, duplicate or hidden entries, unsupported actions, protection
indicators, the count bound and changed receipts or saved objects.
Two separate action-free synthetic controls paired a blue drawing
with a blank or a marker on cyan paper. At four scales all 162,500
pixels matched the constructed colours and the interactive views.

The comparison covered all 104 original hashes, including 14 encrypted
files and 28 without fields. Default, strict and compatible calls kept
20, 20 and 21 successes with identical bytes and refusal details against
both baselines. All earlier successes retained their existing receipt
fields. The new count was zero on all previous static successes.

| Static baseline | Same successful bytes | New successes | Same refusals | Changed refusal details |
| --- | ---: | ---: | ---: | ---: |
| #389 | 4 | 27 | 63 | 10 |
| #422 | 30 | 1 | 73 | 0 |

Static copies increased from 30 to 31 of 62 eligible files. The union
rose from 35 to 36. All 31 static outputs repeated exactly. Reopening
checked all 92 successful calls across 315 pages.

The new two-page copy discarded one empty private dictionary, 15
editable fields, 16 widgets and 14 alternate names. No field or widget
action was removed. It retained nine page streams, 14 typed nonpainting
text markers and two saved button drawings. No widget lacked artwork.
The widgets had no reading positions. Independent checks found the
original structure, all four parent tree entries, both link bindings
and their destinations intact. The web link remains clickable.

Only verified inert controls were rendered. Removing the two link
actions in memory on both sides preserved the artwork. Copying the
input control independently reproduced the output control's graph.
The text marker rectangles matched the underlying page. Public RGB
rendering matched ordinary PDFium output throughout.

| Scale | Pixels compared | Changes inside buttons | Inside markers | Outside widgets |
| --- | ---: | ---: | ---: | ---: |
| 1 | 1,003,664 | 0 | 0 | 0 |
| 1.5 | 2,255,718 | 0 | 0 | 0 |
| 2 | 4,011,288 | 0 | 0 | 0 |
| 3 | 9,022,872 | 0 | 0 | 0 |

### Bookmarks associated with logical elements (#426)

Two originals already convertible in other modes now also produce
static copies. Their 22 bookmarks retain their titles, destinations
and logical positions across renumbering. The two copies retain four
links, 26 original page streams and 215 saved drawings in 12 pages.
The 215 widget references became marked content in the same reading
positions. The links remain clickable. No action ran during the test.

The four-scale comparison used separate controls with navigation and
actions removed, verified before rendering. All differences were inside
the drawings and at most one channel level. The public renderer agreed
with the direct rendering of each static control.

| Scale | Pixels | Changed inside | Changed outside |
| --- | ---: | ---: | ---: |
| 1 | 6,021,984 | 1 | 0 |
| 1.5 | 13,534,308 | 2 | 0 |
| 2 | 24,067,728 | 2 | 0 |
| 3 | 54,137,232 | 38 | 0 |

Across 104 original hashes the default, strict, compatible and static
calls succeeded on 20, 20, 21 and 33 originals respectively. The union
stayed at 36 of the 62 eligible files. All 92 earlier copies retained
their bytes and receipts against #428. No other outcome changed.

Separately, four constructed forms with ordinary and packed objects
matched across 325,000 pixels at the same four scales. A control that
redirects a saved bookmark to another heading on the same page fails
the graph comparison.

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

## Release 1.5.0 checks

1.5.0 adds the page operations (#744) to the code of 1.4.0. The gates
ran again on the last commit of the release pull request for #752, with
pikepdf 10.21.0 and PDFium 161.0.8216.0, on macOS arm64, Linux arm64 and
Linux x86_64. Their receipts name that commit and version 1.5.0, and the
pull request records them. The gates are the same as for 1.4.0, and the
reading facts of every receipt are compared with those of 1.4.0. The
maintainer accepted the same pixel exception as for 1.4.0 (#347), for
1.5.0 only and on the same conditions.

## Release 1.4.0 checks

1.4.0 adds the metadata readers (#734) to the code of 1.3.0. The gates
ran again on the last commit of the release pull request for #743, with
pikepdf 10.21.0 and PDFium 161.0.8216.0, on macOS arm64, Linux arm64 and
Linux x86_64. Their receipts name that commit and version 1.4.0, and the
pull request records them. The gates are the same as for 1.3.0, and the
reading facts of every receipt are compared with those of 1.3.0. The
maintainer accepted the same pixel exception as for 1.3.0 (#347), for
1.4.0 only and on the same conditions.

## Release 1.3.0 checks

1.3.0 adds the navigation readers (#723) to the code of 1.2.0. The gates
ran again on the last commit of the release pull request for #732, with
pikepdf 10.21.0 and PDFium 161.0.8216.0, on macOS arm64, Linux arm64 and
Linux x86_64. Their receipts name that commit and version 1.3.0, and the
pull request records them. The gates are the same as for 1.2.0, and the
reading facts of every receipt are compared with those of 1.2.0. The
maintainer accepted the same pixel exception as for 1.2.0 (#347), for
1.3.0 only and on the same conditions.

## Release 1.2.0 checks

1.2.0 adds the form preview (#714) and text search (#715) to the code of
1.1.0. The gates ran again on the last commit of the release pull request
for #721, with pikepdf 10.21.0 and PDFium 161.0.8216.0, on macOS arm64,
Linux arm64 and Linux x86_64. Their receipts name that commit and version
1.2.0, and the pull request records them. The gates are the same as for
1.1.0, and the reading facts of every receipt are compared with those of
1.1.0. The maintainer accepted the same pixel exception as for 1.1.0
(#347), for 1.2.0 only and on the same conditions.

## Release 1.1.0 checks

1.1.0 adds placing content (#702) to the code of 1.0.0. The gates ran
again on the last commit of the release pull request (#716, for #712),
with pikepdf 10.21.0 and PDFium 161.0.8216.0, on macOS arm64, Linux
arm64 and Linux x86_64. Their receipts name that commit and version
1.1.0, and the pull request records them. The gates are M1 through M5b
on the 104 forms, the 67 general documents, the damage gate with default
and scalar JPEG decoding, the time gate alone on the host, the four
flattening modes of the static acceptance, and the caller comparison
outside this repository. The reading receipts are also compared with
those of 1.0.0, because the new writer shares the reading code.

The maintainer accepted the same pixel exception as for 1.0.0 (#347), for
1.1.0 only and on the same conditions.

## Release 1.0.0 checks

1.0.0 has the code of 0.8.0: since `c52fb7b` only release metadata (the
version and the classifier) and documentation changed. The gates ran again
on the last commit of the release pull request (#701, for #700), with
pikepdf 10.21.0 and PDFium 161.0.8216.0, on macOS arm64, Linux arm64 and
Linux x86_64. Their receipts name that commit and version 1.0.0, and the
pull request records them: M1 through M5b on the 104 forms, the 67 general
documents, the damage gate with default and scalar JPEG decoding, the time
gate alone on the host, the four flattening modes of the static
acceptance, and the caller comparison outside this repository.

The maintainer accepted, for 1.0.0 only and as for 0.8.0, that the
default damage comparison fails on pixels for the two known damaged JPEG
sources (#347), provided the files made and the answers agree on all 126
sources, the scalar comparison passes, and every other check passes.

## Release 0.8.0 checks

The preflight at `6c51699` used pikepdf 10.21.0 on macOS arm64, Linux
arm64 and Linux x86_64. M1 through M5b passed on the 104 forms, and all
67 general documents agreed across platforms. The separate host timing
run measured a V2 ratio of medians of 1.332 against the limit of 1.5.
For each platform the four flattening modes matched the earlier run
on all 416 calls (111 copies and 305 refusals). The eight visual findings
on each platform were unchanged.

The default damage comparison failed on pixels (124/126). The generated
files and read results matched in 126/126 cases. On each platform all
pixel digests matched that platform's 0.4.0 run. With scalar JPEG decoding,
all three comparisons matched in 126/126 cases. The maintainer accepted
only the two known damaged JPEG differences (#347) for 0.8.0, conditional
on the same result and all other checks passing on the release candidate.

## Release 0.7.0 checks

Version 0.7.0 holds the fixes of the review before 1.0: #665, #666, #667,
#668, #669 and #675. The engine pins did not change. The release pull
request records `tools/checks.py --all` of the versioned commit on macOS
arm64, Linux arm64 and Linux x86_64. The corpus comparisons below ran on
the development heads of the pull requests named. On the 104 forms and
the 67 general documents, pull request #670 found 132 added `covered_by`
positions (128 in 13 forms files, 4 in 2 general files), all later
widgets without a selected saved appearance, and one more unreadable
coverage value on the forms (23 to 24); every other widget fact, the
field inventories and the warnings matched. Pull request #671 matched its
base byte for byte on the 104 forms and the 67 general documents. The M2
gate (`bench/gates/m2.py`) matched all 174,548 widget comparisons on the
104 forms in #674, and again on the parent and the head of #676. The full
preflight of 0.4.0 was not repeated for this release.

## Release 0.6.0 checks

Version 0.6.0 adds `Field.kid_count` (#661). The engine pins did not
change. The release pull request records `tools/checks.py --all` of the
versioned commit on macOS arm64, Linux arm64 and Linux x86_64. Pull
request #662 compared the widget facts with main on the 104 forms and the
67 general documents and found no file with a differing existing fact.
The full preflight of 0.4.0 was not repeated for this release.

## Widget coverage with generated artwork (#665)

On PDFium 161.0.8216.0, `tests/test_widget_covered_by.py` measures the
centre of a synthetic checked box on grey at scale 1. With forms enabled,
a later empty text widget with white background or a button with white
background and border paints the centre white (255) without a saved
appearance, as does a saved white text appearance. An undecorated text
widget leaves it black (0). Reversing each pair leaves it black.
A saved white Square paints white alone and with forms disabled, yet
the widget pass leaves the centre black in either order. Without forms
the widget pairs leave the grey page (128). All five later entries count
in `covered_by`. No earlier entry counts.

## Release 0.5.0 checks

Version 0.5.0 adds `Widget.kid_index` (#653), `Widget.covered_by` (#654)
and `Fill(max_auto_size=...)` (#655), and fixes the quads of reflected
text (#651). The engine pins did not change. The release pull request
records `tools/checks.py --all` of the versioned commit on macOS arm64,
Linux arm64 and Linux x86_64.

Each change was compared with the main branch before it on the 104 forms
and the general documents, as its pull request records:

- #652, on the 104 forms and 65 of the 67 general documents: only pages
  holding text under a matrix of negative area changed; paths and images
  did not change.
- #656, #657: no file had a differing widget fact.
- #658: 6,929 fills without the new argument gave identical outputs or
  identical refusals.

The full preflight of 0.4.0 was not repeated for this release: the gates
on three platforms, the constructed damage runs and the timing rounds.
Its results above describe 0.4.0.

## Release 0.4.0 preflight

On 2026-12-30 we tested the library at `7894f76e` (#646), still
labelled `0.4.0.dev0`, on macOS arm64, Linux arm64 and Linux x86_64.
The release pull request for #647 records the separate checks of the
versioned commit. The engine pins did not change.

### Real documents

- The three platforms agreed file by file on the 104 forms for m1,
  m2, m3, m4a, m4b, m5a and m5b. This includes the widget and path
  measurements. The general gate reported no findings on 67 documents
  and all compared results agreed. It excludes time and memory use
  from the comparison.
- All three platforms reproduced the [form copy results](#form-copy-coverage-on-the-fixed-corpus)
  on the 104 originals. The 111 successful calls had identical output
  hashes across platforms. The 305 refusals had identical details.
  The loss reports, receipts and visual measurements also agreed.
  Default and strict each accepted 20 of the 62 eligible files,
  compatible 21, static 50 and at least one mode 51.
- At 1, 1.5, 2 and 3 times scale, the 204 pages of the static copies
  had no pixel differences outside widgets in either display or print
  comparisons. Inside widgets the largest change was one channel level
  out of 255. The known saved artwork difference in the ordinary modes
  remained. These measurements do not certify physical print separations.
- In five rounds on the quiet host the median time per file was
  0.0458 s for the reference, 0.0604 s for V2 and 0.0915 s for V1.
  V2 passed the limit of 1.5 with a ratio of medians of 1.318.
  On 38 of the 104 files the individual ratio exceeded 1.5.

### Constructed damage

Each platform completed both seed 1 runs of 600 damaged variants
from 126 sources, with 295 opened and no faults. The strict default
comparison **failed** (exit 1). The generated files and answers agreed
for all 126 sources, the pixels for 124. The two damaged JPEG groups
still render differently across processors. In the separate
`--jpeg-scalar` run all three measures agreed for all 126 sources.
Every per-source row in each mode matched the corresponding platform
and mode in #347. Both comparisons used exact digests.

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

The pinned pikepdf 10.21.0 wheel supplies QPDF 12.4.4.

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
| Minimum Python version | 3.11 for pikepdf 10.21.0 |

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

The [text conventions](conventions.md#glyphs-words-and-lines) document
V1 and V2 differences for `/ActualText`, spaces and ligatures (#211).

At commit `3cb0fc4be0830c831f95168bac6d6171238d6264`, the general gate
found no unexpected results on macOS arm64, Linux arm64 or Linux x86_64.
The receipts agreed on every file. `bench/gates/general_table.py` generated
the tables below from the manifest and all three receipts.

<!-- general-corpus-table:start -->
| Category | Listed | Read | Bytes listed | Pages | Glyphs V2 | Words V2 | Lines V2 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| forms of other countries | 8 | 8 | 904,367 | 16 | 54,731 | 12,565 | 5,722 |
| scientific papers made with TeX | 8 | 8 | 6,151,375 | 156 | 524,445 | 99,439 | 15,215 |
| Chinese, Japanese and Korean | 5 | 5 | 340,044 | 9 | 2,039 | 102 | 83 |
| Arabic | 5 | 5 | 329,740 | 12 | 23,964 | 4,732 | 1,817 |
| Greek and Cyrillic | 5 | 5 | 1,117,462 | 25 | 69,645 | 13,453 | 4,815 |
| scans | 13 | 13 | 24,239,773 | 355 | 350,674 | 65,322 | 19,497 |
| slides and drawings with many paths | 7 | 7 | 12,863,523 | 135 | 50,012 | 8,703 | 4,257 |
| tagged reports with annotations and links | 5 | 5 | 10,731,085 | 383 | 1,001,798 | 152,002 | 20,476 |
| encrypted, damaged or unusual files of public test suites | 11 | 8 | 159,861 | 8 | 170 | 26 | 9 |
| together | 67 | 64 | 56,837,230 | 1,099 | 2,077,478 | 356,344 | 71,891 |

### Pages whose V2 text is unknown

Counted once per function; glyphs, words and lines of `TextRules.V2` told apart:

| Reason and detail | Pages (glyphs V2) | Pages (words V2) | Pages (lines V2) |
| --- | --- | --- | --- |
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

### How subpaths were written and the cost of reading them (#169, 2026-12-25)

PDFium gives the same points for a rectangle drawn with `re` and one drawn
one edge at a time. To tell them apart, `paths()` walks the content with
QPDF and matches the result to PDFium's paths. The walk includes annotation
appearances. `images()` does not run it.

The comparison of `1923863` with `0a0f168` verified all 171 files against
the two manifests by SHA-256. Both revisions opened the same 168 files.
All previously available path and subpath fields agreed, including unknown
values and their reasons. The ordered document warnings matched both at
open and after the last page. The new field had these values, counting each
subpath once and grouping unknowns by reason.

| Corpus | `rectangle-operator` | `segments` | `unreadable` | `engines-disagree` |
| --- | ---: | ---: | ---: | ---: |
| Forms | 38,017 | 32,499 | 488 | 0 |
| General | 10,928 | 24,873 | 8,604 | 22 |

On the shared macOS arm64 host, the median paired increase in CPU time
for `paths()` was **47%** across both corpora. Each of five rounds split
the files into 12 groups and alternated the order of the two revisions.
One child process ran at a time. For each page the timer measured
`time.process_time()` around `paths()` after the page geometry had been
read. The sums exclude opening the file and reading its geometry.

| Round | `0a0f168` (s) | `1923863` (s) | Ratio |
| ---: | ---: | ---: | ---: |
| 1 | 23.651 | 34.772 | 1.47 |
| 2 | 28.303 | 42.987 | 1.52 |
| 3 | 31.730 | 44.945 | 1.42 |
| 4 | 25.518 | 42.092 | 1.65 |
| 5 | 24.105 | 34.850 | 1.45 |

The median of the five ratios is 1.47. Dividing the two columns' medians
gives 1.65. The paired statistic compares each measurement with its own
baseline under the same run conditions. The median paired ratios were
1.459 for forms and 1.457 for the general corpus.

Earlier measurements used different baselines. For example, `4dc04c8`
took 1.61 to 1.63 times the CPU time of `bfcf512` in paired runs. Profiling
at `f13e4a1` attributed most of the extra time in two sampled files to
walking page and appearance content, including checking tokens and operands.
The earlier measurements, commands and per-file profiles are preserved in
`docs/capabilities.md` at `1923863`. The suite passed 7,001 tests at
`203cb85` and 8,064 at `1923863`.
