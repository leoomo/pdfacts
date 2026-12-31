# bench

Tooling for measuring pdfacts against other libraries. Nothing in this folder
is part of the wheel.

## Corpus

`corpus/manifest.csv` names 104 official German forms by size and SHA-256. The
files are fetched from their sources and are never committed.

`corpus/general.csv` names public files beyond those forms, in the
categories of issue #194, each with its size and SHA-256, the licence or
terms the publisher states and the page that names them, and, where the
source publishes one, the password that opens the file. Beside the
`manifest.csv` columns it has two columns of its own, plus `licence`,
`licence_url` and `password`:

| Column | Meaning |
| --- | --- |
| `licence`, `licence_url` | the name of the licence or terms the page states, and that page. Where a page states less than public domain (NASA NTRS states "Work of the US Gov. Public Use Permitted." or "Public Use Permitted." on its items), that is written |
| `password` | the password the source publishes, where it publishes one: `asdfasdf` for pdf.js's `pr6531_1.pdf` and `pr6531_2.pdf` (`test/unit/api_spec.js` and `api_flattening_spec.js`) and `ELXRTQWS` for `issue3371.pdf` (`test/test_manifest.json`), all at the manifest's pinned pdf.js commit; pypdf's qpdf-built test resources carry the password in pypdf's `tests/test_encryption.py` |
| `pages` | the page count as pikepdf gives it, read on the downloaded file (the page limit and expected errors aside) — so a file's time limit is known before its child starts |
| `expect` | empty, or the error the file has to give. `DamagedFileError` for the three damaged pdf.js files: `test-scan-bad.pdf` and `test-xref-missing.pdf` are damaged by design, and `test-encrypted-attachment.pdf` has its `startxref` pointing to 2242 where no cross-reference section begins, only an entry of one, so PDFium reads it only by rebuilding its table (`open()` rightly refuses it as damaged) |

Every row's terms come from a page that states them and each row's `expect`
and `password` were checked against the downloaded bytes. Three of the
`scans` entries are image-only scans with no text layer and Public Domain
Mark 1.0 on their archive.org item pages; all six Unicode charts are the
fixed-address version 17.0.0 charts (`/Public/17.0.0/charts/PDF/`). `fetch.py
--manifest bench/corpus/general.csv` reads the manifest; its files go to
`corpus/general/`, which git ignores. The behaviour towards the hosts is
the same for both manifests.

```bash
uv run python bench/corpus/fetch.py                 # verify what is present, fetch the rest
uv run python bench/corpus/fetch.py --verify-only   # no network access
uv run python bench/corpus/fetch.py --manifest bench/corpus/general.csv --verify-only
uv run python bench/corpus/fetch.py --from DIR      # copy matching files from a local folder
uv run python bench/corpus/fetch.py --check-sources # download every verified source and compare; writes nothing
```

The manifest states for every entry what is known about its source:

| `source_state` | Meaning | Entries on 2026-09-27 |
| --- | --- | --- |
| `verified` | the source served exactly the listed bytes on the date in `source_checked` | 98 |
| `changed` | the publisher serves other bytes now | 5 |
| `local-only` | no published file has these bytes | 1 |

Only a verified source is downloaded. The six other entries can only be
supplied with `--from`.

A form that was revised by its publisher is reported as `changed` and kept
next to the expected name with the suffix `.changed`. It is never accepted in
place of the listed file. When the revised form is wanted in the corpus, it is
added as a new entry; the old entry stays.

### How the script behaves towards the hosts

Some publishers state conditions for automated clients. The script keeps them
for every host:

| Behaviour | Detail |
| --- | --- |
| it names itself | the `User-Agent` header starts with `pdfacts-corpus-fetch` |
| it reads `robots.txt` first | an address that the host disallows is not fetched |
| `robots.txt` cannot be read | nothing is fetched from that host; a missing file (status 404) means the host has no rules |
| spacing | three seconds between two requests to one host, or the crawl delay the host states, whichever is longer |
| status 429 | it waits 20 seconds and tries again, then 60 seconds, then reports the failure; a longer wait asked for by the host is kept, up to 120 seconds; the slower pace stays for the rest of the run |

A run over all sources sends 132 requests to 34 hosts. Do not repeat it
several times a day: one host answered with status 429 after three such runs
on 2026-09-27.

## Comparison with other libraries

```bash
uv run python bench/libraries/ask_libraries.py            # ask and judge, print the table
uv run python bench/libraries/ask_libraries.py --table    # print the table of the last receipt
```

`libraries/library_cases.py` builds small files and asks one question of each;
the answer follows from the construction, never from a library.
`libraries/adapters/` holds one file per library: how it is asked, and notes on
its answers. Each library runs in an environment of its own. Its version is
pinned; what it brings along is recorded in the receipt.

| Result | Meaning |
| --- | --- |
| right | the value constructed, within the tolerance of the case; where the right answer is to refuse, a refusal for that reason |
| wrong | another value, given as if it were known |
| refused | an error, or a statement that the value is not known |
| absent | nothing, and no sign that something is there |
| no interface | the library has no documented way to ask |

One rule holds for all of them:

- A library is asked in the best way its documentation shows, with settings
  other than the defaults where they help. The note in the adapter says what
  the defaults give.
- An asterisk marks an answer the library has no call for, which the adapter
  put together from entries of the file's objects, from the operators of a
  content, or with a function of a C interface.
- A library's own reading of a damaged file counts, also where it is a step
  of its own that writes the file anew.
- Left out are ways that take away or switch off content to see what is left,
  in the file or in memory, that need another program, or that would have the
  adapter interpret fonts or colour spaces itself.

The cases were chosen by the authors of pdfacts, from facts that pdfacts sets
out to give. They show what each library says in these cases, not which one is
better. A correction of an adapter by someone who knows the library is welcome.

## Referees

A comparison needs a referee that is independent of the libraries being
compared. In order of trust:

1. **Construction.** The test file is built by code; the expected coordinates
   are the construction parameters.
2. **File content.** Options, values and flags of form fields, read from the
   dictionaries in the file.
3. **Rendering.** The page is rendered and boxes are checked against the ink.
4. **Agreement plus review.** Where independent engines agree, the result is
   trusted. Disagreements are judged by a person and recorded.

The output of one library is never the expected value for another.

## Gate scripts and the digest tool

The M1 gate reads every file of the corpus twice: page geometry through
`pdfacts.open`, and glyph data through PDFium itself, after the runtime
installed the font policy. What is there:

| Script | What it does |
| --- | --- |
| `digest.py` | SHA-256 over int, float and str values; the module states the encoding |
| `gates/m1.py` | reads the corpus and writes one receipt: per file a geometry digest, a glyph digest, counts, warnings |
| `gates/compare.py` | compares two or more receipts of one gate, the M1, the M4a, the M4b, the M5a, the M5b or the damage gate, prints one table per file and column: identical, differs, missing, error |
| `gates/m2.py`, `gates/m2_referee.py` | the M2 gate: the widgets and fields of the corpus, against a referee that reads the dictionaries with pikepdf |
| `gates/m3.py` | the M3 gate: the paths and images of the corpus, read twice, their numbers against PDFium's own |
| `gates/m4a.py` | the M4a gate: the glyphs, words and lines of the corpus, digested for comparing platforms, their characters against PDFium's own count, and what the rule set leaves out or may get wrong, counted |
| `gates/m4b.py` | the M4b gate: the glyphs, words and lines of `TextRules.V2` of the corpus, digested for comparing platforms; PDFium's characters looked for among the glyphs at the same origin, and what V2 has that PDFium leaves out, counted apart; the word boxes measured against a rendering of the text alone, for the boxes of V2 and for the boxes of the font descriptor's height |
| `gates/m4b_time.py` | the time gate of M4b, on the host alone: the processor time per file of PyMuPDF's text extraction, of `pdfacts.open` to the page's lines with `TextRules.V2`, and with the default rules |
| `gates/m5a.py` | the M5a gate: what `pdfacts.inspect()` finds, checked with pikepdf; the encrypted files decrypted, and read and written by pypdf and PyMuPDF; faults introduced into the results of `decrypt()` and `recover()` |
| `gates/m5b.py` | the M5b gate: the annotations other than widgets and the words and lines of `TextRules.V3` of the corpus, digested for comparing platforms; per file an EditSession with `Decrypt` alone and one with `Rewrite` alone, each compared with the function it replaces |
| `gates/general.py` | the general gate: every file of `general.csv` in a process of its own, with a wall time and a memory limit, read through the public interface; per function the pages known and unknown, the time and a digest |
| `gates/damage.py` | the gate of damaged files: files made from the small corpus files and from `tests/synthetic`, broken by a seed, each read in a child process by every public reader, `recover()`, `decrypt()` and an edit session, without limits and with small ones, and every reader again after its deadline; per source the counts of what was given and raised, a digest of the facts and one of the pixels rendered. `--jpeg-scalar` starts every child with `JSIMD_FORCENONE=1`, so the platforms decode JPEG alike |

The M2, M3, M4a, M4b, M5a and M5b gates take the same `--commit`, `--out`,
`--only` and `--corpus` as the M1 gate and refuse a run on the same grounds;
the font policy is checked by the M4a, M4b, M5a and M5b gates as well, not by
the M2 and M3 gates, which run on one machine. The M5a gate reads with pypdf and PyMuPDF,
the dependency group `bench`, and refuses a run without it:

```bash
uv run --group bench python bench/gates/m5a.py --commit "$(git rev-parse HEAD)" --out bench/out/m5a-manual.json
```

The rest of this section is about the M1 gate; the M4a, M4b, M5a and M5b
gates run on three platforms and are compared the same way.

Run the gate on one machine, from the repository root, with the corpus in
place (`bench/corpus/fetch.py --verify-only` reports `104 files: ok 104`):

```bash
uv run python bench/gates/m1.py --commit "$(git rev-parse HEAD)" --out bench/out/m1-manual.json
```

`--commit` takes the commit of the working tree, 40 lowercase hex digits.
`--only ID ...` reads part of the corpus and writes `"partial": true` into
the receipt; `--corpus DIR` reads the files from another folder. A file that
is missing, or whose SHA-256 is not the one in the manifest, ends the run
with status 2 and no receipt. Status 1 means the receipt was written and a
file is under `errors`.

Compare receipts with:

```bash
uv run python bench/gates/compare.py bench/out/m1-darwin-arm64.json bench/out/m1-linux-arm64.json
```

It refuses a receipt that is partial, that names other engines or another
commit, or where no receipt names any file. It exits 0 only when every file
is identical in every column.

Receipts go to `bench/out/`, which git ignores; they are never committed. A
receipt holds digests, counts and versions, never text of a document and
never a warning text.

### The run on three platforms

```bash
python3 bench/gates/run.py m1
```

`run.py` takes the gate, `m1`, `m4a`, `m4b`, `m5a`, `m5b` or `damage`, and runs
`bench/gates/<gate>.py` on
macOS natively (in a fresh copy of the working tree) and in the Linux arm64
and Linux x86_64 containers of `tools/checks.py`, all three over the same
snapshot of the tree. It refuses to run while the working tree has uncommitted
changes, and when `bench/corpus/fetch.py --verify-only` does not report
`104 files: ok 104`. The corpus is not part of the snapshot: each run places
it from a read-only source with `fetch.py --from`, which checks every hash. A
platform that fails leaves no receipt of an earlier run behind. With
`--jpeg-scalar`, the damage gate's option above, the receipts go to
`bench/out/jpeg-scalar/` under the same names.

The three receipts go to `bench/out/`, named `m1-darwin-arm64.json`,
`m1-linux-arm64.json` and `m1-linux-amd64.json` on this machine. A full run
took 14.5 s on the host, 25.0 s in the arm64 container and 32.3 s in the
emulated amd64 container (2026-09-29); reading the corpus alone took 13.1 s,
19.0 s and 25.0 s. Compare them with:

```bash
uv run python bench/gates/compare.py bench/out/m1-darwin-arm64.json bench/out/m1-linux-arm64.json bench/out/m1-linux-amd64.json
```

`run.py` does not compare the receipts itself; that is the next step, and its
exit status says whether every file was identical on every platform.

Each receipt names its gate, and `compare.py` compares the receipts of one
gate only: a receipt of another gate, or one that names none, is refused.
For the M4a gate, `python3 bench/gates/run.py m4a` writes
`m4a-darwin-arm64.json`, `m4a-linux-arm64.json` and `m4a-linux-amd64.json`,
and the comparison has a column for each of the glyph, the word and the line
digests, and one for the tallies: the unknown values, what is not given or
left out, the new lines inside one text object, the pages whose characters
differ from PDFium's and the pages not compared:

```bash
uv run python bench/gates/compare.py bench/out/m4a-darwin-arm64.json bench/out/m4a-linux-arm64.json bench/out/m4a-linux-amd64.json
```

For the M4b gate, `python3 bench/gates/run.py m4b` writes
`m4b-darwin-arm64.json`, `m4b-linux-arm64.json` and `m4b-linux-amd64.json`.
The comparison has a column for each of the glyph, the word and the line
digests of `TextRules.V2`, one for the agreement with PDFium's characters (the
classes, the unknown values and the pages unknown as a whole) and one for the
word boxes measured against the rendering. PDFium's characters are looked for
among the glyphs of V2 white space included. The rendering is PDFium's on each
platform, rounded up to whole pixels with the page stretched over them, and
points are mapped by that scale; the last column says also whether the three
platforms render the text alone to the same counts. The gate reads the images with numpy and scipy,
pinned in the dependency group `dev`, which `uv sync` installs; their versions
are in the receipt's `engine_info`, and a comparison of receipts made with
other versions is refused. The gate prints the totals, the classes of the
agreement, the counts of the word boxes for both heights, and two verdict
lines, `word boxes correct: N of M (x.xx%), at least 99%: yes/no` and `the
descriptor's height does better: yes/no`. It exits 0 only when no file had an
error, no page's text was unknown as a whole, the rendering of every page was
mapped as PDFium maps it, at least 99% of the word boxes judged were correct,
and the descriptor's height does not do better; where it does, the gate exits
1, since the question goes back to the maintainer (`ROADMAP.md`, M4b). A word
box is judged unless all the glyphs of its word are invisible, which take no
ink; a visible word with no ink of its own is judged and not correct, and
counted apart.

```bash
uv run python bench/gates/compare.py bench/out/m4b-darwin-arm64.json bench/out/m4b-linux-arm64.json bench/out/m4b-linux-amd64.json
```

The time gate of M4b is run on the host alone, on a quiet machine: look at
`uptime` and `top` first, and leave the machine alone while it runs. It needs
PyMuPDF from the group `bench`, imported where it is used, and refuses a run
without it. For each file it takes turns, for `--rounds` rounds (5 if not
given), between PyMuPDF's text page (its dict, raw dict and words), `pdfacts`
from `open` to the lines of every page with `TextRules.V2`, and the same with
the default rules, and keeps the fastest processor time of each:

```bash
uv run --group bench python bench/gates/m4b_time.py --commit "$(git rev-parse HEAD)" --out bench/out/m4b-time-manual.json
```

It prints a line for each file with the three times, then the medians of the
three, the ratios over PyMuPDF's of the medians and the medians of the ratios
per file, the files where V2 takes more than 1.5 times as long, and the verdict
line `median time per file, ratio of the medians: x.xxx, at most 1.5: yes/no;
median of the ratios per file: y.yyy`. It exits 0 only when no file had an
error, at least one file was timed and that ratio is at most 1.5. Its receipt
names the gate `m4b-time`; `compare.py` does not compare it, since times differ
from run to run.

For the M5a gate, `python3 bench/gates/run.py m5a` installs the group
`bench` on each platform and writes `m5a-darwin-arm64.json`,
`m5a-linux-arm64.json` and `m5a-linux-amd64.json`; the comparison has a
column for each of the inspection, the decryption, the recovery and the
faults introduced:

```bash
uv run python bench/gates/compare.py bench/out/m5a-darwin-arm64.json bench/out/m5a-linux-arm64.json bench/out/m5a-linux-amd64.json
```

For the M5b gate, `python3 bench/gates/run.py m5b` writes
`m5b-darwin-arm64.json`, `m5b-linux-arm64.json` and `m5b-linux-amd64.json`.
The comparison has a column for each of the annotation, the word and the line
digests, and one for the edit session's equivalence with `decrypt()` and
`recover()`. The encrypted files are compared through `decrypt()` only, for an
encrypted write is never the same twice; the others through `recover()`. The
gate exits 0 only when no file had an error, no page's facts were unknown as a
whole, and every session's result equalled the function's — so a platform
whose gate fails leaves `run.py` no receipt to compare:

```bash
uv run python bench/gates/compare.py bench/out/m5b-darwin-arm64.json bench/out/m5b-linux-arm64.json bench/out/m5b-linux-amd64.json
```

For the damage gate, `python3 bench/gates/run.py damage` writes
`damage-darwin-arm64.json`, `damage-linux-arm64.json` and
`damage-linux-amd64.json`: 600 files of seed 1. No damaged file is stored;
`uv run --locked python bench/gates/damage.py --variant N --write PATH` makes
file N again. The gate exits 1 when a call
raises what is not a `PdfactsError`, when a reader answers after its deadline,
and when a child ends before its answer, takes more than 120 seconds over a
file or more than 2 GiB. Exit status 2 means the run was refused. A pass
says that these files found no fault, not that none exists. The comparison
checks three things separately — the files made, the answers and the pixels.
Each damage receipt records `environment.jpeg_simd` as `default` or `scalar`.
Compare only receipts from the same mode. The comparison refuses a mix or a
missing mode. Use the original comparison tool for older unlabelled receipts.

```bash
uv run python bench/gates/compare.py bench/out/damage-darwin-arm64.json bench/out/damage-linux-arm64.json bench/out/damage-linux-amd64.json
```

#### The scalar JPEG run

Two damaged JPEGs in the seed 1 run produced different pixels on arm64 and
x86_64. With SIMD disabled in libjpeg-turbo both images agreed across all
three platforms. To repeat that comparison, run the following commands.

```bash
python3 bench/gates/run.py damage --jpeg-scalar
uv run python bench/gates/compare.py bench/out/jpeg-scalar/damage-{darwin-arm64,linux-arm64,linux-amd64}.json
```

The runner sets `JSIMD_FORCENONE=1` only in the reader children on the host
and in both containers. Each child reports its setting. The default run
requires the variable to be unset. Neither mode changes the caller's
environment. The seed, limits and exact checks stay the same. Differences
can still occur and still fail the comparison.

For a single platform, give the receipt its own path.

```bash
uv run --locked --group bench python bench/gates/damage.py --commit "$(git rev-parse HEAD)" --out bench/out/jpeg-scalar/damage-manual.json --jpeg-scalar
```

To reproduce a variant, generate it with `--variant N --write PATH` as
usual. Set `JSIMD_FORCENONE=1` before starting the process that **reads**
the resulting file. This can slow down JPEG decoding and affects other
users of libjpeg-turbo in that process.

### Review one static copy

To create a separate PDF after all checks pass, choose a new filename in a
trusted local directory and run

```bash
uv run --locked python bench/gates/static_review.py --create original.pdf static.pdf
```

The command stages the checked bytes in the destination directory, flushes
and reads them back, then publishes the complete file with a hard link.
Use a filesystem that supports hard links. An existing file or link at the
destination prevents publication, even if it appeared during review. Keep
the directory private. An interrupted process can leave a temporary file
containing the document.

To check an existing copy without writing anything, use the same locked
development checkout that made it and omit `--create`.

```bash
uv run --locked python bench/gates/static_review.py original.pdf static.pdf
```

Use trusted local files. Supply the exact input to `FlattenForms(mode="static")`
first. If you filled the form before flattening, supply that saved, filled
version. Read-only review requires a byte match with the current writer's
output. Even a later save that only changes metadata will fail this check.
The reviewer never opens the supplied copy in a PDF reader.

Both commands run the static writer in memory and check the reopened
result, geometry, retained artwork, navigation and losses. They use the
same inert controls, blank checks, public rendering check and
[regional comparisons](#the-form-snapshot-acceptance-gate) as the corpus
gate. They run display and print at 1, 1.5, 2 and 3 times the page size.
No script runs and no link is followed. Neither command modifies the
original, writes a receipt file or affects the fixed corpus.

- Exit 0 means the copy was created or matched and all checks passed.
  Review the printed loss counts. For individual widget details, use the
  [writer's receipts](../README.md#flattening-forms).
  Check hidden review information and retained attachments before sharing.
  The command counts attachments without opening or assessing their contents.
  When widget, field or document scripts were removed, the command warns
  once to check the saved appearance against the intended values. The same
  warning identifies a removed focus script. A reset or visibility action
  alone does not trigger a script warning. A nonzero `unlinked_widgets`
  count means the original had widgets outside its logical reading order.
  Check whether assistive software can read their content in the copy.
  A nonzero `logical_artifacts` count warns that readers may skip text
  even though the structure tree gives it a reading position.
  A nonzero `detached_layout_paragraphs` count warns that readers may
  skip paragraphs outside that order. Both text and JSON reports include
  these counts and warnings without quoting the page text.
  Proof overprint and screen-only layers on the intended print path.
- Exit 1 means a mismatch, a failed check or missing evidence. Treat any
  displayed counts as diagnostic. In particular, text edges can exceed the
  one-level RGB limit even with unchanged text drawing commands.
- Exit 2 means the check or file operation could not finish. The original must
  support static flattening. When the readers cannot verify encryption or
  the field list, the command reports `unknown-encryption` or `unknown-fields`
  and stops before calling the writer. For common writer refusals it adds
  a fixed hint about the first obstacle, such as a locked control or
  ambiguous stacking order. Other problems may remain. An unsupported
  signature field alone does not establish that the form is signed.
  Unknown reasons keep the generic message. Neither command prints the
  writer's error detail, retries another mode or renders a refused input.
  Each regular file must fit in 64 MiB and
  each page must fit in 16 million pixels at 3x. These local review limits
  do not apply to the corpus gate.

#### Read the result as JSON

Add `--json` to either command to read one object from standard output.

```bash
uv run --locked python bench/gates/static_review.py --json original.pdf static.pdf
```

Check that `version` is 1 and `status` matches the exit code. Only status 0
includes an `outcome` of `verified` (existing file) or `created` (new file).

- `loss` gives one count per `StaticLoss` field. Lists become counts.
  `generated` counts generated appearances.
- `actions` counts removed widget scripts (`scripts`, including the `focus`
  subset), Hide clicks and steps (`hide`, `steps`), and ResetForm clicks
  and excluded fields (`reset`, `exclusions`).
- `regions` gives one row per `view` (`display` or `print`) and `scale`.
  Each row includes total `pages` and `pixels`, changed pixel counts
  (`saved`, `drawn`, `blank`, `shared`, `outside`) and the largest absolute
  RGB channel difference (`peak`).
- Show the `warnings` to the person preparing the copy for distribution.

Failure returns a fixed `reason` and may include a human-readable `hint`.
For example, `copy_mismatch` means the supplied bytes differ from the
writer's output. `writer_refused` means the writer declined the input.
For `visual_failure`, a hint can identify which view and scale exceeded
the limit in saved artwork, a generated outline, a blank widget or the
area outside widgets. A region identifies where the pixels changed.
Page content behind a control can also affect that region. The command
makes no diagnosis from incomplete measurements and never retries with
different rendering settings.
No failure includes success counts, even when publication fails after
the visual checks. Paths, digests, widget positions, field values and
engine messages stay out of the result. Counts can still distinguish
documents, so keep results private.

This developer tool is not a sandbox. Keep normal process isolation and
resource limits in place. The command cannot establish that a saved
drawing reflects the intended field value, that a script would leave it
unchanged or that a copy is safe to disclose.

### The form snapshot acceptance gate

An offline acceptance gate for the flattening of forms (`#391`, `#397`), run
from a clean checkout with a corpus of its own:

```bash
uv run --locked python bench/gates/static_acceptance.py --commit "$(git rev-parse HEAD)" \
    --corpus /path/to/bench/corpus/files \
    --baseline /path/to/baseline.json [--previous PATH] [--out PATH] [--scales 1,1.5,2,3]
```

It verifies all 104 manifest files against their SHA-256 — missing, changed
or duplicated inputs are refused — classifies them with the library into the
pinned groups of 62 eligible files with fields and widgets, 28 in
`no-fields` and 14 in `encrypted`. For continuity the latter two groups
include unverifiable field lists and unverifiable encryption respectively.
The gate refuses a classification that differs from the pinned baseline,
a dirty working tree, or a commit that is not the checked-out head
(`#397`). It then runs the default, the explicit strict, the compatible and
the static flattening on every input, and records each result by input hash,
refusal class, output hash, action and loss receipts, counts and the union of
inputs that complete in at least one mode. Every copy is written again and
compared for determinism, reopened, and checked for page count, geometry, an
empty form and widget inventory, its retained non-widget annotations, the
surviving navigation digest with pages keyed by position, and — for a static
copy — its `StaticLoss` against independent counts. If verification fails,
the gate records the writer outcome and the failure, skips all visual work
for that copy and withholds acceptance. The counts include fields,
widgets, blanks, tooltips, unlinked widgets, discarded widget lists,
retained links and attachments, and live and discarded bookmarks.
Count labels only on members of the field tree and page widgets,
once per declaration.
In tagged originals count widget slots without a structure key.
A duplicate of a whole page's widget list counts as detached only
when no active object or trailer refers to it. Inspect stream
dictionaries without interpreting stream bytes as references.
For navigation, compare all catalog entries in scope and page links
as a single graph. Match link sources by page and position among
surviving annotations, even without a page backlink. Compare shared
references and hash stored stream bytes, including indexed artwork
that no page paints. Bind each bookmark's `/SE` to its path of child
positions in the logical tree. Two headings can have the same role
on the same page. The role, page and child presence checks still apply
at that position after widget replacement. The private navigation
digest format changed in #464. Compare input and output within a run.
Cross-run regressions still use the PDF hashes and receipts.

For an embedded file, match the file specification and stream to the
active-content inventory on each read. Count references from all active
objects, including unused definitions. Check the stored length separately
because the navigation fingerprint omits stream lengths. The fingerprint
covers the names, other metadata and stored bytes. Only the actual PDF
keeps the attachment. Both inert rendering controls omit the name tree.

For an indexed static copy the gate maps each structure identifier to
its path of child positions and its role in the reading order. Both
must survive renumbering and widget replacement. The comparison stays
in memory and stores no identifiers in the receipt. Only the rendering
controls omit the verified index leaf. They retain the logical elements
and their identifiers. The check for a surviving `/Names` anywhere in a
control still applies.

For every successful copy, resolve inherited page resources at the nearest
ancestor when absent on the page. Account for each added XObject name
with a placement call and for the screen layer property with a verified
screen placement. Compare the remaining bindings, transparency groups,
original page streams in order and selected saved Forms in a single graph.
This checks shared targets across pages even when object numbers change.
The writer can copy the resource dictionaries it extends. Check normalized
markers and single-space drawings in this same traversal. Only their
verified source streams get the expected Form subtype for comparison.
Derive intersections from original annotation boxes and check each
nonpainting call. Independently parse the saved text shows across
siblings, compare them with the stored space and verify that the
selected embedded font is shared. Check the two lists of original
slots separately from empty markers that gained a subtype. Shared font references must
still agree across markers, saved drawings and original page resources.

Read only the writer's unfiltered placement commands for geometry. Match
the blank slots, normalized markers and generated drawings in annotation
order. Projecting the four corners through the Form and page matrices
must recover the widget rectangle to one millionth of a page unit, or two
millionths for a compatible generated box whose size and position round
separately. For a static checkbox hairline compare the exact stroke at
its input slot against the original rectangle. Independently collect
generated positions on DeviceCMYK transparency pages, check both groups
and the retained resource graph, and match the ordered subset against
`cmyk_hairlines`. The two preview passes cannot certify physical line
widths or press separations.

For a tagged widget, match its original object reference to the same
child slot in the saved reading order. Its mark must identify the actual
page and the next appended parent-array entry in paint order. Check that
entry's owner and the identifier in the placement command, even when
the widget is blank. In every mode match retained annotation references
by logical position, parent key, page and slot among surviving annotations.
Include their dictionaries and artwork in the reading metadata graph.
The compatible structure-only strikeout and its popup must stay off the
page annotation list. Check every parent key exactly once.

Keep existing logical marks in their original page and parent slots. For page
marks outside the logical order, compare the owners in page and slot
order as a single graph with the role and class maps.
Check shared owners, ancestors, figure text and
layout across renumbering. Include catalog language, marking information
and the metadata of each logical element in this comparison. Match
parent and page references by position. Compare child counts and array
shape separately from the planned widget replacements. Preserve every
unused parent slot by page, key and index, including trailing gaps on
pages without linked widgets. Count isolated empty text positions
separately. For numbered artifacts at empty slots, independently match
each direct page mark to its page, key and slot on both reads. Compare
the exact set of positions and the reported count. For artifact text in
the reading order, count the conflicts separately. Match each physical
sequence to its Part, logical path and literal integer child slot before
and after writing. Check the incoming references on both paths, including
unused definitions. The gate does not judge the meaning
of tags or decide whether a saved appearance expresses the field value.

For each static success, check the inert input before accepting a new
or cached visual comparison. Each terminal field must have a distinct
full name and at least one widget. Match every widget by page and
annotation index to PDFium's forms overlay, including all widgets of
a shared field. Compare the entire UTF-16 name in memory. An extra
widget, a missing slot or an unreadable or conflicting name fails
verification. The receipt and errors contain no field names. This
checks field bindings. A saved drawing can still misrepresent a field value.

For static inputs with omitted blank widgets, the `omissions` section
also records a comparison between two inert **input** controls. Match
the omitted slots to the loss count and to widgets without an appearance
dictionary. Set just the Hidden bit on those slots in the second control,
verify the reopened graph and field identities, and keep forms enabled
on both sides. Check each affected page at every requested scale for
display and print before accepting even a cached output comparison.
Count changes inside the union of the omitted rectangles and elsewhere.
Any change or incomplete measurement fails the run. Matching images
establish only the joint visible contribution in that scene. A matching
background or an opaque neighbour can conceal paint. The checks on
declarations, placements and the final copy still apply.

Before any rendering or reuse of a computed visual, both controls are
compared against the files they were built from: every page and annotation
of each side is visited, and only the slots the inerting strips are lifted
from the comparison — a link's /A and a widget's /AA at the annotation's own
level, and the /P back-reference, read as the page it names; every other
key, nested keys included, is compared as written. A control that fails this
is a fault of the inerting and fails the run; a changed control is caught
there, per kind. A copy is compared with a rendering at 1, 1.5, 2 and 3
times scale between the two inert controls, the original rendered with forms
enabled against the copy, other annotations enabled on both sides. A control
is the file with the receipt's verified widget and field triggers and its
navigation actions removed in memory, proven to reopen as it was written, to
keep everything a rendering sees, and to hold nothing an action or a script
can hang on; marked-content attributes are inert structure and are verified
as preserved, distinctly from actions. The field triggers a static copy
discards carry their events (keystroke, format, validation) and the /V and
/DV storage of the field tree is counted per owner. Separate counts
for indirect strings appear only when present. No text is recorded.
The gate matches a focus trigger to the annotation inventory and the
printed blank text widget. It checks private ownership before removing
the binding from the control. The receipt keeps `Fo` distinct from `F`.
For reset clicks the gate matches the excluded names to terminal fields,
checks the written byte strings against the page-side parent chains and
compares counts per input slot. For a document script it checks ownership
and removes only the verified leaf from the input navigation comparison.
The passive appearance index must match before both rendering controls
drop navigation. Neither script contents nor field names enter the report.
The empty private form extensions are counted independently. Bookmark identity through the
widget-to-structure substitution is validated by walking the outline trees
of the input and the copy in parallel: every bookmark's title, target page
and /SE element — its /S, the page its /Pg names, and the presence of a /K —
agree, and the substitution itself is verified by the rendering comparison.
For a static copy, flattening the original-side control is proven to give
the copy-side control's graph. The library's own render of the copy is
verified separately against the same direct rendering. Distinct outputs
can yield identical controls when navigation is removed. Reuse the two
control views in that case, but compare each distinct output through the
public display API at every requested scale. Each pair's `public outputs`
maps output hashes to page, pixel and difference counts. A missing scale,
mismatched shape or changed pixel prevents acceptance. Identical output
bytes with the same control pair share the public check. Changes outside
widgets, in blank or shared regions, or against the public render fail
the run. The gate records differences inside saved artwork and generated
outlines separately. It prints a review finding for each saved-artwork
peak above one RGB channel level per scale and view of a control pair.

For each static copy, a peak above one channel level in either artwork
region fails acceptance. This check also applies when an ordinary call
measured the pair first. Ordinary calls keep their existing review
policy. Unverified controls prevent full acceptance. The gate never
runs a script, executes an action or follows a link. Originals, copies
and renders live in memory only.

The gate runs the same comparison twice. The receipt records the display
results under `scales` and PDFium's print rendering under `print scales`.
Both use the same widget regions and failure criteria. Only the display
comparison includes the public rendering check. PDFium can draw a
nonprinting widget in its forms overlay even with the print flag set.
The gate also checks each original widget's visibility flags independently.
These comparisons do not predict the output of a physical printer.

The gate keeps all four calls on all files. A success outside the
eligible group fails the run. The receipt retains that outcome, and
the gate excludes it from coverage and control construction. Only a
fully accepted run with eligible inputs prints rates. The denominator
includes every eligible refusal. The union counts each eligible input
once across modes. Static display and print totals count each successful
static input once per scale, even when different modes or originals
share a control. Each view must report complete, consistent regional
counts. Round widget bounds outwards in display coordinates and clip
them to the bitmap. A widget entirely beyond the crop covers no pixel.
The peak is the maximum absolute RGB channel change. Each view records
the full frame peak in `max channel` and the two artwork peaks in
`saved max channel` and `drawn max channel`. Each regional peak is
zero exactly when no pixel changed there. Only the saved region's
own peak determines a saved-artwork finding.

When a fully accepted run has static copies, the console also totals
each `StaticLoss` field once per successful static input. Position lists
contribute their lengths. Generated appearances, widget script triggers,
Hide clicks and their hide or show steps, ResetForm clicks and their
excluded fields are separate counts. Field triggers and document scripts
stay in their own receipt fields. These totals use fixed labels and
counts only. They do not change the private receipt or any comparison.

For a diagnostic run, `--scales 1` measures just one scale. The gate
records missing required scales as gaps and exits with status 1 if the
run is otherwise successful. Full acceptance requires every page in both
views at 1, 1.5, 2 and 3 times scale. Scales must be positive, finite and
distinct.

The receipt goes to `proof/static-acceptance-<head>.json` in the
repository's git directory, which version control ignores, and holds no
filename, manifest position, value or document text; what the gate prints is
an aggregate. `--baseline` compares the run with the pinned matrix: on the
pinned commit every recorded output hash has to reproduce, and on a later
commit the transitions are reported — new static coverage is legitimate, a
lost success or a changed output is a regression. `--matrix`, `--losses` and
`--receipts` compare against a proof's matrix, its static loss receipts and
its per-mode output receipts. Supply `--matrix` for the current run.
Each input must have exactly four mode entries. Each pair is either
`["success", "<lowercase SHA-256>"]` or `["<full refusal detail>", null]`.
A different hash or even a change of position within the same refusal
class prevents acceptance. Historical comparisons use refusal classes
and allow new successes. All three comparison files must cover the same
inputs and modes. Historical files must also agree on input groups.
Duplicate JSON keys or missing outcomes invalidate the evidence.

For a separate first pass over the same originals, run the following
from the repository root in a clean checkout. Use a fresh directory
for each capture. Keep the three files together in the local git
directory. They contain input hashes and refusal locations.

```bash
head=$(git rev-parse HEAD)
proof="$(git rev-parse --git-dir)/proof/capture-$head"
corpus=/path/to/bench/corpus/files
uv run --locked python bench/gates/static_capture.py \
    --commit "$head" --corpus "$corpus" --out "$proof" &&
uv run --locked python bench/gates/static_acceptance.py \
    --commit "$head" --corpus "$corpus" --baseline /path/to/baseline.json \
    --previous /path/to/previous.json --matrix "$proof/matrix.json" \
    --losses "$proof/losses.json" --receipts "$proof/receipts.json"
```

The capture reads the public results directly. It verifies the manifest
and group counts, repeats the static writes, reopens each copy, checks
page geometry and inventories, and keeps only evidence on disk.
The capture does no rendering and gives no acceptance verdict. The
second command repeats the calls, reconstructs the evidence independently
and performs the full structural, visual and regression checks.
Only use a capture that exited successfully. An interrupted write can
leave an incomplete directory. The capture refuses an existing directory.

Both `--losses` and `--receipts` independently require exactly the
successes they cover, down to the ordered events and
original object identities. Missing and extra entries, duplicate keys and
changed value types fail the comparison. The gate stores normalized markers
and generated appearances as page, annotation, object number and generation
in that order. Earlier receipts with only the first two numbers still work
as outcome history. A previous run (`--previous`)
is regression evidence, never a correctness oracle, and a skipped visual is
never counted as a pass. Exit status 2 means the run was refused; 1 means it
is not a full acceptance — a failed check, a gap, or a reported regression;
0 is a full acceptance: every input read, every check held, every success
verified, and the default and the explicit strict call alike on every
input.

### The general gate

The general gate measures what pdfacts gives for files beyond official
German forms (`docs/capabilities.md`, "The general corpus"). It reads
`corpus/general.csv` and takes `--commit`, `--out`, `--only` and `--corpus`
(default `bench/corpus/general/`), and `--manifest` (default
`corpus/general.csv`), `--seconds` (default 120), `--seconds-per-page`
(default 3) and `--memory` (MiB, default 2,048):

```bash
uv run python bench/corpus/fetch.py --manifest bench/corpus/general.csv --verify-only
uv run python bench/gates/general.py --commit "$(git rev-parse HEAD)" --out bench/out/general-manual.json
```

One child process per file, at most four at once, through the public
interface only: `open()`, geometry, glyphs, words and lines with each of
`TextRules.V1`, V2 and V3, widgets, annotations, paths, images, `fields()`
and `inspect()`. A `PdfactsError` of a page is counted for that page by
type and does not end the function; every page's index and outcome kind
enter the digest.

The time limit ends a child that hangs; it does not measure speed. It is
120 seconds plus 3 seconds per page from the manifest's `pages` column, the
same on every platform. The time limit on d75ecbe (60 s plus 1 s per page)
stopped children that were still at work on the emulated Linux x86_64
container, which runs 2.1 times slower at the median and 3.4 at most than
macOS — so the limit is generous and fixed by the page count known before
the child starts.

Each child is started with `Popen` and waited for with `os.wait4` in a short
loop to the deadline, then killed and reaped with `os.wait4`. Its peak
resident size comes from `wait4`'s `ru_maxrss` for every child, however fast
(bytes on macOS, KiB on Linux; recorded in KiB as `peak_kib` for every file,
one that gave its expected error too, whose `open_seconds` is kept as well).
Linux children also set
`RLIMIT_AS`; on macOS nothing stops a child before its end or its deadline,
so a peak above the memory limit is a finding even after a normal end, and
so is ending after the deadline. Before each step the child writes
`STEP <name>` to stderr, and the last such line whose name is one of the
gate's steps names what a stopped or crashed child was in. Nothing else the
child writes reaches the receipt: a traceback can quote the file. The count
of warnings is taken twice, `warnings_at_open` after `open()` and `warnings`
after every function has read the file.

The child writes one complete entry or one error and the SHA-256 of the
bytes it read; anything else, a missing or an extra key among them, a digest
that is not a SHA-256, a negative count or a missing time, is a finding, and
`general_compare.py` refuses the same in a receipt. A
finding is: a crash, a time or memory limit, an `EngineError` from any
function, an error other than `expect`,
an `expect` that does not come, a page count other than the manifest's, a
SHA-256 mismatch, or an exception that is no `PdfactsError`. Every future's
result is collected and every selected row has exactly one outcome. The
receipt holds no text of a document; an `Unknown`'s detail can hold a name
of the file, such as a CMap's name (`/Identity-V`). Exit status is 0 when
there are no findings, 1 when there are, 2 when the run was refused and no
receipt was written (an empty selection, an unknown id, unreadable
manifest).

`run.py` does not run this gate and `compare.py` does not compare its
receipts — the other gates are unchanged. Run `general.py` once on each of
macOS, Linux arm64 and Linux x86_64, writing one receipt per platform
(for example `bench/out/general-darwin-arm64.json`, `general-linux-arm64.json`
and `general-linux-amd64.json`, with `fetch.py --manifest` placing the
corpus from a read-only source into each container), then compare them
with `general_compare.py` and write the table from them with
`general_table.py` (the second and third commands):

```bash
uv run python bench/gates/general_compare.py bench/out/general-darwin-arm64.json bench/out/general-linux-arm64.json bench/out/general-linux-amd64.json
uv run python bench/gates/general_table.py --write docs/capabilities.md bench/out/general-darwin-arm64.json bench/out/general-linux-arm64.json bench/out/general-linux-amd64.json
```

`general_compare.py` compares everything except times, memory sizes and
the environment (digests, counts, unknown pages with reasons, errors by
page, both counts of warnings, page counts, expected errors and `limits`). A
receipt with findings never passes. It refuses with status 2 a partial
receipt, another gate's receipt, an entry without every function or without
its peak memory, and receipts with different commits, engines or files.
`general_table.py` refuses the same, and receipts whose files are not those
of the manifest, whose limits differ, or that have findings.

## Comparison with other libraries

A comparison of what pdfacts reads with what other libraries read, on the
same files, is part of milestone M7. Until then, the M5a gate has pypdf and
PyMuPDF read the files `pdfacts.decrypt()` writes, and compares each
library's reading with its own reading of the original.

PyMuPDF is installed here with the group `bench`, for comparison. It is
licensed under the AGPL and must not be imported by the library or by the
library's tests.

### Independent M2 comparisons after #669

Run from the root of a clean checkout with the 104 manifest files available.

```sh
uv run --locked python bench/gates/m2.py --commit "$(git rev-parse HEAD)" --out "$receipt" --corpus "$forms"
```

The original 19 columns retain the provenance described in `m2_referee.py`.
The additional checks use the same raw QPDF access and the written rules.
Their author had seen the production reader. The referee imports no library
reader. It compares the following independently of repeat stability.

- For each terminal field in tree order, including fields with no widget
  on a page, compare its object and generation where present and its own
  child count. Direct fields use traversal position. Check the count again
  through widget links, including local parent claims outside the tree.
- For each page and original annotation slot compare the child's place by
  object and generation in the terminal array. Keep absent, empty and
  structurally invalid arrays distinct. The older field inventory check
  still flags an indirect widget field absent from the returned inventory,
  even where its local link is valid.
- For coverage compare the open intervals of the written rectangles, flags,
  subtype and explicit state against later slots. An absent stream does
  not exclude an entry. This checks candidates under the convention, not
  rendered pixels, opacity or actual visibility.

The referee cannot certify PDFium agreement, reproduce the library's
warning isolation or adjudicate how a damaged stream will render. Whole
unknown page inventories and engine disagreements are recorded as
`uncheckable` and fail the run. Other differences and read exceptions
still fail. A matching unknown compares the reason only. The field checks,
field unknowns and differences are separate from widget equality counts.
A missing input or digest mismatch refuses the run before comparison.
Keep receipts local and report only aggregate counts, positions and fact
identifiers. The release procedure in CONTRIBUTING.md applies separately
to the versioned candidate.
