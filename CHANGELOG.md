# Changelog

Every change to the public interface or to a convention is recorded here.
Before 1.0 the interface changed in ways that broke callers.
From 1.0 onward a breaking change requires a new major version.

## Unreleased

### Added

- `SelectPages` carries AcroForm fields across page deletions (#754).
  `PageSelectionReport` lists removed widgets, removed and reduced
  fields, and entries removed from the calculation order. Selection
  refuses XFA and refuses to remove whole fields in the presence of
  JavaScript.

## 1.5.0 (2027-01-02)

A minor release: it adds page operations to the edit session, turning and
cropping pages and selecting pages in a new order, and it changes nothing
a caller already uses. Every written file is reopened and verified, or no
bytes are returned. Links, bookmarks and named destinations that point to
a removed page are removed or lose their target and are reported; each
kept page keeps its label, or the selection is refused; any other
reference to a removed page is refused. The default cross-platform pixel
comparison fails on the two known damaged JPEG cases (#347), as it did for
1.4.0. Pillow's advisory GHSA-rr9w-vmjp-9cg9 still has no patched release
(#248); pdfacts does not call `ImageMath`. The maintainer accepted both
for 1.5.0 only.

### Added

- `SelectPages` extracts, deletes and reorders pages. `Edited.carried`
  reports the page map and navigation changes in a `PageSelectionReport`
  (#746). Selection checks unsupported references before writing,
  including those in overridden resources and shared outlines.
  It refuses shared annotation arrays and widget ancestors, and
  checks for matching omitted annotations on reopening, comparing
  both raw and strictly decoded widget names.
- `RotatePage` and `CropPage` edit page geometry in a separate session.
  `PageEditFailedError` reports a refused or unverified change (#745).

## 1.4.0 (2027-01-02)

A minor release: it adds readers for the document information dictionary
and the XMP packet, and a comparison of the two, and it changes nothing a
caller already uses. No time zone is assumed and neither store is chosen
over the other. The XMP parser refuses document type declarations,
entities and external references before parsing. The default
cross-platform pixel comparison fails on the two known damaged JPEG cases
(#347), as it did for 1.3.0. Pillow's advisory GHSA-rr9w-vmjp-9cg9 still
has no patched release (#248); pdfacts does not call `ImageMath`. The
maintainer accepted both for 1.4.0 only.

### Added

- `xmp_metadata` reads bounded XMP packets, including descriptions with
  a shared nonempty subject, legacy `about` attributes and inert
  `adobe-xap-filters` instructions. `compare_metadata` compares nine
  fields without choosing between stores (#736).
- `document_info` reads /Info strings and dates with their original bytes (#735).

## 1.3.0 (2027-01-02)

A minor release: it adds readers for links, bookmarks and page labels, and
it changes nothing a caller already uses. The readers follow no action and
open no URI. The default cross-platform pixel comparison fails on the two
known damaged JPEG cases (#347), as it did for 1.2.0. Pillow's advisory
GHSA-rr9w-vmjp-9cg9 still has no patched release (#248); pdfacts does not
call `ImageMath`. The maintainer accepted both for 1.3.0 only.

### Added

- `outline` reads bookmarks and their targets in pre-order (#725).
- `links` reports inert actions and written and resolved destinations (#724).
- `page_labels` reads printed labels without fallback numbering (#726).

## 1.2.0 (2027-01-02)

A minor release: it adds a form preview to rendering and a literal text
search, and it changes nothing a caller already uses. The default
cross-platform pixel comparison fails on the two known damaged JPEG cases
(#347), as it did for 1.1.0. Pillow's advisory GHSA-rr9w-vmjp-9cg9 still
has no patched release (#248); pdfacts does not call `ImageMath`. The
maintainer accepted both for 1.2.0 only.

### Added

- `find_text` searches a page for a literal phrase and returns `TextMatch`
  values with glyph indices and one highlight quad per line (#715).
- `Page.render(widgets=True)` previews form fields for display on a separate
  PDFium document (#714). Ordinary renders still omit widgets.

## 1.1.0 (2027-01-01)

A minor release: it adds placing content on any page and changes nothing
a caller already uses. `PlaceText`, `PlaceImage` and `PlaceMark` write
in one edit session. The rewritten copy is checked after it is reopened,
and a placement that cannot be verified raises `OverlayFailedError`.
`PlaceImage` imports Pillow when it is used.

The default cross-platform pixel comparison fails on the two known
damaged JPEG cases (#347), as it did for 1.0.0. Pillow's advisory
GHSA-rr9w-vmjp-9cg9 still has no patched release (#248); pdfacts does not
call `ImageMath`. The maintainer accepted both for 1.1.0 only.

### Added

- `PlaceImage` stretches PNG or JPEG bytes into a user-space rectangle
  (#705). Images, marks and text share a session in drawing order. The session
  checks each image and any soft mask after reopening the file. It
  refuses APNG, incomplete PNG data and permissive truncated-image loading.
- `PlaceMark` paints a check, cross or inset rectangle in user space
  (#703). An edit session accepts marks in drawing order across pages,
  checks the rewritten copy and raises `OverlayFailedError` for mixing placements
  with other edits or for an unverifiable placement. Choose the shape with `MarkKind`.
- `PlaceText` writes one line at a user-space baseline origin with a
  standard Latin face or supplied TrueType bytes (#704). It can share
  a session with marks and images. The line metrics and glyph outlines must fit
  inside the visible box. Placement accounts for TrueType side bearings
  and refuses unproved glyph origins. Both text readers check the added glyphs.

## 1.0.0 (2027-01-01)

The first stable release. The code is that of 0.8.0; nothing a caller
reads or writes changes. From this version on, a change that breaks
callers needs a new major version (rule 7 of docs/architecture.md). A
minor version may add names, fields, members of an enumeration and
reasons of `Unknown`, may correct a fact or change it with a newer engine,
and may need a newer Python or system.

The default cross-platform pixel comparison fails on the two known
damaged JPEG cases (#347), as it did for 0.8.0. Pillow's advisory
GHSA-rr9w-vmjp-9cg9 still has no patched release (#248); pdfacts does not
call `ImageMath`.

## 0.8.0 (2027-01-01)

This release upgrades pikepdf and fixes four cases where reading a PDF
could lose information, raise an error or exceed a configured limit.
Linux wheel users need glibc 2.28 or later. Read the attributes of
`EngineInfo` directly if you previously used `__dict__`. Handle unknown
results for incomplete V1 text, cyclic fields and ambiguous V2/V3 pages.

The default cross-platform pixel comparison failed on the two known
damaged JPEG cases (#347). All 126 file and reading results agreed.
With scalar JPEG decoding all 126 pixel results agreed too.

### Documentation

- Clarify that rule A recovery describes empty or rewrite-only sessions,
  and that scripts and appearances retain separate byte budgets (#694).
  Runtime behaviour is unchanged.

### Maintenance

- The checks run on Python 3.13.18 (was 3.13.5) with uv 0.14.0 (was 0.6.14),
  and the repository's lock takes lxml 6.2.1 (was 6.1.3). pdfacts' own
  requirements are unchanged (#694).

### Fixed

- V1 reports unreadable page text if a shown string exceeds 32,767 bytes
  as PDFium consumes them or if the original and bounded selected-page
  checks cannot establish completeness. V2 and V3 are unchanged (#690).
- When counting forms or decoded content bytes before loading a page,
  check the annotation count against `max_items_per_page` before reading
  entries and poll the deadline during the walk (#692).
- A loop through field `/Kids` now makes `fields()` unknown instead of
  returning an empty or incomplete list. A widget naming a non-terminal
  field reports that broken link accurately (#686).
- When the page tree lists one page twice, V2 and V3 glyphs, words and
  lines now report `Unknown(unreadable)` for the ambiguous page identity
  instead of raising `EngineError` (#688).

### Changed

- Upgrade pikepdf from 10.19.0 to 10.21.0 (#684). QPDF remains at 12.4.4.
  The CPython 3.13 Linux wheels now require glibc 2.28 on both architectures.
  The gates on the corpus found no change to a measured fact.
- `EngineInfo` instances now use slots and no longer have a `__dict__` (#679).
- Clarify the coordinate spaces of `AppearanceStream.bbox`,
  `AnnotationAppearance.bbox`, `Path.written_line_width` and
  `Bitmap.display_region` (#679). The coordinates are unchanged.

## 0.7.0 (2026-12-31)

The fixes of the review before 1.0. `Widget.covered_by` now also lists
later annotations that PDFium can paint without a saved appearance, so an
empty tuple stays safe to rely on; its tuples can grow. Facts that rested
on conflicting owners of a widget become `Unknown`. `Fill` checks its
automatic-size ceiling exactly and accepts `Fraction` in typed code. The
engine pins did not change.

### Changed

- `Widget.covered_by` can return larger tuples because PDFium can supply
  missing artwork. An invalid or unmatched explicit normal state on a
  visible overlapping candidate gives `Unknown`. With forms initialised,
  PDFium draws widgets again above ordinary annotations, so a listed
  candidate need not obscure the widget. The maintainer approved this
  convention change on 2026-12-31 (#665).
- `Widget.covered_by` skips a later entry whose readable flags set Hidden
  or NoView even when it lacks a subtype name. Its unreadable rectangle
  or NoZoom or NoRotate flag no longer makes coverage unknown. The
  maintainer approved this convention clarification on 2026-12-31 (#675).

### Fixed

- When the field tree assigns a widget to a different known owner than
  its unlisted `/Parent`, the widget's field, child index and export value
  now give `Unknown` with reason `invalid-in-file` (#666).
- `Fill` checks the original automatic-size ceiling before flooring it.
  Exact fractions outside 4 through 12 now fail, and a float immediately
  below a thousandth stays below it. The constructor accepts real numbers
  including `Fraction` in typed code and stores a float or `None` (#667).
- References and `Unknown.detail` store plain integer and string values
  so restored keys remain hashable even with unhashable input subclasses
  (#667).

### Documentation

- Align the binding edit-session error rows and session description with
  the implemented calls and dispatch order (maintainer consent 2026-12-31,
  #668). Runtime behaviour is unchanged.
- M6 integration completed on 0.6.0 (#106). Earlier release plans linking
  the switch to 1.0 are historical. The 1.0 decision remains separate.
  Clarify form editing, font choices and the service limits example.

## 0.6.0 (2026-12-31)

Read how many entries a field's `/Kids` holds, so that a caller can prove
it has found every widget of a field across pages. Existing facts do not
change. Code that constructs a `Field` itself must pass the new argument.

### Added

- `Field.kid_count` gives the number of entries in the terminal field's
  `/Kids`, including widgets on no page. Callers constructing a `Field`
  must supply this new argument (#661).

## 0.5.0 (2026-12-31)

Read where each widget sits in its terminal field's `/Kids` and
which later annotations may paint over it, cap the automatic text size
when filling, and get boxes on the correct side of the baseline for
reflected text. The additions do not change existing facts; the fix
changes the quads of reflected text only. Code that constructs a `Widget`
itself must pass both `kid_index` and `covered_by`.

### Added

- `Widget.kid_index` is the widget's zero-based place in the `/Kids` of its
  terminal field (#653). `None` where the widget is its own terminal field;
  unknown where the widget's field is unknown, or where the link between the
  widget and its field does not hold. The index comes from the place in
  `/Kids` alone.
- `Widget.covered_by`: the zero-based places in the page's `/Annots` of the
  annotations after the widget that may paint over it — each one whose
  rectangle intersects the widget's with positive area, that is not Hidden
  and not NoView, and that has a normal appearance. It is a geometric fact:
  it says "may cover", never that the paint is opaque or anything is hidden.
  Unknown, `invalid`, where a rectangle involved is not readable or an
  annotation involved names no `/Subtype` as a name; `unreadable` where the
  NoZoom or the NoRotate flag stands on the widget or on an annotation
  involved, or where an overlapping, shown annotation's normal appearance
  is not decided; `engines-disagree` where the engines disagree on the
  widget or on a widget at or after its place (#654).
- `Fill` takes a keyword-only `max_auto_size`: a caller-supplied ceiling
  for the automatic text fit, from 4 through 12, that replaces the default
  12 units wherever a size is fitted — single-line text, multiline text
  and the labels of combo boxes and lists. The rounding and the 4-unit
  floor apply to it as to 12; explicit sizes are used as declared and the
  field's `/DA` keeps size 0 (#655).

### Fixed

- `Glyph.quad`, and the word and line boxes derived from it, keep the
  orientation of reflected text (#651). Under a matrix of negative area —
  a mirror in x or y, or a reflecting form `/Matrix` — the ascent lay on
  the side of the baseline that upright text's ascent takes; the corners
  now follow from the origin, the advance, the signed transverse axis,
  and the font's ascent and descent. Text of positive area, sheared or
  turned, reads as it did, and a singular matrix still gives `Unknown`.

## 0.4.0 (2026-12-30)

Fill an AcroForm with `Fill` or make a separate, verified page copy with
`FlattenForms`. Use a new edit session to flatten a filled copy. The
default mode is strict. Static mode can drop interactions and retain
private information such as attachments. Check the returned disclosures
and review the copy before distributing it.

### Upgrading from 0.3.0

**Breaking changes.** Read facts again from the PDF instead of loading
pickles from another version. Update the following calls and names.

- Pass `rules=` by keyword to `glyphs()`, `words()` and `lines()`.
  Call `scripts(document, max_script_bytes=N)`.
- Replace `Colour` with `PixelFormat`, `Bitmap.colour` with
  `Bitmap.pixel_format`, and the `colour=` rendering keyword with
  `pixel_format=`. Use `Glyph.quad` in place of `Glyph.box`.
- Use `Document.trailer_size` and `Inspection.trailer_size` in place of
  `Document.object_count` and `Inspection.size`. The index attributes on
  `ActionTrigger`, `Action`, `EmbeddedFile` and `PageContents` now end
  in `_index`. See the detailed renames under Changed.
- Replace `engine_info().as_dict()` with `dataclasses.asdict(engine_info())`.
  Remove the test argument `_clock` where supplied.

### Added

- Static form copies retain a detached paragraph's layout when its
  custom role maps directly to the standard paragraph role (#616).
  The existing count and warning still apply. Assistive readers may
  skip this text.

- Static form copies retain verified paragraph layout outside the
  logical reading order (#613). `StaticLoss.detached_layout_paragraphs`
  counts these paragraphs and defaults to zero. The review command
  warns in text and JSON that assistive readers may skip them.

- Static form copies can discard independently owned parent index records
  outside the page and reading order. `StaticLoss` reports the numbers of
  entries, empty titles and unlisted links removed (#611).

- Static form copies retain the PDF process set on a verified empty text
  appearance in an RGB ICC transparency group (#609).

- Static form copies preserve verified row and column spans on tagged
  data cells without adding a header scope (#607).

- Static form copies can draw missing Off outlines on verified DeviceCMYK
  transparency pages (#593). `StaticLoss.cmyk_hairlines` lists the input
  positions that need line width and separation checks before printing.

- Static form copies can preserve text marked as an artifact on the
  page and claimed by a verified Part in the reading order (#592).
  `StaticLoss.logical_artifacts` counts these conflicts and defaults
  to zero. Readers may skip the text.

- Static form copies report a discarded focus script on a verified
  blank text widget as `Fo` in `Edited.removed_actions` (#591).
  The saved view cannot reproduce changes that required focus.

- Static form copies can preserve one independently indexed attachment
  (#587). Check `StaticLoss.retained_embedded_files` before sharing.
  Recipients can access the attachment. Its contents have not been
  checked for safety.

- Static form copies can preserve one verified structure-only strikeout
  and its closed popup. Check `StaticLoss.retained_strikeouts` before
  sharing. Hidden text and author details can remain in the file (#567).
- Static copies can preserve a verified saved Off checkbox outline
  with overprint in a matching RGB ICC page group (#566).
  `StaticLoss.overprint_widgets` lists the original positions, including
  matching ungrouped checkboxes. Check colour separations before printing.

- Static navigation refusals identify unsupported catalog name
  collections and locate rejected link addresses without revealing
  names or targets (#550). Conversion decisions are unchanged.

- Static copies preserve intersecting nonpainting text markers and
  can add a missing Form subtype to a verified single-space drawing
  without changing its font or bytes (#537). `StaticLoss.overlapping_markers`
  and `StaticLoss.normalized_spaces` identify the affected input widgets.

- Static copies can discard verified reset clicks and one document
  script while keeping the saved view (#536). Each reset reports
  `RemovedAction.reset_exclusions`. The script is counted separately
  in `StaticLoss.discarded_document_scripts`. Both counts default to zero.

- Static copies preserve numbered page decorations at verified empty
  positions in the structure index. `StaticLoss.unowned_artifacts`
  reports how many such marks remain outside the reading order (#535).

- Static form copies accept separately stored encoding tables in widget
  editing defaults and saved zero-byte Forms when every ordered entry
  matches and all references are accounted for. The saved artwork keeps
  its own fonts and encoding objects (#534).

- Static flattening refusals distinguish pushbuttons, signature fields
  and unknown field types by position. Flag and overlap failures locate
  the affected annotations, including conflicts involving the clearance
  for a generated outline (#532). Conversion decisions are unchanged.

- Static form copies keep the opening view when discarding a verified
  primary widget click made up of Hide instructions (#520). Each
  `RemovedAction` for such a click includes ordered booleans in `hide`
  and the counts `hide_count` and `show_count`. No target is looked up
  or reported. Text events keep an empty tuple.

- Static copies accept a verified single centered blank text widget
  and a blank pair across pages with one saved zero-byte Form (#518).
  The saved placement stays. Only omitted widgets count as blanks.
  `StaticLoss.discarded_widget_dates` counts lost modification dates.

- Static copies can preserve an indexed page artifact that has one
  matching physical mark and an exclusive owner outside the reading
  order (#510). The original role mapping and tagging inconsistency
  remain. No logical paragraph is created.

- Static copies can discard an unused text declaration pointing to a
  verified blank widget with the same style (#504). The new zero-default
  counts `StaticLoss.discarded_field_declarations` and
  `StaticLoss.discarded_field_alternate_names` report the lost records
  and labels separately from the live form.

- `EditSession.add(Fill(field_ref, True))` checks an AcroForm checkbox.
  `False` clears it. The session updates all its widgets with their existing
  state names and verifies one full rewrite. `FillFailedError` explains an
  unsupported or unverifiable fill. Availability is reported by
  `Capability.FILL_CHECKBOXES` (#348).
- `EditSession.add(Fill(field_ref, "Müller"))` sets or replaces single-line
  AcroForm text. An empty string clears it. Text and checkbox operations
  share one verified save. Each text widget gets a new normal appearance
  for supported standard Latin fonts and layouts. Unsupported text fails
  the session. See `Capability.FILL_TEXT` (#350).
- Text fills accept a keyword-only `font` (#352). A standard Latin face
  name overrides an unavailable font. Static TrueType bytes with the
  optional `fonts` extra enable Chinese and mixed single-line text.
  The save embeds the full program once per distinct font in a batch
  and verifies the character maps, widths and program on reopen.
  Omitting `font` keeps the previous behaviour.
- `Fill(ref, text, font=program, subset=True)` embeds one verified
  TrueType subset for the fields using those bytes in a session (#354).
  This keyword-only option requires permission to subset the font.
  The default remains full embedding. Conflicting modes for one font
  or a failed reduction fail the session without returning a file.
- `Fill` accepts plain AcroForm text with the effective Multiline flag
  (#356). Each widget wraps independently, preserving the field's exact
  value, spaces and explicit line endings. Overflow in any widget fails
  the session. Single-line behaviour is unchanged.
- `Fill(ref, state)` selects a radio button by the exact `Name` in its
  widget's normal appearance states (#358). Use the `Off` name to clear
  a group that allows it. A session can also fill checkboxes and text.
  The save verifies every selection and reuses the existing appearance
  streams. See `Capability.FILL_RADIO`.
- `Fill(ref, option)` selects an existing `ChoiceOption` in a combo box
  or list (#359). Pass a tuple to select several options on a list
  that allows it, or `()` to clear. The session saves exports in option
  order, draws labels and highlights selected list rows. Choice fields
  can share fonts and a verified save with text fields. See
  `Capability.FILL_CHOICES`.
- `EditSession(saved).add(FlattenForms()).apply()` creates a separate
  copy of a supported AcroForm with its visible, printable normal
  appearances in the page content (#362). Reopening verifies the artwork,
  placements and retained annotations. `FlattenFailedError` reports a
  refused operation or failed verification. See `Capability.FLATTEN_FORMS`.
- `FlattenForms()` also supports tagged AcroForms with verified widget
  links (#364). The existing Form elements retain their positions and
  accessibility text. They now point to marked page content in the copy.
  The writer verifies the saved structure and parent mappings on reopen.
- `FlattenForms()` can now preserve the page beneath a plain empty
  text field on an untagged form when all its widgets have no appearance
  or decoration (#365). The writer checks the original declarations
  and inherited values. Missing button states still block the copy.

- `FlattenForms()` accepts an explicitly disabled soft mask on
  untagged forms under the bounded graphics state checks (#368).
  Active masks and ambiguous declarations remain unsupported.

- `FlattenForms()` can preserve one local opening page view specified
  by a verified `GoTo` action (#369). It rechecks the target page,
  view and arguments after saving without executing the action.

- `FlattenForms()` permits intersecting text widgets on untagged forms
  when both are verified blank (#370). A widget still cannot overlap
  a painted widget or a retained annotation.

- `FlattenForms()` accepts distinct checkbox on names when every
  widget explicitly selects verified Off artwork, matching button
  declarations repeated on widgets, and a single verified axial
  shading call inside a page compatibility section (#374).

- `FlattenFailedError.detail` gives positions and more specific reasons
  for artwork, action and tagged structure refusals when known (#375).
  Conversion decisions are unchanged.

- `FlattenForms()` can preserve a page transparency group when the
  selected opaque path artwork uses the page's RGB ICC profile (#378).
  A directly invoked group may contain a verified empty marked span.
  Blended, translucent and overprinting widget artwork remains excluded
  on grouped pages.

- For a checkbox with a missing normal Off state, `FlattenFailedError`
  now explains when a readable pressed Off stream cannot substitute
  for the required artwork (#379). The form remains unsupported.

- `FlattenForms(mode="compatible")` can draw a missing normal Off state
  for a verified unchecked checkbox. `Edited.generated_appearances` lists
  the affected input widgets in order and defaults to an empty tuple.
  `FlattenForms()` keeps the strict behaviour of `mode="strict"` (#382).

- Compatible flattening can retain one verified strikeout and closed
  popup linked only through the structure tree. Both stay off the page
  and their data remains in the copy. Strict mode keeps its refusal
  and the generation receipt is unchanged (#384).

- `FlattenForms(mode="static")` paints saved artwork on supported
  untagged forms and discards verified keystroke and format bindings
  without running JavaScript (#386). `Edited.removed_actions` defaults
  to an empty tuple. Each `RemovedAction` identifies the input widget,
  event and kind. Strict and compatible modes keep their action refusals.

- Static form copies can omit the drawing of a verified blank text
  widget with no appearance, including in supported object streams
  (#388). Keystroke and format removals still appear in the receipt.
  The copy loses tooltips and field accessibility labels. Alternate
  field names never become page text.

- Static snapshots support nested fields, radio and choice appearances,
  verified empty comb text, shared field triggers and local opening
  views (#390). Existing page tags can remain when all widgets lack
  logical links. `Edited.static_loss` reports lost features and separate
  field triggers through `StaticLoss` and `RemovedFieldAction`. Widget
  triggers still use `Edited.removed_actions`. Other modes are unchanged.

- Static snapshots can place saved screen-only text artwork in a
  view-on, print-off vector layer (#475). `StaticLoss.screen_only_widgets`
  lists the affected input widgets. Readers that ignore layer print
  settings may print them.

- Static snapshots can omit an empty text box with no appearance
  when a simple solid border and two explicitly empty color arrays
  prove it has no paint (#502). On supported transparency group pages,
  a saved empty text marker can keep its screen-only placement. Check
  `StaticLoss.blank_widgets` for omissions and
  `StaticLoss.screen_only_widgets` for retained screen slots.

- Static snapshots can draw a gray device hairline for a verified
  unchecked, undecorated checkbox missing its normal Off artwork
  (#482). Check `Edited.generated_appearances` for the input widgets,
  even on a copy reporting removed actions. Printed thickness depends
  on the device. Strict and compatible modes keep their previous behavior.

- Static snapshots can retain HTTP and HTTPS page links with verified
  UTF-8 Latin domains (#473). The links remain clickable and their
  original bytes survive. The writer never follows them.

- Static snapshots preserve verified empty span positions outside the
  reading order (#471). `StaticLoss.isolated_text_slots` reports how
  many positions lack a physical mark. It defaults to zero.

- Static snapshots can accept one verified control character in a
  terminal field name (#468). If dropping it, replacing it with a space
  or truncating the name could alias another field, the copy is refused.
  The original names and all three ordinary modes are unchanged.

- Static copies verify supported incremental saves and use only the
  current field appearances and action bindings (#392). Keep the
  original to retain its history.

- Static copies accept an object stream that extends a later one
  in the same save (#470). Both streams must have verified positions
  and slot ownership. The entire extension graph must be acyclic.
  References across saves must still point to an earlier stream.

- Static snapshots can keep checked bookmarks, page links and linked
  widget positions in the reading order (#393). Web links remain
  clickable. `StaticLoss` counts retained links and bookmarks and
  separately reports obsolete bookmark entries omitted on save.

- Static snapshots preserve a verified empty text marker without a Form
  subtype, including its original stream bytes and placement (#396).
  `StaticLoss.normalized_markers` identifies the input widgets whose
  markers gained the subtype. Missing normal checkbox states still
  prevent a static copy.

- Static form copies keep linked widgets in their original reading
  positions, including shared Form elements and verified blanks.
  Supported passive layout attributes survive the rewrite (#399).

- Static snapshots can discard checked widget-local editing defaults
  on verified empty text fields. A saved normal text marker retains
  its own resources and placement (#400).

- Static snapshots can retain saved black and white paths and empty
  text markers on supported DeviceRGB transparency group pages (#402).
  The page group, artwork and colour declarations stay in the copy.

- Static copies retain verified black text and combo box appearances
  on supported DeviceRGB group pages (#503). The original clip,
  embedded TrueType program and optional white fill stay together,
  including when the saved label consists entirely of spaces.

- When these features are combined, a linked blank keeps an empty
  reading position and a saved marker keeps its own resources. A
  marker may gain a missing Form subtype only on a page without a
  transparency group.

- Static copies can omit unreferenced duplicates of complete page
  widget lists. `StaticLoss.discarded_widget_lists` counts them (#405).

- Static copies can preserve explicit normal Off appearances when
  the unused state names contain high bytes or when siblings have
  distinct On names and the field has no value or default (#408).

- Static copies can preserve verified paragraph and span subtrees
  outside the logical reading order without reattaching them (#411).

- Static copies can discard verified text validation triggers and
  privately owned script streams (#413). Widget and field receipts
  now accept `V` after `K` and `F`. No value is validated or changed.

- Static copies preserve checked named appearances separately from
  named destinations and keep bookmark colours and style flags (#409).
  Verified obsolete sibling lists are omitted and counted in
  `StaticLoss.discarded_bookmarks`.

- Static copies keep escaped spaces in verified custom text roles
  without changing the role names or their mappings (#417).

- Static copies count alternate names on intermediate field groups
  and accept redundant print flags verified on every child widget
  (#418).

- Static copies can verify a split initial cross-reference table when
  only the primary stream supplies the catalog and document information
  references (#416). Both streams must identify the same save and
  account for all rows. Later revisions keep their existing checks.

- Static copies can account for unreachable bookmark runs between
  consecutive live siblings without changing the live outline (#423).

- Static copies can verify earlier structure elements with escaped or
  UTF-8 role names when the current element confirms the same role and
  page (#424). Only the current structure is retained.

- Static copies can discard up to 16 verified empty private dictionaries
  from the form (#421). `StaticLoss.discarded_empty_extensions` reports
  their count, defaulting to zero. No private names are reported.

- Static copies preserve a live bookmark's link to a verified logical
  element on its explicit destination page, including when that
  element contains widgets converted to marked content (#426).
- Static copies accept redundant text type and flag declarations on
  separate widgets. A local left alignment is accepted only when no
  field or form alignment is present (#432).
- Static snapshots can discard a private indirect reset string on a
  text or choice field with a direct current string and verified saved
  artwork. Both strings must be nonempty. The reset value never supplies
  a drawing (#447).
- Static copies retain verified structure identifier indexes, including
  identifiers on elements whose widget references become marked page
  content. The index must match the live reading order exactly (#450).

- `Limits.max_content_bytes_per_page` (`int | None = None`, #213): bounds the
  decoded bytes of a page's content streams and of the forms, tiling
  patterns, soft mask groups, Type 3 glyph procedures and normal appearances
  its pre-load walk visits. Checked with `max_forms_per_page` before PDFium
  loads the page, each stream sized before QPDF parses it and Flate inflated
  in pieces of at most 64 KiB that are dropped, stopping at the first stream
  that passes what is left (`LimitExceededError` with `found` the limit plus
  one). Flate with a `/Predictor` other than 1, undetermined filters, data in
  another file, damaged Flate and pages QPDF cannot walk give
  `LimitUncheckedError`; Type 3 fonts count 257 times their largest procedure's
  bytes. Off by default.
- `Path.written_line_width`, `Path.matrix`, `Path.form_depth` and
  `Path.clip_count` on paths from `paths()`: the stroke width before any
  matrix (1.0 where the content sets no width; None where not stroked), the
  `Matrix` from the path's own space to user space (forms and appearance
  placement included), how many forms hold the path, and how many clipping
  paths PDFium counts (counted, not applied). Each is `Unknown` where PDFium
  gives none, never a value such as -1, and defaults to `Unknown` with reason
  `not-read` on a `Path` a caller builds (#207).
- `Subpath.written_as` records how the PDF drew a subpath (#169).
  `SubpathSource.RECTANGLE` means the content used the rectangle operator
  `re`. `SubpathSource.SEGMENTS` means it used individual segments. The
  geometric fields `shape`, `rect` and `quad` keep their previous meanings.
  The new field is unknown when the content cannot be read reliably or the
  two engines disagree. A caller-built subpath defaults to `not-read`.
  Reading the field adds a content walk to `paths()` for page and appearance
  paths. On the two corpora, the median paired CPU time for `paths()` rose
  by 47% (see `docs/capabilities.md`). `images()` skips this walk.
- `font_name` and `fill_colour` of `Glyph`, with `TextRules.V2` and `V3`: the
  font's `/BaseFont` as written, a `Name`, and the colour the glyph is filled
  with, a `DisplayColour` as a path has it. None where the font has no
  `/BaseFont`, and where the render mode does not fill. The colours of a page
  that sets a pattern colour are unknown. `TextRules.V1` gives both unknown,
  `not-read`. A Glyph pickled by an earlier version has to be read anew
  ("Glyphs, words and lines", #166).
- [docs/reference.md](docs/reference.md): every exported name with its signature and
  its docstring, which now says for each field what it is, its unit or space, when it
  is None and when it is `Unknown`. [docs/questions.md](docs/questions.md) answers
  what callers meet, and `examples/read_untrusted.py` reads a file from a stranger in
  a process of its own. No behaviour changes (#209).
- `appearances(document, page_index, max_bytes)`, `AppearanceStream` and
  `AppearanceKind`: the streams `/AP` of each annotation names, with its
  `/BBox` and `/Matrix` and its data, all together no longer than
  `max_bytes` ("Annotations", #192).
- `Unknown(reason=...)` is annotated as `UnknownReason | str`, as it already
  accepted a member's value; `reason` is still read as an `UnknownReason`
  (#272).
- `bench/libraries/time_libraries.py` and `docs/comparison.md`: time and
  memory of pdfacts (words with V1, V2 and V3), pypdfium2, pypdf, pdfplumber
  and PyMuPDF on the forms and general corpora beside part 1's constructed-
  fact table, with pinned versions and adapters (#200).
- `python3 bench/gates/run.py damage --jpeg-scalar` runs the damage gate
  with SIMD disabled for libjpeg-turbo in each reader process (#345).
  The default command, seed, limits and exact comparisons are unchanged.
  Scalar receipts go to `bench/out/jpeg-scalar/`. Both modes now record
  `jpeg_simd`. The comparison refuses mixed modes and older damage
  receipts without that field.
- `bench/gates/static_acceptance.py` (#391): an offline acceptance gate for
  form flattening snapshots. It verifies the 104 manifest inputs by their
  SHA-256, classifies them into the pinned 62 eligible, 28 without fields
  and 14 encrypted, and runs the default, explicit strict, compatible and
  static flattening on each, recording refusal classes, output hashes,
  action and loss receipts, determinism, reopened copies, retained
  annotations, the surviving navigation by page position, and a `StaticLoss`
  verified against counts read independently of it. Copies are compared
  with a rendering at four scales between two independently verified inert
  in-memory controls, one built on each side and compared against the files
  they were built from before any rendering, with the public render
  verified separately; marked-content attributes are handled as inert
  structure, distinctly from actions; bookmark /SE identity through the
  widget-to-structure substitution, V events and payload ownership, and
  the empty private form extensions are verified; and a saved-artwork
  rendering difference beyond one channel level is reported as a finding
  for review. Receipts go to `proof/` in the git
  directory and hold no filename, value or document text. A pinned baseline
  is compared by input hash; a previous run is regression evidence, never a
  correctness oracle; gaps withhold a full acceptance. No public interface
  changes.

- `FlattenForms(mode="static")` keeps a retained link whose stored address
  has no scheme and removes its click action (#612, approved 2026-12-29).
  The removal is limited to one exclusive indirect URI action with exactly
  `/S` and `/URI`, naming a direct, nonempty address of at most 4,096 bytes
  that contains no colon, whatever the byte values, with no catalog base,
  alternative destination, additional action, chain or sharing, and no
  second route to the action object anywhere in the file. The link
  annotation and every visible and structural attribute stay; only the
  `/A` entry goes, so the link becomes inert. The bytes are never decoded,
  resolved or visited. `StaticLoss.discarded_link_actions` counts the
  removals beside `retained_links` and never exceeds it. Other unsupported
  addresses and actions remain refusals.

### Changed

- Form verification reuses resolved dictionary entries and avoids
  unnecessary lookups of missing keys (#639, #641, #643, #645).
  Every reopened copy still goes through the same checks.
- When a page's text demonstrably uses an embedded TrueType program under
  a contradictory font subtype, `TextRules.V1` gives `Unknown` with reason
  `unreadable` for its glyphs, words and lines, and `Page.render()` raises
  `EngineError` (#344). Unused fonts and ambiguous declarations do not
  trigger a refusal. V2 and V3 keep their existing rules.
- `images()` skips path details on pages and in forms and annotation
  appearances. Paths still count toward the item limit and keep their
  positions in the drawing order (#340).
- Reduced first-read work for text by skipping unnecessary number and
  reference scans and constructing fewer temporary objects for glyphs and
  lines. The reading rules and limits are unchanged (#338).
- Clarified when an earlier read of a damaged object can affect later
  answers on the same document. Open a fresh document for each independent
  question. The reading rules are unchanged (#269).
- On first use of a QPDF value (or `document.warnings`), `engines-disagree`
  makes every value from QPDF unknown for the document where: (1) a linear
  scan of the raw file bytes finds a run of PDF number characters (`0`-`9`,
  `+`, `-`, `.`) longer than 256 bytes — comments, literal strings and stream
  data included (a stated over-refusal boundary, e.g. dark grey `#333333`
  image areas, dot leaders and wrapped hex strings; detail reports the run's
  length), except a run lying wholly inside a single-line hex string (`<`
  not preceded by `<`, hex digits and space/tab/form feed/NUL only, no CR/LF,
  then `>`); (2) an object-stream header token exceeds 256 bytes, an object
  stream cannot be decoded cleanly, or an object or compressed slot writes a
  number over 256 bytes or a reference `n g R` (signs and leading zeros
  included) whose number the cross-reference gives with another generation
  and not `g`, or an uncompressed object's span lacks a matching `n g obj`
  header at its cross-reference offset (header matched once per distinct
  offset). Type-1 entries at cross-reference offset 0 are skipped; bracket
  nesting, unclosed strings and a span ending before `endobj` are not
  findings of their own. Rule A also refuses where QPDF warned at open that
  it mis-read the trailer, the catalog, a page-tree node, or a page object
  that writes `/Kids` (`#xx` decoded), judged only on the warnings gathered
  in `open()` (never later read warnings) and excluding #195's relaxed
  duplicate-key warnings, names with a stray `#` QPDF keeps (in the trailer
  too), duplicated-key warnings and `expected endobj` warnings. The PDF header origin must
  start at byte ≤ 1023 with a `%PDF-x.y` version there and no QPDF header
  warning. The facts read through PDFium (the visible box, `TextRules.V1`,
  rendering) are given as usual; `inspect()` returns an `Inspection` whose
  fields are that unknown, `scripts()` returns that unknown, and
  `decrypt()` raises `DecryptionFailedError`. `recover()` and
  `EditSession.apply()` still write QPDF's reading and verify it: when QPDF's
  rewrite removes the cause they succeed with no separate rule A warning,
  and when a refused number survives the rewrite verification raises
  `RecoveryFailedError`. The text of `TextRules.V2` and `V3` is unknown,
  `unreadable`, where a content stream or a form it draws writes a number of
  more than 255 bytes — inside `TJ` arrays and other aggregate operands, and
  in arrays or dictionaries of an inline image header, as well as at the top
  level; `TextRules.V1` is unchanged ("Object identity", "Glyphs, words and
  lines", "Damaged files", #220).

- `paths()` and `images()` fresh QPDF colour and pairing views load the page-tree
  objects and object streams prepared once at `open()` in their original load
  order instead of repeating the Python page-tree walk, cross-reference dict
  rebuild and object-stream header re-parsing on every view. The replay plan
  is used only on files that pass `open()`'s page-tree and object-stream
  checks and whose unprepared view warns nothing at open through view
  preparation (those warnings are handed to the document); every other file
  runs full preparation on each fresh view (relaxed duplicate-key warnings
  turn it off too). Open-time warnings heard during preparation are handed
  to the document in this order: the walked view's warnings first, then the
  unwalked view's, and the page-tree order is recorded during open's single
  preparation pass. Answers, warning hearing and once-per-view warning
  behaviour are unchanged (#277).

- `paths()` no longer reports as known a line width, points or colour that
  PDFium substituted silently for a malformed path operand (#276). A listed
  path operator whose operands are wrong in type or count (`(3) w`, `cm` with
  fewer than six numbers, `Do` without one name, `0 1 rg`) gives one
  whole-page `Unknown` with reason `invalid-in-file`. A colour-operator fault
  in a scope that sets a pattern colour keeps the answer of the colour rules
  instead, and does not hide a later fault of another operator. `J` and `j`
  accept whole-valued reals such as `1.0`. The scan reads a copy of the
  content in which 0x80 and 0xFF are white space and a raw 0x0B byte is not,
  as PDFium reads them; QPDF reads the opposite. Where the scan itself cannot
  read the content, the page gives `Unknown` with reason `unreadable`, except
  that an annotation whose facts are already unknown keeps its unknown
  placeholder; a warning alone changes nothing. Content parse warnings, such
  as an unclosed `<<` or an inline image QPDF ends early, are named as
  boundaries (#297). `images()` does not change. The conventions also describe
  a non-integer `/Rotate` under the page check rule and three omissions of
  `TextRules.V1`, without changing either.

- `PageGeometry.user_unit` is `Unknown(unreadable)` where QPDF warns that it
  mis-read the `/UserUnit` of the pages, such as one that names a damaged
  object; it was 1.0, the value of an absent key. A name with a stray `#`,
  which QPDF keeps, is no such warning. `open()` reads the units of all
  pages right after QPDF's walk of the page tree, so the answer does not
  depend on what was read first. A mis-read the walk heard, such as a damaged
  object in the page dictionary or its object stream, leaves the units unknown
  too, except a duplicated key that #195 relaxes. QPDF's warning is then
  among the document's warnings from `open()`, and like any mis-read it makes
  `annotations()` and `widgets()` unknown and `max_forms_per_page` refuse on
  every page, not only once the damaged page was read (#288).
- The promise of 1.0 ([architecture.md](docs/architecture.md), rule 7) no
  longer covers the constructors of the error classes: a parameter without a
  default may be added to one, and `PdfactsError` and `LimitError` may stop
  accepting attributes that the table "Errors" does not list. The classes,
  what they derive from, their documented attributes and which error is
  raised for which condition stay covered. A caller that builds an error
  itself, as a test might, or derives a class that passes other attributes,
  may have to change; one that catches errors does not (#292).
- `Inspection.size` is now `Inspection.trailer_size`, the name
  `Document.trailer_size` gives the same `/Size`; `ActionTrigger.action` is now
  `ActionTrigger.action_index`, the name `Script.action_index` gives the same
  index. Every other field that holds an index into another list now ends in
  `_index` as well: `Action.next` is `Action.next_index`,
  `EmbeddedFile.streams` is `EmbeddedFile.streams_index`, and
  `PageContents.contents` is `PageContents.contents_index` (#287).
- A page index too long to write out (over 4300 digits) raises `IndexError`
  like any other index outside the pages, no longer `ValueError`. `AnnotationRef`
  accepts a subclass of `str` as `kind`, and `FieldRef` a subclass of `tuple` or
  `int` in `path`; each keeps the plain value (#287).
- `appearances()` (new in this release, #192): absent, failed and value are
  distinct in every step of its reading. Clean `null` or missing or dangling
  entries are absent; a failed reading gives `unreadable` and never a known
  `ref` (`ref`, `bbox` and `matrix` are None on failed rows). Where QPDF gives
  any warning while planning the page's appearances, the shared intermediate
  plans are used only for counting (`max_items_per_page` is checked first)
  and every planned item of the page is returned as that failed row with
  `data` unknown `unreadable`; clean siblings and earlier keys do not keep
  their streams or results. Only after a warning-free planning pass do
  stream-data steps read streams, and a warning in a stream-data step then
  affects only the rows naming that stream (a stream whose step stayed silent
  keeps `ref`, `bbox` and `matrix` when only `data` decoding fails or
  `max_bytes` refuses its data). When the call's quiet views run out, an entry
  of `/Annots` cannot be listed, or a failed entry cannot give an
  `AnnotationRef` with its subtype name, `appearances()` gives one whole-call
  `Unknown` (`unreadable`) instead of `()`, partial or invented items. Raw
  spans of uncompressed objects come from header-adjusted offsets with exact
  object headers; spans of compressed objects come from decoded object-stream
  bytes. The header origin is cached with its value stored before its ready
  flag. Planning and stream steps and the `max_bytes` budget order do not
  depend on `/Annots` order (`deadline_seconds` check and `max_bytes`
  docstrings stated explicitly in docs) ("Annotations").
- When pdfacts translates an engine failure, it no longer chains that failure
  or its underlying engine exception to the public error. The detail of
  `RecoveryFailedError` still includes QPDF's message (#272).
- `glyphs()`, `words()` and `lines()` take `rules` by name only:
  `glyphs(document, page_index, rules=TextRules.V2)`. Passing rules by
  position raises `TypeError` (#272).
- `open()`, `decrypt()`, `recover()` and `EditSession.apply()` no longer take
  `_clock`, an argument for tests; given, it raises `TypeError`. The deadline
  reads `time.monotonic` as before (#272).
- `EngineInfo.as_dict()` is removed: `dataclasses.asdict(engine_info())` gives
  the same dictionary, and a method would become permanent at 1.0 (#272).
- The versioning rule says what 1.0 promises in more places: which error a
  function raises for which condition, type annotations, the exclusion of
  the cause, context and traceback of an error, deprecated strings and members of an enumeration, and the
  "Deprecated" and "Removed" headings of this changelog. README lists what is
  not covered, `pdfacts.backends` among it, and SECURITY.md which
  versions receive fixes: the newest release only (#273).
- Update callers for these renames (#281). The old names have no aliases.
  - Use `Document.trailer_size` in place of `Document.object_count`. The
    trailer's `/Size` includes unused object numbers.
  - Use `Glyph.quad` in place of `Glyph.box`. It holds a quadrilateral when
    known. `Word.box` and `Line.box` still hold rectangles.
  - Replace `Colour` with `PixelFormat`, `Bitmap.colour` with
    `Bitmap.pixel_format` and `Page.render(colour=...)` with
    `Page.render(pixel_format=...)`.
  - Replace both 0.3.0 calls, `scripts(document, max_bytes=N)` and
    `scripts(document, N)`, with `scripts(document, max_script_bytes=N)`.
    Passing the allowance by position now raises `TypeError`. A call such as
    `scripts(document, 0)` looked like a request for page zero, though the
    allowance applies to the whole document (#254). The input file limit
    remains `Limits.max_bytes`.
- Two conventions relaxed only where the engines were measured to read alike,
  with the maintainer's consent of 2026-12-23 (recorded in the #195 issue
  comment; #195, "Limits", "Paths and images"):
  - **Duplicate dictionary keys** (#195, scope a, narrowed in its reviews to
    the uncompressed shape the corpus duplicates need): QPDF's whole-sentence
    object-form `dictionary has duplicated key /K; last occurrence overrides
    earlier ones` warning in the `(object N G, offset O)` form (with the exact
    `stream <input> ` prefix, never missing or `object stream S `) no longer
    counts as an object mis-read (`misread`,
    `lost_a_value`, `annotations()`, `widgets()`, `fields()`, `max_forms_per_page`/
    `parsed_streams`, `page_uses_pattern`, `inspect()` `structure`/
    `active_content`, `decrypt()`'s mis-read check and `V2`/`V3` mis-read text)
    **only where all of this holds**: the file's PDF header starts at byte 0
    (after any prefix the warning still counts as a mis-read); the object is a type-1 xref entry of the
    latest xref table (uncompressed, never an object-stream entry) and its exact
    `N G obj` header stands at its xref offset (PDF white space or `%` comments
    between `N`, `G` and `obj`, no search); the warned dictionary's span lies
    inside the value span `_value_at` verifies from that header; the object's
    value span has bracket/dictionary nesting depth at most 32; the duplicated
    key has one identical non-empty raw spelling of 1 to 84 raw bytes after `/`
    (bytes `0x21..0x7E` only, no `#`) and the dictionary is scannable into
    well-formed name/value pairs; and **both duplicated values are plain
    decimal integers of at most 7 digits with an optional `-`** (no `+`, no
    real, no `N G R` reference at any depth). Object streams (type-2 entries,
    and any Flate/predictor handling) and content streams (inline `BDC`
    dictionaries and `(content, offset O)` warnings) are never relaxed.
    Whole-sentence matching is end-to-end with DOTALL. On `/Encrypt`'s own
    uncompressed object at header byte 0 the key set is exactly `/R`, `/P`,
    `/Length` and `/Filter`: `/R`, `/P` and `/Length` (small integers) relax
    while `/Filter` (name values) does not; `/O`, `/U`, `/V`, `/StmF`, `/StrF`,
    `/CFM` and other keys never relax. `expected endstream`, `stream dictionary
    lacks /Length key` and a warning with any extra text still count as
    mis-reads; trailer warnings still do not; and `max_forms_per_page` raises
    `LimitUncheckedError` wherever it did before. `recover()` still fails on any warning on its rebuilt file.
  - **Byte `0x0B`** (#195, scope b): a raw `0x0B` inside a string token's byte
    span (literal with nested parentheses/escapes or hex outside inline
    images, scanned token by token on each decoded stream with constant
    memory) no longer makes `_paint` refuse path colours, per stream in page
    joined content and in forms as drawn. `0x0B` outside a string token keeps
    the rule, also next to delimiters where engines agree and inside `%`
    comments; inline image header strings never relax a `0x0B`; an unfinished
    `BI` without `ID`/`EI` with a `0x0B` and inline image data keep colours
    unknown, and inline images themselves still make colours unknown. Text
    readers do not change.
  - **Relaxed warnings and `Document.warnings`**: a relaxed object-form warning
    given in the document's main QPDF views is kept in `Document.warnings` (each
    distinct message once) while not counting as a mis-read. `Document.warnings`
    is otherwise collected as before (no new collection of joined content
    warnings), as are quiet-view warnings and `Inspection.warnings`.
- `annotations()` gives `annotation_flags` 0 where `/F` is absent, the value
  ISO 32000-1 gives it (12.5.2), as `paths()` and `widgets()` do; it was
  unknown, `invalid-in-file` (#254). An `/F` that is not an integer or lies
  outside 32 bits stays unknown, `invalid-in-file`.
- `Page.render()` now checks `deadline_seconds` before every render,
  including repeat renders of a cached page (#254). If the deadline has
  passed, the call raises `LimitExceededError`. The deadline does not
  interrupt a render in progress.

### Fixed

- Static copies can retain a paragraph spanning pages when a marked
  content reference names its own page. Check each child against that
  page's content and parent array. Widget references and the default,
  strict and compatible modes retain their previous rules (#500).

- Static flattening identifies a refused primary widget action by its
  input page and annotation slot, even when the action definition comes
  first in storage. Structure attributes retain their own checks. No
  additional actions are supported or executed (#494).

- Static copies check retained catalog entries, document information
  and remaining page entries on every reopen (#487). This includes
  article threads and their page references even when the form has
  no private declarations. The existing graph limits apply to these
  entries too. Default, strict and compatible are unchanged.

- `paths()` now gives whole-page `Unknown` with reason `unreadable` when
  the operand scan finds that PDFium reads an operator inside what QPDF
  takes for a dictionary or array (#317). Previously a hidden `(3) w`
  could give a known line width of 0. The rule also covers valid and
  text-only operators. An annotation whose facts are already unknown
  keeps its placeholder. A parse warning alone leaves the answer unchanged.
  `images()` is unaffected.
- A raw `0x0B` in a name or immediately before its slash in the trailer,
  catalog or page tree could make `PageRef` identify a different page from
  the one PDFium drew, even when both engines agreed on the page count and
  boxes. In that case the object identity check now gives `Unknown` with
  reason `engines-disagree` for values from QPDF. Rendering, the visible
  box and `TextRules.V1` remain available (#316).
- A dictionary or an array written as an operand of content that PDFium ends
  before QPDF does no longer hides what PDFium draws after it. PDFium gives a
  dictionary up at a word that is not a name where a key belongs, or that
  begins no value it reads, and ends an array at the `]` of an array inside
  it; then it reads on as content, while QPDF takes the rest up to the
  object's end, or the stream's, into the object. Where that rest holds an
  operator, `max_forms_per_page` refuses the page with `LimitUncheckedError`
  and every colour of the content's paths is unknown. Before,
  `<< 1 /Fx Do /Fx Do` counted no form where PDFium draws two,
  `[ [ 1 ] /Fx Do ]` none where it draws one, and a pattern colour set after
  such an operand left a colour PDFium made up for it given as known (#297).
- The page walk used by `max_forms_per_page` and
  `max_content_bytes_per_page` now accounts for forms and soft mask groups
  when an operator takes a string or boolean in place of a name (#271).
  A non-name `Do` operand gives `LimitUncheckedError` where
  `/XObject` resources hold a form, and a non-name `gs` operand where a
  state holds a mask `/G` group under a key beginning with `SMas`. The
  refusal identifies the operator and resource. Checking these groups can
  add QPDF warnings about unselected objects to `Document.warnings`. A `gs`
  naming a state now also checks every `SMas`-prefixed key from
  `mask_keys()` (looked up by key), not only `/SMask`, so mask groups under
  those keys count. A string operand of `Tf` selects its font for PDFium
  like a name; Type 3 glyph procedures were already counted by #266's
  reachability rule and tests now pin this, including inside forms and with
  inherited resources. Overlong name operands stay refused under #291's
  name-length bound.
- `max_forms_per_page` no longer depends on the order in which a page draws
  the forms that use a tiling pattern or a soft mask group, where each drawing
  inherits the same state. Each was counted again with every drawing of the
  form that met it first, so two forms drawn as AAB and as BAA counted 7 and 5.
  A soft mask group now counts for each resources its names fall back on.
- `max_forms_per_page` counts a Type 3 font for being reachable, not for being
  selected: each Type 3 font in a `/Font` that a counted stream's resources
  hold, or that the array of an `/ExtGState` there refers to under a key whose
  first four bytes are `Font`, which PDFium takes as `/Font`, counts once for
  the page, as 257 times its largest glyph procedure (every code, and one parse
  more). A font written in place is known by the object that holds it. Before,
  its glyph procedures were counted from where the page selects it, their
  names and the font's encoding, and PDFium could parse more: it takes a
  font's name from operands and keys QPDF reads otherwise, a boolean among
  them. The page is refused with `LimitUncheckedError` where such a font has a
  glyph procedure whose bytes hold `Tf`, `gs`, `Do`, `sh`, `scn` or `SCN`, in a
  comment too, and where its `/Font` holds an object QPDF mis-reads, also
  where the page does not use it (#266).
- `max_forms_per_page` reads the bytes 0x80 and 0xFF as white space, as PDFium
  does, where it splits a stream into names and operators: a name ends at one,
  and an operator is told after one. QPDF reads them as part of a token, so
  the form of `/Fx\xff Do` and the pattern of `scn\x80`, which PDFium draws,
  were left out of the count (#266).
- `max_forms_per_page` refuses a page with `LimitUncheckedError` where a key
  of a dictionary the count reads, or its `/Subtype` or `/Type`, holds 0x80 or
  0xFF, written as the byte or as `#80` or `#FF`: QPDF keeps the byte in the
  name, so `/Subtype /Type3\xff` hid a Type 3 font and a key `/Fx\xff` a form.
  It refuses one too where an inline image may end elsewhere for PDFium than
  where QPDF ends it and the resources hold something counted: an unfiltered
  image whose size is known must end where PDFium's size ends it, and the data
  of any other must not hold `EI`, nor the rest of the stream an `EI` that
  ends no image; the size is unknown where an entry of the header is written
  with more than the 255 bytes PDFium keeps, and an `ID` with no `BI` header
  before it, or after a header of an odd number of items, counts as such an
  image (#266). The font check looks up keys beginning with `Font`.
  The check for resources reachable after an uncertain image also looks for
  mask groups under keys beginning with `SMas`. A page that needs either set
  of keys is refused if the file writes more than 32 alternatives to the
  corresponding `/Font` or `/SMask` key. The names a file
  writes are read in each object from its offset after the header to where it
  closes; where objects that do not close would have the file read more than
  four times, a page that needs them is refused (#266).
- `paths()` checks the operands inside a form drawn by `Do` when the
  resource name contains a raw `0x0B`, just as it does for the spelling
  `#0B`. The scan could previously skip the form and report a line width
  PDFium had substituted. If the scan cannot distinguish `0x0B` from
  `0x01` in the name, the page's paths are `Unknown` with reason
  `unreadable` (#307).
- A name that `Do`, `gs`, `cs`, `CS`, `scn`, `SCN` or `Tf` looks up in the
  resources, written with more than the 254 bytes after its slash that PDFium
  keeps, is no longer compared whole: PDFium looks up the name cut short.
  After `Do`, `gs` or `Tf` the text `TextRules.V2` and `V3` read from the
  content is unknown, `unreadable`; after `Do`, `cs`, `CS`, `scn` or `SCN` the
  colours of the page are unknown; after `Do`, `gs`, `scn`, `SCN` or `Tf`
  `max_forms_per_page` refuses the page with `LimitUncheckedError`. Before, a
  form PDFium draws under the cut name was not counted, V2 and V3 read the
  text of the form or font QPDF finds under the whole name, and the colour of
  a path under a Pattern colour space PDFium selects by the cut name was given
  as known (#291).
- Where QPDF stops at a parser limit with content left unread, a set
  `max_forms_per_page` raises `LimitUncheckedError`. The pattern check leaves
  the colours unknown and the path operand scan reports the affected content
  as `unreadable`. Previously, after 15 parse errors, forms PDFium drew could
  go uncounted and a pattern colour or line width could be given as known
  (#311).
- An object that writes many keys twice no longer takes time quadratic in
  its size: the rules of #195 parsed the whole object again for each of its
  duplicate-key warnings. 1600 keys written twice took about 20 s for
  `fields()` and `annotations()`, now about 0.03 s; answers and warnings are
  unchanged (#295).
- `fields()` no longer reports a value QPDF failed to read as absent (#251).
  The field tree is built once in a fresh QPDF view; if QPDF warns that it
  mis-read an object while that view opens, or gives any warning while
  building the tree (resolving `/AcroForm` or `/Fields`, walking nodes or
  reading `/V`, `/DV`, `/Ff`, or converting any value of the tree), `fields()`
  returns `Unknown` with reason `unreadable` for the whole call instead of
  partial known values, `()` or `Field.value=None` for unread values. Clean
  `null` or missing `/AcroForm` and `/V` keep their answers and clean trees are
  unchanged. The answer does not depend on call order or on reuse of the
  cached field tree, and all warnings of that view are drained and recorded
  before it closes. Opening resolves the catalog, the root of the page tree
  and the object stream each is in, so a mis-read there that has nothing to do
  with the form also makes the call `Unknown`. QPDF's stray-`#` name warning
  and a duplicated key relaxed by #195 are recorded without making the call
  `Unknown`; such a name keeps its `invalid-in-file` answer, and such a key its
  last value.
- Both archives declare `License-Expression: MIT AND APAFML AND BSD-3-Clause`
  instead of `MIT` alone: MIT for pdfacts's code, APAFML for the Core 14 AFM
  data and BSD-3-Clause for the Adobe Glyph List bundled in
  `src/pdfacts/backends/adobe_fonts.py`. `THIRD_PARTY.md` now says which
  dependency versions pdfacts pins (`pypdfium2`, `pikepdf`) and which are only
  `uv.lock` versions, and states what redistributors of those dependencies
  must keep and do, including lxml's statically linked iconv (LGPL 2.1) and
  pikepdf's MPL-2.0 binary duties (#259).
- The sdist includes `examples/`, which `docs/questions.md` links to and its
  tests read; 17 of them failed in the unpacked sdist. The checks now run
  those tests from the unpacked sdist (#258).
- A build from the repository between releases has a version of its own,
  `0.4.0.dev0`, in `__version__` and `engine_info().pdfacts`. It reported
  `0.3.0` before, though its facts cannot be exchanged with those of 0.3.0 by
  `pickle`. After each release the version becomes the next minor's `.dev0`
  (#253).
- `paths()` and `images()`: QPDF colours of a page's content and of an
  appearance were read from a view shared with earlier readers and earlier
  calls, where QPDF gives some warnings (such as a truncated Flate object
  stream holding a pattern) only once per view, and appearances were selected
  one by one as earlier warnings were heard. The page's pattern check and
  appearance selection now share one fresh prepared view per call in that
  fixed order. Where QPDF warns in that shared selection view, while
  preparing it, during the pattern check or while selecting appearances, that
  it mis-read an object, every appearance of the page is undecided (its facts
  unknown), in any `/Annots` order. Each content's
  and each appearance's colours are read in fresh prepared views of their
  own, so warnings given once per view are heard on every call whatever was
  read first, and a warning heard in a content's or an appearance's own
  colour walk leaves only that content's or appearance's colours unread
  (closes #243; refers to #254 item 3).
- `paths()` and `images()` decide a page's appearances after the page's
  content and appearances have been read and their warnings heard: where
  QPDF mis-read an entry such as a later broken entry of `/Annots`
  (`/Annots [5 0 R 7 0 R]`), an appearance was known on the first call and
  unknown on later ones; they now give the same unknown appearance on every
  call (refers to #254 item 3).
- `annotations()` is typed as a function for a type checker in strict mode;
  mypy took it for the `__future__` feature of the same name. The error
  constructors take `**fields: object` instead of `Any`, and
  `EngineInfo.font_policy` is annotated with the public `FontPolicy`. The
  checks type-check a caller of every public reader against the installed
  wheel (#252).
- `TextRules.V2` and `V3`: a page whose read makes QPDF warn of an object, which
  QPDF does once, as it first resolves the object, is unknown every time it is
  read, whichever pages and readers came before. Before, only the first read
  heard the warning: the page was unknown then and known after, and a page read
  after another page, or after `paths()`, that resolved the object was known
  (#244). The text of pages is now read from a view of its own, and where a page
  heard a warning QPDF does not repeat, the next page is read from a new one.
  That new view opens and prepares the whole file again, so on a damaged file
  where every page resolves an object QPDF warns of once, reading all pages
  takes time that grows with the number of pages times the size of the file:
  0.44 s, 1.56 s and 5.59 s for 100, 200 and 400 such pages of a synthetic
  file on one macOS arm64 machine. `deadline_seconds` is checked before each
  page, not while the view is prepared.
- `TextRules.V1`: the glyphs of a font that is neither embedded nor one of the
  standard 14, and so words and lines, no longer depend on what the process read
  or rendered before, as far as a measurement of PDFium's two substitute fonts
  before each page load can see. They are those of a process that has drawn
  nothing, but that where such a font without serifs has no `/Widths`, `N` and
  `Ñ` are a thousandth of the font size narrower and move the glyphs after them
  as far. A page is not read (`EngineError`) where the fonts cannot be set back.
  `render()` of a page whose pattern or annotation appearance draws text in such
  a font can still differ from one rendering to the next ("Fonts", #241).
- `TextRules.V2` and `V3`: of the two details of an `unreadable` page, "QPDF
  warns while it reads the content" and "QPDF warns that it mis-read an object
  of the file", the one a page gives no longer depends on what was read before.
  A page QPDF warns of while it is read is read again: where QPDF warns again,
  as it does of the content and of the streams it decodes, the page says that
  QPDF warns while it reads the content, every time; where it does not, the
  page says that QPDF mis-read an object where its own warnings say so. Before,
  the first read of such a page said the first, every later one the second
  (#242, #244). A page QPDF does not warn of is unknown where QPDF has warned
  that it mis-read an object of the file, as before: that depends on whether a
  page or reader that resolved the object came first. The reason is unchanged.

## 0.3.0 (2026-12-24)

This release adds two opt-in text rule sets, annotation reading, the scripts of
actions and verified edit sessions, and brings both engines up to date, which
closes five vulnerabilities a crafted file could reach ([SECURITY.md](SECURITY.md)).
Calls to `glyphs()`, `words()` and `lines()` still use `TextRules.V1`. What a
caller of 0.2.0 has to change is marked **Breaking**.

**Facts that 0.2.0 pickled have to be read anew from the PDF.** Several types have
new fields. Loading an old pickle need not fail: a `Widget` comes back with its
`Field` in `contents`, and a `FieldRef`, a `GlyphRef` or an `Action` without its new
fields. A pickle was never meant to be read by another version (rule 7 of
`docs/architecture.md`).

### Added

- `TextRules`, with `V1` (M4a's rules) and `V2`, and `rules` of `glyphs()`:
  `glyphs(document, page_index, rules=TextRules.V2)` gives the codes the
  content shows, read on QPDF's tokens, white space included. `V1` stays the
  default.
- `rules` of `words()` and `lines()`: with `TextRules.V2`, the words and
  lines of those glyphs, a line's box holding the white space on the line,
  a word's text keeping U+0002 as it is.
- `TextRules.V3`, and `rules` of `glyphs()`, `words()` and `lines()`: with
  it the rotated glyphs take part in the words and lines, each line holding
  one direction; its glyphs are V2's, but for `hyphen`, which looks at the rest of
  the line (decision of the maintainer, 2026-10-09,
  #137).
- `fill_alpha` and `stroke_alpha` of `Glyph`, with `TextRules.V2` and `V3`:
  the alpha constants of the content's `gs`, times those of the transparency
  groups the glyph is drawn in; None where the render mode does not paint that
  side. `TextRules.V1` gives both unknown, `not-read`. They are not the opacity
  of the text on the page ("Glyphs, words and lines", #165).
- `EditSession(data, password=None)`, its operations `Rewrite` and
  `Decrypt`, and the `Edited` result: operations collected and applied by the
  code of `recover()` and `decrypt()`, with their errors, checks and limits, as
  the convention "The edit session" states. A damaged encrypted file is rebuilt
  and then decrypted (`Rewrite` beside `Decrypt`), which neither function can do
  alone (#203).
- `annotations(document, page_index)`: the annotations of a page other than
  widgets, with their `/Rect`, `/F`, `/Contents`, `/C` colour and the
  appearance their `/AP` selects, as the convention "Annotations" states. The
  type `AnnotationAppearance` and the capability `ANNOTATIONS` are new.
- `contents`, `colour`, `appearance` and `written_page` of `Annotation`, and so of
  `Widget`: fields with defaults, which `widgets()` fills too. `written_page` is
  the object `/P` refers to, as written; it is not compared with the page that
  lists the annotation ("Annotations", "Fields and widgets", #190, #202).
- `written_name` of `Field`: the non-empty `partial_names` joined with `.`,
  also where one of them holds a period, which `name` refuses; the Unknown
  of `partial_names` where that is unknown. It equals `name` where `name`
  is known. Two fields can share one written name ("Fields and widgets",
  #164).
- `fields` and `flags` of an `Action`: the `/Fields` and `/Flags` of a
  `ResetForm` or `SubmitForm` action as written ("Inspection", #191).
- `scripts(document, max_bytes)` and its type `Script`: the script of each
  `JavaScript` action. `max_bytes` bounds the bytes of all of them together, after
  their streams are decoded and before they are made text; one that several
  actions share counts once ("Inspection", #191).

### Changed

- **Breaking.** `GlyphRef` has `rules`, the rule set that counts the glyphs:
  `TextRules.V1`, or `V2` for the glyphs of `V2` and `V3`. The same place under
  V1 and V2 can be two glyphs. The constructor requires it (#204).
- **Breaking.** `FieldRef` has `path`, the indices from `/Fields` through each
  `/Kids`, for a field that has no object number, and None for any other;
  unknown for one that a widget holds directly. Before, two such fields had
  equal references. So the reference of such a field in `fields()` is no longer
  equal to the one its widget gives; for a field with an object number it is.
  The constructor requires `path` (#204).
- **Breaking.** `Recovery`, `Decryption` and `EngineInfo` refuse values that
  cannot be facts, as the other constructors do. The fields of `EngineInfo` are
  given by name only (#206).
- **Breaking.** `PageRef`, `AnnotationRef` and `FieldRef` refuse a generation
  above 65535, as `ObjectRef` does (#206).
- **Breaking.** `Document`, `Page` and `Pages` cannot be copied or pickled:
  `copy.copy()`, `copy.deepcopy()` and `pickle` raise `TypeError` (before,
  `copy` returned a second handle on the same document and `pickle` failed with
  a `ValueError` from `ctypes`) (#205).
- **Breaking.** `Matrix.apply()`, `apply_rect()` and `then()` take a `Point`, a
  `Rect` and a `Matrix` and raise `TypeError` for anything else. Before, an object
  with the same attributes would do, and one without them raised `AttributeError`
  (#206).
- **Breaking.** Installing pdfacts requires Pillow 13.0.0 or later.
- `widgets()` is unknown, `unreadable`, where QPDF warned that it mis-read an
  object of the file, which can be one of another page ("Annotations"). Before, a
  value it gave up was taken for absent (#201).
- pikepdf 10.19.0 with QPDF 12.4.4, before 10.14.0 with 12.4.1 (#198). It fixes
  five vulnerabilities a crafted file could reach through pdfacts, one critical
  ([SECURITY.md](SECURITY.md)): among them, `inspect()` and `recover()` no longer
  crash the process on a long chain of streams, the `/Length` of each a reference
  to the next. What else differs:
  - `recover()` can lose the objects of an object stream whose
    `/N`, `/First` or `/Filter` is in another object stream, with a warning in
    the result ("Damaged files").
  - An encrypted file whose `/O` or `/U` is a reference can be read, decrypted
    and recovered.
  - A stream whose `/Filter` is an array of one `/FlateDecode` is rewritten as it
    is, no longer decoded and compressed again.
  - `recover()` gives a file with a dictionary that repeats a key very often, with
    warnings; it failed before.
- pypdfium2 5.16.0 with PDFium 161.0.8216.0, before 5.13.0 with
  153.0.7999.0 (#199). `EngineInfo.pdfium_origin` is
  `sourcebuild-toolchained`, before `pdfium-binaries`. Two measured
  statements of the conventions follow the new build (consent of the
  maintainer, 2026-12-23): a number of a page's box beyond 32 bits is read as
  the nearest float, no longer as 0 ("Damaged files"); and an image in a
  pattern colour space, which no image may have, is `unreadable` in its
  colour space and bits per pixel, where the colour space was
  `invalid-in-file` and the bits per pixel a number ("Paths and images"). Pages
  look a little different: at a scale of 0.6, 99 of 836 pages differ, in at most
  0.4% of their pixels.
- `paths()` and `images()` give those of an annotation as `unreadable` where a
  number and not a name selects the state of its appearance (`/AS 1`, or `/V` in
  its place). Before, an integer was taken for the name of a state, which was
  wrong for one of more than 256 bytes and, with the new build, for some beyond
  32 bits (#199).
- The new build reads some `/F` beyond 32 bits otherwise, so whether the
  engines agree on one can change. With `/F 4294967296`, for example,
  `widgets()`, `paths()` and `images()` give what they read of the annotation as
  `engines-disagree`, where only its flags were `invalid-in-file` (#199).
- The count of `max_forms_per_page` and the search for pattern colours no longer
  take memory for each operator of a page's content, only for the different names
  it uses (#212).
- The README and "Limits" say which limits a service that takes files from
  strangers should set, and what they do not hold (#212).
- "Glyphs, words and lines" says where the default rules, `TextRules.V1`, have
  something else than the text a page shows: a replacement from `/ActualText`,
  spaces left out, a ligature spelled out. `TextRules.V2` has the text as
  shown. No rule changes (#211).
- `close()` also lets go of the input's bytes and of the password. A close in
  which one engine failed still closes the rest, and one that was interrupted is
  finished by the next call of `close()` (#205).
- A document dropped without `close()` is closed by the next call that asks an
  engine after the garbage collector found it; before, by the garbage collector
  itself where no other thread was in an engine (#205).
- A process forked while another thread reads can open documents of its own;
  before, it could hang at its first call. The fork waits for the engine call that
  is running. A document opened before the fork is not for the child, and on macOS
  `spawn` or `forkserver` is still the way (`docs/architecture.md`, #205).
- `deadline_seconds` of `decrypt()` counts from its start also for the reads
  that check the result, which had the time a second time (#203).
- What a caller may rely on from version 1.0 on, and what a minor version may
  change, is written out in rule 7 of `docs/architecture.md` (#206).
- The package is licensed under MIT, and the repository is public; the
  `Private :: Do Not Upload` classifier is gone (decision of the maintainer,
  2026-10-11, #162).
- The order of milestones: M4b, the text probe and text in full, comes
  before the switch in M6 and before version 1.0, no longer after them. The
  switch waits in the first consumer's project, and what the probe decides
  about text can still change the interface without a major version.
  Decision of the maintainer, 2026-10-06.

### Fixed

- `glyphs()`, `words()` and `lines()` with the default rules no longer raise
  `EngineError` where PDFium puts a U+0020 of its own into right-to-left text
  and does not say that it generated it; the character is left out, as those it
  calls generated are. Any other character of no text object that it does not
  call generated is still an error (#210).
- `glyphs()`, `words()` and `lines()` no longer raise `ZeroDivisionError` where the
  content has a text size of 0, or `ValueError` where a number it gives is beyond
  what a float holds. What such a glyph has no extent or no place for is unknown,
  `unreadable`, and it is in no word and no line. Where a float cannot hold the step
  from one glyph to the next, the next begins a new line ("Glyphs, words and lines",
  #235).
- `typing.get_type_hints(Widget.__init__)` raised `NameError` (#206).

### Conventions

- "Glyphs, words and lines": the glyphs of `TextRules.V2`, their values, and
  where the text of a page is unknown with them; its words and lines, and
  that the page read last is kept for its rule set. "Word and line boxes": the line
  boxes of `TextRules.V2`. "Glyph boxes", "Text" and "Fonts" say what
  differs for them. Decisions of the maintainer, 2026-10-06 and 2026-10-07.
- "Glyphs, words and lines": the glyph boxes of `TextRules.V2` for fonts whose
  ascent and descent come from a font descriptor, Type 1, MMType1 and TrueType
  fonts and the descendants of Type 0 fonts: a `/Descent` above 0 is
  read as its negation, an `/Ascent` at or below 0 is the top of the
  descriptor's `/FontBBox`, and where the box has no top above 0 the box is
  unknown, `invalid-in-file`. Decision of the maintainer, 2026-10-07 (#121).
- `THIRD_PARTY.md`: data extracted from Adobe's Core 14 AFM files and the
  Adobe Glyph List is shipped in `backends/adobe_fonts.py`, with their
  notices (decision of the maintainer, 2026-10-07).
- `docs/architecture.md`, "The two engines": pdfacts interprets content
  streams itself, on QPDF's tokens, where a fact needs what PDFium's
  interface does not give: the colour state that confirms a pattern colour,
  and from M4b the text of a second rule set, `TextRules.V2`. Its glyphs are
  checked against PDFium's characters on the corpus at the gate of M4b, not
  at run time. The text probe of M4b decided this; decisions of the
  maintainer, 2026-10-07.

## 0.2.0 (2026-10-06)

The interface as the review before 1.0 left it (A1 to A3): rendering
changes no fact, names and types made plain, the errors of each entry, rule
7 and the reason `not-read`. The first consumer has not switched yet.

### Added

- `UnknownReason.NOT_READ`, `"not-read"`: pdfacts does not read values of
  this kind; a later version may.

### Changed

These break callers, as 0.x allows; the review of the interface before 1.0
found them.

- `Bitmap.region` is now `Bitmap.display_region`: it is in display space,
  where `Page.render(region=)` takes user space, and the old name read as if
  the one could be given back as the other.
- `EngineInfo.font_policy` is a `FontPolicy`, or None until the runtime has
  started, where it was a string, `"not-started"` before the start.
- `FontPolicy.HOST` and `Capability.FONT_POLICY_HOST` are gone: the policy
  was never implemented. `configure(font_policy="host")` now raises
  `ValueError`, as any other name that is no policy does; it raised
  `UnsupportedError`.
- The value and the default value of a signature field, and those of a text
  field written as a stream, are unknown `not-read`; they were `unreadable`,
  which says that a value could not be read from the file.

### Conventions

- "Rendering" states that rendering changes no fact: pages are drawn through
  a document of their own, opened from the same bytes and password when a
  page is first rendered.
- "Paths and images" no longer says that an annotation PDFium generated an
  appearance for is unknown once the page was rendered: such an appearance
  is drawn only by the document that renders, from which no fact is read
  (consent of the maintainer, 2026-10-06).
- `docs/architecture.md`, rule 7: the version of the package is the version
  of the facts' structures, which carry none of their own; a minor version
  may add fields to a fact and members to an enum; a caller that builds a
  fact itself is not covered; a name that is to go is deprecated for at
  least one minor version first. "Three answers" has a fourth reason,
  `not-read`, and "Forms" uses it. "Glyphs, words and lines": `words()` and
  `lines()` keep their rules, and other rules come through a keyword or a
  function of their own. Decisions of the maintainer, 2026-10-06.
- "Errors" lists what each entry raises, measured, and no longer says that
  every error is a `PdfactsError`: a wrong argument raises `TypeError` or
  `ValueError`, and a page index outside the document `IndexError`, as they
  did before. It states that an engine's other exceptions are raised as
  `EngineError`, and that QPDF's messages to pikepdf's logger are not
  warnings of the document.

### Corrected

- Rendering a page could change the facts read after it. Drawing an
  annotation of some kinds that has no appearance (a square, a circle, ink,
  a highlight, an underline, a squiggly or struck-out line, a text note, free
  text), PDFium adds one to it, and `paths()` and `images()` gave it from
  then on as a path and an image whose values were unknown. Rendering now
  draws through a document of its own (#111).
- "Errors" said `ConfigurationError` is raised where the runtime is
  configured twice with different values. Configured before the start, it
  takes the last value; only another policy than the active one, after the
  start, raises it.

## 0.1.0 (2026-10-06)

The release the first consumer switches on.

### Added

- Error types: `PdfactsError` and its subclasses, listed under "Errors" in
  `docs/conventions.md`.
- `Unknown` and `UnknownReason` for values that could not be determined.
- The capability table: `Capability`, `capabilities()`, `require()`. Each
  capability becomes available with the change that implements it.
- Geometry: `Point`, `Rect`, `Matrix` and `PageGeometry`, with the transforms
  between user space and display space listed under "Coordinate spaces" in
  `docs/conventions.md`.
- The runtime: `configure(font_policy=...)` and `FontPolicy`. The policy
  "embedded-only" ignores fonts installed on the host; "host" exists and is not
  supported. The capability `FONT_POLICY_EMBEDDED_ONLY` is available.
- `open(data, *, password=None, limits=None)` opens a PDF from its bytes and
  returns a `Document` with `page_count`, `close()`, `closed` and a context
  manager. Before an engine sees the input: `EmptyInputError` for no bytes,
  `LimitExceededError` for more than `max_bytes`, `NotPdfError` without a
  header, `DamagedFileError` when the file does not end with `%%EOF` and
  white space, or when part of a revision, or a `startxref` that names
  another section, follows the end of its last whole revision. From PDFium:
  `PasswordRequiredError`, `DamagedFileError` (also
  when it has to rebuild the cross-reference table, finds no page, or finds
  no page dictionary for a page it counts), `EngineError`, and
  `LimitExceededError` for more than `max_pages`. Data that is not `bytes`, a
  password that is not a `str` and limits that are not a `Limits` raise
  `TypeError`; a password with NUL or one that cannot be written as UTF-8
  raises `ValueError`. Nothing is repaired.
- `Limits` with `max_bytes`, `max_pages`, `max_objects`, `deadline_seconds`
  and `max_render_pixels`; none is set by default. `max_objects` raises
  `LimitUncheckedError` when the object count is unknown; the deadline counts
  from the start of `open()` and is checked before each page is read.
- Pages: `Document.pages` (length, an index from 0, iteration; no slices, no
  negative index), `Page` with `index`, `geometry` and `ref`, and `PageRef`.
  Geometry comes from PDFium. Object numbers, `UserUnit` and
  `Document.object_count` come from QPDF, and are `Unknown` with the reason
  where QPDF cannot open or read the file or the engines disagree on the
  page count or on a page's visible box or rotation; a `UserUnit` that is
  not a number above 0 and a `/Size` that is not a whole number above 0 are
  `Unknown(INVALID)`. `UserUnit` is 1.0 where the file does not write it.
  `Document.warnings` gives the reasons first, then what QPDF reported; it
  grows as pages are read. The capabilities `PAGE_GEOMETRY`, `USER_UNIT` and
  `OBJECT_NUMBERS` are available.
- Rendering: `Page.render(scale=1.0, *, region=None, colour=Colour.GREY)`
  returns a `Bitmap`: the bytes (row 0 at the top), width and height as the
  engine made them, row length, channels, colour, scale, the region in display
  space and `display_to_pixel`. `region` is in user space and is cut to the
  page; a region without area on the page, or of which less than a pixel is
  left, raises `ValueError`, and so does a scale that is not finite and above
  0, or at which the page is more pixels than the engine addresses. A scale
  that is not a number and a region that is not a `Rect` raise `TypeError`.
  `Colour` is `GREY` or `RGB`, red, green, blue, given as a member or by its
  value. `Limits.max_render_pixels` is checked before the engine is called.
  The bitmap holds a copy of the bytes, and the engine's bitmap is freed. The
  capability `RENDERING` is available.
- Recovery: `recover(data, *, password=None, limits=None)` returns a
  `Recovery` with the recovered `data`, its `page_count` and the `warnings`
  QPDF gave while rebuilding and writing the file. The input is classified as
  `open()` classifies it, without the rule on the end of the file. QPDF reads
  the file up to the end of its last whole revision, leaving out a damaged
  end, and rebuilds a file without one from its objects. The result is
  written with `/Size` in the trailer, encryption kept, the content of the
  metadata kept, an unencrypted result the same bytes for the same input; it
  has to open as `open()` opens a file, without a warning and with `/Size`.
  `RecoveryFailedError` otherwise: when QPDF cannot rebuild the file; when
  the last revision is unfinished or its `startxref` leads nowhere, which
  QPDF would read as the earlier revision without a word or mix with it; and
  when an encrypted file has lost the trailer that names its encryption
  dictionary but kept the dictionary. `max_pages` and `max_objects` are
  checked on the result, `deadline_seconds` from the start of `recover()`. An
  intact file is rewritten, with no warnings unless QPDF reports a defect in
  it. The capability `RECOVERY` is available.
- A password given for a file that needs none no longer lets pikepdf warn:
  `open()` failed to open such a file with QPDF under a filter that turns
  warnings into errors.
- Fact types for forms: `Annotation`, `Widget`, `Field`, `FieldType`,
  `ChoiceOption`, `DeviceColour`, `BorderStyle`, the references
  `AnnotationRef` and `FieldRef`, and `Name` with `NameEncoding`.
- `widgets(document, page_index)` and `fields(document)`: the widgets of one
  page and the terminal fields of a document, every value from QPDF and each
  widget checked against what PDFium reads in its own dictionary.
- `Limits.max_items_per_page`: entries of a page's /Annots, checked before
  any is read.
- The capability `FORMS`.
- `Limits.max_forms_per_page`: the content streams PDFium parses for one
  page, counted by QPDF before PDFium loads the page; `LimitExceededError`
  above it, `LimitUncheckedError` where QPDF cannot count.
- Fact types for paths and images: `Path`, `Image`, `Subpath`, `Segment`,
  `SegmentKind`, `ShapeKind`, `FillRule`, `LineCap`, `LineJoin`,
  `DisplayColour`, `Dash` and `ColourSpace`; the geometry `Quad` and the
  reference `GraphicRef`, returned by `paths()` and `images()`.
- `paths(document, page_index)` and `images(document, page_index)`: what
  PDFium interprets for a page, its content and the normal appearance of each
  annotation, in drawing order, each appearance checked against the one QPDF
  selects and placed on the page as the file says; values that cannot be
  determined are unknown with the reason. The capability `GRAPHICS`.
- Fact types for text: `Glyph`, `Word`, `Line` and the reference `GlyphRef`;
  `glyphs()`, `words()` and `lines()` return them.
- `glyphs(document, page_index)`, `words(document, page_index)` and
  `lines(document, page_index)`: a page's text in content order, read
  through PDFium and made into glyphs, words and lines by the rules of
  "Glyphs, words and lines"; unknown as a whole where a form lies deeper
  than PDFium reads forms. The capability `TEXT`.
- `inspect(document)`, in the package `pdfacts.inspection`: what QPDF reads of
  the file's structure and its active content, every object read, as the
  convention "Inspection" states. The fact types `Inspection`, `ObjectCounts`,
  `PageContents`, `Contents`, `ContentsStream`, `ContentsForm`,
  `Encryption`, `CryptFilter`, `Permissions`, `CryptMethod`, `ActiveContent`,
  `Action`, `ActionTrigger`, `ActionPlace` and `EmbeddedFile`, and the
  reference `ObjectRef`. The capability `INSPECTION`.
- `decrypt(data, *, password=None, limits=None)`: an encrypted file written
  anew by QPDF without encryption and checked against the input, as the
  convention "Decryption" states. It returns `Decryption`; the errors
  `NotEncryptedError` and `DecryptionFailedError`. The capability
  `DECRYPTION`.
- `Pages`, the type of `Document.pages`, is exported.
- `pdfacts.__version__` is read from the installed distribution's metadata,
  as `engine_info().pdfacts` already was; both say 0.1.0 for this release,
  where `pyproject.toml` said 0.0.1 at every commit before.
- README, "Interface": the interface is `pdfacts.__all__`; facts are carried
  by `pickle`; the text of details, warnings and messages is not interface.

### Changed

- `EngineInfo` has a new required field `font_policy`: the active font policy,
  or `"not-started"`. Constructing an `EngineInfo` without it, for example
  from a receipt written by 0.0.1, raises `TypeError`.
- The minimum Python version is 3.13. It was 3.11.
- The order of milestones follows what the first consumer needs in order to
  switch: M1, M2 (forms), M3, M4a (text, first level), M5a (inspection, repair
  and decryption), then the switch in M6 for documents with form fields. The
  text probe and text in full (M4b), the edit session, annotations other than
  widgets, rotated text and the design note on form filling (M5b) come after
  the switch.
- The comparison with other libraries moved from M0 to M7.
- The division of work between the engines is described by kind of work:
  PDFium for what needs interpretation, QPDF for file structure.
- The repository uses no hosted continuous integration. The checks of every
  change run on the development machine: natively on macOS, and in containers
  for Linux arm64 and Linux x86_64.
- `max_objects` is compared with the larger of the trailer's `/Size` and the
  number of objects QPDF's cross-reference holds, which QPDF reads whatever
  `/Size` says: a file whose `/Size` is too small no longer passes.
  `Document.object_count` is still `/Size`.
- open() checks that the engines agree on the encryption: where PDFium reads
  the file as encrypted and QPDF as not, or the two read another revision of
  the security handler, every value from QPDF is unknown, engines-disagree, as
  where the page counts differ. An update whose trailer leaves out `/Encrypt`
  hid the encryption from QPDF, which read its values from the encrypted bytes
  where it could open the file. A limit `max_objects` or `max_forms_per_page`
  that is set now makes `open()` fail with `LimitUncheckedError` for such a
  file, as for a file whose page counts differ.

### Conventions

- The conventions of `docs/conventions.md` are binding since milestone M1 was
  done on 2026-09-29.
- A file counts as damaged also when it does not end with `%%EOF` and white
  space, when PDFium can read it only by rebuilding its cross-reference table,
  and when PDFium finds no page in it or no page dictionary for a page it
  counts.
- A file counts as damaged also when part of a revision, an object, a
  cross-reference section or a trailer, follows the end of its last whole
  revision: its last `startxref` cannot be read, or its last update is
  unfinished (#32).
- A file counts as damaged also when, after the end of its last whole
  revision, the last `startxref` whose offset can be read, one in a comment
  too, names another section than that revision's: the engines would follow
  it, and read an earlier revision without a word where it names one's table
  (#44).
- A page counts as damaged when it is read if PDFium's visible box for it is
  not finite or has no area, or the boxes the file writes leave no area (a
  flat crop box, or a media box that is flat or that, intersected with the
  crop box, has no area); the other pages are read as usual.
- The run-time check of a page compares its visible box, within 0.001, and its
  rotation. On QPDF's side the visible box is the media box, US letter where
  QPDF has none it can use, intersected with the crop box; the rotation is
  taken modulo 360, and a value that is not a multiple of 90 counts as 0.
- The font policy is installed before the first document is opened, and
  `engine_info()` names it in `font_policy`, because it changes the facts.
- The transform from user space to display space is the table under
  "Coordinate spaces"; display space is measured in user space units, and
  `UserUnit` does not scale it.
- Three answers: `None` for absent, `Unknown(reason)` for unknown, the
  capability table and an error for unsupported.
- Damaged files are recovered by an explicit step. `open` does not change what
  it reads.
- A recovery can lose pages, or objects a page uses, and still succeed; the
  library cannot tell, and the caller compares the page count with the one
  they expect. An encrypted file cut before the end of its encryption
  dictionary and its trailer is a known gap: its result is unencrypted, with
  its strings and streams still encrypted.
- The two engines are checked against each other at run time. A value that
  depends on a failed check is unknown.
- On open, every object stream the cross-reference names has to be
  readable, and its header has to name every object once, never object 0,
  at the index the cross-reference gives; otherwise every value from QPDF
  is unknown for the document, with the reason, and a set `max_objects`
  raises `LimitUncheckedError`.
- Limits: the library checks size, page count, object count, items per page
  and a deadline between pages. Time and memory are the caller's
  responsibility. There are no built-in numbers.
- Rendering returns raw bytes. No type of an imaging library appears in the
  public interface.
- A region to render is given in user space and cut to the displayed page.
  Pixel coordinates count from the top left corner; `display_to_pixel` is
  `Matrix(s, 0, 0, -s, -rx0·s, ry1·s)` for the region `(rx0, ry0, rx1, ry1)` in
  display space at scale s. The engine places points in 32-bit floating point:
  on pages of up to 2^20 pixels a side its own transform differs from it by
  up to about one pixel, and the edges it fills may snap to whole pixels; on
  larger pages the difference grows, to tens of pixels near 2^31 pixels a
  side. The pixels of one rendering are a limit, checked before the engine is
  called.
- There are two coordinate spaces, user and display. There is no third space
  with y pointing downwards.
- The digest is a tool under `bench/`, not part of the public interface.
- The digest hashes exact values, and platforms are compared by hash. The M1
  gate found the glyph data and page geometry of all 104 corpus files
  identical on macOS arm64, Linux arm64 and Linux x86_64 with unrounded values.
- Text strings are decoded as ISO 32000-2 says, UTF-16LE read as well,
  language escapes removed, and what does not decode given as U+FFFD. Names
  are returned as their bytes and as text, UTF-8 where valid, else Latin-1.
- The "Fields and widgets" section of "Forms": `widgets()` and `fields()`,
  every value from QPDF, each widget checked against what PDFium reads of its
  own dictionary, the terminal field with its inheritance and link rules, and
  the item limit and deadline of reading a page's annotations.
- A widget's facts are unknown unless PDFium reads a widget at the same
  index whose own dictionary agrees: rectangle, flags, /T, /AS, /Parent, /V,
  /DV, /TU, /FT, with the page's annotation counts equal.
- "Limits" gains a check before PDFium loads a page: the content streams it
  would parse, counted by QPDF, since a page of a few kilobytes can make that
  one engine call take gigabytes or not return.
- "Paths and images": facts in user space; where a subpath ends; the shape of
  each subpath (line, rectangle, quad, polyline, curves) by documented rules,
  numbers compared within 0.001 plus a millionth of the larger magnitude.
- "Limits": the count of what PDFium would parse follows its lenient reading
  (a stream's dictionary where a dictionary is expected, a string `/Subtype`),
  and a page where QPDF warns that it mis-read an object — any warning naming
  an object and its offset — or where the two engines read an object
  differently, a stream-object body inside an object stream among them, is
  refused with `LimitUncheckedError` where the limit is set, since a few
  kilobytes could otherwise make PDFium parse what QPDF counted as nothing.
- "Paths and images": where each value comes from, how an appearance is
  checked and placed, where colours, widths and image values are unknown,
  what is not applied or not given, and that paths and images count against
  `max_items_per_page`. "Object identity" names paths and images as the
  exception to facts read through PDFium being returned as usual: where QPDF
  cannot back the page (its values unknown, the engines seeing the page
  differently or counting different annotations, `/Annots` no array), the
  page's paths and images are unknown as a whole.
- "Glyph boxes": the advance box takes, along the writing direction, the
  extent of PDFium's loose box, since PDFium gives no advance width that can
  be relied on; across, the font's ascent and descent as before (decision of
  the maintainer, 2026-10-01).
- "Glyphs, words and lines": a page's text in content order; what a glyph
  is and its values; the rule that makes words and lines, a gap forward of
  0.15 of the glyph's size ending a word and a step of 0.8 either way
  beginning a line; what is passed over; what is known to go wrong.
- "Glyphs, words and lines": `glyphs()`, `words()` and `lines()`; a page's
  text unknown where a form lies deeper than PDFium reads forms; the
  characters count against `max_items_per_page`; the text drawn again that
  PDFium leaves out of its text page, the first drawing kept.
- "Glyphs, words and lines", what is known to go wrong: words a `TJ` spaces
  0.8 of the size or more apart begin new lines, and so does the glyph after
  a run of spaces that PDFium gives as one character, where the gap the
  others leave is 0.8 of the size or more (decision of the maintainer,
  2026-10-02).
- "Limits": the number of objects `max_objects` checks counts the objects of
  the cross-reference too; a page's count for `max_forms_per_page` can be
  refused once another page was read, as a colour can become unknown, since
  QPDF warns of an object it mis-read only when it reads it (decisions of the
  maintainer, 2026-10-02).
- "Text strings and names": a name with a `#` not followed by two hexadecimal
  digits has no bytes; a value that is such a name is unknown, and so are the
  graphics of an annotation one of whose appearance states is such a name,
  and every graphic of a page where PDFium draws an annotation whose
  `/Subtype` is such a name. "Fields and widgets": no name without bytes is
  compared with PDFium's.
- "Limits", "Paths and images": a name without bytes in a content stream
  leaves the page's form count refused where the count takes it, as the name
  operand of `Do`, `gs`, `scn`, `SCN` or `Tf`, and its colours unknown where
  the pattern check takes it, as the name operand of `Do`, `scn`, `SCN`, `cs`
  or `CS`, as a mis-read object does; QPDF's warning about it names the
  content stream and an offset, and where `/Contents` is an array no warning
  reaches the document (asked for by the maintainer in the prompt of
  2026-10-03).
- "Limits": a known gap stated: `open()` decodes the object streams whole
  before `max_objects` is checked, in memory about three times the decoded
  size of the largest, which `max_bytes` does not bound (decision of the
  maintainer, 2026-10-03).
- "Object identity": a check on open that both engines read the file as
  encrypted, with the same revision of the security handler, or both as not
  (decision of the maintainer, 2026-10-04).
- "Inspection": what `inspect()` reads and how, with no limit of its own
  (decision of the maintainer, 2026-10-03); permissions reported, not
  enforced. `docs/architecture.md`: the feature package is `inspection/`, so
  that it is not named as the function `inspect()` is (decision of the
  maintainer, 2026-10-03). "Object identity": the inspection is the exception
  to the check before a value from QPDF is used for a page or an annotation
  (decision of the maintainer, 2026-10-04).
- "Decryption": what `decrypt()` refuses, the crypt filters and the objects
  the engines decrypt otherwise among them, and what it checks: each page's
  geometry, annotation dictionaries, characters and rendering (decisions of
  the maintainer, 2026-10-02 and 2026-10-04); permissions not enforced.
  "Errors": `NotEncryptedError` and `DecryptionFailedError`.
- "Errors": a password is given to both engines as PDFium takes it, the
  conversion PDFium makes for the file's revision included, with four known
  gaps: a user and an owner password in different forms of one text, a
  password longer than 127 bytes from revision 5 on, password bytes that
  hold a NUL below revision 5, and a file whose `/V` and `/R` disagree;
  "Decryption": the known gap of a password outside ASCII is closed
  (decisions of the maintainer, 2026-10-04).
- "Decryption": `decrypt()` also compares the fields as QPDF reads them for
  `fields()` and `widgets()`: the field tree of `/AcroForm` and each page's
  widgets, their own entries and their `/Parent` chains, each object by the
  order in which it is first met, since QPDF numbers the objects anew; a
  result that gives other fields is refused with `DecryptionFailedError`;
  `max_items_per_page` holds QPDF's count of a page's `/Annots` too (decision
  of the maintainer, 2026-10-05).
- "Paths and images": where a pattern colour is set, the colour of a path's
  fill or stroke is known where QPDF reads it, set by `g` or `rg` or black, as
  PDFium reports it, and it is neither the grey of 191 nor the white PDFium
  makes up for a pattern, which stay unknown wherever a pattern colour is set;
  unknown otherwise. It was unknown for every path of the content or
  appearance. Where QPDF's paths are not PDFium's one for one, or the content
  holds what the engines may read otherwise, every colour of the content is
  unknown, as before; a known gap is stated, where the engines read a file
  otherwise without either one warning. The parts of a page's `/Contents` are
  joined with a space, as PDFium joins them, where they were joined with a
  line break; this holds for the pattern check and the count of
  `max_forms_per_page` too (decisions of the maintainer, 2026-10-05 and
  2026-10-06).
- "Rendering" states what is drawn: the content and the annotations' normal
  appearances as PDFium draws them by default; not an annotation flagged
  hidden or not to be viewed, a pop-up, or a widget, so form fields are not
  drawn. This was so before and was not written down.
- "Damaged files" states that iterating `Document.pages` raises at a damaged
  page and stops there, the pages after it read by their index (decision of
  the maintainer, 2026-10-06). This was so before and was not written down.

### Corrected

- `max_forms_per_page` (#56) counted too little where a file writes in the
  place of a dictionary or a name what PDFium reads leniently, and where QPDF
  read an object otherwise than PDFium: such a page could pass the check
  while PDFium parsed far more. #62 corrected the count.
- `docs/conventions.md` stated that unrounded values differ between platforms
  with one and the same engine. That was measured with the reference engine,
  not with PDFium. The section now lists what was measured and what was not.
- "Object identity" said the page-to-object mapping held for all 7935
  widgets in the corpus; the corpus has 7934 (7935 was the first
  measurement, on 109 files, five of them test files).
- A glyph's direction came from the C library's `atan2`, in radians turned
  into degrees: on the corpus it gave one glyph a direction on macOS that
  differed in its last bit from the one on Linux, and two glyphs on every
  platform a direction one bit off the angle of its unit vector along the
  baseline, rounded once. Words and lines took the vector along the baseline
  from the C library's `sin` and `cos`. Both are now computed in decimal
  arithmetic and rounded once, the same on every platform.
- A name with a `#` not followed by two hexadecimal digits, which QPDF reads
  with a warning, made `widgets()` and `fields()` fail with `EngineError`
  wherever it was a value they read, and `paths()` and `images()` where it was
  an annotation's `/Subtype`. Others, such as `/T#4#31` or one that ends in
  `#` and a hexadecimal digit, were read as bytes neither engine reads, and so
  was an appearance state named so. Such a name is now an unknown value,
  invalid in the file.
- A name with a `#` not followed by two hexadecimal digits in a content
  stream, where the count behind `max_forms_per_page` or the check that
  decides whether colours are known read it, was read as QPDF holds it, which
  PDFium does not: QPDF's warning about it names no object in the form issue
  #62's rule looks for, so the page stayed countable and the check behind the
  colours still answered it — for `scn` and `SCN` it answered unknown colours
  even before. Such a name now leaves the page uncountable
  (`LimitUncheckedError` where `max_forms_per_page` is set) and the check
  unanswered, its colours unknown, as a mis-read object does.
- A password outside ASCII that PDFium opened a file with did not open it in
  QPDF where PDFium converted it: QPDF was given only the password's UTF-8
  bytes. `open()` gave every value from QPDF as unknown, `recover()` refused
  the password and `decrypt()` the file. QPDF is now given the bytes PDFium
  converts the password to, at the revisions PDFium converts it for. And from
  revision 5 on, QPDF opened a file given a password longer than 127 bytes
  whose first 127 bytes are the file's, which PDFium refuses; `recover()`
  then raised `RecoveryFailedError`. Such a password no longer counts in
  QPDF, and `recover()` raises `PasswordRequiredError`; where PDFium opens the
  file with it, as the owner password where the user password is its first
  127 bytes, every value from QPDF is now unknown, `decrypt()` refuses the
  file and `recover()` the password, as the second known gap of "Errors"
  states.
- The check that decides whether a pattern colour is set missed some, and the
  colour PDFium makes up was given as the path's: a Pattern colour space
  selected through a default colour space — where `cs` selects `/DeviceRGB`
  and the resources give `/DefaultRGB` as one, PDFium reports white or black;
  `/DefaultGray` and `/DefaultCMYK` are read alike — or one whose family is
  the string `(Pattern)`, a base following; and a pattern set in `/Contents`,
  a part of it, or a form, that an object stream holds as what QPDF reads as a
  dictionary and PDFium as a stream: where the check meets one, it now has no
  answer, and the colours are unknown. A `/ColorSpace` resource named
  `/DeviceRGB`, which PDFium does not look up, no longer counts as a Pattern
  colour space.
- `max_forms_per_page` did not see `/Contents`, or a part of it, that an
  object stream holds as what QPDF reads as a dictionary and PDFium as a
  stream: such a page is now unchecked, as a form so held already left it.
- A warning QPDF gives as it reads an annotation's appearance, that it
  misread an object, was not heeded for that appearance, whose colours were
  given; they are now unknown.
- "Paths and images" named closed pop-ups among what a rendering does not
  show; no pop-up is drawn, open or closed (measured, 2026-10-06).

## 0.0.1

Project skeleton: pinned engines, `engine_info()`, import checks, corpus
manifest.
