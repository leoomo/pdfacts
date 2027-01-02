# Reference

Written by `tools/reference.py` from the docstrings, which `help()` shows as well;
edit those and not this file. What the values mean across names, their spaces,
limits and reasons, is in [conventions.md](conventions.md). The fields after `_: KW_ONLY` are
given by name.

- [Open a file](#open-a-file)
- [A page](#a-page)
- [Values and what is unknown](#values-and-what-is-unknown)
- [Text](#text)
- [Forms](#forms)
- [Metadata](#metadata)
- [Navigation](#navigation)
- [Annotations](#annotations)
- [Paths and images](#paths-and-images)
- [Inspection](#inspection)
- [New files: recovery, decryption, the edit session](#new-files-recovery-decryption-the-edit-session)
- [Limits](#limits)
- [Errors](#errors)
- [Geometry](#geometry)
- [Versions, capabilities, configuration](#versions-capabilities-configuration)

## Open a file

### open

```python
open(
    data: bytes,
    *,
    password: str | None = None,
    limits: Limits | None = None,
) -> Document
```

Open a PDF file from its bytes.

The caller keeps the bytes: the facts describe exactly them, and their
hash identifies them. A path would hide which bytes were read.

Raises EmptyInputError, NotPdfError or DamagedFileError for input that is
not a readable PDF, PasswordRequiredError when a password is needed or
wrong, LimitExceededError when a limit is exceeded, LimitUncheckedError
when max_objects is set and the object count is unknown or
max_forms_per_page or max_content_bytes_per_page is set and QPDF cannot
count, and EngineError when an engine fails otherwise. MemoryError passes
unchanged.

### Document

```python
class Document
```

An open PDF document; open() makes one.

Closing it releases the engines' handles. Afterwards every member except
close() and closed raises ClosedError.

#### Document.page_count

```python
Document.page_count -> int
```

The number of pages, as PDFium counts them.

#### Document.pages

```python
Document.pages -> Pages
```

The pages, each read when it is first asked for.

#### Document.trailer_size

```python
Document.trailer_size -> int | Unknown
```

The /Size of the trailer, as QPDF reads it.

#### Document.warnings

```python
Document.warnings -> tuple[str, ...]
```

Why values from QPDF are unknown, where they are, and what QPDF reported.

#### Document.closed

```python
Document.closed -> bool
```

Whether close() was called; it can be asked of a closed document.

#### Document.close

```python
Document.close() -> None
```

Release the document. A further call does nothing but finish this one.

### Pages

```python
class Pages
```

The pages of a Document: len(), an index from 0, iteration.

No slices and no negative index. A page is read when it is first asked
for, and the deadline is checked before. Iteration raises where reading a
page raises, at a damaged page too (DamagedFileError), and stops there;
the pages after it are read by their index.

## A page

### Page

```python
class Page
```

One page of a Document: its geometry and its reference.

Both were read when the page was first asked for. They are plain data and
stay usable after the document is closed; the Page is not: afterwards
every member raises ClosedError.

#### Page.index

```python
Page.index -> int
```

The page's place in the document, from 0.

#### Page.geometry

```python
Page.geometry -> PageGeometry
```

The visible box, the rotation and the transforms to display space.

#### Page.ref

```python
Page.ref -> PageRef
```

The page's index and its object in the file.

#### Page.render

```python
Page.render(
    scale: float = 1.0,
    *,
    region: Rect | None = None,
    pixel_format: PixelFormat | str = PixelFormat.GREY,
    widgets: bool = False,
) -> Bitmap
```

The page, or a region of it, as raw bytes.

`scale` is pixels per user space unit, finite and greater than 0.
`region` is in user space, like glyph boxes, path coordinates and
widget rectangles;
None is the whole visible page. The region is cut to the page; one
without area on the page raises ValueError, and nothing is rendered for
it. So does one of which no pixel is left once the engine has rounded
the page and the cut to whole pixels, so that a region narrower than a
pixel may give one or raise; and a scale at which the page is more
pixels than the engine addresses.

Raises EngineError when page text is confirmed to use an embedded
TrueType program under a contradictory font subtype, even for a
region (docs/conventions.md, "Glyphs, words and lines").

With widgets=True, draw the form fields for display on top of the page.
A non-boolean widgets argument raises TypeError.

Each call checks deadline_seconds after acquiring the engine lock,
even if the page was rendered before. The deadline does not interrupt
a render in progress. If the deadline has passed or the region at
this scale exceeds max_render_pixels, the call raises
LimitExceededError before rendering. The document withholds pages
refused by max_forms_per_page or max_content_bytes_per_page
(docs/conventions.md, "Limits"). The caller is responsible for
other memory limits.

### PageGeometry

```python
class PageGeometry:
    _: KW_ONLY
    index: int
    visible_box: Rect
    rotation: int
    user_unit: float | Unknown
```

Where a page is visible, how it is turned, and the transforms to show it.

- `index`: The page's index, from 0.
- `visible_box`: The media box intersected with the crop box, in user
  space. With no `/MediaBox` on the page or inherited, PDFium takes
  612 by 792, US Letter, before cropping; where QPDF reads that page, it
  warns of the substitution in `Document.warnings`.
- `rotation`: Clockwise: 0, 90, 180 or 270.
- `user_unit`: The file's `/UserUnit`, the size of a user space unit in
  1/72 inch; 1.0 where the file does not state it. It does not scale
  display space.

#### PageGeometry.width

```python
PageGeometry.width -> float
```

The width of the page as displayed, its rotation applied.

#### PageGeometry.height

```python
PageGeometry.height -> float
```

The height of the page as displayed, its rotation applied.

#### PageGeometry.to_display

```python
PageGeometry.to_display -> Matrix
```

User space to display space.

Built from 0, 1 and -1 and the corners of the visible box, so that it
carries no rounding from trigonometry.

#### PageGeometry.to_user

```python
PageGeometry.to_user -> Matrix
```

Display space to user space.

### PageRef

```python
class PageRef:
    _: KW_ONLY
    page_index: int
    object_number: int | Unknown
    generation: int | Unknown
```

Which page: its index, and its object in the file when that is known.

- `page_index`: From 0.
- `object_number`, `generation`: The page's object, from 1, and its
  generation, from 0 to 65535.

### Bitmap

```python
class Bitmap:
    _: KW_ONLY
    width: int
    height: int
    row_length: int
    channels: int
    pixel_format: PixelFormat
    data: bytes
    scale: float
    display_region: Rect
    display_to_pixel: Matrix
```

The pixels of a page or a region of it.

Pixel coordinates: x is the column, y the row, both counted from the top
left corner. display_to_pixel maps display space onto them. The bytes are
a copy; the bitmap holds no memory of the engine.

- `width`, `height`: Columns and rows of pixels.
- `row_length`: Bytes per row; may be more than `width * channels`.
- `channels`: Bytes per pixel, 1 for GREY and 3 for RGB.
- `pixel_format`: What the bytes of a pixel are, a `PixelFormat`.
- `data`: `row_length * height` bytes; row 0 is the top.
- `scale`: Pixels per user space unit, as asked for.
- `display_region`: The rendered region in display space, cut to the page;
  render() takes its region in user space.
- `display_to_pixel`: The `Matrix` from display space to pixel
  coordinates.

### PixelFormat

```python
class PixelFormat(StrEnum):
    GREY = "grey"
    RGB = "rgb"
```

The pixels a page is rendered to.

- `GREY`: One byte per pixel.
- `RGB`: Three bytes per pixel: red, green, blue.

## Values and what is unknown

### Unknown

```python
class Unknown:
    reason: UnknownReason
    detail: str = ""
```

A value that could not be determined, and why.

It has no truth value: `if value:` raises TypeError. Test it with
`isinstance(value, pdfacts.Unknown)`. Two are equal where the reason and the
detail are.

- `reason`: An `UnknownReason`, for programs. It may be given as the
  member's value, `Unknown("unreadable")`, and is read as the member.
- `detail`: What happened, for people; not to be parsed, and empty where
  there is no more to say.

### UnknownReason

```python
class UnknownReason(StrEnum):
    ENGINES_DISAGREE = "engines-disagree"
    UNREADABLE = "unreadable"
    INVALID = "invalid-in-file"
    NOT_READ = "not-read"
```

Why a value is unknown.

- `ENGINES_DISAGREE`: The two engines describe the object differently.
- `UNREADABLE`: The value could not be read from the file.
- `INVALID`: The file contains a value that the PDF specification does not
  allow.
- `NOT_READ`: A kind of value pdfacts does not read; a later version may.

### Name

```python
class Name:
    raw: bytes
    text: str
    encoding: NameEncoding
```

A name as the file writes it: its bytes, and its text.

- `raw`: The bytes without the slash, `#xx` resolved.
- `text`: What `raw` decodes to, for people.
- `encoding`: The `NameEncoding` it was decoded with.

### NameEncoding

```python
class NameEncoding(StrEnum):
    UTF8 = "utf-8"
    LATIN1 = "latin-1"
```

How a name's bytes became its text.

- `UTF8`: The bytes are valid UTF-8.
- `LATIN1`: They are no valid UTF-8, and each byte is one character.

## Text

### glyphs

```python
glyphs(
    document: Document,
    page_index: int,
    *,
    rules: TextRules | str = TextRules.V1,
) -> tuple[Glyph, ...] | Unknown
```

The page's glyphs in content order, by the rule set `rules`; or why
they are unknown. V1 gives Unknown (unreadable) for confirmed use of
an embedded TrueType program under a contradictory font subtype.

Raises TypeError, ValueError for `rules`, the errors of `pages[i]`, and
LimitExceededError for deadline_seconds and max_items_per_page
(docs/conventions.md, "Errors").

### words

```python
words(
    document: Document,
    page_index: int,
    *,
    rules: TextRules | str = TextRules.V1,
) -> tuple[Word, ...] | Unknown
```

The page's words in content order, by the rule set `rules`; or why
they are unknown. V1 gives Unknown (unreadable) for confirmed use of
an embedded TrueType program under a contradictory font subtype.

Raises TypeError, ValueError for `rules`, the errors of `pages[i]`, and
LimitExceededError for deadline_seconds and max_items_per_page
(docs/conventions.md, "Errors").

### lines

```python
lines(
    document: Document,
    page_index: int,
    *,
    rules: TextRules | str = TextRules.V1,
) -> tuple[Line, ...] | Unknown
```

The page's lines in content order, by the rule set `rules`; or why
they are unknown. V1 gives Unknown (unreadable) for confirmed use of
an embedded TrueType program under a contradictory font subtype.

Raises TypeError, ValueError for `rules`, the errors of `pages[i]`, and
LimitExceededError for deadline_seconds and max_items_per_page
(docs/conventions.md, "Errors").

### find_text

```python
find_text(
    document: Document,
    page_index: int,
    text: str,
    *,
    rules: pdfacts.core.text_rules.TextRules | str = TextRules.V2,
    join_hyphens: bool = False,
) -> tuple[pdfacts.text.search.TextMatch, ...] | pdfacts.core.values.Unknown
```

Leftmost non-overlapping literal matches in page lines, or why unknown.

White space in the query separates words. A line break contributes one
space unless join_hyphens removes a line-end hyphen and the break.
Raises ValueError for empty or blank text, more than 4096 characters
or a control character other than tab, LF or CR. The page readers'
errors and limits apply.

### TextMatch

```python
class TextMatch:
    _: KW_ONLY
    page_index: int
    rules: TextRules
    glyphs: tuple
    quads: tuple
```

One literal occurrence in the chosen layout.

- `page_index`: Page from zero.
- `rules`: Rule set that counted the glyphs.
- `glyphs`: Non-space glyph indices in content order.
- `quads`: One user-space quadrilateral per contributing line, in line order.

### TextRules

```python
class TextRules(StrEnum):
    V1 = "v1"
    V2 = "v2"
    V3 = "v3"
```

The rule sets of `glyphs()`, `words()` and `lines()`.

- `V1`: The characters PDFium's text interface reads, which leaves out part of
  the white space.
- `V2`: The codes the page's content shows, white space included, read on
  QPDF's tokens.
- `V3`: The glyphs of V2 but for `hyphen`, which depends on the lines, and
  words and lines that take the rotated ones too, each line holding one
  direction.

### Glyph

```python
class Glyph:
    _: KW_ONLY
    ref: GlyphRef
    text: str | Unknown
    origin: Point | Unknown
    direction: float | Unknown
    size: float | Unknown
    quad: Quad | Unknown
    upright: bool | Unknown
    render_mode: int | Unknown
    hyphen: bool | Unknown
    fill_alpha: float | None | Unknown = Unknown(
        UnknownReason.NOT_READ, "the glyph's rule set does not read the alphas"
    )
    stroke_alpha: float | None | Unknown = Unknown(
        UnknownReason.NOT_READ, "the glyph's rule set does not read the alphas"
    )
    font_name: Name | None | Unknown = Unknown(
        UnknownReason.NOT_READ, "the glyph's rule set does not read the font's name"
    )
    fill_colour: DisplayColour | None | Unknown = Unknown(
        UnknownReason.NOT_READ, "the glyph's rule set does not read the fill colour"
    )
```

What one place of a page's text draws: a character PDFium reads from the
content, or several it gives at one origin, a ligature it expanded.

- `ref`: The page, the place in the content order and the rule set that
  counts it.
- `text`: The characters as the font or PDFium maps the code, with
  `TextRules.V1` U+0002 for a hyphen at the end of a line; unknown where
  no character is found for a code.
- `origin`: Where the glyph begins on the baseline, in user space.
- `direction`: The angle of the baseline, in degrees counterclockwise from
  the x axis, from 0 up to 360.
- `size`: The font size across the baseline, in user space.
- `quad`: The advance box, a quadrilateral, its corners in the order: the start of the
  baseline at the descent, its end at the descent, its end at the ascent,
  its start at the ascent; known only where the origin, the direction and
  the size are.
- `upright`: Whether the baseline runs left to right as the page is shown,
  within one degree; known only where the direction is.
- `render_mode`: 0 to 7 as `Tr` sets it; 3 and 7 paint nothing.
- `hyphen`: Whether it is a hyphen at the end of a line: as PDFium says
  with `TextRules.V1`; a hyphen that nothing but white space follows on
  its line with `V2` and `V3`.
- `fill_alpha`, `stroke_alpha`: From 0 to 1, the alpha constants the glyph
  is filled and stroked with, times those of the transparency groups it is
  drawn in; None where the render mode does not fill or not stroke.
  They are not the opacity of the text on the page: a pattern, the
  content of a Type 3 glyph and what lies over the text are not looked at.
- `font_name`: The `/BaseFont` of the font as the file writes it, a
  subset's prefix included. None where the font has none.
- `fill_colour`: The colour the content fills the glyph with, as PDFium
  converts it for display, the way of `Path.fill_colour`. None where the
  render mode does not fill, unknown on a page that sets a pattern colour.

`TextRules.V1` does not read the alphas, the font's name and the colour:
they are unknown, `not-read`.

### GlyphRef

```python
class GlyphRef:
    _: KW_ONLY
    page_index: int
    glyph_index: int
    rules: TextRules
```

Which glyph: its page and its place in the content order of the page's glyphs.

`rules` names the rule set that numbers the glyphs, for V1 and V2 do not
read the same ones. V3 reads the codes of V2 in the same order, so its
glyphs have the same references, which say V2; V3 never stands here.

- `page_index`: From 0.
- `glyph_index`: The place in the content order, from 0.
- `rules`: `TextRules.V1` or `V2`.

### Word

```python
class Word:
    _: KW_ONLY
    page_index: int
    glyphs: tuple[int, ...]
    text: str | Unknown
    box: Rect
```

Glyphs of one line with no space between them.

- `page_index`: The page, from 0.
- `glyphs`: The glyphs' indices on the page, in content order, none of
  them white space.
- `text`: Their text, with `TextRules.V1` U+0002 written as "-"; unknown
  where the text of one of them is.
- `box`: The rectangle that holds their boxes, in user space.

### Line

```python
class Line:
    _: KW_ONLY
    page_index: int
    words: tuple[int, ...]
    text: str | Unknown
    box: Rect
```

Words one after another along one baseline.

- `page_index`: The page, from 0.
- `words`: The words' indices on the page, in content order.
- `text`: Their text, one space between two; unknown where the text of one
  of them is.
- `box`: The rectangle that holds their boxes, in user space, and with
  `TextRules.V2` and `V3` those of the white space glyphs on the line.

## Forms

### widgets

```python
widgets(document: Document, page_index: int) -> tuple[Widget, ...] | Unknown
```

The widgets of one page, their facts checked against what PDFium reads.

Raises TypeError, the errors of `pages[i]`, and LimitExceededError for
deadline_seconds and max_items_per_page (docs/conventions.md, "Errors").

### fields

```python
fields(document: Document) -> tuple[Field, ...] | Unknown
```

The terminal fields of the document, depth first from /AcroForm /Fields.

`Unknown` with reason `unreadable` for the whole call where QPDF warns
that it mis-read an object while the field tree's own view opens, or warns
while building the tree in that view — resolving `/AcroForm` or
`/Fields`, walking nodes, reading `/V`, `/DV`, `/Ff` or converting any
value of the tree. Clean `null` or missing `/V` still gives `None` and a
clean `null` or missing `/AcroForm` still gives `()`. QPDF's warning that
a name has a stray `#` does not by itself give this whole-call unknown:
such a name keeps its own `invalid-in-file` rule ("Text strings and
names"); nor does a duplicated key that "Limits" relaxes (#195), whose
last value is read.

`Unknown` with reason `invalid-in-file` for the whole call where the
field tree is otherwise readable and uncut but loops through `/Kids`.
Reaching a field again after finishing its descendants is not a loop.

Raises TypeError, ClosedError, LimitExceededError for deadline_seconds,
and EngineError (docs/conventions.md, "Errors").

### Widget

```python
class Widget:
    _: KW_ONLY
    ref: AnnotationRef
    rect: Rect | Unknown
    annotation_flags: int | Unknown
    contents: str | Unknown | None = None
    colour: DeviceColour | Unknown | None = None
    appearance: AnnotationAppearance | Unknown | None = None
    written_page: ObjectRef | None | Unknown = None
    field: Field | Unknown
    states: tuple[Name, ...] | None | Unknown
    state: Name | None | Unknown
    export_value: str | None | Unknown
    covered_by: tuple[int, ...] | Unknown
    kid_index: int | None | Unknown
    border_colour: DeviceColour | None | Unknown
    background_colour: DeviceColour | None | Unknown
    border: BorderStyle | None | Unknown
```

One widget of a page: an annotation that belongs to a field.

- `field`: The field it shows a part of. Unknown where the file does not
  link the two both ways.
- `states`: The names of the appearances its `/AP /N` has, in the order of
  their bytes. None where it has no such dictionary.
- `state`: The `/AS`, the state the file says is on. None where it is absent.
- `export_value`: The entry of the field's `/Opt` for this check box or radio
  button. None where the field has no `/Opt`, and for other types.
- `border_colour`, `background_colour`: The `/BC` and the `/BG` of the `/MK`.
  None where they are absent.
- `border`: The `/BS`. None where it has neither a width nor a style.
- `covered_by`: The zero-based places in the page's `/Annots` of the
  annotations after this widget that may paint over it: they intersect
  the widget's rectangle with positive area, they are not Hidden and
  not NoView. PDFium can supply missing artwork, so even entries without
  a saved appearance count. The places are unique and ascending. An empty
  tuple excludes later covering paint. A listed entry need not hide the
  widget, since PDFium can draw widgets again above ordinary annotations.
  Unknown where a rectangle or flag involved is unknown, where the normal
  appearance of an annotation involved is not decided, where an annotation
  involved has the NoZoom or NoRotate flag, where an annotation
  involved is a dictionary that names no `/Subtype` as a name (an
  entry of `/Annots` that is no dictionary paints nothing and does not
  count), or where the engines disagree on this widget or on a widget
  annotation after it — only a widget can be one the engines disagree
  on, for the other annotations come from QPDF alone.
- `kid_index`: The widget's zero-based place in the `/Kids` of its
  terminal field. None where the widget is its own terminal field (a
  merged field and widget). Unknown wherever `field` is unknown, with
  the same reason, and where the link between the widget and its field
  does not hold ("Fields and widgets").

Where the engines disagree on the widget, every fact but its place in
/Annots is unknown, `engines-disagree`, also one the file does not have.

### Field

```python
class Field:
    _: KW_ONLY
    ref: FieldRef
    name: str | Unknown
    partial_names: tuple[str, ...] | Unknown
    type: FieldType | Unknown
    field_flags: int | Unknown
    label: str | None | Unknown
    value: str | tuple[str, ...] | Name | None | Unknown
    default_value: str | tuple[str, ...] | Name | None | Unknown
    options: tuple[ChoiceOption, ...] | None | Unknown
    in_form: bool | Unknown
    kid_count: int | None | Unknown
```

One terminal field of the form. The type, the flags and the values are
inherited from the fields above it where its own dictionary has none.

- `ref`: Which field: its object, or its place in the field tree.
- `name`: The non-empty partial names joined with `.`. Unknown where one of
  them holds a period; `written_name` has it then.
- `partial_names`: The `/T` of the field and of those above it, from the top.
- `type`: What the field is.
- `field_flags`: The `/Ff` as written, from 0 to 2^32 - 1; 0 where there is
  none.
- `label`: The `/TU`. None where there is none.
- `value`, `default_value`: The `/V` and the `/DV`: a string for a text, a
  tuple of strings for a combo box or a list box, a Name for a check box or
  a radio button. None where there is none; unknown, `not-read`, for a
  signature and for a text written as a stream.
- `options`: The `/Opt` of a combo box or a list box. None where there is
  none, and for other types.
- `kid_count`: The number of entries in the terminal field's `/Kids`,
  including widgets that appear on no page. None when absent, unknown
  for a non-array, a non-widget entry, a duplicate or an invalid node.
- `in_form`: Whether the field tree of `/AcroForm /Fields` reaches the field.

Two unknown refs with the same reason and detail are equal; group widgets
by `field.ref` only where its `object_number` is an int.

#### Field.written_name

```python
Field.written_name -> str | Unknown
```

The non-empty partial names joined with '.', also where one of
them holds a period; the Unknown of `partial_names` where that is
unknown. In a Field pdfacts returns, it equals `name` where `name`
is known.

### FieldRef

```python
class FieldRef:
    _: KW_ONLY
    object_number: int | None | Unknown
    generation: int | None | Unknown
    path: tuple[int, ...] | None | Unknown
```

Which field: its object in the file, or its place where it has none.

- `object_number`, `generation`: The field's object, from 1, and its
  generation, from 0 to 65535; both None for a field written directly into
  `/Fields`, a `/Kids` or an `/Annots`.
- `path`: The way to a field without an object number: its index in
  `/Fields`, then one index for each `/Kids`. Unknown for one a widget
  holds directly, whose place is not looked for. None for every other field.

Where the object number or the path is unknown, two equal references need
not stand for the same field.

### FieldType

```python
class FieldType(StrEnum):
    TEXT = "text"
    CHECKBOX = "checkbox"
    RADIO = "radio"
    PUSHBUTTON = "pushbutton"
    COMBO_BOX = "combo-box"
    LIST_BOX = "list-box"
    SIGNATURE = "signature"
```

What a terminal field is: its `/FT`, and for buttons and choices its
flags too.

- `TEXT`: `/Tx`.
- `CHECKBOX`, `RADIO`, `PUSHBUTTON`: `/Btn`, by the flags Radio and
  Pushbutton.
- `COMBO_BOX`, `LIST_BOX`: `/Ch`, with and without the flag Combo.
- `SIGNATURE`: `/Sig`.

### ChoiceOption

```python
class ChoiceOption:
    export: str
    display: str
```

One entry of a `/Opt` array.

- `export`: The text a form exports for it.
- `display`: The text it is shown with; the same where the entry is one
  string.

### BorderStyle

```python
class BorderStyle:
    width: float | None
    style: Name | None
```

A widget's border, its `/BS` as written.

- `width`: The `/W`, 0 or more. None where it is absent.
- `style`: The `/S`. None where it is absent.

### DeviceColour

```python
class DeviceColour:
    components: tuple[float, ...]
```

A colour of the device space: 0, 1, 3 or 4 components, each from 0 to 1.

- `components`: One for grey, three for red, green and blue, four for cyan,
  magenta, yellow and black; an empty tuple for transparent.

## Metadata

### xmp_metadata

```python
xmp_metadata(document: Document, max_bytes: int) -> XmpMetadata | None | Unknown
```

Read the catalog XMP packet up to max_bytes decoded bytes.

### compare_metadata

```python
compare_metadata(
    info: DocumentInfo | None | Unknown,
    xmp: XmpMetadata | None | Unknown,
) -> tuple[MetadataComparison, ...]
```

Compare corresponding fields without preferring either store.

### XmpMetadata

```python
class XmpMetadata:
    packet: bytes
    title: str | None | Unknown = None
    creators: tuple[str, ...] | None | Unknown = None
    description: str | None | Unknown = None
    keywords: str | None | Unknown = None
    producer: str | None | Unknown = None
    creator_tool: str | None | Unknown = None
    create_date: XmpDate | None | Unknown = None
    modify_date: XmpDate | None | Unknown = None
    metadata_date: XmpDate | None | Unknown = None
    trapped: str | None | Unknown = None
```

The packet and selected properties, None for absent properties.

- `packet`: Decoded stream bytes.
- `title`, `description`: The x-default texts.
- `creators`: Creator names in sequence order.
- `keywords`, `producer`, `trapped`: PDF namespace properties.
- `creator_tool`: Creating application.
- `create_date`, `modify_date`, `metadata_date`: XMP dates.

### XmpDate

```python
class XmpDate:
    written: bytes
    year: int
    month: int | None
    day: int | None
    hour: int | None
    minute: int | None
    second: int | None
    fraction: str | None
    utc_offset: timedelta | None
```

An ISO date retaining the precision of the property.

- `written`: The property's text in UTF-8.
- `year`, `month`, `day`: Calendar fields.
- `hour`, `minute`, `second`, `fraction`: Time and fractional second digits.
- `utc_offset`: None when absent.

### MetadataComparison

```python
class MetadataComparison:
    field: str
    info: TextValue | PdfDate | Name | Unknown | None
    xmp: str | tuple[str, ...] | XmpDate | Unknown | None
    equal: bool | Unknown
```

One pair of corresponding properties.

- `field`: The DocumentInfo field name.
- `info`, `xmp`: The original values.
- `equal`: Whether equality is established, or why it is unknown.

### document_info

```python
document_info(document: Document) -> DocumentInfo | None | Unknown
```

Read the trailer's /Info dictionary, or None when absent.

### DocumentInfo

```python
class DocumentInfo:
    title: TextValue | None | Unknown
    author: TextValue | None | Unknown
    subject: TextValue | None | Unknown
    keywords: TextValue | None | Unknown
    creator: TextValue | None | Unknown
    producer: TextValue | None | Unknown
    creation_date: PdfDate | None | Unknown
    modification_date: PdfDate | None | Unknown
    trapped: Name | None | Unknown
    other: tuple[tuple[Name, TextValue | Unknown], ...]
```

The trailer's information dictionary.

- `title`, `author`, `subject`, `keywords`: Descriptive strings.
- `creator`, `producer`: Creating application and PDF producer.
- `creation_date`, `modification_date`: Dates as written and parsed.
- `trapped`: The /Trapped name.
- `other`: Remaining entries in byte key order.

### TextValue

```python
class TextValue:
    written: bytes
    text: str | Unknown
```

A PDF text string and its interpretation.

- `written`: String bytes.
- `text`: Decoded text or the reason decoding failed.

### PdfDate

```python
class PdfDate:
    written: bytes
    year: int
    month: int | None
    day: int | None
    hour: int | None
    minute: int | None
    second: int | None
    utc_offset: timedelta | None
```

A date with the precision and offset the file gives.

- `written`: Original string bytes.
- `year`, `month`, `day`: Calendar fields, None for omitted parts.
- `hour`, `minute`, `second`: Time fields, None for omitted parts.
- `utc_offset`: Signed time east of UTC, None when unspecified.

#### PdfDate.instant

```python
PdfDate.instant() -> datetime | Unknown
```

An aware datetime, using January, day one and zeros for omitted components.

## Navigation

### outline

```python
outline(document: Document) -> tuple[OutlineItem, ...] | Unknown
```

The document's bookmarks in pre-order, including children of closed items.

### OutlineItem

```python
class OutlineItem:
    index: int
    parent: int | None
    depth: int
    title: str | Unknown
    target: Destination | LinkAction | None | Unknown
    open: bool | None | Unknown
    ref: ObjectRef
```

One bookmark in the document outline.

- `index`: Position in pre-order, from zero.
- `parent`: Index of the parent, or None at top level.
- `depth`: From zero at top level.
- `title`: The decoded /Title.
- `target`: The destination or inert action, or None if absent.
- `open`: From the sign of /Count, or None for a leaf.
- `ref`: The item's indirect object.

### links

```python
links(document: Document, page_index: int) -> tuple[Link, ...] | Unknown
```

The page's link annotations in /Annots order. No action is taken.

### page_labels

```python
page_labels(document: Document) -> tuple[str | Unknown, ...] | None | Unknown
```

One printed label per page, or None if the catalog omits /PageLabels.

### Link

```python
class Link:
    ref: AnnotationRef
    rect: Rect | Unknown
    quads: tuple[Quad, ...] | None | Unknown
    target: Destination | LinkAction | Unknown
```

A link annotation.

- `ref`: Its position and identity.
- `rect`: The rectangle in page user space.
- `quads`: /QuadPoints in written order or None if absent.
- `target`: The destination or inert action.

### LinkAction

```python
class LinkAction:
    kind: Name
    uri: str | None | Unknown
    destination: Destination | None | Unknown
```

An action reported without executing it.

- `kind`: The action's /S name.
- `uri`: The string for URI only.
- `destination`: The destination for GoTo only.

### Destination

```python
class Destination:
    written: tuple[ObjectRef | Name | int | float | None, ...] | Name | bytes
    page_index: int | Unknown | None
    view: DestinationView | Unknown
```

A destination as written and as resolved.

- `written`: Explicit array, name or raw string bytes.
- `page_index`: From zero, or None for no page.
- `view`: The resolved view in target user space.

### DestinationView

```python
class DestinationView:
    kind: str
    parameters: tuple[float | None, ...]
```

How the viewer is asked to show the target page.

- `kind`: XYZ, Fit, FitH, FitV, FitR, FitB, FitBH or FitBV.
- `parameters`: In array order, with None for null.

## Annotations

### annotations

```python
annotations(document: Document, page_index: int) -> tuple[Annotation, ...] | Unknown
```

The annotations of the page other than widgets, in /Annots order.

Each with its place and object, its rectangle and flags, and its
/Contents, its /C colour and the appearance its /AP selects, as the file
writes them. Or why they are unknown.

Raises TypeError, the errors of `pages[i]`, and LimitExceededError for
deadline_seconds and max_items_per_page (docs/conventions.md, "Errors").

### Annotation

```python
class Annotation:
    _: KW_ONLY
    ref: AnnotationRef
    rect: Rect | Unknown
    annotation_flags: int | Unknown
    contents: str | Unknown | None = None
    colour: DeviceColour | Unknown | None = None
    appearance: AnnotationAppearance | Unknown | None = None
    written_page: ObjectRef | None | Unknown = None
```

One annotation of a page, as its own dictionary has it. A Widget is one
too, with the form's view of it besides.

- `ref`: Which annotation: its page, its place in `/Annots`, its kind and
  its object.
- `rect`: The `/Rect`, in user space.
- `annotation_flags`: The `/F`, from 0 to 2^32 - 1; 0 where it is absent,
  as ISO 32000-1 gives it (12.5.2).
- `contents`: The `/Contents`, decoded. None where it is absent, unknown
  where it is not a string.
- `colour`: The `/C`, of 0, 1, 3 or 4 components. None where it is absent,
  unknown where it has another form.
- `appearance`: The normal appearance the `/AP` selects. None where it
  selects none, unknown where QPDF cannot tell which one PDFium draws.
- `written_page`: The object the `/P` refers to, which need not be a page and
  is not compared with the page that lists the annotation. None where `/P`
  is absent or refers to nothing, unknown where it is no reference to a
  dictionary.

Two unknown values with the same reason and detail are equal.

### AnnotationAppearance

```python
class AnnotationAppearance:
    _: KW_ONLY
    ref: ObjectRef
    bbox: Rect | Unknown | None = None
    matrix: Matrix | Unknown | None = None
```

The appearance an annotation's /AP selects, as the file writes it.

- `ref`: The object of the appearance stream.
- `bbox`: Its `/BBox`, in the appearance's own space. None where the stream
  has none; unknown where it is not four finite numbers.
- `matrix`: Its `/Matrix`. None where the stream has none; unknown where it
  is not six finite numbers.

### appearances

```python
appearances(
    document: Document,
    page_index: int,
    max_bytes: int,
) -> tuple[AppearanceStream, ...] | Unknown
```

The appearance streams the /AP of each annotation of the page names.

Order: /Annots, then N, R, D, then the state names in byte order; widgets
included. `max_bytes` (an int of at least 0, never a bool) bounds the
decoded stream data read in one call, each distinct stream object counted
once: items naming the same stream share its data (with `/N` and `/R`
naming one 3-byte stream and `max_bytes=3`, both items have those three
bytes in `data`). Which steps read streams and how the budget is spent do
not depend on the order of `/Annots`. Where the page's list of annotations
is unknown it gives the same `Unknown` as `annotations()`: an `Unknown` of
QPDF's file values or of the page's object number is forwarded unchanged
(its reason and detail are kept, so its reason can be `invalid-in-file` or
`engines-disagree`); `invalid-in-file` is given where `/Annots` is not an
array (and QPDF has lost no value), `engines-disagree` where QPDF and PDFium
count different entries, and `unreadable` where QPDF has warned that it
misread an object of the file. It also gives `Unknown` with reason
`unreadable` where an entry of `/Annots` fails so that an `AnnotationRef`
with its subtype name cannot be made, where the written bytes of `/Annots`
cannot be bound unambiguously to its entries (their byte spans are never
taken by array position), or where the eight quiet views of the call run
out (detail saying the views are spent); `/AP` itself is read only in quiet
views.
The deadline (`deadline_seconds`) is also checked on a page already loaded.

### AppearanceStream

```python
class AppearanceStream:
    _: KW_ONLY
    annotation: AnnotationRef
    kind: AppearanceKind | None
    state: Name | None
    ref: ObjectRef | None
    bbox: Rect | None | Unknown
    matrix: Matrix | None | Unknown
    data: bytes | Unknown
```

One appearance stream (or one failed appearance entry) of an annotation's /AP.

- `annotation`: the `AnnotationRef` of the annotation the item belongs to.
- `kind`: the `/AP` entry (`AppearanceKind.NORMAL`, `ROLLOVER` or `DOWN`), or None
  where `/AP` or the entry itself was no kind or failed before its kind was read.
- `state`: the `Name` of the state in a states dictionary, also where that state
  entry is not a stream or failed, or None for a stream directly under `/N`, `/R`
  or `/D` and where no state is named. An empty state key `/` is a `Name` with
  `raw=b''` (not None); a state key with no bytes (holding a null byte, as
  `/A#00B`) gives None.
- `ref`: the `ObjectRef` of the stream, or None where no stream is named, the
  object is not a stream, or QPDF's reading step of the stream failed (warned
  or raised). Never a reference from a failed step. Kept where only `data`
  decoding failed or `max_bytes` was exceeded.
- `bbox`: the stream's `/BBox` (`Rect` or `Unknown`), or None where no stream
  is named or QPDF's reading step failed. None whenever `ref` is None, and
  kept where only `data` is `Unknown`. An absent `/BBox` on a stream whose
  reading step stayed silent gives None with `ref` known.
- `matrix`: the stream's `/Matrix` (`Matrix` or `Unknown`), or None where no
  stream is named or QPDF's reading step failed. None whenever `ref` is None,
  and kept where only `data` is `Unknown`. An absent `/Matrix` on a stream
  whose reading step stayed silent gives None with `ref` known.
- `data`: the decoded stream bytes, or `Unknown` (`unreadable` where reading
  or decoding failed, `invalid-in-file` where the entry is not an appearance
  stream, or `not-read` where it exceeds the bound or has a filter or `/F`
  pdfacts does not read under the bound).

Absent, failed and value are kept apart while reading: an entry that is null or a
dangling reference read as null without warning is absent and gives no item; a
reading that failed gives `Unknown` with reason `unreadable` and never a known `ref`.
Two states naming one failed object both give `unreadable`. Where QPDF gives
any warning while planning the page's appearances (page, ancestors, `/Annots`,
entries, `/AP` or object streams), every planned item of that page is given
one failed row (`kind`, `state`, `ref`, `bbox`, `matrix` None, `data` unknown
`unreadable`). Where an entry of `/Annots` fails so that an `AnnotationRef`
with its subtype name cannot be made, `appearances()` gives one whole-call
`Unknown` (`unreadable`) instead of items.
`max_bytes` bounds the decoded stream data read in one call: each distinct
stream object is read and charged against the budget once, and every item
naming it shares its bytes. With `/N` and `/R` naming one 3-byte stream and
`max_bytes=3`, both items give all three bytes in `data` and the budget is
then spent (for Flate, decoded to at most one byte more than the remaining
bound). It is not a bound on the sum of `data` lengths over all items, on
compressed input size, or on all decompression work.

### AppearanceKind

```python
class AppearanceKind(StrEnum):
    NORMAL = "N"
    ROLLOVER = "R"
    DOWN = "D"
```

Which /AP entry a stream is written under: /N, /R or /D.

### AnnotationRef

```python
class AnnotationRef:
    _: KW_ONLY
    page_index: int
    annotation_index: int
    kind: str
    object_number: int | None | Unknown
    generation: int | None | Unknown
```

Which annotation: its page and place in /Annots, and its object.

- `page_index`: From 0.
- `annotation_index`: The position in the page's `/Annots`, from 0.
- `kind`: The `/Subtype` as text, not empty.
- `object_number`, `generation`: The annotation's object, from 1, and its
  generation, from 0 to 65535; both None for an annotation written
  directly into `/Annots`.

## Paths and images

### paths

```python
paths(document: Document, page_index: int) -> tuple[Path, ...] | Unknown
```

The paths the page draws, in drawing order; or why they are unknown.

Where QPDF reads a listed operator with operands wrong in type or count,
the whole page gives `Unknown` with reason `invalid-in-file`. On a page
or selected appearance that sets a pattern colour, a colour-operator
fault keeps the documented pattern colour answer and does not hide a
later fault in a non-colour operator.

An exception in the operand scan gives whole-page `Unknown` with reason
`unreadable`, unless the affected annotation's facts are already unknown.
This includes a parser limit that leaves content unread and a finding
that PDFium reads an operator where QPDF still reads a dictionary or
array, even if the operator has valid operands. A content parse warning
alone does not stop the scan. See docs/conventions.md, "Paths and images".

`images()` is unaffected by this check. Subpaths carry `written_as`, how
QPDF's walk read their origin, independent of `shape`, `rect` and `quad`.

Raises TypeError, the errors of `pages[i]`, and LimitExceededError for
deadline_seconds and max_items_per_page (docs/conventions.md, "Errors").

### images

```python
images(document: Document, page_index: int) -> tuple[Image, ...] | Unknown
```

The images the page places, in drawing order; or why they are unknown.

Raises TypeError, the errors of `pages[i]`, and LimitExceededError for
deadline_seconds and max_items_per_page (docs/conventions.md, "Errors").

### Path

```python
class Path:
    _: KW_ONLY
    ref: GraphicRef
    subpaths: tuple[Subpath, ...] | Unknown
    fill: FillRule | None | Unknown
    stroke: bool | Unknown
    fill_colour: DisplayColour | None | Unknown
    stroke_colour: DisplayColour | None | Unknown
    line_width: float | None | Unknown
    dash: Dash | None | Unknown
    line_cap: LineCap | None | Unknown
    line_join: LineJoin | None | Unknown
    annotation_flags: int | None | Unknown
    written_line_width: float | None | Unknown = Unknown(
        UnknownReason.NOT_READ, "a path built by a caller, not read from a file"
    )
    matrix: Matrix | None | Unknown = Unknown(
        UnknownReason.NOT_READ, "a path built by a caller, not read from a file"
    )
    form_depth: int | Unknown = Unknown(
        UnknownReason.NOT_READ, "a path built by a caller, not read from a file"
    )
    clip_count: int | Unknown = Unknown(
        UnknownReason.NOT_READ, "a path built by a caller, not read from a file"
    )
```

A path the page draws, in user space.

- `ref`: What draws it and its place in the drawing order.
- `subpaths`: The `Subpath`s in the order drawn.
- `fill`: The `FillRule`; None where the path is not filled.
- `stroke`: Whether the path is stroked.
- `fill_colour`: A `DisplayColour`; None where the path is not filled,
  then only.
- `stroke_colour`, `line_width`, `line_cap`, `line_join`: The
  `DisplayColour`, the width in user space, the `LineCap` and the
  `LineJoin` of the stroke; None where the path is not stroked, then only.
- `dash`: The `Dash`; None for a solid line and where the path is not
  stroked.
- `annotation_flags`: The `/F` of the annotation whose appearance draws
  the path; None for the page's content.
- `written_line_width`: The width of the stroke before any matrix, as
  PDFium reads it in the path's own space; 1.0 where the content sets no
  width, the initial value of the graphics state; None where the path is
  not stroked.
- `matrix`: The `Matrix` from the space the path was written in to user
  space, the forms around it included; for a path in an appearance, its
  placement on the page included.
- `form_depth`: How many forms lie between the page's content, or the
  appearance, and the path; 0 for neither.
- `clip_count`: How many clipping paths apply to the path, as PDFium
  counts them; clips are counted, not applied.

### Subpath

```python
class Subpath:
    segments: tuple[Segment, ...]
    shape: ShapeKind = field(init=False)
    rect: Rect | None = field(init=False)
    quad: Quad | None = field(init=False)
    written_as: SubpathSource | Unknown = Unknown(
        UnknownReason.NOT_READ, "a subpath built by a caller, not read from a file"
    )
```

A move, the segments that follow it, and the shape they make.

- `segments`: The move first, and at least that one.
- `shape`: The `ShapeKind` the segments make.
- `rect`: The rectangle, for RECTANGLE; None otherwise.
- `quad`: The four corners in the order drawn, for QUAD; None otherwise.
- `written_as`: How the content wrote the subpath, a `SubpathSource`
  (`rectangle-operator` for `re`, `segments` for `m` or after a close),
  or `Unknown` where QPDF's walk and PDFium's paths disagree or cannot
  be read; `not-read` for a subpath a caller builds. `shape`, `rect` and
  `quad` do not depend on it.

#### Subpath.closed

```python
Subpath.closed -> bool
```

Whether the last segment closes the subpath.

### SubpathSource

```python
class SubpathSource(StrEnum):
    RECTANGLE = "rectangle-operator"
    SEGMENTS = "segments"
```

What the content wrote a subpath with: `re`, or `m` and its segments.

### Segment

```python
class Segment:
    kind: SegmentKind
    points: tuple[Point, ...]
    closes: bool = False
```

One segment of a subpath, its points in user space.

- `kind`: A `SegmentKind`.
- `points`: The point it goes to; for a curve three, its two control
  points and its end.
- `closes`: Whether it closes its subpath; only the last segment may.

#### Segment.end

```python
Segment.end -> Point
```

The last of the points: where the next segment begins.

### SegmentKind

```python
class SegmentKind(StrEnum):
    MOVE = "move"
    LINE = "line"
    CURVE = "curve"
```

What a segment does.

- `MOVE`: Begins a subpath, drawing nothing.
- `LINE`: A straight line from the segment before.
- `CURVE`: A cubic Bézier curve from the segment before.

### ShapeKind

```python
class ShapeKind(StrEnum):
    LINE = "line"
    RECTANGLE = "rectangle"
    QUAD = "quad"
    POLYLINE = "polyline"
    CURVES = "curves"
```

What a subpath is under the rules of docs/conventions.md, "Paths and images".

- `LINE`: A move and one line, not closed.
- `RECTANGLE`: Four corners, closed or drawn back to the first, with edges
  that keep to the axes in turn.
- `QUAD`: Four corners drawn back to the first, with any other edges.
- `POLYLINE`: Any other subpath without a curve.
- `CURVES`: A subpath with a curve.

### FillRule

```python
class FillRule(StrEnum):
    NONZERO = "nonzero"
    EVEN_ODD = "even-odd"
```

Which points are inside a path (ISO 32000-1, 8.5.3.3).

- `NONZERO`: By the nonzero winding number rule, the operators f, F, B
  and b.
- `EVEN_ODD`: By the even-odd rule, the operators f*, B* and b*.

### LineCap

```python
class LineCap(StrEnum):
    BUTT = "butt"
    ROUND = "round"
    SQUARE = "square"
```

The end of a line that is not closed (ISO 32000-1, 8.4.3.3).

- `BUTT`: Squared off at the end.
- `ROUND`: A half circle around the end.
- `SQUARE`: Squared off half a line width beyond the end.

### LineJoin

```python
class LineJoin(StrEnum):
    MITER = "miter"
    ROUND = "round"
    BEVEL = "bevel"
```

The corner of two lines (ISO 32000-1, 8.4.3.4).

- `MITER`: The outer edges go on until they meet.
- `ROUND`: A circle around the corner.
- `BEVEL`: Cut off straight.

### Dash

```python
class Dash:
    lengths: tuple[float, ...]
    phase: float
```

A dash pattern in user space. A solid line has none.

- `lengths`: The lengths of dashes and gaps in turn, 0 or more and at
  least one above 0 (ISO 32000-1, 8.4.3.6).
- `phase`: How far into the pattern the line begins.

### DisplayColour

```python
class DisplayColour:
    red: int
    green: int
    blue: int
    alpha: int
```

A colour as PDFium converts it for display: 8-bit red, green, blue and alpha.

Not the colour space and components the file writes; PDFium clamps what
lies outside the range.

- `red`, `green`, `blue`, `alpha`: From 0 to 255 each; alpha 255 is
  opaque.

### Image

```python
class Image:
    _: KW_ONLY
    ref: GraphicRef
    corners: Quad | Unknown
    pixel_width: int | Unknown
    pixel_height: int | Unknown
    colour_space: ColourSpace | None | Unknown
    bits_per_pixel: int | Unknown
    annotation_flags: int | None | Unknown
```

An image placed on the page: where, and what PDFium reports of it.

- `ref`: What draws it and its place in the drawing order.
- `corners`: The unit square of the image space in user space, in the
  order (0, 0), (1, 0), (1, 1), (0, 1); the image's first row begins at
  (0, 1) (ISO 32000-1, 8.9.4).
- `pixel_width`, `pixel_height`: The size in pixels, each from 1 to 2^31 -
  1.
- `colour_space`: A `ColourSpace`; None where PDFium decodes the image and
  reports none: an image mask, or an image without `/ColorSpace`. So it is
  None only where `bits_per_pixel` is known.
- `bits_per_pixel`: As PDFium decodes the image, not as the file writes
  it.
- `annotation_flags`: The `/F` of the annotation whose appearance places
  the image; None for the page's content.

### ColourSpace

```python
class ColourSpace(StrEnum):
    DEVICE_GRAY = "DeviceGray"
    DEVICE_RGB = "DeviceRGB"
    DEVICE_CMYK = "DeviceCMYK"
    CAL_GRAY = "CalGray"
    CAL_RGB = "CalRGB"
    LAB = "Lab"
    ICC_BASED = "ICCBased"
    SEPARATION = "Separation"
    DEVICE_N = "DeviceN"
    INDEXED = "Indexed"
```

The families of colour space PDFium reports for an image.

Pattern is not among them: an image's colour space is never a pattern
(ISO 32000-1, 8.9.5.1, Table 89).

### GraphicRef

```python
class GraphicRef:
    _: KW_ONLY
    page_index: int
    annotation: AnnotationRef | None
    drawing_index: int
```

Which path or image: its page, what draws it, and its place in the drawing order.

The drawing order counts the paths and images of a page together: first
the page's content, forms drawn where they are drawn, then the normal
appearance of each annotation in /Annots order.

- `page_index`: From 0.
- `annotation`: The `AnnotationRef` of the annotation whose appearance
  draws it; None for the page's content.
- `drawing_index`: The place in the drawing order, from 0.

## Inspection

### inspect

```python
inspect(document: Document) -> Inspection
```

The file's objects, each page's /Contents, its encryption and its active
content, read through QPDF, every object read (docs/conventions.md,
"Inspection").

Raises TypeError, ClosedError, LimitExceededError for deadline_seconds,
and EngineError (docs/conventions.md, "Errors").

### scripts

```python
scripts(document: Document, *, max_script_bytes: int) -> tuple[Script, ...] | Unknown
```

The script of each action of kind `JavaScript`, in the order of
`inspect(document).active_content.actions`; unknown where that is.

All scripts together take no more than `max_script_bytes` bytes, as they stand
in the file after decoding. A script several actions share counts once.
One that does not fit what the scripts before it left is unknown,
`not-read`; the ones after it are still read where they fit.

Raises TypeError, ValueError for a negative max_script_bytes, and the errors of
inspect() (docs/conventions.md, "Errors").

### Inspection

```python
class Inspection:
    _: KW_ONLY
    trailer_size: int | Unknown
    objects: ObjectCounts | Unknown
    pages: tuple[PageContents, ...] | Unknown
    contents: tuple[Contents, ...] | Unknown
    encryption: Encryption | None | Unknown
    active_content: ActiveContent | Unknown
    warnings: tuple[str, ...]
```

What pdfacts reads of a file's structure and its active content, through QPDF.

- `trailer_size`: The trailer's `/Size`, as `Document.trailer_size` gives it.
- `objects`: The objects by kind.
- `pages`: A `PageContents` for each page, in page order.
- `contents`: What each page's /Contents names, in the order the pages
  first name it: a stream or an indirect array once, however many pages
  name it. Unknown where `pages` is, with its reason.
- `encryption`: An `Encryption`; None where the file is not encrypted.
- `active_content`: The actions, the XFA and the embedded files.
- `warnings`: What QPDF warned of while it read every object for the
  inspection.

### ObjectCounts

```python
class ObjectCounts:
    _: KW_ONLY
    total: int
    streams: int
    object_streams: int
    cross_reference_streams: int
    dictionaries: int
    arrays: int
```

The objects QPDF reads, and of them each kind.

- `total`: All objects, those of no kind below included.
- `streams`: Streams other than those of the next two kinds.
- `object_streams`, `cross_reference_streams`, `dictionaries`, `arrays`:
  Those of each kind.

### PageContents

```python
class PageContents:
    _: KW_ONLY
    page_index: int
    ref: ObjectRef
    form: ContentsForm
    array: ObjectRef | None
    contents_index: int
```

What a page writes in /Contents.

- `page_index`: From 0.
- `ref`: The page object as QPDF reads the file's page tree, not checked
  against PDFium as a PageRef's is ("Object identity").
- `form`: The `ContentsForm` of its `/Contents`.
- `array`: The object of an indirect array; None otherwise.
- `contents_index`: What `/Contents` names, as an index into
  `Inspection.contents`. Pages whose `/Contents` is the same stream or the
  same indirect array give the same index.

### ContentsForm

```python
class ContentsForm(StrEnum):
    STREAM = "stream"
    ARRAY = "array"
    INDIRECT_ARRAY = "indirect-array"
    ABSENT = "absent"
    OTHER = "other"
```

How a page writes /Contents.

- `STREAM`: A stream.
- `ARRAY`: An array written in the page.
- `INDIRECT_ARRAY`: An array that is an object of its own.
- `ABSENT`: No key, a null, or a reference to an object the file lacks.
- `OTHER`: Anything else: a number, a name, a dictionary.

### Contents

```python
class Contents:
    _: KW_ONLY
    streams: tuple[ContentsStream, ...]
    others: int
```

What a /Contents names: its streams, and its entries that are none.

- `streams`: In order: one for STREAM, none for ABSENT and OTHER.
- `others`: The entries of the array that are no streams, a null included;
  1 for OTHER, 0 for a stream and for ABSENT.

### ContentsStream

```python
class ContentsStream:
    _: KW_ONLY
    ref: ObjectRef
    length: int | Unknown
    length_indirect: bool
```

A stream of a page's /Contents and the /Length its dictionary writes.

- `ref`: The stream's object.
- `length`: As written: in an encrypted file, the length of the encrypted
  data; unknown, invalid, where it is below 0, which QPDF reads as 0.
- `length_indirect`: Whether `/Length` is a reference to the integer.

### Encryption

```python
class Encryption:
    _: KW_ONLY
    ref: ObjectRef | None
    filter: Name | None | Unknown
    sub_filter: Name | None | Unknown
    v: int
    r: int
    length: int | None | Unknown
    p: int
    permissions: Permissions
    encrypt_metadata: bool | None | Unknown
    stream_filter: Name | None | Unknown
    string_filter: Name | None | Unknown
    embedded_file_filter: Name | None | Unknown
    crypt_filters: tuple[CryptFilter, ...] | Unknown
    key_bits: int
    stream_method: CryptMethod | Unknown
    string_method: CryptMethod | Unknown
    embedded_file_method: CryptMethod | Unknown
    user_password_matched: bool
    owner_password_matched: bool
```

A file's encryption: its dictionary as written, and what follows from it.

- `ref`: The object the encryption dictionary is written in; None where
  the trailer holds it directly.
- `filter`, `sub_filter`: `/Filter` and `/SubFilter`, the names as
  written; None where absent; unknown where of another type, or where QPDF
  mis-read an object of the file and finds it absent, for QPDF drops a key
  whose value it reads as null.
- `v`, `r`: `/V` and `/R` as written.
- `length`: `/Length` in bits as written; None and unknown as `filter`.
- `p`: `/P` as written.
- `permissions`: The bits of `p` for revision `r`.
- `encrypt_metadata`: `/EncryptMetadata` as written; None and unknown as
  `filter`.
- `stream_filter`, `string_filter`, `embedded_file_filter`: `/StmF`,
  `/StrF` and `/EFF`, the names of the crypt filters for streams, strings
  and embedded files; None where absent, and unknown where QPDF mis-read
  an object of the file, for it may have dropped one.
- `crypt_filters`: Those `/CF` defines, in the order of their keys' bytes;
  unknown as the three before.
- `key_bits`: The key's length in bits, as QPDF gives it.
- `stream_method`, `string_method`, `embedded_file_method`: The methods
  for streams, strings and embedded files, as ISO 32000-2 gives them for
  the values above; unknown where they do not settle it: invalid for
  another `/CFM`, a filter `/CF` lacks or an entry of another type;
  unreadable where QPDF may have dropped what it rests on; the engines
  disagreeing for `/CFM` `/None` or none, and for a filter named
  `/Identity` that `/CF` defines.
- `user_password_matched`, `owner_password_matched`: Whether the password
  given to `open()` matched the user's, and whether it matched the
  owner's; no password is the empty one.

### CryptMethod

```python
class CryptMethod(StrEnum):
    IDENTITY = "identity"
    RC4 = "rc4"
    AES = "aes"
```

How strings, streams or embedded files are encrypted (ISO 32000-2, 7.6).

- `IDENTITY`: The crypt filter /Identity, or none named: not encrypted.
- `RC4`: `/V` 1 and 2, or `/CFM` `/V2`.
- `AES`: `/CFM` `/AESV2` or `/AESV3`, with a key `Encryption.key_bits` long.
  Both engines decrypt /AESV3 with the key of 128 bits of /V 4, and /AESV2
  with the key of 256 bits of /V 5 (measured).

### CryptFilter

```python
class CryptFilter:
    _: KW_ONLY
    name: Name | Unknown
    cfm: Name | None | Unknown
```

A crypt filter of the encryption dictionary's /CF, as written.

- `name`: Its key in `/CF`.
- `cfm`: `/CFM`; None where absent; unknown where it is no name, where the
  filter is no dictionary, or where QPDF may have dropped it, as
  `Encryption.filter`.

### Permissions

```python
class Permissions:
    _: KW_ONLY
    print: bool
    modify: bool
    copy: bool
    annotate: bool
    fill_forms: bool | None
    accessibility: bool | None
    assemble: bool | None
    print_high_quality: bool | None
```

The bits of /P (ISO 32000-2, Table 22): True where the bit is 1.

Reported, not enforced. Revision 2 defines bits 3 to 6 only; there the
others are None.

- `print`: Bit 3, printing.
- `modify`: Bit 4, changes other than those of bits 6, 9 and 11.
- `copy`: Bit 5, copying text and graphics.
- `annotate`: Bit 6, annotations and filling in fields.
- `fill_forms`: Bit 9, filling in fields, also where bit 6 is 0.
- `accessibility`: Bit 10, extraction for accessibility in ISO 32000-1;
  ISO 32000-2 uses it no more, and has writers set it.
- `assemble`: Bit 11, inserting, turning and deleting pages.
- `print_high_quality`: Bit 12, printing without loss of quality.

### ActiveContent

```python
class ActiveContent:
    _: KW_ONLY
    actions: tuple[Action, ...] | Unknown
    sequences: tuple[tuple[int, ...], ...] | Unknown
    triggers: tuple[ActionTrigger, ...] | Unknown
    xfa: tuple[ObjectRef, ...] | None | Unknown
    embedded_files: tuple[EmbeddedFile, ...]
    embedded_streams: tuple[tuple[ObjectRef, ...], ...]
```

A file's actions, the entries that name them, its XFA and its embedded files.

Every index points into its list: Action.next_index and ActionTrigger.action_index
into `sequences` and `actions`, the entries of `sequences` into
`actions`, EmbeddedFile.streams_index into `embedded_streams`.

- `actions`: Every action, each once, in the order docs/conventions.md
  states.
- `sequences`: The actions each /Next names, in order, as indices into
  `actions`.
- `triggers`: Every entry that names an action, each once.
- `xfa`: The streams of /AcroForm's /XFA, in order; None where it has no
  /XFA; unknown, invalid, where /XFA is neither a stream nor an array of
  pairs of a packet's name and its stream.
- `embedded_files`: The file specifications whose /EF is a dictionary, in
  object order, also where it names no stream.
- `embedded_streams`: The streams each /EF names, in the order of their
  keys' bytes, each once.

### ActionTrigger

```python
class ActionTrigger:
    _: KW_ONLY
    place: ActionPlace
    owner: ObjectRef
    page_index: int | None
    annotation_index: int | None
    event: str | None
    action_index: int
```

An entry that names an action to run.

- `place`: An `ActionPlace`, which says what holds the entry.
- `owner`: The object the dictionary that holds the entry is written in:
  the catalog, a page, an annotation, a field or an outline item, also
  where its /AA is an object of its own; a node of the name tree; or the
  object that holds it, where it is written in another.
- `page_index`, `annotation_index`: The first page that lists the
  annotation, and its index in that page's `/Annots`, where the entry is
  an annotation's, or a field's that is an annotation a page lists; the
  page alone for PAGE; None otherwise.
- `event`: The entry's key as text: "OpenAction", "A", or an event of /AA;
  None for an entry of the name tree, whose key is a string.
- `action_index`: The action the entry names, as an index into
  ActiveContent.actions.

### ActionPlace

```python
class ActionPlace(StrEnum):
    DOCUMENT = "document"
    DOCUMENT_JAVASCRIPT = "document-javascript"
    PAGE = "page"
    ANNOTATION = "annotation"
    FIELD = "field"
    OUTLINE_ITEM = "outline-item"
```

Where an entry names an action to run (ISO 32000-2, 12.6.3).

- `DOCUMENT`: The catalog's /OpenAction, and the events WC, WS, DS, WP and
  DP of its /AA.
- `DOCUMENT_JAVASCRIPT`: An entry of the catalog's JavaScript name tree,
  run when the document opens.
- `PAGE`: The events O and C of a page's /AA.
- `ANNOTATION`: An annotation's /A, but a Movie annotation's, which is no
  action, and the events E, X, D, U, Fo, Bl, PO, PC, PV and PI of its /AA,
  also where a field no page lists writes them.
- `FIELD`: The events K, F, V and C of a field's /AA.
- `OUTLINE_ITEM`: An outline item's /A.

### Action

```python
class Action:
    _: KW_ONLY
    kind: Name | None | Unknown
    ref: ObjectRef
    next_index: int | None
    fields: tuple[str | ObjectRef, ...] | None | Unknown = None
    flags: int | None | Unknown = None
```

An action dictionary, or a stream read as its dictionary.

- `kind`: /S; None where absent; unknown, invalid, where it is no name.
- `ref`: The object the dictionary is written in: its own, or the one that
  holds it.
- `next_index`: The actions its /Next names, as an index into
  ActiveContent.sequences; None where /Next names none.
- `fields`: The /Fields of an action of kind ResetForm or SubmitForm, as
  written: a string for each string, the ObjectRef for each reference.
  None where absent, and for every other kind.
- `flags`: The /Flags of such an action, an integer; None likewise.

### Script

```python
class Script:
    _: KW_ONLY
    action_index: int
    ref: ObjectRef | None
    script: str | Unknown
```

The script of one action of kind `JavaScript`.

- `action_index`: the action, as an index into
  `inspect(document).active_content.actions`.
- `ref`: the object that holds the script; None where it is written in
  the action itself, or absent.
- `script`: the text. Unknown, `not-read`, where it does not fit the bound
  or has a filter that cannot be held to it; `unreadable` where its data
  is damaged; `invalid-in-file` where the action has none.

### EmbeddedFile

```python
class EmbeddedFile:
    _: KW_ONLY
    specification: ObjectRef
    streams_index: int
```

A file specification whose /EF names its embedded file streams.

- `specification`: The object the file specification is written in.
- `streams_index`: The streams its /EF names, as an index into
  ActiveContent.embedded_streams.

### ObjectRef

```python
class ObjectRef:
    _: KW_ONLY
    object_number: int
    generation: int
```

An object of the file: its number and its generation.

- `object_number`, `generation`: From 1, and from 0 to 65535.

## New files: recovery, decryption, the edit session

### recover

```python
recover(
    data: bytes,
    *,
    password: str | None = None,
    limits: Limits | None = None,
) -> Recovery
```

The file QPDF rebuilds from `data`, written anew and checked.

The input is classified as open() classifies it: EmptyInputError,
LimitExceededError for max_bytes, NotPdfError; it need not end with
%%EOF. PasswordRequiredError when a password is needed or wrong. An intact
file is rewritten as well, with no warnings unless QPDF reports a defect
in it as written.

RecoveryFailedError when QPDF cannot rebuild the file, and when the result
fails a check: it has to open as open() opens a file, with both engines
agreeing on its pages, without a warning from QPDF, and with /Size in its
trailer. max_pages and max_objects are checked on the result.
deadline_seconds counts from the start of recover(); it is checked once
the file is rebuilt and once the result is checked. EngineError when an
engine fails otherwise.

The file is read up to the end of its last whole revision: the last
startxref outside the data of a stream that QPDF reads through, whose
offset, counted from the header, names a cross-reference section after
the revision before and which QPDF, recovery off, reads; a linearized
file's first-page section is no revision. What follows, a damaged end,
is left out. Where part of a revision follows, an object, a
cross-reference table or a trailer, the last revision is unfinished;
where QPDF cannot read the last revision after another, its startxref
leads nowhere. Either is RecoveryFailedError, since QPDF would read the
revision before without a word, or, rebuilding the file from its
objects, mix the two; it places objects in object streams only through
a cross-reference stream, which an unfinished update lacks. A file
without a whole revision, one cut short, is rebuilt from its objects,
and an object cut short is lost. QPDF cannot rebuild an encrypted file
whose objects are in object streams. A file that is rebuilt gets a
comment at its end, longer than QPDF's search for startxref, so that
QPDF rebuilds it without reading a startxref first and keeps an object
that only white space follows. Its warnings count the comment: that QPDF
cannot find startxref, that startxref was more than 1024 bytes before
the end of the file, and the offsets of the end of the file.

Pages, and objects a page uses, can be lost without a failure: QPDF has
repaired the page tree before anything can be read, so neither engine
tells how many pages the damaged file was meant to have. A caller who
knows how many to expect compares that number with page_count; the
warnings may name what was lost, though QPDF sends some messages to
pikepdf's logger instead, for example about a kid it drops. QPDF may
repair the page tree while it walks it, for example give a page without
a media box US letter; the repair is written into the result and named
among the warnings. The object numbers of the result can differ from
those of the input, or stay the same; recovering a result again can give
the same bytes.

The metadata keeps its content, as every stream the result keeps does,
though QPDF may encode a stream otherwise. An object nothing refers to
is dropped. An encrypted file stays encrypted, and its
result differs from run to run; an unencrypted result is the same
for the same input. When QPDF finds no trailer, it does not know that
the file is encrypted: if the encryption dictionary is left,
RecoveryFailedError, also for an unencrypted file that holds one nothing
names; if the cut took that too, nothing tells, and the result is
unencrypted with its strings and streams still encrypted
(docs/conventions.md, "Damaged files").

### Recovery

```python
class Recovery:
    _: KW_ONLY
    data: bytes
    page_count: int
    warnings: tuple[str, ...]
```

A damaged file rebuilt, written anew and checked.

- `data`: The recovered file.
- `page_count`: Pages in the recovered file.
- `warnings`: What QPDF reported while it read the damaged file.

### decrypt

```python
decrypt(
    data: bytes,
    *,
    password: str | None = None,
    limits: Limits | None = None,
) -> Decryption
```

The encrypted file `data`, written anew by QPDF without encryption and
checked against the input.

The input is opened as open() opens it, with its errors and its limits,
a page of it damaged too: a password is needed where open() needs one,
and either of the file's passwords decrypts it. Then, in this order:
DecryptionFailedError when every value from QPDF is unknown for the
input, whether or not it is encrypted; NotEncryptedError when both
engines read the file as not encrypted, unless QPDF finds an encryption
dictionary the catalog does not reach or warns that it mis-read an
object, which is DecryptionFailedError; DecryptionFailedError when a
crypt filter that /StmF, /StrF or /EFF names is neither absent, nor
/Identity where /CF defines no filter of that name, nor defined in /CF
with a /CFM of METHODS; and DecryptionFailedError when an object reached
from the catalog or /Info is one the engines decrypt otherwise
(OTHERWISE).

DecryptionFailedError also when QPDF cannot write the file or reports
anything while it reads or writes it, and when the result fails a check.
The result has to open as open() opens a file, read as not encrypted by
both engines, with /Size in its trailer; give for each page what the
input gives: its geometry, what PDFium reads in each annotation
dictionary of its /Annots, the characters PDFium reads in its content,
and the pixels of PDFium's rendering in RGB (CHECK_PIXELS); and give the
input's fields as QPDF reads them, the field tree and each page's
widgets (_Fields). Neither the input nor the result may give a warning.

The limits apply as for open(), to the input and to the result, with two
exceptions: max_bytes applies to the input only, and deadline_seconds
counts from the start of decrypt(), checked as open() checks it, once
the file is written, after each page of the check and after the fields
of each page. max_render_pixels applies to the renderings of the check;
max_items_per_page holds the entries of each page's /Annots as each
engine counts them, and its characters as glyphs() holds them.
EngineError when an engine fails otherwise.

The object numbers of the result may differ from those of the input. Its
/ID keeps the first part of the input's and gets a second made from its
content. A signature of the input no longer matches the bytes.

### Decryption

```python
class Decryption:
    _: KW_ONLY
    data: bytes
    page_count: int
```

An encrypted file written anew without encryption, and checked.

- `data`: The decrypted file.
- `page_count`: Pages in the decrypted file, as many as in the input.

### EditSession

```python
EditSession(data: bytes, *, password: str | None = None)
```

Operations on one file, applied and checked when apply() is called.

`Rewrite` is what recover() does and `Decrypt` what decrypt() does: the
session runs their code. An empty session is one `Rewrite`. A damaged
file is decrypted only with a `Rewrite` beside the `Decrypt`, which
rebuilds it first. The order of Rewrite and Decrypt changes nothing.

Use SelectPages alone.
Use RotatePage and CropPage together in their own session.
Use PlaceImage, PlaceMark and PlaceText in their own session, in painting order.

One or more `Fill` operations set checkboxes, radio groups, plain
text, combo boxes and list boxes in one verified rewrite of an
unencrypted, unsigned AcroForm. Keep other operations separate.
Use `FlattenForms` alone in a new session on the saved bytes to
paint the selected appearances into ordinary page content.

#### EditSession.add

```python
EditSession.add(
    operation: Rewrite | Decrypt | Fill | FlattenForms | PlaceImage | PlaceMark | PlaceText | RotatePage | CropPage | SelectPages,
) -> EditSession
```

One more operation; overlays are painted in the order added.

#### EditSession.apply

```python
EditSession.apply(*, limits: Limits | None = None) -> Edited
```

The file with every operation applied, checked.

Raises what recover() raises for a `Rewrite` and what decrypt()
raises for a `Decrypt`. A file that failed a check is not returned.
max_bytes holds the input, and deadline_seconds counts from the start
of apply(). The session stays as it is and can be applied again.

For `Fill`, raises the errors of opening and reading the form and
FillFailedError on a conflicting, unsupported or unverifiable change,
including combining Fill with Rewrite or Decrypt. See
docs/conventions.md, "Filling checkboxes", "Filling text",
"Filling multiline text", "Filling radio buttons" and
"Filling combo boxes and lists".

For page edits, conflicting operations, encrypted or signed inputs
and failed verification raise PageEditFailedError.

For `PlaceImage`, `PlaceMark` and `PlaceText`, mixing with other edits,
unsupported input or failed verification raises OverlayFailedError.

For `FlattenForms`, opening, reading and limit errors still apply.
Identical modes collapse. Raises FlattenFailedError on conflicting
modes, a mixed session, an unsupported form or
failed verification. See "Flattening forms" in docs/conventions.md.

### Rewrite

```python
class Rewrite:
    pass
```

QPDF rebuilds the file and writes it anew (recover()'s operation).

### Decrypt

```python
class Decrypt:
    pass
```

QPDF writes the file anew without its encryption (decrypt()'s operation).

### Fill

```python
class Fill:
    field_ref: FieldRef
    value: bool | str | Name | ChoiceOption | tuple[ChoiceOption, ...]
    _: KW_ONLY
    font: str | bytes | None = None
    subset: bool = False
    max_auto_size: float | None = None
```

Set one AcroForm button, plain text field, combo box or list in an EditSession.

- `field_ref`: The indirect terminal field's reference from fields() on
  the session's input. References are local to those exact bytes.
- `value`: True checks a checkbox and False clears it. For a radio
  group pass the exact Name from the chosen widget's states. The Off
  name clears a group that allows it. Export strings are separate.
  For a combo box or list, pass a ChoiceOption from field.options.
  A list allowing multiple selections accepts a tuple of options.
  An empty tuple clears a choice field. Labels are drawn and export
  values are saved in option order.
  A string replaces plain text. The empty string clears it. Only a field with
  the effective Multiline flag accepts CR, LF and CRLF and wraps
  automatically. Wrapping affects the appearance only. Unsupported
  fonts, characters or layouts and overflow in any widget raise
  FillFailedError on apply().
- `font`: For text or choice labels, an explicit Latin face name such as
  "Helvetica" or the bytes of a static TrueType font that you may embed.
  The latter requires pdfacts[fonts]. None keeps the original font
  rules. The choice applies to this edit's appearances only.
- `subset`: True embeds only the glyphs needed from supplied TrueType
  bytes across this session, including their components. Use only if
  the licence permits subsetting. False keeps full-program embedding.
- `max_auto_size`: For text and the labels of combo boxes and lists, a
  ceiling for the automatic fit that replaces the default 12 units
  where the effective size is 0, from 4 through 12. None keeps the
  default. The constructor accepts a `numbers.Real`, including `Fraction`.
  The stored float is rounded down to thousandths, and the
  field's /DA keeps size 0: only the new appearance stream carries the
  fitted size, and a positive declared size is used as declared.
  Requests for one field must agree on it, compared after the
  rounding.

The session sets the field and all its widgets together. Re-read the
written file for its references. A full rewrite can renumber objects.

### PlaceImage

```python
class PlaceImage:
    page_index: int
    rect: Rect
    image: bytes
```

Stretch an image over a rectangle above page content, below annotations.

- `page_index`: Page from zero.
- `rect`: A positive area in user space inside the visible box.
- `image`: PNG or JPEG bytes, at most 32 MiB and 40,000,000 pixels.

### PlaceMark

```python
class PlaceMark:
    page_index: int
    rect: Rect
    kind: MarkKind
    _: KW_ONLY
    colour: DeviceColour = DeviceColour(components=(0.0,))
```

Paint a mark above page content, below annotations.

- `page_index`: Page from zero.
- `rect`: A positive area in user space inside the visible box.
- `kind`: The shape to draw.
- `colour`: Opaque device grey, RGB or CMYK. Defaults to black.

### RotatePage

```python
class RotatePage:
    page_index: int
    quarter_turns: int
```

Turn a page clockwise on display, relative to its effective rotation.

- `page_index`: Zero-based input page.
- `quarter_turns`: One, two or three turns of 90 degrees, negative for
  counterclockwise turns. Repeated turns add up.

### CropPage

```python
class CropPage:
    page_index: int
    box: Rect
```

Set the crop box without deleting content.

- `page_index`: Zero-based input page.
- `box`: Positive-area rectangle inside the media box in default user
  space, before rotation.

### SelectPages

```python
class SelectPages:
    page_indices: tuple[int, ...]
```

Keep the specified pages in order in a session of its own.

- `page_indices`: Nonempty tuple of distinct zero-based input indices.
  A repeated index or an empty tuple raises ValueError.

### PageSelectionReport

```python
class PageSelectionReport:
    _: KW_ONLY
    page_map: tuple[int | None, ...]
    removed_links: tuple[AnnotationRef, ...] = ()
    cleared_bookmarks: tuple[tuple[str, ...], ...] = ()
    removed_destinations: tuple[bytes, ...] = ()
    removed_open_action: bool = False
    removed_widgets: tuple[tuple[AnnotationRef, str], ...] = ()
    removed_fields: tuple[str, ...] = ()
    reduced_fields: tuple[tuple[str, int], ...] = ()
    removed_calculation_entries: tuple[str, ...] = ()
```

Changes to navigation and forms when carrying selected pages to the copy.

- `page_map`: For each input page its new zero-based index, or None
  if omitted.
- `removed_links`: Input references of links removed from retained
  pages, in original page and annotation order.
- `cleared_bookmarks`: Title paths from the top in outline order.
  Only the targets were removed.
- `removed_destinations`: Removed names as raw bytes in byte order,
  once per distinct name across both destination stores.
- `removed_open_action`: Whether the opening destination was removed.
- `removed_widgets`: Input references and full field names in page
  and annotation order.
- `removed_fields`: Full names in field tree order, including parents.
- `reduced_fields`: Full names and remaining widget counts of
  reduced terminal fields, in field tree order.
- `removed_calculation_entries`: Full names in input /CO order.

### PlaceText

```python
class PlaceText:
    page_index: int
    at: Point
    text: str
    _: KW_ONLY
    font: str | bytes
    size: float
    subset: bool = False
    colour: DeviceColour = DeviceColour(components=(0.0,))
```

Place a single line above page content, below annotations.

- `page_index`: Page from zero.
- `at`: First glyph's baseline origin in user space.
- `text`: One to 4096 characters without CR or LF.
- `font`: Standard Latin face name or TrueType bytes with pdfacts[fonts].
- `size`: Font size in user space, from 1 to 1000 inclusive.
- `subset`: Embed only the required part of a supplied TrueType font.
- `colour`: Device grey, RGB or CMYK. Defaults to black.

### MarkKind

```python
class MarkKind(StrEnum):
    CHECK = "check"
    CROSS = "cross"
    FILL = "fill"
```

The shape painted by PlaceMark.

- `CHECK`: A two-stroke tick with a round join.
- `CROSS`: Two diagonals.
- `FILL`: An inset solid rectangle.

### FlattenForms

```python
class FlattenForms:
    _: KW_ONLY
    mode: str = "strict"
```

Paint a supported AcroForm into a new PDF.

- `mode`: `"strict"` (the default) uses only existing normal appearances.
  `"compatible"` also permits drawing a missing normal Off state for
  a verified unchecked checkbox. The outline can differ from a viewer's.
  `"static"` uses saved artwork where present and removes
  verified text events, visibility or reset clicks and a supported
  document script without running them. A verified
  local opening view, bookmarks and links can remain in the copy.
  Web links are still clickable. No link is followed.

Before sharing a static copy, inspect `Edited.static_loss`,
`Edited.generated_appearances` and `Edited.removed_actions`.
`Edited.static_loss` counts lost form features and
lists field triggers, intersecting markers, drawings given a Form
subtype and screen-only widgets. An empty marker or a verified drawing
of a single space can gain a subtype without changing the saved bytes.
A space remains content. Intersecting nonpainting markers keep their
distinct calls. A plain printable checkbox explicitly set to Off with
a missing normal Off drawing can receive a gray vector hairline
on its boundary. Print thickness depends on the device. Each such
input widget appears in `Edited.generated_appearances`.
`Edited.static_loss.cmyk_hairlines` lists generated outlines on
DeviceCMYK transparency pages. Check their line widths and colour
separations on the intended print path.
`Edited.static_loss.overprint_widgets` identifies saved checkbox
outlines with verified overprint settings. Check separations before
printing. A preview cannot establish the ink on a physical press.
`Edited.removed_actions` lists widget triggers. A primary click can
contain multiple hide or show instructions. The copy keeps the
opening view without resolving their targets or applying any step.
A removed focus script is listed as Fo. The copy cannot show changes
that would only have appeared after the widget gained focus.
Reset clicks report the number of fields excluded from the reset.
No field is reset. A discarded document script is counted separately.
Saved artwork can disagree with the field value
or with what a viewer would show after formatting. A verified blank
text widget without artwork leaves the page beneath it visible, even
on supported packed inputs. Static copies lose interactive tooltips
and field accessibility labels. Local font and encoding defaults
for editing disappear with the widgets. The copy keeps the resources
of the saved artwork. Alternate names never supply text.
See "Static field and page plans" in docs/conventions.md.

See "Compatible flattening" in docs/conventions.md and inspect
`Edited.generated_appearances` for the affected input widgets.
Compatible and static modes can retain a structure-only strikeout
and its closed popup. They remain outside page annotation lists and
produce no generation receipt. Static mode reports this hidden
review information in `StaticLoss.retained_strikeouts`.
Readers may skip text counted by `StaticLoss.logical_artifacts` even
though the structure tree includes it in the reading order.
Assistive readers may also skip paragraphs counted by
`StaticLoss.detached_layout_paragraphs`. These remain outside that order.
Check `StaticLoss.retained_embedded_files` before sharing. Recipients
can access retained attachments. Review their contents separately.

Use alone in an EditSession, after saving any fills. Every field must
have visible widgets with verifiable artwork. They must print unless
static mode can preserve a screen-only text widget in a vector layer.
Readers that ignore layer print settings may print it. Strict and
compatible modes allow a plain empty text field on an untagged form
to have no appearance on any of its widgets. See "Flattening blank
text fields" in docs/conventions.md.
The result has no AcroForm or widgets. The input remains interactive.

Strict and compatible modes require verified widget associations
on tagged forms. Existing Form elements keep their logical order.
Static mode accepts either fully linked or independently unlinked
widgets. Each linked widget keeps its slot, even a verified blank
that paints nothing. Unlinked widgets get no reading position.
No mode invents accessibility text.
See "Flattening tagged forms" in docs/conventions.md.
This operation does not redact data, prevent editing or establish
PDF/UA or PDF/A conformance.

### RemovedAction

```python
class RemovedAction:
    _: KW_ONLY
    widget: AnnotationRef
    event: str
    kind: str
    hide: tuple[bool, ...] = ()
    reset_exclusions: int = 0
```

One trigger removed from a static copy. Contains no action payload.

- `widget`: The indirect widget in the input, before flattening.
- `event`: `"A"` for a primary click, `"K"` for keystroke, `"F"` for
  format, `"V"` for validation or `"Fo"` for focus.
- `kind`: `"Hide"` or `"ResetForm"` for a primary click, or `"JavaScript"`
  for a text event.
- `reset_exclusions`: Number of distinct fields excluded from a reset,
  zero for other events. No field names are reported.
- `hide`: In instruction order, True for hide and False for show.
  A visibility click has 1 to 32 entries. Other actions have none. These are
  declarations only. No target is looked up or reported.

#### RemovedAction.hide_count

```python
RemovedAction.hide_count -> int
```

Number of hide instructions discarded with this trigger.

#### RemovedAction.show_count

```python
RemovedAction.show_count -> int
```

Number of show instructions discarded with this trigger.

### RemovedFieldAction

```python
class RemovedFieldAction:
    _: KW_ONLY
    field: FieldRef
    event: str
    kind: str
```

A trigger on a separate input field that a static copy discards.

- `field`: Its indirect field owner in the original file.
- `event`: `"K"` for keystroke, `"F"` for format or `"V"` for validation.
- `kind`: `"JavaScript"`. No payload or field text is included.

### StaticLoss

```python
class StaticLoss:
    _: KW_ONLY
    fields: int
    widgets: int
    blank_widgets: int
    alternate_names: int
    unlinked_widgets: int
    field_actions: tuple[RemovedFieldAction, ...]
    retained_links: int = 0
    retained_bookmarks: int = 0
    discarded_bookmarks: int = 0
    normalized_markers: tuple[AnnotationRef, ...] = ()
    discarded_widget_lists: int = 0
    discarded_empty_extensions: int = 0
    isolated_text_slots: int = 0
    screen_only_widgets: tuple[AnnotationRef, ...] = ()
    discarded_field_declarations: int = 0
    discarded_field_alternate_names: int = 0
    discarded_widget_dates: int = 0
    unowned_artifacts: int = 0
    discarded_document_scripts: int = 0
    overlapping_markers: tuple[AnnotationRef, ...] = ()
    normalized_spaces: tuple[AnnotationRef, ...] = ()
    retained_strikeouts: int = 0
    overprint_widgets: tuple[AnnotationRef, ...] = ()
    retained_embedded_files: int = 0
    cmyk_hairlines: tuple[AnnotationRef, ...] = ()
    logical_artifacts: int = 0
    detached_layout_paragraphs: int = 0
    discarded_parent_entries: int = 0
    discarded_structure_titles: int = 0
    discarded_unlisted_links: int = 0
    discarded_link_actions: int = 0
```

What a static snapshot removes and which navigation it preserves.

- `fields`: Number of terminal fields, including their editable values.
- `widgets`: Number of removed widgets.
- `blank_widgets`: Verified empty text widgets omitted for lack of artwork.
- `discarded_widget_dates`: Modification dates lost from saved empty siblings.
- `alternate_names`: Lost /TU declarations in the live form, including
  tooltips and accessibility labels.
- `discarded_field_declarations`: Unused text declarations outside the form
  that pointed to independently verified blank widgets.
- `discarded_field_alternate_names`: Lost /TU labels on those declarations.
  Each accepted unused declaration has one. Neither count includes live fields.
- `unlinked_widgets`: Widgets on tagged pages without a logical association.
  The copy introduces no reading position for them.
- `field_actions`: Triggers on separate fields in input object order,
  then keystroke, format and validation. See also `Edited.removed_actions` for widgets.
- `retained_links`: Number of links left on the pages, including web links.
- `retained_bookmarks`: Number of entries in the surviving outline tree.
- `discarded_bookmarks`: Old, unreachable bookmark entries omitted on save.
- `cmyk_hairlines`: Input checkboxes with generated hairlines on
  DeviceCMYK transparency pages, in page and annotation order.
  Check physical line widths and separations before printing.
- `overprint_widgets`: Input checkboxes whose saved Off outlines use
  the verified overprint pattern. The copy keeps the local settings
  and ICC profile. Check colour separations before printing.
  Other artwork can also use overprint.
- `normalized_spaces`: Input widgets whose stored single space keeps
  its drawing and font. The copy adds a Form subtype and drops the
  widget's editing defaults. These are never counted as blanks.
- `overlapping_markers`: Input text widgets with intersecting, verified
  nonpainting Form calls. Both drawings and their placements survive.
- `normalized_markers`: Input widgets whose nonpainting text appearance
  received a Form subtype in the copy, in page and annotation order.
  The placement and stored bytes survive. These are separate from
  omitted blank drawings and generated checkbox artwork.
- `discarded_widget_lists`: Unreferenced copies of complete page widget
  lists omitted on save. The widgets themselves count only once.
- `discarded_empty_extensions`: Number of direct, empty private dictionaries
  omitted with the form, from 0 to 16. Their names are not reported.
- `isolated_text_slots`: Preserved parent array positions for isolated
  text spans with no page mark. The copy leaves this structure defect in place.
- `discarded_document_scripts`: Number of document script entries removed,
  zero or one. The saved view can differ from a viewer after scripts run.
- `retained_embedded_files`: Zero or one opaque attachment still available
  to recipients. Its contents have not been checked for safety.
- `retained_strikeouts`: Zero or one structure-only strikeout. Its closed
  popup, contents and author information can remain hidden in the copy.
- `discarded_parent_entries`: Independent index entries removed outside
  all pages and the logical reading order.
- `discarded_structure_titles`: Empty title records removed with those entries.
- `discarded_unlisted_links`: Unlisted links removed with their annotation
  contents and private web actions. No target is visited.
- `logical_artifacts`: Existing text sequences marked as artifacts on
  the page and included in the reading order. Readers may skip this text.
- `detached_layout_paragraphs`: Paragraphs with verified layout attributes
  retained outside the logical reading order. Assistive readers may skip
  their text. Zero does not establish that all text is accessible.
- `unowned_artifacts`: Numbered page decorations preserved at empty
  parent positions. The copy leaves these marks outside the reading order.
- `screen_only_widgets`: Input text widgets placed in a view-on, print-off
  layer, in page and annotation order. A reader that ignores the layer's
  print settings may print this artwork.
- `discarded_link_actions`: Retained links that lost a click action
  because the stored address had no scheme. Page and annotation text
  can still contain the address.

### Edited

```python
class Edited:
    _: KW_ONLY
    data: bytes
    page_count: int
    warnings: tuple[str, ...]
    generated_appearances: tuple[AnnotationRef, ...] = ()
    removed_actions: tuple[RemovedAction, ...] = ()
    static_loss: StaticLoss | None = None
    carried: PageSelectionReport | None = None
```

A file written by the edit session, checked against its operations.

- `data`: The written file.
- `page_count`: Pages in the written file.
- `warnings`: What QPDF reported while it read and wrote.
- `generated_appearances`: Input widgets for which flattening drew
  a new checkbox outline, in page and annotation order. Compatible
  mode creates a frame and static mode can draw a device hairline.
  Empty by default. A static copy can also have removed actions.
  These references identify the original widgets, absent from the copy.
- `removed_actions`: Triggers discarded by static flattening, in input
  page and annotation order, then primary click, keystroke, format,
  validation and focus. A click reports its ordered hide/show instructions
  or the number of fields excluded from a reset.
  Empty by default.
  Review these before sharing the copy. Their order is independent
  of generated artwork. They do not describe the effects of running code.
- `static_loss`: Counts of discarded form features, triggers owned by
  separate fields and input widgets with normalized drawings,
  intersecting markers or screen-only artwork.
  Present on every static copy, even without events.
  None for all other operations.
- `carried`: Page map and changes to navigation and forms for SelectPages.
  None for other sessions.

## Limits

### Limits

```python
class Limits:
    _: KW_ONLY
    max_bytes: int | None = None
    max_pages: int | None = None
    max_objects: int | None = None
    deadline_seconds: int | float | None = None
    max_render_pixels: int | None = None
    max_items_per_page: int | None = None
    max_forms_per_page: int | None = None
    max_content_bytes_per_page: int | None = None
```

None means no limit. Each is checked as early as it can be.

- `max_bytes`: The size of the input; checked before anything else.
- `max_pages`: The page count; checked as soon as PDFium has opened the
  file.
- `max_objects`: The object count: the trailer's /Size, or the number of
  objects QPDF's cross-reference holds where that is larger, since QPDF
  reads any of them whatever /Size says; checked as soon as QPDF has
  opened the file, which is after it has decoded the object streams the
  cross-reference names. When the count is unknown, open() raises
  LimitUncheckedError.
- `deadline_seconds`: Seconds from the start of open() or recover().
  open() loads no page's content, though it reads each page's
  dictionary, and does not check it after it has begun; recover()
  checks it once the file is rebuilt and once the result is checked. Later
  it is checked before a page is loaded or rendered, when a reader begins,
  during the pre-load annotation walk and after counting forms. Readers
  check even on a page already given. A running engine call cannot be
  interrupted.
- `max_render_pixels`: Pixels of one rendering, counted from the region
  and the scale; checked before the engine is called. Memory grows with
  the square of the scale, and a running engine call cannot be stopped.
- `max_items_per_page`: What one reader reads of one page. For
  `annotations()` and `widgets()` the entries of /Annots, checked before
  any is read. The same check applies before walking /Annots to count
  forms or decoded content bytes. For `glyphs()`, `words()` and `lines()` what the content
  shows, white space among it: the characters PDFium makes of it with
  `TextRules.V1`, of which one glyph can hold several, the codes with
  `V2` and `V3`. For `paths()` and `images()` the entries of /Annots, and
  on their own the paths and images of the content and the appearances
  together. No more items are taken from an engine than the limit and
  one, though it may have read all of them. `fields()` does not count.
- `max_forms_per_page`: Content streams PDFium parses for one page: each
  form each time it is drawn, patterns, soft masks, the glyph procedures
  of Type 3 fonts, the normal appearances of each annotation, whose
  /Annots is subject to the item limit. Counted by QPDF before PDFium loads the
  page, since the parsing is one engine call that cannot be stopped. The
  count is an estimate from QPDF's reading: where the engines read a file
  differently it can differ from what PDFium parses. Drawings in another
  order, each inheriting the same state, count the same, and it counts
  more than PDFium parses where an exact count is not simple, as for the
  glyph procedures of a Type 3 font, which count for every Type 3 font
  the page can reach, whether or not it is selected (#266). When QPDF
  cannot count them, the page is refused with LimitUncheckedError, also
  where a glyph procedure of such a font may make PDFium parse another
  stream, where an inline image may end elsewhere for PDFium than for
  QPDF while something counted is reachable, and where a key of a
  dictionary the count reads, or its /Subtype or /Type, holds 0x80 or
  0xFF.
- `max_content_bytes_per_page`: Decoded bytes of one page's own content
  streams together and of the forms, tiling patterns, soft mask groups,
  Type 3 procedures (257 times the largest procedure's bytes per font)
  and normal appearances that the pre-load walk visits. Counted by QPDF
  before PDFium loads the page, each stream's size taken before QPDF
  parses it and Flate inflated in pieces that are dropped, stopping at
  the first stream that passes what is left. On LimitExceededError
  `found` is the limit plus one. A Flate `/Predictor` other than 1,
  filters other than Flate and leading ASCIIHex or ASCII85, data in
  another file, damaged Flate and a page QPDF cannot walk leave the
  size undetermined and raise LimitUncheckedError; ASCII filters are
  decoded whole (ASCII85 can grow fourfold). Images and fonts are not
  counted (docs/conventions.md, "Limits"; #213).

## Errors

### PdfactsError

```python
class PdfactsError(Exception):
    pass
```

Base class of the errors pdfacts raises about a file, a limit, a
password, a document's state or an engine; not of an argument's.

### InputError

```python
class InputError(PdfactsError):
    pass
```

The bytes are not a PDF file that can be read as it is.

### EmptyInputError

```python
class EmptyInputError(InputError):
    pass
```

The input has no byte.

### NotPdfError

```python
class NotPdfError(InputError):
    pass
```

The input has no `%PDF-` header where both engines look for one.

### DamagedFileError

```python
class DamagedFileError(InputError):
    detail: str
```

The file has a PDF header and cannot be read as it is written.

`recover()` can rebuild many such files.

- `detail`: What failed, for people.

### PasswordRequiredError

```python
class PasswordRequiredError(PdfactsError):
    password_was_given: bool
```

The file is encrypted, and the password is missing or wrong.

- `password_was_given`: Whether there was one, which then is wrong.

### LimitError

```python
class LimitError(PdfactsError):
    limit: str
    allowed: int | float
```

A limit set by the caller was exceeded or could not be checked.

- `limit`: The name of the field of `Limits`.
- `allowed`: The value the caller gave it.

### LimitExceededError

```python
class LimitExceededError(LimitError):
    found: int | float
```

A limit set by the caller was exceeded.

- `found`: What was found when it was, which can be less than the whole.
  For `max_content_bytes_per_page` it is always `allowed` plus one, because
  the pre-load walk stops at the first stream that passes what is left of
  the limit and does not measure the bytes after it. When both
  `max_forms_per_page` and `max_content_bytes_per_page` are checked in one
  pre-load walk and `max_forms_per_page` passes first, `found` is the form
  count at the stream where the walk stopped.

### LimitUncheckedError

```python
class LimitUncheckedError(LimitError):
    reason: Unknown
```

A limit was set and could not be checked; it does not count as passed.

- `reason`: The `Unknown` that stands for the value to check.

### RecoveryFailedError

```python
class RecoveryFailedError(PdfactsError):
    detail: str
```

`recover()` could not rebuild the file, or the result failed a check.

- `detail`: What failed, for people.

### NotEncryptedError

```python
class NotEncryptedError(PdfactsError):
    pass
```

`decrypt()` was given a file without encryption.

### DecryptionFailedError

```python
class DecryptionFailedError(PdfactsError):
    detail: str
```

`decrypt()` could not write the file, or the result failed a check.

- `detail`: What failed, for people.

### FillFailedError

```python
class FillFailedError(PdfactsError):
    detail: str
```

The session cannot safely fill the requested fields or verify its result.

- `detail`: What prevented the fill, for people.

### OverlayFailedError

```python
class OverlayFailedError(PdfactsError):
    detail: str
```

The session cannot place content or verify the written pages.

- `detail`: What prevented the placement, for people.

### PageEditFailedError

```python
class PageEditFailedError(PdfactsError):
    detail: str
```

The session cannot edit pages or verify the written file.

- `detail`: What prevented the page edit, for people.

### FlattenFailedError

```python
class FlattenFailedError(PdfactsError):
    detail: str
```

The session cannot flatten a whole form or verify the resulting copy.

- `detail`: What prevented flattening, for people.

### UnsupportedError

```python
class UnsupportedError(PdfactsError):
    capability: Capability
```

This version of pdfacts does not have the capability.

- `capability`: Which `Capability`.

### ConfigurationError

```python
class ConfigurationError(PdfactsError):
    pass
```

The runtime was configured, after its start, with another font policy
than the active one.

### ClosedError

```python
class ClosedError(PdfactsError):
    pass
```

A document, or something of it, was used after `close()`.

### EngineError

```python
class EngineError(PdfactsError):
    engine: str
    detail: str
```

An engine failed in a way that none of the other errors describes.

## Geometry

### Point

```python
class Point:
    x: float
    y: float
```

A point of user space or of display space.

- `x`, `y`: The coordinates, finite floats.

### Rect

```python
class Rect:
    x0: float
    y0: float
    x1: float
    y1: float
```

A rectangle with `x0 <= x1` and `y0 <= y1`; the corners are put in order.

- `x0`, `y0`: The lower left corner, where y points upwards.
- `x1`, `y1`: The upper right corner.

#### Rect.width

```python
Rect.width -> float
```

x1 - x0.

#### Rect.height

```python
Rect.height -> float
```

y1 - y0.

### Quad

```python
class Quad:
    p1: Point
    p2: Point
    p3: Point
    p4: Point
```

Four corners, in the order the fact that holds them states.

- `p1`, `p2`, `p3`, `p4`: The corners, each a `Point`.

#### Quad.bounds

```python
Quad.bounds -> Rect
```

The smallest rectangle that holds the four corners.

### Matrix

```python
class Matrix:
    a: float
    b: float
    c: float
    d: float
    e: float
    f: float
```

A PDF matrix: `x' = a*x + c*y + e`, `y' = b*x + d*y + f`.

- `a`, `b`, `c`, `d`, `e`, `f`: The six numbers of the matrix, in the
  order a PDF writes them.

#### Matrix.apply

```python
Matrix.apply(point: Point) -> Point
```

Where the matrix takes the point; ValueError where that is beyond a float.

#### Matrix.apply_rect

```python
Matrix.apply_rect(rect: Rect) -> Rect
```

The bounding rectangle of the four transformed corners.

#### Matrix.then

```python
Matrix.then(other: Matrix) -> Matrix
```

The matrix that applies self first and other second.

#### Matrix.inverse

```python
Matrix.inverse() -> Matrix
```

The matrix that undoes this one; ValueError where none can be computed,
for example where this one puts a page on a line.

## Versions, capabilities, configuration

### engine_info

```python
engine_info() -> EngineInfo
```

Return the versions of pdfacts and of both engines, and the font policy.

The font policy is None until the runtime has started; asking does not
start it.

### EngineInfo

```python
class EngineInfo:
    _: KW_ONLY
    pdfacts: str
    pypdfium2: str
    pdfium: str
    pdfium_origin: str
    pdfium_flags: tuple[str, ...]
    pikepdf: str
    qpdf: str
    font_policy: FontPolicy | None
```

The versions a fact depends on, and the font policy.

- `pdfacts`: The version of pdfacts.
- `pypdfium2`, `pdfium`: The version of the binding, and that of the
  PDFium in it.
- `pdfium_origin`, `pdfium_flags`: Who built PDFium, and the flags of the
  build, as pypdfium2 names them.
- `pikepdf`, `qpdf`: The version of the binding, and that of the QPDF in
  it.
- `font_policy`: The active `FontPolicy`, which changes the facts; None until
  the runtime has started.

### capabilities

```python
capabilities() -> Mapping[Capability, bool]
```

Every capability of this version, and whether it is available. Read-only.

### require

```python
require(capability: Capability | str) -> None
```

Raise UnsupportedError when `capability` is not available.

A name that is not a capability at all raises ValueError.

### Capability

```python
class Capability(StrEnum):
    PAGE_GEOMETRY = "page-geometry"
    USER_UNIT = "user-unit"
    OBJECT_NUMBERS = "object-numbers"
    RENDERING = "rendering"
    RECOVERY = "recovery"
    FORMS = "forms"
    GRAPHICS = "graphics"
    TEXT = "text"
    INSPECTION = "inspection"
    DECRYPTION = "decryption"
    ANNOTATIONS = "annotations"
    FONT_POLICY_EMBEDDED_ONLY = "font-policy-embedded-only"
    FILL_CHECKBOXES = "fill-checkboxes"
    FILL_TEXT = "fill-text"
    FILL_RADIO = "fill-radio"
    FILL_CHOICES = "fill-choices"
    FLATTEN_FORMS = "flatten-forms"
```

Something a version of pdfacts can or cannot do; see `capabilities()`.

- `PAGE_GEOMETRY`: `Page.geometry`.
- `USER_UNIT`: `PageGeometry.user_unit`.
- `OBJECT_NUMBERS`: The object numbers in references.
- `RENDERING`: `Page.render()`.
- `RECOVERY`: `recover()`.
- `FORMS`: `fields()` and `widgets()`.
- `GRAPHICS`: `paths()` and `images()`.
- `TEXT`: `glyphs()`, `words()` and `lines()`.
- `INSPECTION`: `inspect()`.
- `DECRYPTION`: `decrypt()`.
- `ANNOTATIONS`: `annotations()`.
- `FONT_POLICY_EMBEDDED_ONLY`: `FontPolicy.EMBEDDED_ONLY`.
- `FILL_CHECKBOXES`: `Fill` with a boolean in an `EditSession`.
- `FILL_TEXT`: `Fill` with single-line or multiline plain text in an
  `EditSession`. The field's Multiline flag enables wrapping.
  Explicit standard faces are included. Caller-supplied TrueType
  programs, including opt-in subsets, require the optional fonts extra.
- `FILL_RADIO`: `Fill` with a radio widget's appearance state `Name`
  in an `EditSession`.
- `FILL_CHOICES`: `Fill` with existing `ChoiceOption` entries for
  combo boxes and lists, including multiple selections and clearing.
- `FLATTEN_FORMS`: `FlattenForms` in a separate `EditSession` on a
  supported AcroForm. Strict mode uses saved printable artwork.
  Compatible mode can draw a missing unchecked checkbox appearance.
  Static mode paints saved artwork and reports removed keystroke,
  format and validation actions on supported text fields and
  widgets. Proven blank text
  widgets without artwork add no drawing, including on supported
  packed forms. Static copies lose tooltips and field labels.

### configure

```python
configure(*, font_policy: FontPolicy | str = FontPolicy.EMBEDDED_ONLY) -> None
```

Choose the font policy before the runtime starts.

After the start, asking for the active policy again does nothing, and
asking for another one raises ConfigurationError.

### FontPolicy

```python
class FontPolicy(StrEnum):
    EMBEDDED_ONLY = "embedded-only"
```

Which fonts PDFium may use for a font the file does not embed.

- `EMBEDDED_ONLY`: Only fonts embedded in the file and the engine's
  built-in substitutes.

### __version__

The version of pdfacts, a `str`.
