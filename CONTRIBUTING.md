# Contributing to pdfacts

pdfacts extracts structured facts from PDF files on two engines, PDFium and
QPDF. Before changing anything, read [ROADMAP.md](ROADMAP.md) for what each
milestone delivers, [docs/architecture.md](docs/architecture.md) for the
layers and the rules, [docs/conventions.md](docs/conventions.md) for the
decisions a reader follows and [docs/provenance.md](docs/provenance.md) for
what may be read and what may not be copied. [AGENTS.md](AGENTS.md) holds
the full rules of this repository, for coding agents and for humans; this
page is the short path for a contribution.

## The workflow

One issue, one branch, one pull request. A branch starts from `main`, and
its pull request says which issue it closes, what was run and where the
change differs from its issue. Pull requests are merged with a merge commit
when all of these hold:

| Condition | Meaning |
| --- | --- |
| checks | the final `python3 tools/checks.py --all` run passed, on the commit that is merged |
| review | a second reviewer found nothing blocking, and the findings are answered in the description |
| description | the pull request states what was run and what it changes |
| changelog | a change to the public interface or to a convention has an entry in [CHANGELOG.md](CHANGELOG.md) |

A change to an existing convention in `docs/conventions.md` needs the
maintainer's consent before the merge.

## The checks

Python 3.13 or newer; dependencies are managed with uv only. A fresh clone
passes the tests: the test suite builds its own PDFs and its own corpora
and needs nothing outside the repository.

```bash
uv sync
uv run pytest
uv run ruff check
uv run ruff format --check
uv run python tools/check_architecture.py
uv build
```

All of these, plus a test of the built wheel, on macOS arm64, Linux arm64
and Linux x86_64, in one run:

```bash
python3 tools/checks.py --all
```

[docs/reference.md](docs/reference.md) is made from the signatures and the
docstrings. A test fails when it is not what `uv run python tools/reference.py`
writes.

State what was run and what the result was. If a test fails, show the
output; if a step was skipped, say that it was skipped. The corpora the
gates read (`bench/corpus/`) are not part of the repository; their files
are never committed. The forms are listed in `bench/corpus/manifest.csv`,
and the gates place them from a read-only source of the project; the
general corpus is listed in `bench/corpus/general.csv`, and
`bench/corpus/fetch.py`
fetches it from the public addresses it names.

The [public contract fixture](tests/release/README.md) is checked offline
by pytest. Review its release provenance and the construction tests before
changing a compatibility expectation.

## Making a release

Publishing needs the maintainer's go-ahead for that version. The steps:

1. Every gate in `bench/gates/` that the changes since the last release can
   touch has passed on the three platforms, the time gate `m4b_time.py` on a quiet
   machine alone, and the comparison of a caller has been run again outside this
   repository. An engine upgrade touches them all.
2. A pull request sets `version` in `pyproject.toml`, brings `uv.lock` in line with
   `uv lock`, where nothing but that version may change, renames "Unreleased" in
   [CHANGELOG.md](CHANGELOG.md) to the version and its date, says there what a
   caller has to change, and records the gates in
   [docs/capabilities.md](docs/capabilities.md). It sets the version in the address
   under "Installation" of the [README](README.md) too. Before it is merged, the
   gates of step 1 run again on its last commit, on the three platforms and the
   time gate alone on a quiet machine, so that their receipts name that commit
   and the release version. It is merged like any other.
3. The merge commit is tagged `vX.Y.Z`, and the wheel and the source archive are
   built from a clean checkout of the tag with `uv build`.
4. The GitHub release holds that section of the changelog, both files and their
   SHA-256.
5. The published files are downloaded, their SHA-256 compared, and the wheel
   installed into an empty environment outside the checkout, where the quick start
   of the README is run with it and `pdfacts.engine_info()` names the version and
   the engines. The tag is installed too, from its source, into another fresh
   environment:
   `uv run --isolated --no-project --with "pdfacts @ git+https://github.com/leoomo/pdfacts.git@vX.Y.Z" python -c "import pdfacts; print(pdfacts.engine_info())"`.
6. A pull request sets `version` to the next minor version with `.dev0`, for
   example `0.5.0.dev0` after `0.4.0`, and brings `uv.lock` in line. A build
   from `main` then never names a released version, whose facts it may not
   share (#253).

What a version number promises, and which part of it goes up from 1.0 on, is
rule 7 of [docs/architecture.md](docs/architecture.md).

## The rules

The eight rules of [AGENTS.md](AGENTS.md), in short:

- No AGPL code is copied or translated in. Reading MuPDF's and PyMuPDF's
  source to learn from it is allowed; a module written after reading
  third-party source is logged in [docs/provenance.md](docs/provenance.md).
  MuPDF's bindings are imported under `bench/` only, never in `src/`,
  `tests/` or `tools/`.
- Expected values in tests come from construction: a test builds its PDF
  with the byte-level builder of the test tree and takes its numbers from
  what it wrote. The output of one library is never the expected value of
  another, and pdfacts is never its own reference.
- Nothing is made up: what cannot be determined is `Unknown` with a reason,
  or an error — never a default that looks like a real value, never an
  empty result in place of a failure.
- The engines stay behind the boundary: pypdfium2 is imported only in
  `src/pdfacts/backends/pdfium.py`, pikepdf only in
  `src/pdfacts/backends/qpdf.py`; `tools/check_architecture.py` checks it.
- Engine versions are pinned exactly; an upgrade is a pull request of its
  own.
- Build what is called: an abstraction arrives when a feature uses it; no
  empty packages, no options for cases that do not exist.
- Nothing private: no names, paths, rules or data of any project that uses
  pdfacts, in code, documents, commit messages, issues or pull requests.
- Report what happened.

## A change of what is read

A change that can alter a fact, an engine upgrade above all, is measured on
real files before it is merged. `bench/gates/run.py` runs a gate on the 104
forms of the corpus on all three platforms, and `bench/gates/compare.py` says
whether the platforms agree. [ROADMAP.md](ROADMAP.md) says what each gate
accepts, [bench/README.md](bench/README.md) how to get the files. The pull
request says which gates ran, on which commit, and which facts changed.

## Reporting a security problem

Use [SECURITY.md](SECURITY.md): GitHub's private vulnerability reporting,
not a public issue.

## Writing

Documents, comments, commit messages, issues and pull requests are written
in English.
