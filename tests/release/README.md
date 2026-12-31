# Reviewing a public contract

[Rule 7](../../docs/architecture.md#7-structures-only-grow) takes effect at
1.0. This is a preflight. The normal pytest run reads local files only.
It needs neither Git history nor a second installation.

## Sources and decisions

The starting point is [v0.6.0](https://github.com/leoomo/pdfacts/releases/tag/v0.6.0).
The release assets used here have these SHA-256 digests.

| Asset | SHA-256 |
| --- | --- |
| `pdfacts-0.6.0-py3-none-any.whl` | `cc7eda7943ddaeb4a85ddc46d7496400fcb21cbce43e8e51410b8d57efd6918c` |
| `pdfacts-0.6.0.tar.gz` | `a204a838169e6d3d19dae9c13019ec672115b8c77361a516f636be524ddb7316` |

`v0.6.0.json` records declarations from the installed wheel. One line
represents an export, member or caller constructor. Arrays in a type
position mean alternatives. A generic maps its name to its arguments.
Missing defaults mean required arguments. Reference identity and hashing
record field names only. The error tables in [errors.md](errors.md)
come from the source archive's conventions with the session correction
below. Pytest compares the retained rows, including editorial changes
within a row, and exercises the corrected session cases directly against
the runtime. New rows can be added. The tables alone cannot prove dispatch.

The following decisions separate the released evidence from the candidate.

- #665 counts overlapping, visible later entries even without saved
  artwork. #666 rejects competing observed owners, including direct
  fields. Byte-built M2 cases check both from the written objects.
- #667 widens the constructor input for `Fill.max_auto_size` to include
  `numbers.Real`. The test applies this one change explicitly to the
  prior input alternatives. The stored property stays `float | None`.
  `test_fill_max_auto_size.py` and `test_refs.py` exercise flooring and
  restored reference keys. The installed-wheel caller checks Fraction.
- #668 corrects the two session rows to cover four operations and
  classification before conflict checks. The edit, flattening and
  error tests exercise the calls. As with other behaviours, review the
  evidence for each condition when a row changes. A subclass can still
  satisfy a catch for the prior class.

The comparison allows new exports, result members, enum members and
defaulted parameters. It checks caller constructors only for the classes
listed in rule 7. It checks input widening and output narrowing for unions
and the supported container forms. It compares named types by name,
keeps mapping keys invariant and does not infer arbitrary subtype
relations. Review a flagged relation explicitly. Unknown defaults,
variadic parameters and unsupported annotations require review. The
comparison does not inspect message text or compute a hash across runs.
Construction tests separately check dictionary use, unknown reasons,
accepted strings and word and line boundaries for fixed glyphs.

## Establishing 1.0 and reviewing additions

1. On the versioned release candidate run the [release gates](../../CONTRIBUTING.md#making-a-release)
   on the actual commit. Include each affected non-performance gate on
   all three platforms. Record commit, version, engines, scope and results
   in the release evidence. Keep historical receipts separate. A local
   M2 run on a development branch cannot stand in for these gates.
2. After publication verify the wheel and source archive against the
   release checksums. Install the wheel with `uv pip install --python`
   into a fresh `uv venv` outside the checkout. Use that interpreter in
   isolated mode on this directory's `capture.py`, redirecting stdout to
   a new review file. Check the printed import location and version.
   Compare the two binding error tables with the released source archive.
3. Review the diff, the caller list, accepted strings, errors and the
   construction cases. Resolve unsupported comparisons before accepting a
   baseline. For 1.0 replace the preflight with the verified release
   declarations, remove the temporary #667 adjustment and update the
   source hashes and fixture paths. Never capture from the implementation
   under test to clear a failure.
4. For each later minor release run against the previous released promises
   first. Review each addition and add controls for new behaviour, including
   equality and hashing of extended references. Advance the baseline only
   from the verified published assets in a reviewed change. A break within
   the major version needs a compatibility fix, not a refreshed expectation.
