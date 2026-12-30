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
| Does the output pass the distribution checks? | `bench/gates/static_acceptance.py`, `static_copy.py` and `static_review.py` | Graph and placement checks, action inventory from the library, display and print comparisons, redacted reporting |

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
in each commit with its parent. The 26 merges are outside these
counts. A merge can add logic of its own. For example, `57019402`
bound each discarded link action to the digest with `DiscardedURI`,
which appears in neither parent.

| Example change | Commit | Library files | Files under `bench/` | Test files |
| --- | --- | ---: | ---: | ---: |
| Retain data-cell spans | `e8770cdf` | 1 | 0 | 1 |
| Verify a paragraph role mapping | `b39fa824` | 1 | 1 | 2 |
| Retain an indexed attachment | `f3c644b5` | 3 | 3 | 2 |
| Disclose removed focus scripts | `343415e4` | 4 | 3 | 1 |

The two examples with three files under `bench/` each changed two
gate modules and the bench README.

A syntax change can stay local when the existing plan and receipt
already express the result. A new loss can affect the backend evidence,
the public result, independent verification and the review tool. Those
callers need different levels of detail. For instance, a summary may
count discarded clicks, but the writer must bind each one to its owner.
A synthetic check added in #620 exchanges retained and discarded
receipts while preserving their counts.

## Which checks can share code?

### Loss counts

A caller can construct `StaticLoss` directly. Its constructor checks
types, count bounds and consistency across groups without a PDF.
The writer supplies a different input to `_static_receipts`. This
function derives fields, blanks and placements from the plan and
matches them to evidence. It reports a specific `FlattenFailedError`
before the constructor's generic fallback.

For example, the number of discarded widget dates cannot exceed the
smallest of the field count, blank widget count and painted widget
count. Both paths apply that bound. Only the writer path can check
whether a particular widget belongs to the planned page and drawing.

To exercise the distinction, build `nested()` from
`tests/test_static_pipeline.py` both directly and with `packed_form`.
The two fields own three widgets, two blank and one painted, all
unlinked. Change one value in the returned writer evidence and
separately in the public loss. Keep the two public declaration counts
equal when changing them.

| Count | Invalid value | Writer detail |
| --- | --- | --- |
| Isolated text slots | -1 | `invalid isolated text slot count` |
| Unowned artifacts | -1 | `invalid unowned artifact count` |
| Empty extensions | `MAX_EMPTY_EXTENSIONS + 1` | `invalid static extension count` |
| Unused field declarations | 1 with unlinked widgets | `invalid unused field count` |
| Widget dates | 2 with one painted widget | `invalid widget date count` |

All five mutations raised `ValueError` on direct construction. Replacing
each with `False` raised `TypeError`. Both variants gave the listed
writer details. For each suffix of two or more invalid rows, the writer
reported the first row in that suffix. Both encodings agreed. These
are synthetic fault injections and say nothing about corpus coverage.

### Action bindings

`_action_receipts` already walks the active triggers once. Hide and
ResetForm both require a widget click at a known page, annotation
index and owner. Each consumes a slot once. Hide also checks ordered
steps and their sequence references. ResetForm checks flags and
exclusions against terminal field names. A document script has no
widget slot. On reopening, only retained navigation may still match a trigger.

The check for unused slots complements the digest in
`_FlatGraph.receipts`. A trigger can match the input inventory yet
have the wrong retained or discarded status. Keep the test that swaps
the two sets in `tests/test_static_parent_integration.py` and preserve
the binding of each discarded link to its precise input edge.

### What the offline gate can verify independently

The gate compares the writer's receipts with evidence from the files.
It walks the navigation graph and checks placements separately. Some
evidence shares a reader with the library. In `static_acceptance.py`,
`action_inventory` uses the same `active_content()` as the library's
receipt checks. The input field count and reset targets depend on
`pdfacts.fields`. The gate also uses the library's text decoder for
reset names. A fresh read can repeat the same omission.

A synthetic test used `form()` and `tagged()` from
`test_flatten_static.py` and `test_flatten_tagged.py`. After each
successful write, including the repeat write, the test added a page
open script under `/AA` and `/O` to the returned bytes. A resave
without that change passed the structural checks.

| Inventory exposed to the gate | Result of the structural checks in `run_mode` |
| --- | --- |
| Unmodified reader | Unexpected trigger detected |
| Page trigger hidden by the test | Unbound action detected |
| Trigger and action both hidden by the test | No verification error |

In the last case, `verify_visuals` still rejected the copy control
before rendering. The `inert_walk` scan found `/AA` on both controls
derived from the altered copies. The resulting gaps prevent full
acceptance. The test deliberately altered both the output and the
reader. It demonstrates the limits of one check. Neither the writer
nor the unmodified reader produced the simulated omission.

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

## Order of work

1. **Check for unexpected actions in static output before building
   rendering controls (#629).** Inspect the copy with QPDF alongside
   the existing inventory. Cover the injected omission above and
   detached definitions. Match retained navigation by role and
   location. A local opening view can use `/OpenAction`, a bookmark
   sibling can use `/Next` and a structure attribute can use `/A`.
   Blanket key bans would reject valid copies. Keep the control
   scan as a separate check.
2. **Reuse the cross-reference table within one static read.**
   `_StaticStorage` already receives the table when it builds its raw
   reader. Use only a table from the same view that passes the storage
   checks. Count lookups on both sides of the save and
   preserve lazy lookup for other readers. Verify that the table stays
   unchanged during the walk and that packed entries cost the same
   work against the existing limits.
3. **Resolve inherited resources once on a page with two consumers.**
   This is local to the verification loop but also touches ordinary
   copies. Preserve the order of the contents and resources lookups
   on pages that only need the graph check. Test inherited, absent
   and malformed resources and compare warnings across modes.
4. **Keep the two loss entry points and the action-specific checks.**
   The shared arithmetic is small. If the bounds grow, extract pure
   predicates in the feature layer and test both error paths above.
   A shared click check could cover position, owner and event. Keep
   payload validation, digest bindings and public ordering explicit.
   A common trigger table would change the backend protocol and
   require the same payload checks during the existing walk.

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
