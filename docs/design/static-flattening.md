# Extending static form flattening

This audit covers the post-1.0 draft at `3bd0ceb8` (#626). It describes
the existing implementation and proposes work for separate reviews.
The [conventions](../conventions.md) still govern what can be written.

## Where a decision belongs

There is one conversion path. A caller chooses a mode when adding
`FlattenForms` to an `EditSession`. The library returns an in-memory
result after reopening it. The offline checks and single-copy command
also compare pixels. An ordinary library call does not run those tools.

| Question | Where to start | Evidence that must survive |
| --- | --- | --- |
| Which field owns this widget and which drawing is selected? | `_plan`, `_page` and `_selected` in `forms/edit/flatten.py` | Field and widget identities, page and annotation order, state and placement |
| Does the file actually declare what the reader reported? | `_StaticCopy`, `_StaticStorage` and `_StaticOwnership` in `backends/qpdf.py` | Original syntax, current definitions, incoming edges including dormant routes, work limits |
| What will be painted or retained? | `_FlatContent`, `_FlatTags`, `_StaticNavigation` and `_FlatGraph` | Drawing bytes and dependencies, structure and navigation, allowed replacements and a digest fixed before mutation |
| What changed for the caller? | `_action_receipts` and `_static_receipts` in `forms/edit/flatten.py` | Losses tied to input owners and positions, checked against the active content inventory |
| Did the copy retain the intended result? | `flattened` and `QpdfDocument.verify_flattened` | New document, fresh graph, geometry, form removal and receipt checks |
| Does the output pass the distribution checks? | `bench/gates/static_acceptance.py`, `static_copy.py` and `static_review.py` | Independent graph and action checks, display and print comparisons, redacted reporting |

For example, absence of an appearance in the field facts makes a
blank text widget a candidate. The backend still needs to check the
written declarations. The omission control then tests whether hiding
the widget actually changes pixels. Combining these decisions into one
boolean would remove evidence at two later stages.

## How far a change travels

Between #389 and #626, 72 non-merge commits changed files under
`src/`. Of those, 66 touched `backends/qpdf.py`, 37 touched
`forms/edit/flatten.py`, 29 touched `backends/protocols.py` and 27
touched all three. The counts overlap. They count edits, including
follow-up fixes. One feature can span multiple commits. To reproduce them,
list non-merge commits in `09961987..3bd0ceb8` and compare the paths
in each commit with its parent.

| Example change | Commit | Library files | Bench files | Test files |
| --- | --- | ---: | ---: | ---: |
| Retain data-cell spans | `e8770cdf` | 1 | 0 | 1 |
| Verify a paragraph role mapping | `b39fa824` | 1 | 1 | 2 |
| Retain an indexed attachment | `f3c644b5` | 3 | 3 | 2 |
| Disclose removed focus scripts | `343415e4` | 4 | 3 | 1 |

A syntax change can stay local when the existing plan and receipt
already express the result. A new loss can affect the backend evidence,
the public result, independent verification and the review tool. Those
callers need different levels of detail. For instance, a summary may
count discarded clicks, but the writer must bind each one to its owner.
The regression in #620 showed that exchanging two equally sized sets of
bindings can preserve every count.

## Repeated work inside a single read

Six synthetic conversions traced the static writer and the reopened
verifier separately. The cases used `form(False)`, `form()`,
`nested()`, plain and packed `joint()`, and the grouped `combined()`
fixture from the tagged colour tests. No corpus inputs contributed to
these observations.

- Each of the twelve reads built a table in `_StaticCopy.__init__`.
  The first uncached `_RawObjects.value_at` obtained another table from
  the same QPDF view. Investigate passing the existing table to the
  storage reader. Keep `_compressed()` on its separate view. Never
  share cached values between the input and the reopened copy, or
  treat a role-specific parse as an ordinary raw value.
- On seven of the nine reopened pages, `verify_flattened` resolved
  inherited resources once for `syntax.page` and again for `graph.page`.
  The other two pages needed only the graph lookup. A local variable
  could serve both consumers in that loop. Preserve both checks and
  avoid retaining page handles outside the read.

These observations measure calls. They do not predict elapsed savings.
Test warning order, inherited resources, packed input and rejections at
the limits before adopting either change.

## Regression baseline for a refactor

The #626 independent capture matches the complete #619 replay for
all 416 calls. The library, capture and acceptance code at those
commits are identical. The newer single-copy review separately checked
all 104 originals including its updated warnings. See the
[measured results](../capabilities.md#form-copy-coverage-on-the-fixed-corpus)
and [offline procedure](../../bench/README.md#the-form-snapshot-acceptance-gate).

1. Compare each input and mode. Preserve the 111 successful output
   hashes and 305 refusal details, including encrypted inputs and
   originals without fields. The 62 eligible originals include 51
   with at least one successful call. A constant total can hide a
   regression on a particular input.
2. Compare the ordered action and loss receipts and generated
   placements. On reopening, require the same geometry, painted
   content, surviving navigation and structure, and removal checks.
3. Recheck display and print at 1, 1.5, 2 and 3 times. Compare saved,
   generated, blank, shared and exterior regions separately. Preserve
   the existing ordinary-mode findings and the omission controls.
4. Keep synthetic tests for mutations, aliases, limits and failure
   ordering separate. Check the single-copy command for disclosure,
   privacy and publication failures even when the PDF bytes agree.
