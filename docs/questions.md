# Questions

What callers of pdfacts meet, each with code that runs. The blocks continue the
quick start of the [README](../README.md#quick-start): `data` holds the bytes of a
file. A test runs every one of them.

## Which text rules do I use?

`TextRules.V3` for new code. It reads the codes the content shows, white space
included, and puts text of every direction into words and lines. `TextRules.V2` has
the same glyphs, and words and lines of the upright text alone. `TextRules.V1` reads
PDFium's characters; it stays the default so that the values of a caller who already
uses it do not change, and it is the slowest of the three.

```python
with pdfacts.open(data) as document:
    for line in pdfacts.lines(document, 0, rules=pdfacts.TextRules.V3):
        print(line.text)
```

On the project's 104 forms, `lines()` with `V2` took two thirds of the processor
time of `V1` (0.68 of its sum; macOS arm64, 2026-12-24). `V2` and `V3` leave the
whole page unknown where they do not read one of its fonts; `V1` then still gives
what PDFium makes of it.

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

## Why does a coordinate not match another library?

pdfacts gives user space, the coordinates written in the file: the origin is at the
bottom left as a rule, y grows upwards, and neither the rotation of the page nor its
crop box is applied. Many libraries give the page as it is shown, with y growing
downwards from the top left. `geometry` has the matrix from the one to the other;
`user_unit` says how many 1/72 inch one unit is.

```python
with pdfacts.open(data) as document:
    geometry = document.pages[0].geometry
    corner = pdfacts.Point(geometry.visible_box.x0, geometry.visible_box.y0)
    shown = geometry.to_display.apply(corner)  # origin at the bottom left, as shown
    print(shown.x, geometry.height - shown.y, geometry.user_unit)  # from the top left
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
[`examples/read_untrusted.py`](../examples/read_untrusted.py) does it in the standard
library alone, and [SECURITY.md](../SECURITY.md) says what remains.

## Threads or processes?

Threads may share a document, and are no faster: one engine call runs at a time in a
process. To use several processors, send the bytes to several processes and open them
there; a document cannot be sent, its facts can. Use the start method `spawn` or
`forkserver` ("Process-wide constraints" in [architecture.md](architecture.md)).

## The page has no words, though I see text

Look at the glyphs first. Where there are some, the text is turned as the page is
shown, and `V1` and `V2` leave it out of words and lines: use `TextRules.V3`. Where
there are none, the page shows a picture of text, as a scan does. pdfacts does no
OCR. Such a page has images and no glyphs; a scan with a text layer has glyphs that paint
nothing, of render mode 3.

```python
with pdfacts.open(data) as document:
    glyphs = pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2)
    images = pdfacts.images(document, 0)
    if glyphs == () and images:
        print("a picture alone")
    elif not isinstance(glyphs, pdfacts.Unknown):
        print(sum(glyph.render_mode == 3 for glyph in glyphs), "of", len(glyphs), "invisible")
```

## What does pdfacts not do?

It gives facts and draws no conclusions from them: no tables, no reading order beyond
the order of the content, no paragraphs, no guess which label belongs to which field.
It does no OCR and does not judge whether a signature is valid. It writes only what
`recover()`, `decrypt()` and the operations of an `EditSession` write; it fills no
form. [capabilities.md](capabilities.md) lists what works and how it was tested, and
[ROADMAP.md](../ROADMAP.md) what is planned.
