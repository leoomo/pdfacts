# Comparison with other libraries

Two measurements of pdfacts and four other libraries on the same files, for
issue #200. Part 1 asks facts on constructed files and judges the answers
against construction. Part 2 times and weighs open-and-count-pages, words of
all pages with their boxes, and the form fields on the 104 official German
forms and the 67 general files of the general corpus. Every library runs in an
environment of its own with pinned direct versions.

Part 1's cases were chosen by the authors of pdfacts. They show what each
library says on these cases, not an overall ranking of the libraries; part 2's
tasks are not the same computation in each library (see "What each task
computes" below). Read every number beside what its column computes.

## Versions, date and machine

- Run date: 2026-12-24.
- Part 1 commit (`ask_libraries.py`): base `6082a4d4d151338efb3181536188ac8d2c62d4a0` (its receipt says `-dirty` only because the
  part 2 files were uncommitted beside it; `ask_libraries.py`, `library_cases.py` and the AST of
  `adapters/asking.py`'s `answer()` are verified identical between `6082a4d4d151338efb3181536188ac8d2c62d4a0` and `9251efe226b40a9c819af0aefa2321f1474db89c`).
- Part 2 code commit: `9251efe226b40a9c819af0aefa2321f1474db89c` (`bench/libraries/time_libraries.py` and timed adapter paths).
- Machine model: `Mac16,12` (CPU: `Apple M4`), 10 logical cores (`os.cpu_count()`), architecture `arm64`.
- OS: `macOS-27.2.1-arm64-arm-64bit-Mach-O` (ProductName: macOS, ProductVersion: 27.2.1, BuildVersion: 26B131).
- Limits per child in part 2: wall 60 s, CPU (`RLIMIT_CPU`) 60 s, resident memory 1500 MiB.

| Package / engine | Version |
| --- | --- |
| Python (all five environments) | pdfacts: 3.13.5, pdfplumber: 3.13.5, pymupdf: 3.13.5, pypdf: 3.13.5, pypdfium2: 3.13.5 |
| pdfacts (built from the checkout of #200's branch) | 0.3.0 |
| PDFium in pdfacts / pypdfium2 | 161.0.8216.0 / 161.0.8216.0@sourcebuild-toolchained |
| pikepdf / QPDF in pdfacts | 10.19.0 / 12.4.4 |
| pypdfium2 package | 5.16.0 |
| pypdf (cryptography) | 7.4.2 (51.0.1) |
| pdfplumber / pdfminer.six | 0.11.11 / 20260107 |
| PyMuPDF / MuPDF | 2.3 / 1.28.7 |

`pdfacts` is built from this repository's working tree into its own
environment. Every other library is installed from PyPI at the pinned direct
versions of `ENVIRONMENTS` in `bench/libraries/ask_libraries.py`; what those
bring along is recorded in `receipt.json` and `time_receipt.json`. PyMuPDF is
imported only inside its own `bench/` environment (`adapters/pymupdf_.py`); it
is not a dependency of pdfacts.

## Load (`uptime`) before and after each run, and the idle-machine deviation

**This run's part 2 was made on a shared, loaded machine, contrary to issue
#200's requirement of an idle one** ("Part 2: time and memory, on real files ...
on an idle machine"). Other work ran on the host during the measurements: the
1-minute load average was 2.79 before part 2's overall run and 3.70 after it
on a 10-logical-core machine, and moved between 2.17 and 3.70 across its three
tasks (table below, copied verbatim from the receipts). Part 1 also ran up to
four child processes at a time on that same shared machine.

The numbers above and in part 2's tables are therefore kept and reported as
measured on that shared, loaded machine, not presented as idle-machine
benchmarks. Competing load can shift CPU times and ratios (part 2 times are
per-process user+system CPU of each child, which competing processes do not
add to directly, but scheduling and cache contention on a loaded host affect
timings, and peak RSS of a child is its own resident set, not host-wide
memory). Decision of the maintainer's coordinator on 2026-12-24: **keep this
run's results**, stating this deviation plainly, and **plan a rerun on an idle
machine before the 1.0 release** (as #200 itself also schedules: "It is run
again after #198 and #199 and before 1.0"). No rerun is made now while the
machine is not idle.

The recorded `uptime` lines, unchanged from the receipts:

| Run | `uptime` before | `uptime` after |
| --- | --- | --- |
| Part 1 (`ask_libraries.py`) | `2:46  up  7:33, 1 user, load averages: 2.28 2.70 3.85` | `2:46  up  7:33, 1 user, load averages: 2.42 2.72 3.86` |
| Part 2 overall (after env installs) | `2:48  up  7:35, 1 user, load averages: 2.79 2.71 3.68` | `3:26  up  8:13, 1 user, load averages: 3.70 3.65 3.49` |
| Part 2: open and count pages | `2:48  up  7:35, 1 user, load averages: 2.79 2.71 3.68` | `2:54  up  7:41, 1 user, load averages: 2.17 2.81 3.46` |
| Part 2: words of all pages with their boxes | `2:54  up  7:41, 1 user, load averages: 2.17 2.81 3.46` | `3:18  up  8:05, 1 user, load averages: 3.53 3.37 3.42` |
| Part 2: the form fields | `3:18  up  8:05, 1 user, load averages: 3.53 3.37 3.42` | `3:26  up  8:13, 1 user, load averages: 3.70 3.65 3.49` |

Part 1 ran with its own runner (up to 4 child processes at a time for the 168
case/column questions). Part 2 ran strictly **one child process at a time**, in
round-major order within each task (round 0 over all columns and files, then
round 1, ...).

## Commands to reproduce everything

Run from the root of a checkout, with Python 3.13, `uv`, and the corpus files
placed and verified by `bench/corpus/fetch.py`. Neither corpus's PDFs are
committed; `fetch.py --from DIR` copies local files named as in the manifest
into `bench/corpus/files/` (default `manifest.csv`) or `bench/corpus/general/`
(`general.csv`) after checking every file's SHA-256 against the manifest:

```bash
uv sync
python3 bench/corpus/fetch.py --from /path/to/forms-files
python3 bench/corpus/fetch.py --manifest bench/corpus/general.csv --from /path/to/general-files

# Part 1 (constructed files, judged against construction):
uv run python bench/libraries/ask_libraries.py
uv run python bench/libraries/ask_libraries.py --table

# Part 2 (real files, fresh environments, 5 rounds, one child at a time):
uv run python bench/libraries/time_libraries.py
uv run python bench/libraries/time_libraries.py --table

# Tests of the judging, runner and statistics (constructed values only):
uv run pytest tests/test_ask_libraries.py tests/test_time_libraries.py
```

`fetch.py` flags used for this run: `--from DIR --verify-only` (copy matching
local files after hash check without downloading). The full part 2 run took
2271.58 s wall in total (`open-pages` 371.08 s, `words-boxes`
1421.44 s, `fields` 479.02 s), plus environment installs.

Receipts are written to `bench/out/libraries/receipt.json` (part 1) and
`bench/out/libraries/time_receipt.json` (part 2), with each part 2 child
appended to `time_progress.jsonl` as it finishes. Each progress run is bound
to its run metadata (file SHA-256 hashes, code commit, limits, host identity
including an opaque per-machine token that writes no hostname, and
environments) in a sidecar named after it plus `.meta.json` (for example
`time_progress.jsonl.meta.json`) and a `meta_sha256`
field on each row; `--resume` continues after an interruption without cutting any
file's remaining rounds **only if** that metadata and every row's hash match,
and refuses with `ValueError` on a mismatch or on an unbound older progress
file. Neither receipt holds real-corpus document text or real-corpus exception
messages: part 2's `time_receipt.json` holds counts, times, sizes, manifest
file names and error type names (or exit codes) only, with **0** `why` keys.
Part 1's `receipt.json` holds answers on constructed files, and for caught
adapter exceptions on those constructed files it also holds a `why` string of
the form `ExceptionType: message` (first line, at most 200 characters,
`adapters/asking.py`: `f"{type(error).__name__}: {error}".splitlines()[0][:200]`).
Counting lines containing `"why"` in `receipt.json` gives **16** such exception
descriptions (for example `NotKnown: FPDFText_HasUnicodeMapError` and
`Failed: FPDFAnnot_GetFormFieldValue returns 0`; 5 of the 16 are on
`text-no-unicode`), all from constructed cases.

## Part 1: facts on constructed files

Each case is a PDF built byte by byte by `bench/libraries/library_cases.py`
(two encrypted files are encrypted by QPDF on the construction). The expected
answer comes from the construction, never from a library or from pdfacts.
Result meanings (`ask_libraries.py` `judge()`):

| Result | Meaning |
| --- | --- |
| right | the value constructed, within the case's tolerance; where the case's expected answer is a `Refusal`, a refusal for that exact reason (`Refusal.PASSWORD` or `Refusal.NOT_KNOWN`), per `judge()` |
| wrong | another value, given as if it were known |
| refused | an error, or a statement that the value is not known, where another answer was expected |
| absent | nothing returned (`None`, `""` or `[]`), where another answer was expected |
| no interface | the library has no documented way to ask (`None` in the adapter) |

`*` after a cell marks an answer the adapter assembled from entries of the
file's objects, operators of a content, or a C interface function (`low level`),
rather than a direct call of the library. `broken` would mean the adapter gave
no answer in the agreed form; this fresh run had return status 0 and no `broken` cells.
`right` on the encrypted-file rows where a password is needed is the expected
refusal with reason `password` (`Refusal.PASSWORD`), per `judge()`. **`right` on
`text-no-unicode` is a refusal too, not a text value**: that case's constructed
answer is `Refusal.NOT_KNOWN` (`"not known"`), and `judge()` (`ask_libraries.py`)
implements "Where `answer` is a Refusal, only a refusal for that reason is
right" by checking `said["refused"] == answer`. So on the row for "the text of
three codes, where neither the names of the glyphs nor a /ToUnicode say it",
the `right` and `right*` cells (`pdfacts V1`, `pdfacts V2`, `pdfacts V3`,
`pypdfium2*` and `PyMuPDF`) are all explicit `{"refused": "not known"}` answers
in `receipt.json` (`NotKnown: ...`, including `NotKnown: FPDFText_HasUnicodeMapError`
for `pypdfium2*` and `NotKnown: U+FFFD` for `PyMuPDF`), judged `right` because
`not known` is the expected answer — **not** because they returned text. Only
`pypdf` (`value` `"/g1/g2/g3"`) and `pdfplumber` (`value` `"ABC"`) returned a
value and are judged `wrong`. In "Notes recorded by the adapters" below, the
notes for `pypdfium2` and `PyMuPDF` on `text-no-unicode` describe the adapter's
documented behaviour alongside the refusal check (and what unguarded/default
extraction would give); `judge()` itself and its rules were **not changed**
from part 1's commit. Issue #200's Part 1 summary table describes `refused` as
"an error, or an explicit statement that it is not known" without listing
expected-refusal cases separately; the tables here show what `judge()` returned,
and this paragraph states how expected-refusal cases were judged.

| Case | pdfacts V1 | pdfacts V2 | pdfacts V3 | pypdfium2 | pypdf | pdfplumber | PyMuPDF |
| --- | --- | --- | --- | --- | --- | --- | --- |
| the width and height of a cropped page as it is shown, in points of 1/72 inch, rotated by 90 degrees and with a /UserUnit of 2 | right | right | right | no interface | right | right* | right |
| the words of a line, a space drawn between them | right | right | right | right | right | right | right |
| the words of a line, the second begun half a letter after the first ends, no space drawn between them | right | right | right | right | right | right | right |
| the words of a page with one word turned by 90 degrees | absent | absent | right | right | right | right | right |
| the words of a page with one word turned by 30 degrees | absent | absent | right | right | right | right | right |
| how many letters the content draws, a word of four drawn twice at one place | wrong | right | right | wrong | right | right | right |
| the text render mode of a word drawn invisibly | right | right | right | right* | right* | right* | right |
| the origins on the baseline of the first letter of a word in a form, drawn at two places, in the order drawn | right | right | right | right* | right* | right | right |
| the origin on the baseline of the first letter, in the page's user space, the page rotated by 90 degrees and cropped | right | right | right | right* | right* | right | right |
| the text of three codes, where neither the names of the glyphs nor a /ToUnicode say it | right | right | right | right* | wrong | wrong | right |
| the value of a text field, written two levels above it | right | right | right | refused* | right* | right* | right |
| the partial names of a field, one of which holds a period | right | right | right | right* | right* | right* | right* |
| the options of a combo box, each with its export value and the text shown | right | right | right | no interface | right* | right* | right |
| the /V and the /AS of a checkbox, as written; they contradict each other | right | right | right | right* | right* | right* | right* |
| the four corners of a rectangle drawn with `re` under a matrix that turns by 30 degrees, in any order | right | right | right | right* | right* | right | right |
| the width of a line on the page, 2 wide under a scale of 3 | right | right | right | right* | right* | right | right |
| the four components of a fill colour set with `k` | no interface | no interface | no interface | no interface | right* | right | right* |
| the boxes of an image drawn at three places | right | right | right | right | right* | right | right |
| the /Contents of an annotation, written in UTF-16 | right | right | right | right* | right* | right | right |
| the four components of the /C of an annotation | right | right | right | no interface | right* | right* | right |
| the words, `startxref` 40 bytes off | right | right | right | right | right | right | right |
| the words, the file cut before its cross-reference table | right | right | right | refused | refused | refused | right |
| the words of an encrypted file, asked for without the password it needs | right | right | right | right | right | right | right |
| the words of an encrypted file whose user password is empty | right | right | right | right | right | right | right |

### Notes recorded by the adapters in part 1

| Case | Columns | Note |
| --- | --- | --- |
| page-size | pypdfium2 | documented in units of the page's space; /UserUnit cannot be asked |
| page-size | pdfplumber | the crop box from the page, /UserUnit from its object |
| words-gap | pdfplumber | with `x_tolerance_ratio` set; by default Helloworld |
| words-turned-90 | pdfacts V1, pdfacts V2 | V1 and V2 leave turned words out by their rules |
| words-turned-90 | pdfplumber | with `char_dir_rotated` and `line_dir_rotated` set; by default drawpU |
| words-turned-30 | pdfacts V1, pdfacts V2 | V1 and V2 leave turned words out by their rules |
| text-twice | pdfacts V1 | PDFium removes a letter drawn again at its place |
| text-twice | pypdfium2 | PDFium's text page leaves out a letter drawn again at its place |
| text-no-unicode | pypdfium2 | PDFium marks the codes as errors; `get_text_range()` alone gives ABC |
| text-no-unicode | pypdf | gives the names of the glyphs as text |
| text-no-unicode | PyMuPDF | without TEXT_CID_FOR_UNKNOWN_UNICODE; by default codes come as text |
| field-inherited | pypdfium2 | PDFium does not take the widget for a field, since /FT is inherited |
| field-period | pypdfium2 | the full name without the field's own; a third level above it could not be told apart |
| field-options | pypdfium2 | PDFium gives the text shown, not the export value |
| field-contradiction | PyMuPDF | the value from the widget, /AS from its object |
| colour-cmyk | pdfacts V1, pdfacts V2, pdfacts V3 | the colour is given as displayed, in RGB |
| colour-cmyk | pypdfium2 | PDFium gives the colour converted to RGB |
| colour-cmyk | PyMuPDF | from MuPDF's callback for `k`; `get_drawings()` gives RGB |
| annotation-colour | pypdfium2 | PDFium gives the colour converted to RGB |
| file-startxref | pdfacts V1, pdfacts V2, pdfacts V3 | opened after `recover()`; `open()` refuses the file |
| file-cut | pdfacts V1, pdfacts V2, pdfacts V3 | opened after `recover()`; `open()` refuses the file |

## Part 2: time and memory on real files

The files are the 104 German official forms (`bench/corpus/manifest.csv`,
`bench/corpus/files/`) and the 67 general files (`bench/corpus/general.csv`,
`bench/corpus/general/`; 1102 pages listed in its `pages` column across the 67 rows;
`general.csv` marks 3 of them with `expect` `DamagedFileError`). 7 general files have a non-empty
`password` column in `general.csv`; that password was given to every library
through its environment (`PDF_PASSWORD`), never written to a receipt.

### How a measurement is taken

- **One process per (column, task, file, round).** Command is the library
  environment's Python with `-E -s` (no `PYTHONPATH` or user site packages),
  running `adapters/NAME_.py` for one task and one file. Part 2 runs strictly
  one child at a time. The runner sets `PYTHONHASHSEED` to `0` in each child's
  environment dictionary, **but the child runs `python -E -s` and `-E` ignores
  `PYTHONHASHSEED`**, so `PYTHONHASHSEED` was not in effect in the measured run:
  Python hash randomization was on in every child
  (`sys.flags.hash_randomization == 1`, and `hash("test")` differs between
  children). Verified after the run with
  `PYTHONHASHSEED=0 uv run --no-project python -E -s -c 'import sys;print(sys.flags.hash_randomization,hash("test"))'`,
  which printed `1 -7447989703452797958` on one run and
  `1 7120005503276357688` on the next.
- **Five rounds per cell, no rounds cut.** Per cell the reported time is the
  fastest CPU time of its 5 rounds and the reported peak RSS is the largest
  peak RSS of its 5 rounds.
- **Processor time** is `resource.getrusage(RUSAGE_CHILDREN)` `ru_utime + ru_stime`
  in seconds, measured in the runner as the delta across that one child's run.
  Because nothing else spawns a child during that interval, it is the child's
  user+system CPU. **It includes Python interpreter startup and importing the
  library inside the child**, for every column alike (adapters live in their
  own environments, `pdfacts` included). It is not pure engine parse time.
- **Peak resident size** is the child's `resource.getrusage(RUSAGE_SELF).ru_maxrss`
  at the end of the adapter task, converted to bytes (macOS reports bytes,
  Linux KiB) and shown in tables in MiB.
- **Limits, identical for every library**: 60 s wall time per child (killed by
  process group on expiry), 60 s `RLIMIT_CPU` per child, and 1500 MiB resident
  size limit enforced by the runner polling `libproc.proc_pid_rusage` in
  process every 0.02 s and killing the process group when resident size
  exceeds it (this macOS rejects `RLIMIT_AS` with `EINVAL`, so a runner RSS
  kill is used instead; no helper process is spawned for polling, which would
  otherwise enter `RUSAGE_CHILDREN`). A limit kill, library refusal, raised
  library error, or child exit without a valid answer counts as failure for
  that file. Timeout failures are labelled `TimeoutError` (wall or `SIGXCPU`
  kill), memory limit kills `MemoryLimit`; adapter-caught library errors carry
  the Python exception class name (`type(error).__name__`) only.
- **Default library limits apply.** Each library opens with its default limits
  unless a column says otherwise (for example `pdfacts` `Limits()` on characters
  or forms, or pypdf's `form_fields_maximum_entries`); a raised limit error is a
  failure for that library on that file and named by its exception class.
- **Failed cells and ratios.** If any round of a cell failed, the file is
  failed for that column and task (conservative: a single timeout is not
  dropped to keep a fast round). Per-column median, p90 and slowest file are
  computed over the files that column itself read successfully. Every failed
  file is left out of every library's ratio for that task: ratios use only the
  `common files` set — files all offering columns of that task read — and are
  `median(column times on common files) / median(reference times on common
  files)`. Reference is `pdfacts` for open and fields and `pdfacts V1` for
  words. p90 is linear interpolation at position `(n-1)*0.9` of sorted values.

### open and count pages

Common files in every ratio: 170 of 171. Median of pdfacts on them: 0.0952 s.

| Column | ok | failed | median s | p90 s | ratio vs pdfacts | median items | median RSS MiB | slowest file (s) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| pdfacts | 170 | 1 | 0.0952 | 0.1046 | 1.00 | 4 | 43.8 | test-pr6531-2.pdf (0.1264) |
| pypdfium2 | 171 | 0 | 0.0371 | 0.0379 | 0.39 | 3 | 28.8 | tagged-usgs-sir20265038.pdf (0.0416) |
| pypdf | 170 | 1 | 0.0597 | 0.0676 | 0.63 | 4 | 39.0 | tagged-usgs-sir20265038.pdf (0.0910) |
| pdfplumber | 170 | 1 | 0.0629 | 0.0758 | 0.66 | 4 | 39.3 | 04_Steuererklaerung_ESt1A_2025.pdf (0.1394) |
| PyMuPDF | 170 | 1 | 0.0675 | 0.0687 | 0.71 | 4 | 56.0 | test-pr6531-2.pdf (0.0896) |

Files not read (error type names):

- **pdfacts**: test-encrypted-attachment.pdf (PasswordRequiredError)
- **pypdf**: test-encrypted-attachment.pdf (FileNotDecryptedError)
- **pdfplumber**: test-encrypted-attachment.pdf (PdfminerException)
- **PyMuPDF**: test-encrypted-attachment.pdf (NeedsPassword)

### words of all pages with their boxes

Common files in every ratio: 165 of 171. Median of pdfacts V1 on them: 0.1850 s.

| Column | ok | failed | median s | p90 s | ratio vs pdfacts V1 | median items | median RSS MiB | slowest file (s) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| pdfacts V1 | 170 | 1 | 0.1824 | 0.6092 | 1.00 | 931 | 53.6 | tagged-nist-sp800-57.pdf (6.7274) |
| pdfacts V2 | 165 | 6 | 0.1568 | 0.4899 | 0.85 | 951 | 54.5 | tagged-nist-sp800-57.pdf (4.3817) |
| pdfacts V3 | 165 | 6 | 0.1580 | 0.4924 | 0.85 | 953 | 54.5 | tagged-nist-sp800-57.pdf (4.4589) |
| pypdfium2 | no interface | — | — | — | — | — | — | — |
| pypdf | no interface | — | — | — | — | — | — | — |
| pdfplumber | 170 | 1 | 0.1804 | 0.7697 | 1.02 | 938 | 55.7 | tagged-nist-sp800-57.pdf (8.2475) |
| PyMuPDF | 170 | 1 | 0.0875 | 0.1480 | 0.48 | 931 | 58.8 | tagged-nist-sp800-57.pdf (0.9042) |

Files not read (error type names):

- **pdfacts V1**: test-encrypted-attachment.pdf (PasswordRequiredError)
- **pdfacts V2**: cjk-nonembedded.pdf (Failed), cjk-vertical-fallback.pdf (Failed), cjk-vertical-selection.pdf (Failed), cjk-vertical.pdf (Failed), slides-ntrs-19940019140.pdf (Failed), test-encrypted-attachment.pdf (PasswordRequiredError)
- **pdfacts V3**: cjk-nonembedded.pdf (Failed), cjk-vertical-fallback.pdf (Failed), cjk-vertical-selection.pdf (Failed), cjk-vertical.pdf (Failed), slides-ntrs-19940019140.pdf (Failed), test-encrypted-attachment.pdf (PasswordRequiredError)
- **pdfplumber**: test-encrypted-attachment.pdf (PdfminerException)
- **PyMuPDF**: test-encrypted-attachment.pdf (NeedsPassword)

### the form fields

Common files in every ratio: 170 of 171. Median of pdfacts on them: 0.1080 s.

| Column | ok | failed | median s | p90 s | ratio vs pdfacts | median items | median RSS MiB | slowest file (s) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| pdfacts | 170 | 1 | 0.1080 | 0.1436 | 1.00 | 0 | 44.1 | 12_Sozialhilfe_SGBXII_Antrag.pdf (0.2429) |
| pypdfium2* | 171 | 0 | 0.0513 | 0.0671 | 0.48 | 0 | 33.3 | tagged-nist-sp800-57.pdf (0.1235) |
| pypdf | 170 | 1 | 0.0620 | 0.0796 | 0.57 | 0 | 39.3 | 90_Buergergeld_AnlageEKS_Selbststaendige.pdf (0.1121) |
| pdfplumber* | 170 | 1 | 0.0692 | 0.1332 | 0.64 | 0 | 39.6 | tagged-usgs-sir20265038.pdf (0.4074) |
| PyMuPDF | 170 | 1 | 0.0719 | 0.1006 | 0.67 | 0 | 57.1 | 12_Sozialhilfe_SGBXII_Antrag.pdf (0.3865) |

Files not read (error type names):

- **pdfacts**: test-encrypted-attachment.pdf (PasswordRequiredError)
- **pypdf**: test-encrypted-attachment.pdf (FileNotDecryptedError)
- **pdfplumber**: test-encrypted-attachment.pdf (PdfminerException)
- **PyMuPDF**: test-encrypted-attachment.pdf (NeedsPassword)

* = way without a direct call of the library (`low level`).

Read the columns of these tables carefully: `ok` and `median s`/`p90 s`/`median items`/`median RSS MiB` are over **each column's own successful files**, whose number and set differ between columns. `ratio` is not that `median s` divided by the reference's `median s`. For each offering column `c`, `common_median_time` is the median of `time` over the shared **common files** (the files that succeeded in every offering column of the task); the reference's value on that same set is `reference_common_median`, and `ratio` is `c.common_median_time / reference_common_median` (`summarize_task` in `time_libraries.py`).

`common_median_time` and `ratio` are **computed when tables are built** from the per-file `columns` stored in `time_receipt.json` (`summarize_task` / `table_for_task`, which `time_libraries.py --table` calls): they are **not stored in `time_receipt.json`** (it contains 0 lines with `common_median_time`). Recomputed from `time_receipt.json` (rounded to 4 decimals as in the tables above), the common-set medians are:

| Column | open-pages common s (170 files) | words-boxes common s (165 files) | fields common s (170 files) |
| --- | --- | --- | --- |
| pdfacts / pdfacts V1 | 0.0952 | 0.1850 | 0.1080 |
| pdfacts V2 | — | 0.1568 | — |
| pdfacts V3 | — | 0.1580 | — |
| pypdfium2 | 0.0371 | no interface | 0.0513 |
| pypdf | 0.0597 | no interface | 0.0620 |
| pdfplumber | 0.0629 | 0.1892 | 0.0692 |
| PyMuPDF | 0.0675 | 0.0884 | 0.0719 |

### What each task computes

The tasks are **not** the same computation in each library. These are the
calls the adapters make (code in `bench/libraries/adapters/`).

**Open and count pages (`open-pages`)** — every column uses a direct public open and count (`low level` false):

| Column | What the timed child does | Pages counted |
| --- | --- | --- |
| pdfacts | reads file bytes and calls `pdfacts.open(data, password=...)`; on `DamagedFileError` calls `pdfacts.recover(data)` and opens the recovered bytes (part 1's rule that a library's own recovery step counts — that step is inside the timed child); then `document.page_count` | PDF pages of the document |
| pypdfium2 | `pypdfium2.PdfDocument(path, password=...)` then `len(doc)` (no `init_forms()`) | pages of the PDFium document |
| pypdf | `pypdf.PdfReader(path, password=...)` (default `strict=False`) then `len(reader.pages)` | pages of the page tree pypdf reads |
| pdfplumber | `pdfplumber.open(path, password=...)` then `len(pdf.pages)` | pages of pdfplumber's page list |
| PyMuPDF | `pymupdf.open(path)` and `doc.authenticate(password)` only where `doc.needs_pass`; then `len(doc)` | MuPDF page count |

Note above all that `pdfacts.open` opens **both** of pdfacts's engines: as
`docs/architecture.md` states, "Every document is opened by both engines" (PDFium
and QPDF), and `open()` also classifies input and checks EOF. `pypdfium2` and
PyMuPDF open one C engine; `pypdf` and `pdfplumber` open one pure-Python reader.
Because interpreter startup and library import are inside every child's CPU
time, the medians of this task are close to import cost and must not be read as
a pure page-parse benchmark. On the 170 common files of the open task, every offering column gave the same page count for each file (0 files disagree). (For open-pages `median items`
on each column's own ok files is rounded to whole pages, so an even-size ok set
whose median is 3.5 displays as 4.)

**Words of all pages with their boxes (`words-boxes`)** — pdfacts V1, V2, V3 are
separate columns; two libraries have `no interface` here even though both had
`right` on part 1's word-string cases:

| Column | What the timed child does | Boxes and grouping |
| --- | --- | --- |
| pdfacts V1 | `pdfacts.words(document, i, rules=TextRules.V1)` on every page | glyphs are PDFium's characters (advance/loose boxes per `docs/conventions.md`); PDFium substitutes `/ActualText`, drops some text it takes for text drawn twice, and merges runs of spaces. Words group upright glyphs by the step rules of "Glyphs, words and lines" (word ends at an along-baseline step of 0.15 to 0.8 of glyph size); word boxes hold no white space; turned words are left out (part 1's table above shows `absent` on the 90° and 30° cases). |
| pdfacts V2 | same with `TextRules.V2` | glyphs are the codes the content shows, read on QPDF's tokens (white space codes included as glyphs and ending a word); same step-based word grouping and user-space boxes; turned words left out (part 1 `absent` on turned cases). |
| pdfacts V3 | same with `TextRules.V3` | as V2, with rotated glyphs held in lines (`V3` is `V2` with rotated glyphs in lines); part 1 gives `right` on the 90° and 30° turned-word cases where V1 and V2 give `absent`. |
| pypdfium2 | `no interface` | PDFium's text page gives text ranges, characters and character boxes (`get_charbox`), not words with word boxes; part 1's adapter gave word *strings* by splitting `get_text_range()`. Grouping char boxes into words in the adapter would have the adapter do the word grouping, so this task is marked `no interface` rather than inventing one. |
| pypdf | `no interface` | `extract_text()` returns text; its visitor sees text fragments and matrices, not a documented list of words with boxes. Part 1's `words` was `.split()` on strings with no boxes. |
| pdfplumber | `page.extract_words()` with default arguments on `pdf.pages` (the adapter of part 1's `words-space`) | pdfminer `chars` (layout-parsed page characters) grouped into word dicts with `x0`, `top`, `x1`, `bottom` — coordinates in pdfplumber's top-down space (`top`/`bottom` measured from the page top), tolerances `x_tolerance=3`, `y_tolerance=3` (fixed default numbers, not scaled to font size), ligatures expanded by default. On rotated text part 1's notes record that defaults produce `drawpU` unless `char_dir_rotated`/`line_dir_rotated` are set; part 2 uses defaults. |
| PyMuPDF | `page.get_text("words")` with default arguments on each page | MuPDF's own layout word tuples `(x0, y0, x1, y1, text, block, line, word)` with y downwards from the top-left of the crop box before page rotation (part 1 adapter's convention note); default `TEXTFLAGS_WORDS` = 195 (`PRESERVE_LIGATURES`, `PRESERVE_WHITESPACE`, `MEDIABOX_CLIP`, `CID_FOR_UNKNOWN_UNICODE`). Part 1's table gives `right` for PyMuPDF on the turned-word cases. |

Three consequences matter when reading the words tables:

- `pdfacts` words are in user space (`y` up), while pdfplumber and PyMuPDF boxes
  use their own top-down spaces; this task times the calls, it does not score
  boxes against construction.
- `pdfacts` includes invisible text (`Tr` 3 and 7 paint nothing, but `pdfacts`
  gives them like any other text per conventions) and adapter code raises
  `Failed` where `pdfacts.words` returns `Unknown` for a page — so a page
  whose words are `Unknown` makes that file failed for that pdfacts column
  rather than silently returning fewer words. That is what the `Failed`
  entries on the five `cjk-*` / slides files of pdfacts V2 and V3 are: V2/V3
  read words from content tokens and leave them unknown where their text
  rules cannot read the font/text, while `V1` reads PDFium's text page.
- The table's `median items` is rounded to an integer (`:.0f`) over each
  column's own ok files. More comparable: median word counts on the shared
  `common files` (165 files) are pdfacts V1 951, pdfacts V2 951, pdfacts V3 953, pdfplumber 962, PyMuPDF 943 — close in
  magnitude here, though still not one shared definition of "word". For one
  concrete example, part 1's table above shows PDFium-based V1 and pypdfium2
  giving `wrong` on letters drawn twice at one place where V2, V3, pypdf,
  pdfplumber and PyMuPDF give `right`.

**Form fields (`fields`)** — counts are of different things (terminal fields,
field-tree dict entries, or widget annotations):

| Column | What the timed child does | Items counted |
| --- | --- | --- |
| pdfacts | `pdfacts.fields(document)` | **terminal fields** ("The terminal fields of the document, depth first from /AcroForm /Fields", `docs/reference.md`), not widget annotations: one field with two kid widgets is one item here; `Unknown` raises `Failed` so the file fails for pdfacts. |
| pypdfium2* | `doc.init_forms()` (included in the timed task) and per-page `FPDFPage_GetAnnotCount`/`FPDFPage_GetAnnot`/`FPDFAnnot_GetSubtype`/`FPDFPage_CloseAnnot` via `pypdfium2.raw` (`low level`) | **widget annotations** (`FPDF_ANNOT_WIDGET`); PDFium's C API has no count-all-fields call used here. |
| pypdf | `PdfReader.get_fields()` (`len` of its dict, `0` for `None`) | entries of **pypdf's field dict**, keyed by mapping name as its docstring says ("A dictionary where each key is a field name, and each value is a `Field` object"); not widgets. `get_fields()` also enforces pypdf's field count/depth limits (`LimitReachedError` counted by type name if raised). |
| pdfplumber* | `page.annots` `data` dictionaries with `/Subtype` `/Widget` on `pdf.pages`, opened with `raise_unicode_errors=False` (`low level`) | **widget annotations** from pdfplumber's `annots` objects (part 1's documented object-dict route; pdfplumber/`PDFDocument` has no `get_fields` method). Default `raise_unicode_errors` is `True`; setting it to `False` stops one undecodable annotation `/T` or `/Contents` string from raising out of `page.annots` (measured in smoke on a form). |
| PyMuPDF | `Page.widgets()` for every page of the document (`low level` false — public method) | **widget annotations** yielded by PyMuPDF's `Page.widgets()` generator; adapter counts the yielded `Widget` objects without reading each widget's `.field_value`. |

The median items in the fields table are `0` on each column's own ok files:
more than half of the 171 corpus files have no form fields (median over the
170 common files is also 0). On the 83 common files where
pdfacts's count is above 0, median counts on that same set of files
are: pdfacts 55, pypdfium2 63, pypdf 58, pdfplumber 63, PyMuPDF 63 (a column counting fewer fields can still have 0 on some of them). Nor do the calls materialize the same Python objects:
`get_fields()` builds a dict of `Field` objects and `pdfacts.fields()` returns
`Field` facts, while the PDFium raw count inspects annotation handles and
subtypes, and PyMuPDF yields `Widget` objects that we only count. The fields
times measure exactly those calls, not a common internal representation.

### When another library is a better choice

Claim only what these two tables show. Numbers below come from the part 2 tables above.

- **Page count / metadata only, and you want minimum process overhead**: the
  open task's medians include Python startup and imports. Here pypdfium2's
  median open is 0.0371 s (ratio 0.39, median RSS 28.8 MiB)
  against pdfacts's 0.0952 s (ratio 1.00, median RSS 43.8 MiB);
  pypdf, pdfplumber and PyMuPDF sit at ratios 0.63, 0.66 and 0.71.
  pypdfium2 also opened `test-encrypted-attachment.pdf` for its page count
  where pdfacts, pypdf, pdfplumber and PyMuPDF reported a password-required
  error type (see the failure lists under the tables). On the part 1
  constructed page-size case, pdfacts and pypdf gave `right`, PyMuPDF `right`,
  pdfplumber `right*` and pypdfium2 `no interface` for `/UserUnit`.
- **Words with boxes**: PyMuPDF's default word call has the lowest median here
  (0.0875 s, ratio 0.48, slowest file 0.9042 s vs pdfplumber's 8.2475 s
  on tagged-nist-sp800-57.pdf), with a higher median RSS than pdfacts
  or pdfplumber (58.8 MiB vs pdfacts V1 53.6 MiB and pdfplumber 55.7 MiB).
  pdfplumber's median time is close to pdfacts V1's on common files (ratio 1.02 vs 1.00)
  and pdfplumber reads **five more files** than pdfacts V2/V3 (170 vs 165 ok,
  170 - 165 = 5). Choose by what words mean in your pipeline: pdfacts V2/V3 fail
  on those five files (`cjk-nonembedded.pdf`, `cjk-vertical-fallback.pdf`,
  `cjk-vertical-selection.pdf`, `cjk-vertical.pdf`, `slides-ntrs-19940019140.pdf`,
  `Failed` on `Unknown` words) which pdfplumber and pdfacts V1 both read, V1 and V2 leave out
  turned words (`absent` in part 1) where V3 and PyMuPDF give `right`, and
  pdfplumber's and PyMuPDF's grouping rules differ from pdfacts's (above).
- **Form fields**: on field values and widget facts part 1 gives pdfacts `right`
  without an asterisk on all four field cases, while pypdfium2 gives `no
  interface` for export options and several libraries need `low level` object
  or C-API reads. For counting what the fields columns count, the fields table's ratios are
  pypdfium2 0.48, pypdf 0.57, pdfplumber 0.64, PyMuPDF 0.67 against pdfacts (0.1080 s),
  but most of those columns count widget annotations rather than terminal
  fields (above), and pypdf's `get_fields()` counts dict entries. `pypdfium2`'s
  field count also includes `init_forms()`.
- **Cases where part 1 limits pdfacts**: pdfacts has `no interface` for the CMYK
  components set with `k` (pypdf, pdfplumber and PyMuPDF answer that case),
  V1 and V2 omit turned words, and V1 miscounts the word drawn twice at one
  place (`wrong`, where V2 and V3 are `right`). Conversely, on this
  constructed set pypdf and pdfplumber gave `wrong` on the font without
  `/ToUnicode` where pdfacts was `right`, and `refused` on the file cut before
  its cross-reference table where pdfacts (using its `recover()` step) gave
  `right`. Remember the part 1 cases were chosen by pdfacts's authors.
