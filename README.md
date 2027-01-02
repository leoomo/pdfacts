# pdfacts

[![Python 3.13+](https://img.shields.io/badge/python-3.13%2B-3776AB.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-informational.svg)](https://github.com/leoomo/pdfacts/blob/main/LICENSE)
[![Code style: ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)

Structured, verifiable facts from PDF files: text, paths, images,
annotations and forms — each with explicit geometry, on two engines, and
compared across three platforms.

pdfacts reads what a PDF *is*, not what one renderer makes of it. The facts
it returns — glyphs and their boxes in user space, words and lines under
three rule sets, paths with the colours the file sets, form fields with
their values as written, annotations with the appearance their `/AP`
selects, encryption and active content as a report — are either read from
the file or refused with a reason. What cannot be determined is `Unknown`
with a reason; pdfacts itself makes up no default that looks like a real
value. Some facts report the effective value an engine used, and an engine
can put in a value or pass over a malformed setting without a warning
([#276](https://github.com/leoomo/pdfacts/issues/276)).

It does not render pages or rasterize fonts itself, and leaves most of the
parsing of the file to the engines it stands on. Some parts it reads
itself: from the engines' tokens, the content streams, for `TextRules.V2`
and `V3` and for the drawing state; from the bytes the engines give it,
for example `/ToUnicode` CMaps, Type 1 encodings and the headers of object
streams; and from the input itself, for example the trailers of earlier
revisions where a check needs them.

> **Status: 1.5.** The reading side is complete through milestone M5b
> and proven on a corpus of 104 real documents on three platforms; pages
> render with an optional form preview and text can be searched; links,
> bookmarks, page labels and document metadata can be read; the edit
> session can fill and flatten forms, place text, images and marks on
> any page, and turn, crop and select pages. A change that breaks
> callers now needs a new major version — see [Versioning](#versioning)
> and
> [ROADMAP.md](https://github.com/leoomo/pdfacts/blob/main/ROADMAP.md)
> for what is planned and how each step is accepted.

## Contents

- [Why pdfacts](#why-pdfacts)
- [Installation](#installation)
- [Quick start](#quick-start)
- [The facts of a page](#the-facts-of-a-page) — [text](#text), [forms](#forms),
  [paths and images](#paths-and-images), [annotations](#annotations),
  [inspection](#inspection), [recovery](#recovery), [decryption](#decryption),
  [the edit session](#the-edit-session),
  [filling forms](#filling-forms), [flattening forms](#flattening-forms)
- [Writing on a page](#writing-on-a-page)
- [Two engines, one answer](#two-engines-one-answer)
- [Nothing is made up](#nothing-is-made-up)
- [Limits](#limits)
- [Compared across platforms](#compared-across-platforms)
- [Supported platforms](#supported-platforms)
- [Interface](#interface)
- [Versioning](#versioning)
- [Documentation](#documentation)
- [Development and checks](#development-and-checks)
- [Contributing](#contributing)
- [Security](#security)
- [License](#license)

## Why pdfacts

The mature PDF engines — PDFium, QPDF — leave the interpretation to the
caller. pdfacts adds what they leave out:

- **Facts with explicit geometry.** Glyphs, words, lines, paths, images,
  annotations and form widgets in a stated coordinate space, with the
  transform to the displayed page. You are told which space a box is in,
  and how it was measured; how well the boxes of words match the rendered
  page is measured on the corpus, failures included
  ([capabilities](https://github.com/leoomo/pdfacts/blob/main/docs/capabilities.md#the-words-whose-boxes-fail-the-rendering)).
- **Form data you can trust.** Fields, widgets, values, options and states
  taken from the file itself, not normalised into a generic model that
  quietly loses what the file wrote.
- **Three rule sets for text.** `TextRules.V1` reads PDFium's characters,
  `V2` the codes the content stream itself shows, white space included,
  `V3` holds the rotated glyphs in lines too. Same call, stated rules,
  comparable results.
- **Inspection and repair.** Encryption, active content and object counts
  as a report; rewriting and decryption as explicit, verified operations —
  and an edit session that applies several in one checked write.
- **The three answers.** Every value is either read from the file,
  `Unknown` with a reason, or an error. Some facts take the default the
  PDF specification gives for a value the file leaves out, as 0 for a
  field's `/Ff`; others report what is written, or that nothing is. Where
  a rule set leaves something out, as `TextRules.V1` does with text drawn
  twice, the
  [conventions](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md)
  say so, for each fact. Some facts are the effective value an engine used,
  as US Letter for a page without a media box; an engine can put in such a
  value, or pass over a malformed setting, without a warning ([#276](https://github.com/leoomo/pdfacts/issues/276)).
  `Document.warnings` holds the warnings pdfacts receives.

## Installation

Python 3.13 or newer. The engines are dependencies and their versions are
pinned exactly — extracted facts depend on the engine build, so an upgrade
is a reviewed change, never a side effect.

So pdfacts cannot be installed beside a package that needs other versions of
pypdfium2 or pikepdf; the installer then reports a conflict or takes an older
release of that package. Give the two an environment each.

The package is not on a public index yet. From 0.3.0 on, each version is a
[release](https://github.com/leoomo/pdfacts/releases) with its SHA-256; this adds the
wheel to a project:

```bash
uv add "pdfacts @ https://github.com/leoomo/pdfacts/releases/download/v1.5.0/pdfacts-1.5.0-py3-none-any.whl"
```

`pip install` takes the same address in quotes. A checkout of the repository is
installed with `uv sync`. Upgrading from 0.3.0 requires changes to some
calls and field names. See the
[migration notes](https://github.com/leoomo/pdfacts/blob/main/CHANGELOG.md#upgrading-from-030).

Run Python in that environment, with `uv run python`:

```python
import pdfacts

print(pdfacts.engine_info())  # the versions your facts depend on
```

## Quick start

Keep the bytes: every fact describes them. `form.pdf` is a file of yours; the
region rendered below has to overlap its first page.

```python
from pathlib import Path

import pdfacts

data = Path("form.pdf").read_bytes()  # keep the bytes: the facts describe them
with pdfacts.open(data) as document:
    for page in document.pages:
        geometry = page.geometry  # user space, with the transform to display space
        print(page.index, geometry.visible_box, geometry.rotation, page.ref.object_number)
    print(document.warnings)

    # A region in user space at 3 pixels per unit: grey bytes, row 0 at the top.
    bitmap = document.pages[0].render(3, region=pdfacts.Rect(50, 40, 110, 60))
    print(bitmap.width, bitmap.height, bitmap.row_length, bitmap.display_to_pixel)

    # Include the form fields for display without flattening the file.
    preview = document.pages[0].render(widgets=True)

print(pdfacts.engine_info())  # the versions the facts depend on
```

`open()` leaves the input as it is and never rebuilds the file. The engines
still read past some damage as they open it, and may warn of it in
`Document.warnings`. A damaged file is recovered in a step of its own, which
writes new bytes:

```python
try:
    document = pdfacts.open(data)
except pdfacts.DamagedFileError:
    recovery = pdfacts.recover(data)  # rebuilt, written anew and checked
    print(recovery.page_count, recovery.warnings)  # pages may have been lost
    data = recovery.data  # new bytes, new object numbers: keep these
    document = pdfacts.open(data)
with document:
    print(document.page_count)
```

Both engines are native code, and a crafted file can crash the process that
reads it, or worse. Read files from sources you do not trust in a process of
their own;
[SECURITY.md](https://github.com/leoomo/pdfacts/blob/main/SECURITY.md) says
how, and lists what is published about the engines' vulnerabilities.

## The facts of a page

Each family is one call. The examples continue the quick start: `pdfacts` is
imported, and `data` holds the bytes of a file. They are written for a file in
which everything they ask for can be read. In any other file a value, a field
or the whole answer can be `Unknown`; ask `isinstance(value, pdfacts.Unknown)`
before you use one.

### Text

The text of a page, third rule set — the rotated glyphs take part, each
line holding one direction:

```python
with pdfacts.open(data) as document:
    for word in pdfacts.words(document, 0, rules=pdfacts.TextRules.V3):
        print(word.text, word.box)  # user space

    for line in pdfacts.lines(document, 0, rules=pdfacts.TextRules.V3):
        print(line.text, line.box)  # the box holds the line's white space

    for glyph in pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2):
        print(glyph.text, glyph.origin, glyph.direction, glyph.size)
```

`V1` (the default) reads PDFium's characters. They leave out space glyphs,
about 12% of them in the corpus of forms, and with an `/ActualText` that is not
empty PDFium can replace or omit the text the page shows. `V2` reads the codes
the content itself shows, white space included; `V3` is `V2` with the rotated glyphs held in
lines. `V1` and `V2` give two lists: a glyph's index in one says nothing
about the other.

Find a literal phrase and print its highlight quads in user space.
Search defaults to V2. Choose V3 to include turned lines.

```python
with pdfacts.open(data) as document:
    matches = pdfacts.find_text(document, 0, "Hi all", rules=pdfacts.TextRules.V3)
    if isinstance(matches, pdfacts.Unknown):
        print(matches.detail)
    else:
        for match in matches:
            print(match.quads)
```

### Forms

Fields and widgets as the file writes them:

```python
with pdfacts.open(data) as document:
    for widget in pdfacts.widgets(document, 0):
        print(widget.field.name, widget.field.value, widget.rect)
        print(widget.field.type, widget.state, widget.states)
```

A field's value is what the file holds, or an `Unknown` with a reason where
it cannot be read — never an invented default.

### Paths and images

What a page draws, a path with its colour as displayed:

```python
with pdfacts.open(data) as document:
    for path in pdfacts.paths(document, 0):
        print(path.stroke_colour, path.line_width, len(path.subpaths))

    for image in pdfacts.images(document, 0):
        print(image.pixel_width, image.pixel_height, image.corners)
```

Where a pattern colour is set, a path's colour is unknown unless QPDF
confirms what PDFium reports — the two engines must agree, or the value
says why it does not.

### Annotations

The annotations other than widgets, with what the file writes:

```python
with pdfacts.open(data) as document:
    for annotation in pdfacts.annotations(document, 0):  # other than widgets
        print(annotation.ref.kind, annotation.rect, annotation.contents)
```

The appearance streams each `/AP` names, those of widgets too, with no more data
than the bound allows:

```python
with pdfacts.open(data) as document:
    streams = pdfacts.appearances(document, 0, max_bytes=100_000)
    if isinstance(streams, tuple):
        for item in streams:
            print(item.ref, item.kind, item.state, item.data)
```

### Inspection

A file's structure, encryption and active content as one report:

```python
with pdfacts.open(data) as document:
    report = pdfacts.inspect(document)  # objects, encryption, active content
    print(report.objects.total, report.encryption, report.warnings)
```

Actions are listed with the entries that name them to run, XFA streams and
embedded files included — read as a report, so a caller can decide what to
do with what a file carries.

Actions of `ResetForm` and `SubmitForm` also carry `/Fields` and `/Flags`
(`action.fields`, `action.flags`). JavaScript scripts are read separately
under a byte bound you give — a script is untrusted text, never executed:

```python
with pdfacts.open(data) as document:
    scripts = pdfacts.scripts(document, max_script_bytes=100_000)
    if isinstance(scripts, pdfacts.Unknown):
        print(scripts.reason)
    else:
        for script in scripts:
            print(script.action_index, script.ref, script.script)
```

### Recovery

See the quick start: `pdfacts.recover(data)` rebuilds a damaged file,
writes it anew and checks the result; `recovery.data` are the bytes to
keep.

### Decryption

An encrypted file, written anew without its encryption:

```python
plain = pdfacts.decrypt(data)  # with password="..." where the file asks for one
print(plain.page_count)  # the result was checked before it was returned
data = plain.data  # new bytes, no encryption: keep these
```

### The edit session

Operations on a file, applied in one verified write. Here it is one, a rewrite:

```python
edited = pdfacts.EditSession(data).add(pdfacts.Rewrite()).apply()
print(edited.page_count, len(edited.data))  # written anew, then checked
```

`Decrypt()` beside `Rewrite()` rebuilds a damaged encrypted file and then
decrypts what was rebuilt — which neither `recover()` nor `decrypt()` can
do alone.

### Editing pages

For a page whose media box contains the rectangle below, crop in the
original coordinates and turn clockwise by 90 degrees on display.
Cropping hides content outside the box. It does not redact it.

```python
session = pdfacts.EditSession(data)
session.add(pdfacts.CropPage(0, pdfacts.Rect(10, 5, 190, 95)))
session.add(pdfacts.RotatePage(0, 1))
copy = session.apply().data
```

Use a separate session for page edits. Signed and encrypted files
are refused. See [Editing pages](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md#editing-pages).

To select pages, give their zero-based input indices in the order you
want. Each call below starts a new session on the same three-page input.

```python
def select(*indices):
    return pdfacts.EditSession(data).add(pdfacts.SelectPages(indices)).apply()


shorter = select(0, 2)  # delete the middle page
reversed_copy = select(2, 1, 0)  # reorder
excerpt = select(1)  # extract one page
first, rest = select(0), select(1, 2)  # split
report = shorter.carried
if report is not None:
    print(report.removed_widgets, report.removed_fields)
    print(report.reduced_fields, report.removed_calculation_entries)
```

Read `carried` before sharing the copy. A deleted target can remove a link,
a destination name or an opening action, or leave a bookmark without a
target. A widget leaves with its page. The report lists each field that
lost all its widgets and gives the remaining count for each reduced field.
It also lists entries removed from the calculation order. A tag pointing
to a deleted page or a button value no remaining widget can show prevents
the edit. Selection refuses XFA, and refuses to remove whole fields when
the document has JavaScript.

### Filling forms

For an unsigned, unencrypted AcroForm with a checkbox named `agree` and a
single-line text field named `name`, read both references from the same
bytes you give the session.

```python
with pdfacts.open(data) as document:
    form = pdfacts.fields(document)
    if isinstance(form, pdfacts.Unknown):
        raise ValueError(form.detail)
    (box,) = (f for f in form if f.name == "agree" and f.type == pdfacts.FieldType.CHECKBOX)
    (name,) = (f for f in form if f.name == "name" and f.type == pdfacts.FieldType.TEXT)

session = pdfacts.EditSession(data)
session.add(pdfacts.Fill(box.ref, True))  # False clears the box
session.add(pdfacts.Fill(name.ref, "Müller"))  # "" clears the text
filled = session.apply().data
```

Add any combination of these operations before calling `apply()`. The
session reuses each checkbox's existing on and Off streams. For plain
text it writes a new normal appearance for each widget. This supports
the standard Latin PDF fonts with verified WinAnsi characters, including
German umlauts. A custom font, a complex layout or text that will not
fit can cause the whole session to fail.

To replace the face explicitly, use
`pdfacts.Fill(name.ref, "Müller", font="Helvetica")`. This still uses the
form's colour, alignment and size. Omitting `font` keeps the original
rules. No installed font is selected.

For Chinese, use `pdfacts[fonts]` in place of `pdfacts` before the `@`
in the installation command, or run `uv sync --extra fonts` in a checkout.
Supply the bytes of a static TrueType font with the requested glyphs. Use a font you trust and may
embed and distribute. By default the whole program goes into the PDF.
If the licence permits subsetting, use `subset=True` to embed just the
required glyphs and their components. Given the same input, references
and your own `ttf_bytes`, this writes a checked box and a name together.

```python
session = pdfacts.EditSession(data)
session.add(pdfacts.Fill(box.ref, True))
session.add(pdfacts.Fill(name.ref, "张三", font=ttf_bytes, subset=True))
filled = session.apply().data
```

Use the same mode for every field with identical font bytes in a
session. They share one font. Pass the original bytes again to replace
the text or clear it with `""`. A clear embeds no font for that field.
The override applies to the saved appearance. It leaves the form's
shared font resources and defaults alone. Unsupported glyphs or
scripts requiring shaping fail the operation.

For a form with a multiline field named `notes`, pass the text directly.
The field's Multiline flag can come from its parent.

```python
with pdfacts.open(data) as document:
    form = pdfacts.fields(document)
    if isinstance(form, pdfacts.Unknown):
        raise ValueError(form.detail)
    (notes,) = (f for f in form if f.name == "notes" and f.type == pdfacts.FieldType.TEXT)

session = pdfacts.EditSession(data)
session.add(pdfacts.Fill(notes.ref, "North entrance\nPlease ring twice."))
filled = session.apply().data
```

The saved value keeps your spaces and line endings (LF, CR or CRLF).
Each widget wraps the text to its own width. Only the appearance gains
those extra lines. A fixed font size stays fixed. Automatic sizing can
shrink to 4 units. If any widget runs out of space the whole session
fails. Single-line fields still reject line breaks and never wrap.

For a radio group named `route` with an `East` appearance, take its
`Name` from the widget. Options can span pages. Match the exact bytes
of the state, even if the form has separate export strings in `/Opt`.

```python
with pdfacts.open(data) as document:
    form = pdfacts.fields(document)
    if isinstance(form, pdfacts.Unknown):
        raise ValueError(form.detail)
    (route,) = (f for f in form if f.name == "route" and f.type == pdfacts.FieldType.RADIO)
    choices = []
    for index in range(document.page_count):
        widgets = pdfacts.widgets(document, index)
        if isinstance(widgets, pdfacts.Unknown):
            raise ValueError(widgets.detail)
        for widget in widgets:
            if widget.field == route and isinstance(widget.states, tuple):
                choices.extend(s for s in widget.states if s.raw == b"East")
    (choice,) = choices

session = pdfacts.EditSession(data)
session.add(pdfacts.Fill(route.ref, choice))
filled = session.apply().data
```

Selecting another option switches the group. Repeating the selection
keeps it on. To clear a group, pass the `Off` name from one widget.
Groups with NoToggleToOff refuse that request. A single session can
combine radio buttons, text and checkboxes.

For a combo box or list, pass an option from the field's own `options`.
This example picks the entry with export code `"b"` in the combo box
`colour` and two entries in the multi-select list `palette`.

```python
with pdfacts.open(data) as document:
    form = pdfacts.fields(document)
    if isinstance(form, pdfacts.Unknown):
        raise ValueError(form.detail)
    (colour,) = (f for f in form if f.name == "colour")
    (palette,) = (f for f in form if f.name == "palette")
    if not isinstance(colour.options, tuple) or not isinstance(palette.options, tuple):
        raise ValueError("Missing or unreadable options")
    (blue,) = (o for o in colour.options if o.export == "b")
    picks = (palette.options[0], palette.options[2])

session = pdfacts.EditSession(data)
session.add(pdfacts.Fill(colour.ref, blue))
session.add(pdfacts.Fill(palette.ref, picks))
filled = session.apply().data
```

The saved value contains export codes. The form shows the corresponding
labels and highlights the selected list rows. Pass `()` to clear either
kind of field. A cleared list still shows its options. For Chinese labels
use a font that covers them, for example
`pdfacts.Fill(palette.ref, picks, font=ttf_bytes, subset=True)`.
Editable combo boxes, ambiguous options and selections that cannot all
be shown together fail the session.

The session verifies the new file before returning it. Read `fields()`
again on `filled` before replacing or clearing a value, since a full
rewrite can change the object numbers. A reference carries no file
identity. A reference from another file could select the wrong field.

`FillFailedError` explains an unsupported or unverifiable change, including
mixing `Fill` with `Rewrite` or `Decrypt`. No partial result is returned.
See [Filling checkboxes](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md#filling-checkboxes),
[Filling text](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md#filling-text),
[Choosing a font](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md#choosing-a-font),
[Subsetting a font](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md#subsetting-a-font),
[Filling multiline text](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md#filling-multiline-text),
[Filling radio buttons](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md#filling-radio-buttons)
and [Filling combo boxes and lists](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md#filling-combo-boxes-and-lists)
for the accepted forms. `Page.render()` omits widgets by default. Pass
`widgets=True` to preview them.

### Flattening forms

Keep the original. Save any fills before flattening and write
`result.data` to a separate file. Choose the mode for the copy you
intend to share.

| Mode | When to use it |
| --- | --- |
| Default or `strict` | Require saved artwork for every painted widget. Verified empty text fields can still be omitted. |
| `compatible` | Allow a replacement frame for a supported unchecked box with missing artwork. Inspect each generated frame. |
| `static` | Keep the opening appearance and accept the reported loss of form behaviour and metadata. Check the receipt, display and print preview. |

The [fixed-corpus report](https://github.com/leoomo/pdfacts/blob/main/docs/capabilities.md#form-copy-coverage-on-the-fixed-corpus)
shows which modes succeeded and how the copies compared on screen and
in print. Choose a mode explicitly before retrying a refused form.
A `FlattenFailedError` leaves you with the original and no partial copy.
Its detail describes the first failed check.

In a static refusal, an input field index starts at zero in
`pdfacts.fields(document)` order. A signature field can be empty.
Its presence alone does not establish that the document was signed.
Page and annotation indices also start at zero. Annotation indices
include links. An overlap message identifies both positions and says
when the check included clearance for a generated outline.
A navigation refusal can identify an embedded file or web capture
index key. The key alone does not establish that an attachment exists
or that its contents are valid. A rejected link address is identified
by its page and annotation in the input or the reopened copy. Removing
widgets can change the annotation index. The address stays private.
Correct the source in its authoring application if possible. Keep the
interactive version when users need its calculations or validation.

In this example the form has a text field named `town`.

```python
with pdfacts.open(data) as document:
    form = pdfacts.fields(document)
    if isinstance(form, pdfacts.Unknown):
        raise ValueError(form.detail)
    (town,) = (f for f in form if f.name == "town")

saved = pdfacts.EditSession(data).add(pdfacts.Fill(town.ref, "München")).apply().data
flat = pdfacts.EditSession(saved).add(pdfacts.FlattenForms()).apply().data
with pdfacts.open(flat) as document:
    assert pdfacts.fields(document) == ()
    assert all(pdfacts.widgets(document, i) == () for i in range(document.page_count))
    preview = document.pages[0].render(scale=2)
```

`FlattenForms()` paints the saved normal appearances as vector objects
and removes the fields and widgets from the copy. Every widget must
be visible and printable. A hidden widget, an unsigned signature
field or a missing appearance can block the whole operation.
`FlattenFailedError` explains a refusal.
See [Flattening forms](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md#flattening-forms)
for the supported subset. The copy may still contain links, other
annotations and private data. Flattening provides no redaction, protection
against edits or PDF/A guarantee.

The same example works for [supported tagged forms](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md#flattening-tagged-forms).
For example, a visitor field between a heading and a link keeps its
place in the reading order. Its existing Form tag points to the painted
page content in the copy. A widget without a matching structure entry
in a tagged file blocks the operation. No accessible text is generated
and PDF/UA conformance is not assessed.

An untagged form may also have an unused notes field. If its value
and default are empty and all its widgets lack artwork and decoration,
the same example can leave the underlying page visible there. See
[Flattening blank text fields](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md#flattening-blank-text-fields)
for the exact checks. A damaged appearance or a checkbox missing its
`Off` stream blocks strict flattening. Even an unchecked box can show
an outline.

If you accept a newly drawn outline for a missing normal `Off` state,
choose [compatible flattening](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md#compatible-flattening)
explicitly. For example, on a saved form in `data` with an unchecked box:

```python
operation = pdfacts.FlattenForms(mode="compatible")
result = pdfacts.EditSession(data).add(operation).apply()
for ref in result.generated_appearances:
    print(ref.page_index, ref.annotation_index)
with pdfacts.open(result.data) as copy:
    preview = copy.pages[0].render(scale=2)
```

The printed positions identify widgets in the input. Check the preview
before sharing. The default generated frame is grey with a transparent
centre. A supported explicit border or background takes precedence.
The result can look different from a viewer's outline. Pressed and
rollover drawings never supply the missing state. Other restrictions
still apply to the entire form. Omit the mode or use `mode="strict"`
to require saved artwork.

On a tagged form, compatible and static modes can also keep a
[structure-only strikeout](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md#structure-only-strikeout)
and its closed popup. They stay outside the page annotation lists. The
copy retains their metadata and drawing even though you cannot see them
in a page preview. Flattening does not sanitize a file.

For a [static copy](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md#static-field-and-page-plans)
of a supported form, you can explicitly discard text-field
keystroke, format and validation actions, blank widget focus scripts,
verified visibility or reset
clicks and a supported document script. Inspect the receipt and
preview the copy before sharing it. Here `data` still holds the
interactive original.

```python
operation = pdfacts.FlattenForms(mode="static")
result = pdfacts.EditSession(data).add(operation).apply()
loss = result.static_loss
assert loss is not None
print(loss.fields, loss.widgets, loss.blank_widgets, loss.alternate_names, loss.unlinked_widgets)
if loss.discarded_field_declarations:
    print("Unused field records removed", loss.discarded_field_declarations)
    print("Unused field labels lost", loss.discarded_field_alternate_names)
for label, count in (
    ("Document scripts removed", loss.discarded_document_scripts),
    ("Decorations without a reading position", loss.unowned_artifacts),
    ("Text marked as an artifact, readers may skip it", loss.logical_artifacts),
    ("Readers may skip paragraphs outside the reading order", loss.detached_layout_paragraphs),
    ("Empty text positions preserved", loss.isolated_text_slots),
    ("Empty form extensions removed", loss.discarded_empty_extensions),
    ("Unused widget lists removed", loss.discarded_widget_lists),
    ("Widget modification dates lost", loss.discarded_widget_dates),
    ("Hidden strikeouts retained, check contents and author", loss.retained_strikeouts),
    ("Attachments retained, review before sharing", loss.retained_embedded_files),
    ("Independent index entries removed", loss.discarded_parent_entries),
    ("Empty title records removed", loss.discarded_structure_titles),
    ("Unlisted links and annotation contents removed", loss.discarded_unlisted_links),
    ("Links retained", loss.retained_links),
    ("Click actions removed, address text may remain", loss.discarded_link_actions),
    ("Bookmarks retained", loss.retained_bookmarks),
    ("Obsolete bookmarks removed", loss.discarded_bookmarks),
):
    if count:
        print(label, count)
if loss.discarded_document_scripts:
    print("Check the saved view against the intended result. Scripts did not run.")
for widget in loss.overprint_widgets:
    print("Check overprint separations", widget.page_index, widget.annotation_index)
for widget in loss.overlapping_markers:
    print("Overlapping marker kept", widget.page_index, widget.annotation_index)
for widget in loss.normalized_spaces:
    print(
        "Single-space drawing kept, editing defaults lost",
        widget.page_index,
        widget.annotation_index,
    )
for marker in loss.normalized_markers:
    print("marker", marker.page_index, marker.annotation_index)
for widget in loss.screen_only_widgets:
    print("Screen only", widget.page_index, widget.annotation_index)
if loss.screen_only_widgets:
    print("Check that the printer respects layer settings.")
for widget in result.generated_appearances:
    print("New checkbox outline", widget.page_index, widget.annotation_index)
for widget in loss.cmyk_hairlines:
    print("Check width and separations", widget.page_index, widget.annotation_index)
for binding in loss.field_actions:
    print(binding.field.object_number, binding.field.generation, binding.event, binding.kind)
for action in result.removed_actions:
    ref = action.widget
    print(ref.page_index, ref.annotation_index, action.event, action.kind)
    if action.kind == "ResetForm":
        print("Fields excluded from reset", action.reset_exclusions)
    elif action.kind == "Hide":
        print("Hide instructions", action.hide_count, "show instructions", action.show_count)
with pdfacts.open(result.data) as copy:
    preview = copy.pages[0].render(scale=2)
```

From a development checkout you can [create a verified static copy or
check an existing one](https://github.com/leoomo/pdfacts/blob/main/bench/README.md#review-one-static-copy).
The command compares display and print at four scales. With `--create` it
writes a new file only after verification and never replaces an existing file.
Add `--json` to either command for structured counts and warnings on success
or a fixed reason on failure.
For common refusals, the command explains the first obstacle without
printing document contents. Keep signed originals for verification.
A successful write alone does not establish visual agreement.

The counts cover terminal fields, widgets, verified blanks, alternate
names and widgets without logical links on tagged pages. A
`normalized_markers` entry identifies an empty text marker that gained
a Form subtype. It keeps its placement, resources and stream bytes.
The blank count includes only widgets omitted for lack of artwork.

`overprint_widgets` lists input checkboxes with a verified saved
overprinting outline, including matching drawings outside page groups.
The copy keeps the original colour profile and local graphics states.
Check separations before sending the copy to press. Previews can miss
a change to an overprint flag. An empty tuple says nothing about other
uses of overprint in the document.

`overlapping_markers` lists each intersecting text widget whose saved
drawing was verified to paint nothing. The copy keeps each drawing.
`normalized_spaces` lists widgets whose saved drawing shows a single
space matching the field value. The copy adds the missing Form subtype,
keeps the original font and drawing bytes and drops editing defaults.
A space counts as content even when it leaves no visible ink.

For example, one field can have two verified empty boxes on different
pages. If one has an empty saved drawing, static mode can retain that
drawing and omit the other box. The receipt counts one field, two
widgets and one blank. A lost modification date on the saved box
increments `discarded_widget_dates`. An unused copy of a page's widget
list contributes to `discarded_widget_lists` without increasing the
widget count.

A file can also contain old field descriptions that point to live
blank text boxes. Static mode can drop a description when nothing
references it, the styles agree and it has no value or action.
The two extra counts report these records and their lost labels
separately. The live field count and its labels exclude the old records.
No name or value from them supplies content for the copy.

On supported DeviceRGB transparency pages, static mode keeps the
saved artwork of verified text and combo boxes. A label made of spaces
can still have a visible white background. The copy keeps that paint,
the clip and the embedded font together. Check small lettering in
the intended viewer or printer. Glyph edges can render differently
when a form becomes page content.

Static mode can draw a gray hairline along the boundary of a plain,
printable checkbox explicitly set to `Off` when its normal Off artwork
is missing. Check every position in `generated_appearances` even when
the copy also reports removed actions. The interior stays transparent.
The line thickness depends on the display or printer. Use strict
flattening if every painted checkbox must have saved artwork.
On DeviceCMYK transparency pages, `cmyk_hairlines` lists the affected
positions. The original spot colours stay in the copy. Proof line widths
and colour separations on the intended printer before distribution.

For a text widget with saved artwork and no annotation flags, static
mode can keep the artwork visible on screen in a vector layer set to
stay off in print. This requires a supported PDF version from 1.5
onward and no existing layers. On a supported transparency group page,
only a verified empty text marker qualifies for this layer.
Check `screen_only_widgets` and preview the print job. Readers that
ignore layer print settings may print the artwork.

`isolated_text_slots` counts existing empty positions in the structure
index. They remain outside the reading order. The copy preserves this
defect and supplies no missing text.
`unowned_artifacts` counts numbered page decorations whose corresponding
index positions are empty. The drawing stays visible and the index stays
empty. This preserves a tagging defect without adding to the reading order.

`logical_artifacts` counts text sequences that the page marks as artifacts
even though the reading order includes them. The copy preserves both
declarations. **Readers may skip that text.** Check the reading order
with the intended reader before distributing the copy.

`detached_layout_paragraphs` counts paragraphs with verified layout
attributes that remain outside the logical reading order. The count
includes paragraphs identified by a verified one-step role mapping.
Assistive readers may skip them even when the words look right on the page.
Check the copy with the intended reader before sharing. A zero count
does not establish that every paragraph is accessible.

`discarded_parent_entries` counts independent index entries outside all
pages and the reading order. An entry can contain several empty title
records or one unlisted link. Check `discarded_structure_titles` and
`discarded_unlisted_links` for their separate counts. Keep the original
for these titles, link annotation contents and actions.

`retained_strikeouts` counts a hidden strikeout and its closed popup as
one pair. The copy keeps the original drawing and may contain review
text and author information. Check this count before sharing the file,
even when the page preview shows no annotation.
`discarded_empty_extensions` counts empty private dictionaries removed
with the form. It defaults to zero. A private entry may have meaning to
the application that created it, even when empty. The final two loops
report triggers on separate fields and on widgets. All references
identify objects in the input.

`A` identifies a removed primary click. The copy keeps the opening
view. For `Hide`, each `True` in `action.hide` means hide and each `False` means
show, in instruction order. The counts tell you how many instructions
were lost. No target is looked up or reported. Check that the opening
view alone contains everything you want to share.

For `ResetForm`, `reset_exclusions` counts the fields the click would
leave alone. Several clicks can exclude the same field. The copy keeps
the saved artwork without resetting anything. `discarded_document_scripts`
counts document scripts removed. A reader that runs scripts when opening
the original may display different content. No field name, script text
or script name appears in these receipts.

`K` means keystroke, `F` means format and `V` means validation.
`Fo` means a blank text widget lost its focus script. The saved view
cannot show changes that would happen only after selecting that widget.
No script runs. A validation entry means the copy lost that check.
It tells you nothing about whether the original value would pass.
The painted text may differ from the stored value or the display
after a viewer runs a formatter.

The same example works with [verified blank text fields](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md#blank-text-in-static-copies)
on supported packed forms. If a plain text widget has no artwork,
no decoration and no text or default to paint, the page beneath stays
visible. Its removed actions still appear in the receipt. An ambiguous
checkbox state or an unverified text field stops the entire operation.

**Static copies lose tooltips and field accessibility labels.** Alternate
names (`/TU`) contribute only a count. Keep the interactive original
for field values, defaults, choices, labels and behaviour. On supported
tagged pages, the copy keeps the page's reading order. Widget artwork
without a logical link stays outside that order. A verified local
opening view can remain. Review the copy for accessibility and appearance.
A static copy offers no redaction or sanitization.

**Recipients can still access attachments.** Check
`loss.retained_embedded_files` before distribution. Static mode can
preserve one independently indexed attachment, including its original
name and metadata. The copy check verifies the stored bytes and their
ownership. It never opens the attachment or assesses its safety.
Review it separately before sharing.

For a form saved several times, static mode checks supported
cross-reference streams against the current object table. It uses
the latest saved artwork and reports the current form actions it
removes. The copy has no revision history. Keep the original.

**Web links can still be clicked in a static copy.** No link is
followed while making it. Supported HTTP and HTTPS links can include
UTF-8 Latin letters in the domain. The copy keeps the original bytes.
Different viewers may display the same domain differently.
Check `loss.retained_links` for the number
of remaining link annotations and `loss.retained_bookmarks` for the
number of live bookmarks. A link can stay on the page even when its
stored address has no scheme and the copy removes its click action.
`loss.discarded_link_actions` counts these links. Page or annotation
text may still reveal the address. The counts do not disclose targets.
`loss.discarded_bookmarks` counts obsolete entries that the input
outline tree no longer reaches. On fully linked forms the artwork
takes the widget's place in the reading order. An existing figure
outside the reading order stays outside it.

The preview above covers the first page. Compare the filled text,
selections and checkbox states on every page with the saved original
in a viewer that shows form widgets with actions disabled.
`Page.render()` alone omits the original widgets. If the drawing and
stored value disagree, resolve the discrepancy in the source before
sharing the copy. To save the copy without overwriting an existing
file, use Python's `open(path, "xb")` and write `result.data`.

### Document information

```python
with pdfacts.open(data) as document:
    info = pdfacts.document_info(document)
    print(info.title if isinstance(info, pdfacts.DocumentInfo) else info)
```

### Comparing XMP and document information

```python
with pdfacts.open(data) as document:
    packet = pdfacts.xmp_metadata(document, max_bytes=1_000_000)
    for pair in pdfacts.compare_metadata(pdfacts.document_info(document), packet):
        if pair.equal is False:
            print(pair.field)
```

### Link targets

```python
with pdfacts.open(data) as document:
    links = pdfacts.links(document, 0)
    if isinstance(links, pdfacts.Unknown):
        print(links.reason)
    else:
        for link in links:
            print(link.rect)
```

### Bookmarks

```python
with pdfacts.open(data) as document:
    print(pdfacts.outline(document))
```

### Page labels

```python
with pdfacts.open(data) as document:
    print(pdfacts.page_labels(document))
```

## Writing on a page

A printed form can have a label without a form field. To put a check
beside the word "all" on page 0, use its right edge in user space.
This example assumes one such label and room for the check.

```python
with pdfacts.open(data) as document:
    words = pdfacts.words(document, 0, rules=pdfacts.TextRules.V3)
    if isinstance(words, pdfacts.Unknown):
        raise ValueError(words.detail)
    (label,) = (word for word in words if word.text == "all")

x = label.box.x1 + 4
box = pdfacts.Rect(x, label.box.y0, x + 10, label.box.y0 + 10)
check = pdfacts.PlaceMark(0, box, pdfacts.MarkKind.CHECK)
marked = pdfacts.EditSession(data).add(check).apply().data
```

To write a value instead, use the baseline origin in user space.
This example starts again from the original bytes.

```python
with pdfacts.open(data) as document:
    words = pdfacts.words(document, 0, rules=pdfacts.TextRules.V3)
    if isinstance(words, pdfacts.Unknown):
        raise ValueError(words.detail)
    (label,) = (word for word in words if word.text == "all")

at = pdfacts.Point(label.box.x1 + 4, label.box.y0)
value = pdfacts.PlaceText(0, at, "Ada", font="Helvetica", size=10)
written = pdfacts.EditSession(data).add(value).apply().data
```

To add a stamp, pass PNG or JPEG bytes to
`pdfacts.PlaceImage(0, box, image_bytes)`. Choose the box proportions
yourself. The image stretches to fill it.

Text runs along the user-space x axis. Text, marks and images turn with
the page. A viewer can draw annotations, including widgets, over them.
Use all three together in drawing order, separately from form edits.
A placement that cannot be verified raises `OverlayFailedError` and
returns no copy. For characters outside WinAnsi, install `pdfacts[fonts]`
and supply the bytes of a supported TrueType font you may embed.

## Two engines, one answer

| Engine | Binding | Used for |
| --- | --- | --- |
| PDFium | pypdfium2 | what needs interpretation: text positions of `TextRules.V1` (M4a), paths, rendering |
| QPDF | pikepdf | file structure: objects, dictionaries, streams, rewrite, decryption; the tokens of content streams, which pdfacts interprets for the colour state that confirms a pattern colour and for the text of `TextRules.V2` (M4b) and `TextRules.V3` (M5b), which uses the same glyphs as V2 apart from the line-dependent `hyphen` flag |

Where both engines can answer, the checks listed under "Object identity"
in [conventions](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md)
compare them at run time: for example the number of annotations on a
page, the widgets, the geometry of a page. Where the engines disagree, the
facts that depend on it are `Unknown` with the reason `engines-disagree` —
the disagreement itself is information, and it is never resolved by
trusting one side quietly. Other checks of that list look at what one
engine read and give other reasons, such as `invalid-in-file`. The
conventions say, for each fact, where it comes from.

## Nothing is made up

Every value pdfacts returns is one of three answers:

1. **A value, read from the file.** With its geometry, in a stated space.
2. **`Unknown`, with a reason.** `invalid-in-file` where the file holds
   what the PDF specification does not allow; `unreadable` where the
   engines cannot read it; `engines-disagree` where they differ;
   `not-read` where pdfacts does not read that kind of value yet.
3. **An error.** For a file that cannot be opened, a value that cannot be
   used, a limit that was set and reached.

Never a default of pdfacts' own that looks like a real value, never an empty
result in place of a failure, never mock or placeholder data. Some facts are
the effective value an engine used, which it may have put in without a
warning (#276). The `detail` of an
`Unknown` is written for people, not to be parsed; its `reason` is a
stable enum value.

## Limits

No limit is set by default. A service that takes files from strangers sets them:

```python
limits = pdfacts.Limits(
    max_bytes=20 * 2**20,
    max_pages=500,
    max_objects=100_000,
    max_items_per_page=50_000,
    max_forms_per_page=5_000,
    deadline_seconds=180,
    # Illustrative service choices, separate from the six measured settings.
    max_render_pixels=8_000_000,
    max_content_bytes_per_page=16 * 2**20,
)
with pdfacts.open(data, limits=limits) as document:
    for page in document.pages:
        print(page.index)
```

The first six settings come from the historical corpus measurement in
[Limits](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md#limits).
Choose the last two for your workload. With `max_content_bytes_per_page`
set, `open()` raises `LimitUncheckedError` if QPDF's values are unknown
for the whole document. With that limit set, accessing a page checks
decoded content before PDFium loads it. The count includes page streams and visited
forms, patterns, soft masks, Type 3 procedures and normal appearances.
Calling `page.render()` also checks the pixels for the requested region and
scale. A known excess raises `LimitExceededError`. A count that cannot be
established, for example with damaged Flate content, raises
`LimitUncheckedError` when the corresponding limit is set.

For `widgets()`, `max_items_per_page` counts entries in `/Annots`. With
`n` coincident visible widgets their `covered_by` tuples can hold
`n * (n - 1) / 2` positions in total. There is no separate pair limit.

Decoded content limits leave out images, font programs and object streams
decoded at open. ASCII filters can decode whole streams, and parsed arrays
can use much more memory than their input. Deadlines are cooperative and
cannot stop a running engine call. Read untrusted files in a separate
low-privilege process, enforce time and memory limits from outside it
and discard partial results if it is stopped
([SECURITY.md](https://github.com/leoomo/pdfacts/blob/main/SECURITY.md)).

## Compared across platforms

Every change is checked on macOS arm64, Linux arm64 and Linux x86_64
(`tools/checks.py --all`; there is no hosted continuous integration — the
checks run on every change, and a pull request quotes its run). Beyond the
suite, the repository keeps *gates*: corpus runs over 104 real documents
that digest named facts — geometry, the glyphs of `TextRules.V1` and `V2`, the
words and lines of all three rule sets, annotations, inspection, decryption,
recovery — and compare the digests across the three platforms, with the
results of the per-file receipts summed up in
[docs/capabilities.md](https://github.com/leoomo/pdfacts/blob/main/docs/capabilities.md). Identical means identical:
same counts, same digests, file by file. In the
[0.4.0 preflight](https://github.com/leoomo/pdfacts/blob/main/docs/capabilities.md#release-040-preflight)
all 104 agreed on these measures and on paths and widgets.

Results can differ on other files. If a page demonstrably uses an embedded
TrueType program under a contradictory font subtype, from version 0.4.0 on
pdfacts returns `Unknown` for its V1 text and refuses to render it. A damaged JPEG
can still render differently across processors. See the
[platform findings](https://github.com/leoomo/pdfacts/blob/main/docs/capabilities.md#across-platforms).

## Supported platforms

pdfacts installs on Python 3.13 or newer; the checks of every change run
on Python 3.13.18. The wheels of the pinned dependencies need macOS 15 or
newer, or glibc 2.28 or newer; the checks run on newer systems, not
on the oldest of these. pdfacts supports the platforms the checks of every
change cover:

| Platform | Support |
| --- | --- |
| macOS arm64 | supported; checked natively on the development machine |
| Linux x86_64 and arm64, glibc | supported; checked in containers, x86_64 emulated on an arm64 machine, on no real x86_64 hardware |
| Windows; Linux with musl | not supported: wheels of both engines exist, but nothing has been run on them |

## Interface

The interface is what the package `pdfacts` exports, the names in
`pdfacts.__all__`; the modules beneath it are not. Facts are frozen
dataclasses whose collections are tuples. They are carried between processes
by `pickle`, from and to the same version of pdfacts. A version
ending in `.devN` is that of a build from the repository between two releases,
and two such builds are the same version only where they come from the same
commit; `dataclasses.asdict()`
and JSON are no transport for them: JSON refuses the bytes a name holds, and
`asdict()` turns an `Unknown` into a plain mapping of its reason and detail.
The text of an `Unknown`'s detail, of a warning and of an error's message is
written for people, not to be parsed.

## Versioning

From version 1.0.0 on, a change that breaks callers needs a new major
version. Before 1.0 the interface changed in ways that broke callers; every
such change is recorded in [CHANGELOG.md](https://github.com/leoomo/pdfacts/blob/main/CHANGELOG.md). A minor version
may add names, fields, members of an enumeration and reasons of `Unknown`,
may correct a fact or change it with a newer engine, and may need a newer
Python or system; the changelog says where. [Architecture, rule 7](https://github.com/leoomo/pdfacts/blob/main/docs/architecture.md#7-structures-only-grow)
has the whole list.

What `import pdfacts` exports is the interface; nothing else is. Not covered
are, among others, the modules under `pdfacts`, `pdfacts.backends` among them,
which holds the engines and is internal; names that begin with an underscore,
except `__version__`; the texts of
messages, warnings and an `Unknown`'s detail; `repr()`; and the cause, context and
traceback of an error.

## Documentation

- [Architecture](https://github.com/leoomo/pdfacts/blob/main/docs/architecture.md): layers and the rules that keep new features additive
- [Reference](https://github.com/leoomo/pdfacts/blob/main/docs/reference.md): every exported name, its fields and its errors
- [Questions](https://github.com/leoomo/pdfacts/blob/main/docs/questions.md): what callers meet, most answers with code that runs
- [Comparison with other libraries](https://github.com/leoomo/pdfacts/blob/main/docs/comparison.md): measured facts on constructed cases and time and memory on the corpus files
- [Conventions](https://github.com/leoomo/pdfacts/blob/main/docs/conventions.md): coordinate spaces, boxes, identity, digests
- [Capabilities](https://github.com/leoomo/pdfacts/blob/main/docs/capabilities.md): what works, what does not, what is unknown — with the numbers
- [Provenance](https://github.com/leoomo/pdfacts/blob/main/docs/provenance.md): where knowledge came from and what may not be copied
- [Third-party components](https://github.com/leoomo/pdfacts/blob/main/THIRD_PARTY.md)
- [Changelog](https://github.com/leoomo/pdfacts/blob/main/CHANGELOG.md): every change to the interface or to a convention
- [Roadmap](https://github.com/leoomo/pdfacts/blob/main/ROADMAP.md): what is planned and how each step is accepted
- [Rules for coding agents](https://github.com/leoomo/pdfacts/blob/main/AGENTS.md)

## Development and checks

Dependencies are managed with [uv](https://docs.astral.sh/uv/) only:

```bash
uv sync
uv run pytest
uv run ruff check
uv run ruff format --check
uv run python tools/check_architecture.py
uv build
```

All of these, plus a test of the built wheel, on the three platforms, in
one run:

```bash
python3 tools/checks.py --all
```

A fresh clone passes the tests: the test suite builds its own PDFs and its
own corpora and needs nothing outside the repository. The corpora the gates
read (`bench/corpus/`) are not part of the repository; their files are never
committed. The 104 forms are listed in `bench/corpus/manifest.csv`, and the
gates place them from a read-only source of the project. The 67 files of
the general corpus are listed in `bench/corpus/general.csv` and fetched
from the public addresses it names
([capabilities](https://github.com/leoomo/pdfacts/blob/main/docs/capabilities.md#the-general-corpus-what-pdfacts-gives-beyond-official-german-forms)).

## Contributing

One issue, one branch, one pull request; the checks of every change; the
rules of [AGENTS.md](https://github.com/leoomo/pdfacts/blob/main/AGENTS.md). See
[CONTRIBUTING.md](https://github.com/leoomo/pdfacts/blob/main/CONTRIBUTING.md) for the short path.

## Security

Report security problems through GitHub's private vulnerability reporting,
not a public issue: [SECURITY.md](https://github.com/leoomo/pdfacts/blob/main/SECURITY.md).

## License

[MIT](https://github.com/leoomo/pdfacts/blob/main/LICENSE).
