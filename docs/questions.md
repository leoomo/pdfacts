# Questions

What callers of pdfacts meet, most of it with code that runs. The blocks continue the
quick start of the [README](../README.md#quick-start): `data` holds the bytes of a
file. A test runs every one of them.

## Which text rules do I use?

`TextRules.V3` for new code. It reads the codes the content shows, white space
included, and puts text of every direction into words and lines, where the place of a
glyph is known. `TextRules.V2` reads the same glyphs from the same codes, but makes
words and lines of the upright text alone; so `hyphen`, which looks at the rest of a
line, can differ on turned text. `TextRules.V1` reads PDFium's characters; it stays the
default so that the values of a caller who already uses it do not change.

```python
with pdfacts.open(data) as document:
    lines = pdfacts.lines(document, 0, rules=pdfacts.TextRules.V3)
    if not isinstance(lines, pdfacts.Unknown):
        for line in lines:
            print(line.text)
```

On the project's 104 forms, `lines()` with `V2` or `V3` takes two thirds of the
processor time of `V1` (0.66 and 0.67 of its sum; macOS arm64, 2026-12-24). `V2` and `V3` leave the
whole page unknown where they do not read one of its fonts; `V1` then still gives
what PDFium makes of it, unless it fails on that page too, for example where a form
lies deeper than PDFium reads forms.

## What do I do with `Unknown`?

It is an answer, not a failure of the call: this value cannot be told, and `reason`
says why. None is another answer: the file has no such value. An error means that
the call as a whole gives nothing. Test for `Unknown` before you use a value; it has
no truth value of its own that would stand for "absent".

```python
with pdfacts.open(data) as document:
    words = pdfacts.words(document, 0, rules=pdfacts.TextRules.V3)
    if isinstance(words, pdfacts.Unknown):
        print("the page is not known:", words.reason, words.detail)
    else:
        for word in words:
            if not isinstance(word.text, pdfacts.Unknown):
                print(word.text)
```

Decide by `reason`, which is part of the interface. `detail` is written for people.

## Why did the same question give a different answer on a second call?

On a damaged file, reading another page can reveal that QPDF misread an
object. A later call that relies on the same view of the file can then give
`Unknown` or fail a limit check. Reading `document.warnings` does not clear
that history. For independent questions, open the same bytes separately.

```python
with pdfacts.open(data) as document:
    text = pdfacts.glyphs(document, 1, rules=pdfacts.TextRules.V2)

with pdfacts.open(data) as document:
    annotations = pdfacts.annotations(document, 0)
    if isinstance(annotations, pdfacts.Unknown):
        print(annotations.reason)
    else:
        print(len(annotations))
```

Reopening isolates the second call from the first. It cannot repair the file.
See [Reading order within a document](conventions.md#limits).

## Why does a coordinate not match another library?

pdfacts gives user space, the coordinates written in the file: the origin is at the
bottom left as a rule, y grows upwards, and neither the rotation of the page nor its
crop box is applied. Many libraries give the page as it is shown, with y growing
downwards from the top left. `geometry.to_display` applies the rotation and the box and
leaves y growing upwards; subtract from `height` to turn it. `user_unit` says how many 1/72 inch one unit is.

```python
with pdfacts.open(data) as document:
    geometry = document.pages[0].geometry
    corner = pdfacts.Point(geometry.visible_box.x0, geometry.visible_box.y0)
    shown = geometry.to_display.apply(corner)  # from the bottom left, y upwards
    print(shown.x, geometry.height - shown.y, geometry.user_unit)  # y downwards
```

## The file does not open

`DamagedFileError` means what it says: a reader that repairs the file on its own
gives facts of another file. `recover()` writes that other file, and you keep its
bytes; pages may have been lost. `PasswordRequiredError` asks for `password=`. A file
that opens without one can still be encrypted, with an owner's password; it is read
like any other, and `decrypt()` writes it without encryption.

```python
try:
    document = pdfacts.open(data)
except pdfacts.PasswordRequiredError:
    print("a password is needed")
except pdfacts.DamagedFileError as error:
    print("damaged:", error.detail)
else:
    with document:
        print(document.page_count, pdfacts.inspect(document).encryption)
```

## How do I read files from strangers?

In a process of their own, with limits, a time and a memory: a crafted file can crash
an engine, and no `except` catches that.
[`examples/read_untrusted.py`](../examples/read_untrusted.py) does it with the standard
library alone, but for the memory on macOS, which has to be limited from outside.
[SECURITY.md](../SECURITY.md) says what remains.

## Threads or processes?

Threads may share a document, but one engine call runs at a time in a process, so
threads do not run the engines' work in parallel. To use several processors, send the bytes to several processes and open them
there; a document cannot be sent, its facts can. Use the start method `spawn` or
`forkserver` ("Process-wide constraints" in [architecture.md](architecture.md)).

## The page has no words, though I see text

Look at the glyphs first. Where there are none, the page may show a picture of text,
as a scan does, or draw its letters as paths; pdfacts does no OCR. Where there are
some, the text may be turned as the page is shown, which `V1` and `V2` leave out of
words and lines: use `TextRules.V3`. It may also be white space alone, or glyphs whose
place is unknown, which are in no word. A scan with a text layer often has glyphs that
paint nothing, of render mode 3.

```python
with pdfacts.open(data) as document:
    glyphs = pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V3)
    images = pdfacts.images(document, 0)
    if isinstance(glyphs, pdfacts.Unknown):
        print("the text is not known:", glyphs.reason, glyphs.detail)
    elif glyphs:
        hidden = sum(glyph.render_mode == 3 for glyph in glyphs)
        print(hidden, "of", len(glyphs), "in render mode 3")
    elif isinstance(images, pdfacts.Unknown):
        print("no text, the images are not known:", images.reason, images.detail)
    else:
        print("no text,", len(images), "images")
```

## What does pdfacts not do?

It gives facts and draws no conclusions from them: no tables, no reading order beyond
the order of the content, no paragraphs, no guess which label belongs to which field.
It does no OCR and does not judge whether a signature is valid. It writes only what
`recover()`, `decrypt()` and the operations of an `EditSession` write; it can
[fill supported AcroForms](../README.md#filling-forms) with checkbox,
radio, plain text, combo box and list box values. A separate session can
[flatten a supported form](../README.md#flattening-forms) into page content.
The default mode requires saved appearances. Review the reported losses
before sharing a static copy. [capabilities.md](capabilities.md) lists what works and how it was tested, and
[ROADMAP.md](../ROADMAP.md) what is planned.
