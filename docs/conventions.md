# Conventions

Status: binding since milestone M1 was done on 2026-09-29. Until version 1.0 a
convention changes only with the maintainer's consent, and every change is
recorded in [CHANGELOG.md](../CHANGELOG.md).

Each convention exists because the alternative produced a wrong or unstable
result in measurements on 109 files (104 official German forms, 474 pages,
about one million glyphs).

## Coordinate spaces

| Space | Definition |
| --- | --- |
| user | PDF default user space of the page, as written in the file |
| display | the visible page: media box intersected with crop box, rotation applied, origin bottom left, y upwards |

Facts are stored in user space. The exceptions are the `/BBox` of an
appearance (`AppearanceStream.bbox` and `AnnotationAppearance.bbox`) in
the stream's own space, `Path.written_line_width` in the path's own space
and `Bitmap.display_region` in display space.
`PageGeometry` provides the transform to display
space and back. A library that writes into the file needs user space; a viewer
overlay needs display space.

There is no third space with y pointing downwards. A rendered bitmap carries
the transform from display space to its own pixels.

Reason: on rotated pages, mixing unrotated coordinates with the rotated page
size gave positions that did not match the rendering.

With the visible box `(x0, y0, x1, y1)`, W = `x1 - x0` and H = `y1 - y0`, the
transform to display space is:

| Rotation | x' | y' | `Matrix(a, b, c, d, e, f)` | Displayed size |
| --- | --- | --- | --- | --- |
| 0 | x - x0 | y - y0 | `(1, 0, 0, 1, -x0, -y0)` | W x H |
| 90 | y - y0 | x1 - x | `(0, -1, 1, 0, -y0, x1)` | H x W |
| 180 | x1 - x | y1 - y | `(-1, 0, 0, -1, x1, y1)` | W x H |
| 270 | y1 - y | x - x0 | `(0, 1, -1, 0, y1, -x0)` | H x W |

A `Matrix` means what a PDF matrix means: x' = a·x + c·y + e,
y' = b·x + d·y + f. The matrices hold only 0, 1 and -1 besides the offsets, so
the transform carries no rounding from trigonometry. Display space is measured
in user space units: `UserUnit` does not scale it, because the engine does not
scale what it renders either (measured).

Every coordinate is a finite number. A rectangle puts its corners in order,
because a file may write them reversed.

## Page boxes

The page bounding box is read with a call that resolves inheritance from the
page tree. `FPDFPage_GetMediaBox` does not resolve it;
`FPDF_GetPageBoundingBox` does.

`UserUnit` is read through QPDF. PDFium has no accessor for it. When it cannot
be read, the value is unknown, not 1.

## Glyph boxes

| Box | Definition |
| --- | --- |
| advance box | along the writing direction, the extent of PDFium's loose box: as a rule from the origin, or from the ink where it begins before, to the end of the advance, or of the ink where it reaches further; for some glyphs, mostly hyphens in fonts the file embeds, the ink alone. Across, from the font's descent to its ascent at the glyph's size, on the sides the glyph matrix's signed transverse axis names |
| ink box | tight bounds of the glyph outline |
| advance box of `TextRules.V2` | along the writing direction, from the origin to the advance the font's width gives; across, from the font's descent to its ascent at the glyph's size, on the sides the glyph matrix's signed transverse axis names, both scaled to span one size where they span less ("Glyphs, words and lines") |

Height from the font's ascent and descent placed the top edge within 0.5 pt of
the reference for 98.6% of glyphs. The engine's own loose box reached 89.7%.

PDFium gives no advance width that can be relied on, so the advance box takes
the extent of its loose box along the writing direction (decision of the
maintainer, 2026-10-01). Asked with the character, `FPDFFont_GetGlyphWidth`
gives for the characters of an expanded ligature 0, or the width of another
code, and for a CID font without `/ToUnicode` its default width instead of
the width `/W` gives; the step from one origin to the next holds the
character and word spacing and the adjustments of `TJ`. Of 988690 upright
characters of the corpus that are no space, 79076 have a loose box that ends
at their ink.

## Word and line boxes

The union of the advance boxes of the glyphs that are not white space. Leading
and trailing spaces do not extend a box.

Reason: PDFium omits about 12% of space glyphs, so a box that includes spaces
depends on which spaces the engine happened to keep.

Of `TextRules.V2`, whose glyphs are every code the content shows, a line's
box also holds the boxes of the white space glyphs on the line ("Glyphs,
words and lines"). A word's box holds no white space either way.

## Writing direction

Taken from the glyph matrix. `FPDFText_GetCharAngle` has the opposite sign.

## Text

The raw characters are kept. Normalized text is provided next to them:

| Engine output | Normalized |
| --- | --- |
| U+0002 for a hyphen at the end of a line | U+002D, flagged as a line-end hyphen |
| a ligature expanded into several characters at one origin | kept as one cluster |

The text of `TextRules.V2` is the font's own mapping, not normalized: a soft
hyphen stays U+00AD, and a control character the font maps a code to stays.

## Glyphs, words and lines

A page's glyphs, words and lines are facts in user space, in content order:
by text object, in the order the page's content draws them, forms where they
are drawn; within one object, as PDFium's text page gives its characters. The
characters PDFium adds of its own, spaces and line breaks, are none of them.
Nothing is clipped: text outside the visible box is given as well.

`glyphs(document, page_index)`, `words(document, page_index)` and
`lines(document, page_index)` give them, each a tuple. Where a form lies
deeper in the page's content than PDFium reads forms, 40 levels, the page's
text is unknown as a whole, `unreadable`: PDFium's text page leaves out what
such a form draws without a sign. The characters PDFium reads from the
content count against `max_items_per_page`, white space among them; above
the limit the page is refused, and no more characters are read than the
limit and one, though PDFium has made the whole text page by then. PDFium loads
the page after the pre-load limits are checked. Where QPDF's values for the
input are unknown, V1 can still read PDFium's text ("Object identity")
if the string check below succeeds.

PDFium can stop at 32,767 bytes of a shown string without a warning.
V1 checks strings in page content and drawn forms, each entry of a
`TJ` array separately. It counts bytes as PDFium consumes them. In a
literal string raw CR LF counts as two bytes, an escaped line ending as
none and an octal escape as one. A string of exactly 32,767 bytes passes.

If a shown string exceeds that length, or neither a check of the original
page nor a bounded check of the page selected by PDFium can establish
completeness, V1 gives `Unknown(unreadable)` for the page's glyphs, words
and lines (maintainer consent, 2027-01-01, #690). An incomplete token
walk can leave the result undecided, as can an unavailable page copy.
The fallback collects at most 8 MiB of the single-page export and checks
at most 8 MiB of decoded page and form content, counting each form
once per resource context, subject to any smaller configured budget. Where the original content
reader can count the codes of an overlong string, exceeding
`max_items_per_page` still raises `LimitExceededError` first.

Where a text object of the page, including one in a form, demonstrably uses
an embedded TrueType program under a contradictory font subtype, V1 gives
`unknown`, `unreadable`, for the page's glyphs, words and lines together
(#344). PDFium can give different glyph boxes and draw different pixels on
different platforms for such a font (measured). V2 and V3 are unchanged.

The check is shared with rendering. A resource on the requested page in a
private QPDF view of the input can prompt the check, even under rule A. It
cannot establish which page PDFium read. PDFium supplies both the program
of an actual text object and a copy of the page it selected. QPDF reads the
declarations in that copy alone. The program must have a TrueType signature
and match a decoded `/FontFile2` byte for byte. Its font must have a subtype
other than `/TrueType` or `/CIDFontType2`, for example `/Type1` or an array.
Another possible declaration of those bytes without the contradiction,
even through a different stream, leaves the result as before. An unused
resource or a warning alone never suffices. Neither private view contributes
to the document's warnings.

This is a bounded check, so a contradiction can go undetected. It considers
inputs up to 16 MiB, up to 512 entries across font, graphics state, XObject
and descendant font lists per walk, and the first 16,384 page objects in
drawing order. It collects at most 8 MiB for the page copy and 4 MiB each
for PDFium's program bytes, the declared streams' stored bytes and their
decoded bytes (one more byte can detect overflow). Only unfiltered programs
and single Flate streams without a predictor are compared. Where the hint
is missing or an alternative cannot be checked, there is no new refusal.

PDFium leaves out of its text page what it takes for text drawn again, as a
bold face drawn twice is, and keeps the first drawing, its render mode with
it. What is not on its text page is no glyph. Measured at size 10, the font
policy installed, in a font 1000 thousandths wide unless named:

| Drawn again | Left out | Kept |
| --- | --- | --- |
| a text object with the codes of one of the five text objects before it | "AB" 7.5 to the right; "ABCDE" 8.9 to the right or 5.5 up; Helvetica's "i" 0.6 to the right; at one place, with four text objects between, or eight paths | "AB" 8 to the right; "ABCDE" 9.5 to the right or 6 up; Helvetica's "i" 0.8 to the right; five text objects between |
| a character with the code and font of one of the six characters before it | the "A" of "AC" 0.6 to the right of "AB"; the "A" of "AX" at the place of "ABCDEF"; the "H" of "Hello" at the place of an "H" at size 12 | the "A" of "AC" 0.8 to the right, or in another font; the "A" of "AX" at the place of "ABCDEFG" |

PDFium's characters are also not always those the page shows. In these cases
`TextRules.V1` has something else, without a sign, where `TextRules.V2` has the
codes as shown (measured, PDFium 161.0.8216.0):

| The content | `TextRules.V1` |
| --- | --- |
| shows text in a marked-content sequence with an `/ActualText` that is not empty | not the text shown, but what PDFium makes of the replacement: `x` for `x`, however long the text is; nothing for a tab, or for a character beyond U+FFFF; a space for a tab between two letters |
| shows several spaces one after another on a line, the first where the glyph before it ends | one glyph, of the first |
| sets a space apart from the end of the glyph before it: in Helvetica by 0.15 of the size, not by 0.12 | no glyph for that space, and one word where the step from the glyph before it to the one after it is less than 0.15 of the size |
| shows a ligature that `/ToUnicode` maps to one character | for some, U+FB01 among them, the letters: `fi` |
| selects a font with `/Tf` that the resources do not hold (for example `/Absent 14 Tf`) | PDFium draws the text with its fallback font at the size `/Tf` gives: a glyph of text `A` at size 14 with render mode 0, known, with no warning. `V2` and `V3` give the page's text unknown, `invalid-in-file` (`Tf names a font the resources do not hold`). V1 uses PDFium's choice of font and does not validate the resource named by `Tf` |
| sets an integer `Tr` outside 0 to 7 (for example `19 Tr` after `3 Tr`) | PDFium passes over the setting without a word: glyphs shown after it keep PDFium's previous render mode (`3` after `3 Tr`, or `0` where none was set), known, with no warning. `V2` and `V3` give `render mode` of those glyphs unknown, `invalid-in-file` (`Tr sets a render mode ISO 32000-1 does not allow`) |
| writes a `Tr` operand that is not an integer (for example `(3) Tr` after `3 Tr`) | PDFium sets its render mode back to 0 without a word: a glyph after `(3) Tr` has render mode `0` in `V1` even after `3 Tr`, known, with no warning. `V2` and `V3` give the page's text unknown, `invalid-in-file` (`Tr with operands ISO 32000-1 does not allow`) |

Right-to-left text is another case ([capabilities.md](capabilities.md)).

A glyph is one character of the content, or several one after another at one
origin, as PDFium gives the characters of a ligature it expanded, an accent
at its letter, or the two halves of a character beyond U+FFFF. A glyph of
white space always stands alone: white space is a character Python's
`str.isspace()` calls so, a space, a tab, a no-break space, a line end and
the like, of a code PDFium maps. A glyph keeps the raw characters ("Text");
its values:

| Value | Rule |
| --- | --- |
| text | the characters as PDFium maps the codes, U+0002 for a hyphen at the end of a line; unknown where PDFium finds no character for a code, or gives half of a surrogate pair alone |
| direction | of the glyph matrix, PDFium's matrix scaled by the font size: the angle of its x axis, a font size below 0 turning it half round |
| size | the font size across the baseline: the glyph matrix's area over its length along the baseline, so that horizontal scaling and shear leave it as it is |
| quad | the advance box ("Glyph boxes"), a quadrilateral: the start of the baseline at the descent, its end at the descent, its end at the ascent, its start at the ascent; of several characters, the extent of all their loose boxes. Across, the ascent and the descent lie on the sides the glyph matrix's handedness names: a matrix of negative area, as a mirror in x or y or a reflecting form `/Matrix` gives, turns the transverse axis round, so a mirror and a half turn of the same advance keep their ascents on opposite sides of the baseline |
| upright | whether the baseline runs left to right as the page is shown, its rotation applied, within one degree |
| render mode | 0 to 7 as `Tr` sets it; 3 and 7 paint nothing. Invisible text is given like any other |
| fill alpha, stroke alpha | unknown, `not-read`: the first rule set does not read the alphas |
| font name, fill colour | unknown, `not-read`: the first rule set does not read them |

The direction, size, render mode and font of a glyph of several characters
are its first character's; its box holds all their loose boxes along the
baseline; it is a line-end hyphen where one of them is.

With every rule set, where the glyph matrix has no extent, as at a text size of 0,
the direction, the size, whether the glyph is upright and the box are unknown,
`unreadable`; so are they, or the origin and the box, where a number they are made
of, or their own, lies beyond what a float holds. Such a glyph takes no part in
words and lines. A step from one glyph to the next that no float holds begins a new
line (#235).

Words and lines are made of the upright glyphs whose box is known; the others,
white space among them, are passed over: they move no pen and end no word. For each glyph that takes part after the
first, the step from where the glyph before that took part ended along its
baseline to this glyph's origin is measured in units of this glyph's size,
along its baseline and across it:

| Step | Then |
| --- | --- |
| across, 0.8 or more either way | a new line begins |
| along, 0.8 or more forward, or 0.8 or more back | a new line begins |
| along, from 0.15 up to 0.8 forward | a word ends |
| along, less than 0.15 forward, or less than 0.8 back | the glyph belongs to the word |

A glyph of white space ends a word and belongs to none; it moves the pen like
any glyph. A line without a word is none. A word's text is its glyphs' text
with U+0002 written as "-", the normalized text of "Text"; a line's is its
words' text with one space between two. Either is unknown where the text of
one of its glyphs is. A word joins nothing across a line-end hyphen. A word's
box holds its glyphs' boxes, a line's its words' boxes ("Word and line
boxes").

Reason: on the corpus, these rules give 97.6 % of the words and 92.8 % of
the lines of the engine the first consumer used at the time, 93.6 % of the lines that
are upright as shown; the line breaks PDFium adds give 54.8 % of the lines,
since PDFium joins the text of separate columns on one baseline into one
line. A step back is no gap: an italic glyph's ink can reach past its
advance. The thresholds follow the approach of MuPDF's structured text
(`docs/provenance.md`); each is pinned by a constructed case.

Known to go wrong: a space that `Tw` widens by 0.8 of the size or more begins
a new line, since PDFium's loose box does not hold `Tw`; so does a space 0.8
of the size wide or more that stands at the next character's origin, its box
reaching past it, so that the next step is one back; letters that `Tc` spaces
by 0.8 of the size or more each stand on a line of their own; so do words
that a `TJ` spaces 0.8 of the size or more apart, as justified text may, for
a `TJ` sets columns apart the same way; and a run of spaces, which PDFium
gives as one character at the first one's origin, leaves the width of the
others as a gap, and a gap of 0.8 of the size or more begins a new line. Text
drawn again where PDFium leaves it out is lost, though drawn on purpose: two
lines of the same ten characters 7 apart at size 10 come out as one; and text
drawn invisible under the same text drawn visibly gives that text render mode
3. Not given: words and lines of text that is not upright, and text in
annotation appearances.

`words()` and `lines()` keep these rules (decision of the maintainer,
2026-10-06). A later version that makes words and lines otherwise, of text
that is not upright or from another source of glyphs, gives them through a
keyword or a function of its own; a field it adds to `Word` or `Line`, such
as a direction, is added as rule 7 of `docs/architecture.md` allows.

### The glyphs of `TextRules.V2`

`glyphs(document, page_index, rules=TextRules.V2)` gives the glyphs of the
second rule set; `TextRules.V1`, the default, gives those above. `rules`
takes the enum or its value, `"v1"`, `"v2"` or `"v3"`; any other value raises
`ValueError`. `words()` and `lines()` take `rules` likewise.

A glyph of `TextRules.V2` is one code a text-showing operator of the page's
content shows (`Tj`, `'`, `"`, `TJ`), white space included, in content order:
the page's content first, a form's where `Do` draws it. pdfacts reads the
content on QPDF's tokens and keeps the text state itself (ISO 32000-1, 8.4,
9.3, 9.4): a form is drawn as `q`, its `/Matrix`, its content and `Q`, down to
40 levels, and a `Q` of the form restores nothing saved before it; a `Q`
without its `q` is passed over. A name is looked up in the form's own
`/Resources`, or in those of where it is drawn where it has none; where these
hold no dictionary of that kind of name, in the page's, as for the colours of
paths ("Paths and images"). Nothing is left out: text drawn again stays, and
nothing is clipped. The procedures of a Type 3 font's glyphs and the
appearances of annotations are not the page's content. A glyph's index is its
place among the glyphs of `TextRules.V2`; those of `TextRules.V1` are another
list.

| Value | Rule |
| --- | --- |
| text | the text the font's `/ToUnicode` maps the code to, none where its entry maps it to none; where `/ToUnicode` has no entry for the code, the text of its glyph name. The name is the font's encoding's: `StandardEncoding`, `WinAnsiEncoding` or `MacRomanEncoding`, with `/Differences` over its base, which is the font's own where `/BaseEncoding` names none: a standard 14 font's from its AFM file, an embedded Type 1 program's as its clear-text part declares it, `StandardEncoding` for a font neither embedded nor symbolic (Table 114); Symbol and ZapfDingbats keep their own under `/Differences`, whatever `/Encoding` or `/BaseEncoding` names. A name's text is the Adobe Glyph List specification's: the part before a full stop, its components between underscores each by the ZapfDingbats list (for that font), the glyph list, `uniXXXX` or `uXXXX`. Where the encoding is known and names no glyph for a code 9, 10, 12 or 13, that ASCII white space. Several characters where `/ToUnicode` maps a code to several, as for a ligature. Unknown, `unreadable`, where none of these gives text; `invalid-in-file` where `/ToUnicode` maps the code to bytes that are not UTF-16BE, or where a `bfrange` destination would step past its last byte, which 9.10.3 leaves undefined |
| origin | where the code is shown: the translation of the text rendering matrix. Unknown, `unreadable`, where it lies beyond what a float holds, as then are the direction, size and box |
| direction | the angle of the text rendering matrix's x axis |
| size | the text rendering matrix's area over its length along the baseline |
| box | the advance box: along the baseline, from the origin to the code's width at the size and the horizontal scaling, without `Tc` and `Tw`; the width is the font's `/Widths` from `/FirstChar`, or `/W`, where `/W` gives a code twice the first, else `/MissingWidth` or `/DW`; a standard 14 font's from its AFM file without `/Widths`; a Type 3 font's through its `/FontMatrix`. Across, from the descent to the ascent at the size: the font descriptor's `/Ascent` and `/Descent`, read as the paragraph below says where they are impossible; a standard 14 font's AFM `Ascender` or `Descender` where one is absent, its `FontBBox` where the AFM file gives none; a Type 3 font's `/FontBBox` through its `/FontMatrix`. Where the ascent and the descent span less than one size, both are scaled to span one. Unknown, `invalid-in-file`, where the descriptor's `/Ascent` is at or below 0 and its `/FontBBox` gives no top above 0 (the paragraph below); else `unreadable` where the font gives no ascent or descent, and `invalid-in-file` where the ascent is not above the descent |
| upright | as for `TextRules.V1` |
| render mode | as `Tr` sets it; `invalid-in-file` outside 0 to 7 |
| hyphen | whether the glyph's text is a hyphen, `-` or U+00AD, and no glyph after it on its line is other than white space; the lines are those the rules above make of these glyphs |
| fill alpha, stroke alpha | the nonstroking and the stroking alpha constant, times those of the transparency groups the glyph is drawn in, as below; None where the render mode does not fill (1, 3, 5, 7) or not stroke (0, 3, 4, 7), whatever the content sets; unknown as the render mode where that is unknown |
| font name | the `/BaseFont` of the font dictionary as the file writes it, the prefix of a subset included; for a Type 0 font its own, not its descendant's. None where there is none, as for most Type 3 fonts; `invalid-in-file` where it is not a name |
| fill colour | the colour the content fills the glyph with, as PDFium converts it for display: 8-bit red, green, blue and alpha, the same value as a path's ("Paths and images"). None where the render mode does not fill, as for the fill alpha; unknown as the paragraph below says |

The alphas are those the `gs` of the content set: `/ca` and `/CA` of the
graphics state dictionary, 1 at the start of a page, saved and restored by
`q` and `Q` (ISO 32000-1, 8.4.5). A form takes them from where it is drawn. A
form that is a transparency group, whose `/Group` is a dictionary with the
`/S` `/Transparency`, is drawn with the nonstroking alpha: its content starts
from alphas of 1 and no soft mask, and that alpha multiplies all of its
glyphs' alphas, those of strokes too (11.6.6). The numbers are kept and
multiplied with 50 digits and rounded to a float at the end. They are not the
opacity of the text on the page: a pattern, `/AIS`, the content of a Type 3
glyph and what lies over the text are not looked at.

| Content | Alphas |
| --- | --- |
| a soft mask is set, `/SMask` other than `/None` | both unknown, `not-read`, until a `gs` or a `Q` takes it away |
| a `/ca` or a `/CA` that is not written as a number from 0 to 1 | that one unknown, `invalid-in-file`, until a `gs` or a `Q` sets it |
| a `gs` that takes no name, or whose name stands for no dictionary; a state QPDF warns of | both unknown, `invalid-in-file` for the first two and `unreadable` for the last, and whether a soft mask is set as well: until a `Q`, or a `gs` that sets the alphas and says that there is no mask |
| a form whose `/Group` QPDF warns of, drawn where the alphas are not 1 or a soft mask is set | both unknown, `unreadable`, in the form |
| a product, of 50 digits, above 0 and below 1e-300, near what a float holds as 0 | unknown, `unreadable`; 0 where a factor is 0 |

A form without `/Resources` takes the states where it is drawn. One whose
`/Resources` have no `/ExtGState` takes the page's; one whose `/ExtGState` lacks
the name has no such state. So the text finds its fonts. Where QPDF makes null
of an object that an `/ExtGState` names and warns of it, a name the dictionary
lacks cannot be told from it and is `unreadable`. QPDF reads an object stream as
a whole: a state that lies in one with a broken object is `unreadable` as well.

An alpha that is unknown leaves the text of the page known: the states and the
`/Group` are read in a view of the file of their own, whose warnings are not
among the document's. A view that has warned is closed, and a document opens at most 8.
What was read stays; a state or a `/Group` that would need a ninth view is
`unreadable`, and the detail says so.

The fill colour is PDFium's, for the text object it makes of each operator that
shows a string. The operators pdfacts reads on QPDF's tokens and PDFium's text
objects are taken one for one, in content order. Where their numbers differ, or
two that are taken together begin more than a tenth of the text's size apart
(for text smaller than 0.02 units, more than 0.002 units),
every fill colour of the page is unknown, `engines-disagree`. (PDFium cuts the
widths of a font to whole thousandths, so that text placed by the text before
it drifts; measured, PDFium 161.0.8216.0.) Where the content sets a pattern
colour, or a colour space that is one, anywhere on the page, PDFium has no colour
that can be used, and every fill colour of the page is unknown, `unreadable`; so
it is where a colour space the content names cannot be read, and where the two
engines may read the content of the page, or of a form it draws, differently:

- a byte 0x0B, 0x80 or 0xFF outside strings and comments, which one of them takes
  for white space;
- a name of a colour space or of an XObject of more than 84 bytes, which PDFium
  may cut;
- a `Do` whose name stands for nothing, or for what only one of them takes for a
  form;
- an inline image, unless its header holds nothing but a width, a height and what
  does not change its length (`/ImageMask`, `/BitsPerComponent`, `/Decode`,
  `/Interpolate`), and its data is as long as that size needs. The engines look for
  the end of an image in different ways. Each key may come once and is spelled
  without `#`, a number has digits only, nine at most, an array holds `0`, `1` and
  spaces, no comment stands between them, and white space stands on both sides of
  `ID`;
- a content stream, or one of several, with a filter that nothing comes out of:
  PDFium reads the encoded bytes in its place. It costs nothing where only white
  space comes before it and no word of those bytes can be an operator, as in the
  empty `/FlateDecode` streams that writers put first.

One case is not seen: a reference whose generation is not the object's, which
QPDF reads as null and PDFium follows (#220). Where the resources of a form are
given so, a name in it can stand for another form for each of them, and the
colour can be that of the other.

This limitation concerns the colour check itself. Rule A under "Object
identity" first makes the text unknown where it detects the generation
mismatch (#220). The colour check still cannot resolve a disagreement about
which object the cross-reference selects.

The colour spaces are read in another view of their own, with its own limit of 8.
The alpha of the fill colour is PDFium's and leaves out the transparency groups,
which the fill alpha has. An unknown colour leaves the text known. The colours are read only
for `glyphs()`: `words()` and `lines()` hold none and do not wait for them.

A `gs` sets the font and the size as `Tf` does, where its state has a `/Font`,
an array of a reference to a font dictionary and a number (ISO 32000-1, Table
58). That font is read where text is shown with it. Where a `gs` leaves unknown
which font is set, the font before it is not used: the text of the page is
unknown if a code is shown before a `Tf`, another `gs` or a `Q` sets a font, or
shown at a place a number of a `TJ` moved by that unknown size. That is so for
a `/Font` of any other form and for a `gs` with a name among operands it does
not take, or with more than seven, `invalid-in-file`, and for a state that is
`unreadable` as above. A soft mask that is `unreadable` does not cost the font of
its state. Another `gs` without a name, or whose name stands for no dictionary,
sets no font. Text at a
place a number of a `TJ` moved while the font of a `gs` was set is known only
where pdfacts reads that font too, for it may write vertically.
`TextRules.V1` has the size of such a `/Font` and the widths of the font set
before it, for PDFium reads the size alone (measured, PDFium 161.0.8216.0).

Where the descriptor of a Type 1, MMType1 or TrueType font, or of the
descendant of a Type 0 font, gives an impossible height, the box is made as
follows. A `/Descent` above 0 is read as its negation; one of 0 is kept. An
`/Ascent` at or below 0 is replaced by the top of the same descriptor's
`/FontBBox`: the larger of its second and fourth numbers, as a file may write
a rectangle's corners in either order. The top counts only where the
`/FontBBox` is an array of four numbers and the top is above 0. Where there is
none, the box of every glyph of the font is unknown, `invalid-in-file`, with
the detail "the font descriptor's /Ascent is not above the baseline, nor is
the top of its /FontBBox". No default heights are made up. A Type 3 font's
heights come from the font dictionary's `/FontBBox` through its `/FontMatrix`,
as before; a standard 14 font's AFM values are used where the descriptor gives
no `/Ascent` or `/Descent`, as before.

Reason: ISO 32000-1, Table 122, describes `/Descent` as a negative number, and
PDFium and MuPDF read a positive one as its negation. In a measurement of the
corpus for M4b (#121), fonts whose `/Ascent` is not above 0 gave boxes wholly
below the baseline (one file, 262 words), and fonts with a positive `/Descent`
gave boxes shifted up so that they cut the lower part of their glyphs (14
files). Decision of the maintainer, 2026-10-07.

The text of the page is unknown as a whole:

| Reason | Where |
| --- | --- |
| `not-read` | a font of another subtype than Type1, MMType1, TrueType, Type3 and Type0; a Type0 font whose `/Encoding` is not `Identity-H`, vertical writing among them; an encoding of another name than the three above; a Type 3 font whose `/FontMatrix` turns or skews; a code of a standard 14 font without `/Widths` whose glyph its AFM file lacks |
| `invalid-in-file` | an operator of text, `q`, `Q`, `cm` or `Do` with operands ISO 32000-1 does not allow; text shown before `Tf` or `gs` sets a font; `Tf` naming a font the resources do not hold; a font entry written against ISO 32000-1, among them `/Widths` without `/FirstChar` or not ending at `/LastChar`, and a simple font or a Type 3 font without `/Widths` that is not a standard 14 font; a form that draws itself; a form whose `/Matrix` is not six numbers |
| `unreadable` | QPDF warns while it reads the content (apart from relaxed duplicate-key warnings of #195, "Limits"), or warns that it mis-read an object of the file (apart from the relaxed duplicate-key warnings of #195, "Limits"); QPDF cannot decode a stream the text needs, the content's or a font's; a form deeper than 40 levels |
| `unreadable` | a number of more than 255 bytes in the content or in a form it draws, of which PDFium reads 255 (#220) |

The words and lines of `TextRules.V2` are made of its glyphs by the rules of
the first rule set, the steps and thresholds the same, with two differences.
A word's text is its glyphs' text as it is, U+0002 included, which is no
marker here. A line's box holds, besides its words' boxes, the boxes of the
white space glyphs the rules put on the line, wherever on it they are: before
its first word, between its words or after its last, the tabs and spaces
after a label among them. White space on a line of no word is in no line.

`glyphs()`, `words()` and `lines()` called one after another read a page once
for one rule set: the last page read is kept with its rule set, its glyphs,
words and lines, until another is read or the document is closed. Two
threads that ask for the same page at once may each read it. A closed
document raises `ClosedError`, and the deadline is checked, whatever was
kept.

With `TextRules.V3` the words and lines take the rotated glyphs too: every
glyph whose box is known takes part, and a line holds one direction — the
direction its first glyph has; a glyph whose direction turns from the
line's by more than a glyph stays upright (one degree) begins a new line,
which then holds its direction. The corpus's 2572 rotated glyphs (measured,
2026-10-10: 2510 at 90°, 49 at 180°, 6 at 270°, 6 at 1.82°, 1 at 13°) join
the words and lines of `TextRules.V3` — 155720 words and 32099 lines
against V2's 155329 and 31950, which pass the rotated glyphs over; the
steps and thresholds are the same for both, and text of one direction
groups exactly as V2 groups upright text. `TextRules.V3`'s glyphs are
`TextRules.V2`'s; `V1` and `V2` are unchanged.

Where every value from QPDF is unknown ("Object identity"), the glyphs of
`TextRules.V2` are that unknown, and so are its words and lines. The codes
count against `max_items_per_page`, white space among them, and
`max_forms_per_page` is checked first, as for the first rule set. No value
takes the C library's trigonometry.

Where the pages QPDF found are not the objects the file's page tree lists,
a page object listed twice among them, the glyphs, words and lines of
`TextRules.V2` and `TextRules.V3` are unknown as a whole, reason
`unreadable`, as the other readers of QPDF's view are (#688).

Reason: PDFium's text interface leaves out the white space after a label,
which shapes the line it is on, and its advance boxes reach to the ink. The
text probe of M4b measured the second rule set's glyphs against the first's
(`ROADMAP.md`); the box scaled to span one size is the approach of the engine
the first consumer used at the time, measured, not copied (`docs/provenance.md`).

## Searching text

`find_text(document, page_index, text, *, rules=TextRules.V2,
join_hyphens=False)` searches the selected layout in content order. Each
line contributes its `Line.text`, with one space between words. One space
separates adjacent lines. V1 leaves out turned words, so a phrase absent
under V1 may be found under V3, which includes rotated lines.

The query may contain at most 4096 code points before stripping. Tabs, line
feeds and carriage returns count as white space. Every other control
character (Unicode category Cc) raises `ValueError`. Strip leading and
trailing white space and replace each
remaining run of white space by one space. An empty result raises
`ValueError`. Compare code points exactly, without case folding, Unicode
normalisation, ligature expansion or diacritic folding. Take the leftmost
match and continue after it. No matches gives an empty tuple.

By default line-end hyphens remain. With `join_hyphens=True`, remove a
final hyphen glyph and the space before the next line, if there is one.
V1 recognises U+0002, written as "-" in the word. V2 and V3 recognise
U+002D and U+00AD. This is a search option and makes no claim about the
author's intent.

Each `TextMatch` keeps the page index and the chosen rule set, including
V3. Its indices refer to `glyphs()` under those same rules. Inserted
spaces and removed hyphens contribute no indices. A glyph covering
several characters contributes once per match even for a partial match.
Each contributing line gives one user-space quad in line order. Take
corners 1 and 4 from its first matched glyph. Use corners 2 and 3 from
its last, reversing their order if the transverse edges point to opposite
sides of the baseline. If the edges cannot be paired reliably or the quad
crosses itself, return `Unknown(unreadable)` naming the line and endpoint
glyphs. A zero advance is allowed.

An unknown lines result passes through. If any line has unknown text,
return `Unknown(unreadable)` naming the first such line, counted from
zero. Before joining hyphens, check that every glyph belongs to a word
on a line. Exempt proven white space even when its quad is unknown.
V1 and V2 also exempt a glyph known to be turned only when both its
text and its quad are known. Any other omission makes the whole answer
`Unknown(unreadable)`, naming the glyph index and cause.
An unknown matched quad likewise makes the whole answer unknown.
The readers' limits and deadline checks apply.

## Appearance streams

Path and image facts include what annotation and widget appearance streams
draw. Each fact states whether it came from page content or from an appearance.

Reason: without appearance streams only 54% of the check boxes in the corpus
were found.

## Paths and images

Paths and images are facts in user space, like every fact. A path is a list of
subpaths. A subpath is a move and the segments that follow it, lines and
curves, a curve given by its two control points and its end; it ends before
the next move, or with a segment that closes it. `h` ends a subpath, and a
line or a curve after it begins a new one where the closed subpath began (ISO
32000-1, 8.5.2.1); PDFium gives no move there, so the new subpath's move is
put at that point.

Each subpath has a shape, by the first of these rules that applies to its
segments in user space:

| Shape | When |
| --- | --- |
| curves | a curve is among its segments |
| line | a move and one line, the line not closing the subpath |
| rectangle | a move and four lines, the last line ending at the move, closed or not, the edges alternating between keeping y and keeping x; its `rect` is the smallest rectangle that holds the four corners |
| quad | a move and four lines, the last line ending at the move, that are no rectangle; its `quad` holds the four corners in the order they are drawn |
| polyline | anything else, a lone move included |

The four corners are the point of the move and the ends of the first three
lines; the edges run from each corner to the next and from the fourth back to
the first.

Two numbers are one where they differ by at most 0.001 plus a millionth of the
larger magnitude of the two. Two points are one where their x and their y are;
an edge keeps x or y where its two ends' x or y are one. A caller that needs
other rules keeps the segments.

Reason: PDFium turns `re`, `m l l l h` and `m l l l l h` into the same five
points, the last segment closed, so no rule can tell them apart. PDFium keeps
coordinates as 32-bit floats. Near 14400 units, the largest page ISO 32000-1
recommends (Annex C), they lie about 0.001 apart; anywhere, at most 2^-23 of
the magnitude apart, and coordinates can lie far beyond the page.

`paths(document, page_index)` and `images(document, page_index)` give what
PDFium interprets for the page, in drawing order: its content, each form where
it is drawn, then the normal appearance of each annotation in `/Annots` order.
They give it whether or not a rendering shows it: hidden and NoView
annotations, pop-ups and widgets too. Paths and images share one drawing
index. A fact from an appearance carries the annotation's reference and its
`/F`, 0 where it has none; a fact from the content carries neither. The values
come from PDFium, which gives each object's points in its own space and its
matrix composed through the forms that hold it; pdfacts composes the matrices
in 64-bit floats. The deadline is checked when either function begins.

An appearance's graphics are used only where the engines agree on it. QPDF
selects the normal appearance PDFium would draw (`/AS`, else `/V`, else the
`/V` of `/Parent`, else `/Off`); the text PDFium gives for the annotation's
normal appearance must equal that stream's data, each byte read through
PDFDocEncoding as PDFium reads it, and the flags must agree, modulo 2^32, an
absent `/F` as 0. An `/F` that is not an integer is not compared, and one that
is not an integer from 0 to 2^32 - 1 leaves the facts' flags unknown,
`invalid-in-file`. Where the engines do not agree, every fact of the
annotation is unknown, `engines-disagree`. Where QPDF selects no appearance,
PDFium must draw none; it draws an appearance it generated for an annotation
that has none only in a document that rendered the page, from which no fact is
read ("Rendering"). Where QPDF cannot tell which appearance PDFium draws, and
where QPDF cannot decode the appearance stream, the annotation's facts are
unknown. An annotation whose facts are unknown is given as one path and one
image, each of its own drawing index, with the annotation's reference and
every value unknown with the reason, its flags included. Where PDFium draws an
annotation that has no `/Subtype` to name it by, or an empty one, the page's
paths and images are unknown.

A mis-read warning alone does not make the page's paths and images unknown as
a whole. Where it leaves an appearance undecided, the annotation's facts are
unknown as above. An empty answer means PDFium draws nothing of the requested
kind. It does not certify that QPDF read all of /Annots. The page's pattern check
and appearance selection share one fresh prepared QPDF view for the call
(the pattern check first). Where QPDF warns in that shared selection view,
while preparing it, during the pattern check or while selecting appearances,
that it mis-read an object, every appearance of that page is undecided, so
each appearance's facts are unknown as above whichever order `/Annots` has. Each content's and each
appearance's colours are read in fresh prepared views of their own, so a
warning QPDF gives once per view is heard the same way on every call whatever
was read before, and a warning heard in a content's or an appearance's own
colour walk leaves only that content's or appearance's colours unread (#243).
Those fresh views still get the same prepared state without repeating its
Python checks — only for files that pass open's page-tree and object-stream
checks and whose unprepared view gave no warning at all at open up to and
including that preparation, relaxed duplicate-key warnings of #195 included
(warnings heard at open are handed to the document in this order:
the walked view's warnings first, then the unwalked view's): for them open()
records during its one page-tree preparation pass which page-tree objects
and object streams file-level preparation loads and in what order, without
a second page-tree walk, and each fresh view loads just those objects and
streams in that order before its walk. Every other file runs full
preparation on each fresh view as on #243, so a damaged object not listed in a
plan can never silence its warning (#277).

An appearance is placed on the page as ISO 32000-1 (12.5.5) places it: its
`/BBox`, transformed by its `/Matrix`, is scaled and moved onto the
annotation's `/Rect`, and each point goes through the `/Matrix` and then that
placement. A `/Rect` or `/BBox` that is not four numbers, a `/Matrix` that is
not six, a box without area and a placement that is not finite leave the
annotation's facts unknown, `invalid-in-file`.

| Value | Where it is unknown |
| --- | --- |
| fill and stroke colour | where the content, or a form it draws, selects a pattern colour space or sets a pattern colour (PDFium then reports a colour of its own): a side of a path whose colour QPDF does not read as PDFium reports it (the rules follow the table), and every colour of the content where QPDF cannot take its paths one by one with PDFium's; where QPDF cannot read that content or warns that it misread an object of the file, and where the pattern check reads a name without bytes from the content ("Text strings and names"; measured, 2026-10-03), every colour of the content; and where PDFium gives no colour. |
| line width, dash | where the transform does not scale every direction alike: its two scales differ by more than a thousandth, or the cosine of the angle between its two directions exceeds about a thousandth; elsewhere they are given in user space, scaled by the geometric mean of the two scales. A negative width or dash length and a dash of zeros are `invalid-in-file`; a transform that makes every dash length 0 leaves the dash unknown |
| points | where a point is not finite in user space, `invalid-in-file` |
| cap, join, draw mode, points, matrix | where PDFium gives none |
| an image's values | where PDFium gives no metadata, all of them but its corners; its colour space and bits per pixel where PDFium cannot decode it (it reports 0 bits per pixel), an image in a pattern colour space among them; a pixel size outside 1 to 2^31 - 1 is `invalid-in-file` |
| written_as | where QPDF's walk refuses the content (`unreadable`), or its paths do not agree with PDFium's (`engines-disagree`); `not-read` for a subpath a caller builds |
| everything of the page | where a form in the page's content lies deeper than PDFium reads forms, 40 levels |
| everything of an annotation | where a form in its appearance lies deeper than 40 levels |

Each `Path` also says how it was drawn (`written_line_width`, `matrix`,
`form_depth` and `clip_count`). For a `Path` that caller code builds itself
these four are `Unknown` with reason `not-read` by default. None of them
changes the other facts of `paths()`.

- `written_line_width` is the width of the stroke before any matrix, as PDFium
  reads it in the path's own space. It is 1.0 where the content sets no width,
  the initial value of the graphics state; it is None where the path is not
  stroked. It is unknown, `unreadable`, where PDFium gives no line width or no
  draw mode for the path, and `invalid-in-file` where that width is negative.
  Unlike `line_width`, it is not scaled by any matrix, so a transform that
  leaves `line_width` unknown by scaling unevenly leaves `written_line_width`
  known.
- `matrix` (`Path.matrix`) is the `Matrix` from the space the path was written
  in to page user space, the forms around it included. For a path in an
  appearance, `Path.matrix` also includes the appearance's `/Matrix` and its
  placement from `/BBox` onto `/Rect`, as the path's points do. Applying
  `Path.matrix` to a point of the path as written gives the point in user
  space. `Path.matrix` is unknown, `unreadable`, where PDFium gives no matrix
  for the path or for a form that holds it, or where that matrix is not finite.
- `form_depth` is how many forms lie between the page's content, or the
  appearance, and the path: 0 for a path of the page's own content or directly
  in an appearance, 1 inside one form, 2 inside a form drawn by that form, and
  so on. Where a form lies deeper than PDFium reads forms (40 levels), the
  page's or the annotation's facts are unknown as the table above says.
- `clip_count` is how many clipping paths apply to the path, as PDFium counts
  them: `FPDFPageObj_GetClipPath` on the path object and
  `FPDFClipPath_CountPaths` on what that gives, where `-1` (PDFium's answer for
  an object with no clip path) is given as 0. It is unknown, `unreadable`,
  where PDFium gives no clip path handle or a negative count other than `-1`;
  a failure of one path's clip count never stops `paths()` or changes another
  fact of the path. The clips themselves are not read and not applied: a path
  is given as the content draws it, and a clipped path may be visible in part
  or not at all. `clip_count` follows these rules for what PDFium counts:

  - **No clip.** A path with no clip entries has `clip_count` 0.
  - **Text clips.** Text shown in a text-clipping render mode (`Tr` modes 4 to
    7, where `Tr 7` adds text to the clipping path without painting it) with a
    font set, and still in a text-clipping mode at `ET`, is held by PDFium as
    text entries in the clip rather than path entries: a text clip (`Tr 7`) is
    not counted, and text in other `Tr` modes sets no clip.
  - **Text clip prevents dropping.** While text clips are on a path's clip
    state, the single-rectangle drop under **Containing rectangle dropped**
    does not run, so a lone rectangle entry is still counted there even though
    the text clips themselves are not.
  - **Containing rectangle dropped.** After a content stream is read, PDFium
    removes the whole clip state of a path object when that object has exactly
    one clip entry, no text clips, that one entry is a rectangle with sides
    parallel to the axes where it is held, and that rectangle contains the
    path's box, edges included. Such a rectangle clip that contains the path's
    box is not counted: `clip_count` is 0. The path's box is its bounds as
    PDFium holds them (including its stroke width where the path is stroked);
    for an unstroked filled rectangle it is that rectangle's own bounds.
  - **Rectangle clip merge.** Adding a clip entry with `W` or `W*` (`W*` counts
    the same as `W`) first looks only at the immediately preceding clip entry,
    if there is one. When that preceding entry is a rectangle whose box
    contains the bounding box of the new clip path, PDFium removes that
    preceding entry and then appends the new one. So an inner rectangle inside
    an outer rectangle replaces the outer one, while one that sticks out of it
    leaves two entries; a rectangle followed by a triangle whose box fits in
    it is replaced by the triangle; and a triangle followed by a rectangle
    keeps both.
  - **Non-rectangle clip kept.** A clip entry that is not a rectangle (such as
    a triangle) is kept as its own entry and is not removed by the drop in
    **Containing rectangle dropped** even where it contains the path's box.
  - **Empty path at W.** `W` or `W*` on an empty current path sets no clip and
    adds no entry.
  - **Move-only path at W.** `W` or `W*` on a current path that holds only a
    move (`m`) adds one degenerate entry (a zero-size entry at the origin of
    the space compared, which PDFium does not treat as a rectangle here), so
    it counts as one entry and is not dropped or replaced as a rectangle.
  - **q and Q.** `q` saves the current clip state (entries and text clips) and
    `Q` restores what `q` saved; a `Q` with nothing saved changes nothing.
  - **Form and appearance /BBox.** For a path directly in a form's content or
    in an appearance stream, its clip list starts with the form's or stream's
    `/BBox` as one rectangle entry (where `/BBox` is written), to which the
    merge and drop rules above apply. For a path of the page's own content the
    clip list starts empty; a page's `/MediaBox` is not a clip entry.
  - **Clip around Do.** A clip set before `Do` in the caller is held on the
    form's own page object and not on paths inside that form. Paths in the
    caller's content before and after `Do` keep their own clip list across
    `Do`.
  - **Coordinates compared.** Containment is tested on the coordinates PDFium
    holds the clip and the path's box in: page coordinates for a path of the
    page's content; the form's coordinates for a path directly in a form (its
    `/BBox` through the form's `/Matrix`, and inner paths and clips through
    any `cm` in the form and then `/Matrix`, without the caller's `cm` around
    `Do`); and the appearance stream's own coordinates for a path directly in
    an appearance (with `cm` in that stream, before the appearance's `/Matrix`
    and its placement on `/Rect`).

Every colour of a content is unknown also where QPDF takes into a dictionary
or an array of the content what PDFium reads as content, as "Limits" sets out
(#297): what PDFium reads there may set a pattern colour that QPDF does not
see, as PDFium reads `[ [ 1 ] /Pattern cs /P scn ]`. The paths themselves,
their points and their states, are PDFium's and stay known unless the operand
check below or another rule makes them unknown.

`written_as` of a subpath is `rectangle-operator` (`SubpathSource.RECTANGLE`)
for one the content wrote with `re`, and `segments` (`SubpathSource.SEGMENTS`)
for one written with `m` and the operators after it or begun after a close
without `m` (`h`, or a closed `re`); a subpath begun after a close begins where
that subpath began, as its move is placed above. A subpath a caller builds
without it has Unknown, `not-read`. `shape`, `rect` and `quad` do not depend on
it. QPDF reads it in its own walk of the content, separate from the walks of
colours and of the pattern check and on QPDF views opened for that call
alone: nothing that walk reads or any warning QPDF gives it changes a colour,
a glyph, or a warning, `images()` runs no `written_as` walk at all, and no
object QPDF resolved or warning it spent on one walk's view is reused by
another walk. A call's clean view serves its walks only while every walk on
it has returned paths with no warning: a walk that warns, refuses or fails
retires that view before the next walk, which opens a new one, and the view
of a call is closed when the next call opens its own view or when the
document is closed. Only `pikepdf.PdfError` and `EngineFailure` from closing
retired views are contained (`MemoryError` and programming errors propagate);
while such a failed close leaves a retired view unclosed, walks give
`written_as` unknown without opening new views until a retry at the next
call or at `close()` closes it. Colours and the
pattern check are asked as stated below, in the order they are asked without
`written_as`. The walk is made for page content
and for each appearance alike, forms where they are drawn, where PDFium gives
a path, and its results are kept for that one call only. PDFium's paths and
QPDF's are taken one for one in drawing order: painting, number of paths and
the first point of each, and number of subpaths of a path and the first point
of each, must agree within the tolerance the colours use, and an `re` origin
must have in PDFium's segments a move and four straight line segments with
only the last closing back to the move's point. Where they do not, or the walk
refuses the content or QPDF warns on it, `written_as` is unknown with the
reason in the table and no other fact changes.
For `written_as` the walk looks up no pattern colour (colours keep every rule
stated below, among them that any `0x0B` and an inline image refuse them); a
byte `0x0B` refuses the walk only outside a string (literal with nested
parentheses and escapes, or hex; a `%` comment runs to CR or LF, opens no
string by a parenthesis in it and hides no `0x0B`, so a `0x0B` in a comment is
outside a string). An inline image refuses the walk unless both engines end it
at the same byte (the inline image rule of "Glyphs, words and lines", measured
from the offset of the image's own `BI` token), a `BI`, `ID` or `EI` outside it
refuses too, and an inline image left unfinished at the end of a stream (still
in its header, after `ID`, or after its data before `EI`) refuses it too. Where
a part of a page's `/Contents` is no stream to QPDF, the walk refuses the
content. So does a content stream, or any part of a page's `/Contents` array,
that decodes to nothing while its raw bytes hold words PDFium would read as
operators (the rule `_read_alike` states: no such raw bytes, or raw bytes with
no operator word and nothing before them). And so does a `Do` name whose lookup
in QPDF does not follow the file's written references: every reference along
the lookup — from `/Resources` where it is inherited (the page and its
ancestors) through a form's own `/Resources` and `/XObject` to the name's
entry, and each `/Parent` step of that inheritance — must resolve to the very
object number and generation the file writes (checked against the file's raw
bytes at its xref offsets, not against QPDF's resolved values, which turn a
reference to a missing generation into a placeholder), QPDF must have found
the name in the resource dictionary the file names rather than a fallback,
and an entry naming a non-dictionary is never a drawn stream. A form drawn
with such a resource mismatch refuses its walk whatever shape PDFium draws.
Two more decode and dictionary differences refuse the walk without trying
to verify every encoding (refuse first): a `Do` operand name or a name in raw
PDF dictionary bytes (or a duplicate key in such a raw dictionary) holding
any byte outside printable ASCII `0x21` to `0x7E`, whether that byte was
written literally or as a `#XX` escape (page dictionaries including nested
inline `/Resources` and `/XObject` dicts, `/Resources` and `/XObject` dicts,
stream dictionaries and colour-space names in the content are checked). And
every `/Filter` and `/DecodeParms` entry of a decoded stream (a lone
`/Contents` stream, each `/Contents` array part, each form stream drawn and
each appearance stream walked) is verified only when every value in it is
direct: a name, a number, or a direct array or dictionary of those (checked
against the file's raw bytes and QPDF's reading of those direct values). Any
indirect reference anywhere inside them, at any depth — and any other value
such as `null`, a string or a boolean — refuses the walk without following
references and without generation checks; an inline `/DecodeParms`
dictionary such as `<< /Predictor 1 >>` is direct and stays known. On top of
direct-only values, `/Filter` and `/DecodeParms` must also match in shape.
An absent `/DecodeParms` means default parameters for every filter, whether
`/Filter` is a name or an array; both engines read it that way. The rule:

- a name filter, with `/DecodeParms` absent or a dictionary;
- an array filter, with `/DecodeParms` absent or an array of the same length;
- no filter, with no `/DecodeParms`.

Anything else gives `Unknown` (`unreadable`). This applies to the streams the
walk reads and to every object stream container. Two more checks run on those
streams and containers (#169). First, `written_as` is known only when
a valid PDF header (`_HEADER`, `%PDF-x.y` with digits) starts at byte 0: a
prefix or a non-version header line at byte 0 makes `written_as` `Unknown`
(`unreadable`) for every subpath in the document, and `/Filter` and `/DecodeParms` must be present identically in the
raw dictionary and QPDF's — a key present in only one refuses before any value
is fetched. Second, every numeric token in a raw `/Filter` or `/DecodeParms`
value (sign and decimal point included, at any nesting depth in arrays and
dictionaries) must be at most 10 bytes long; a longer token gives `Unknown`
(`unreadable`). The object-stream header pairs and the
page's `/Contents` references are read with at most 10 digits per number
(the header pairs of every object stream container slot at container
precheck before any compressed entry is trusted, and the page's `/Contents`
value, the body of an indirect `/Contents` array and every array member, with
QPDF's array and every stream member bound to the written object number and
generation and an indirect array bound to its reference); other references
the walk follows must resolve in QPDF to the generation written, and a
reference token PDFium may cut short is not read as a reference, so the walk
refuses. Any failure of these gives `Unknown` (`unreadable`). Before any resolved value is
followed, every object stream named by a type-2 cross-reference entry is
checked: its container must be an uncompressed type-1 stream object at
generation 0 whose own `/Filter` and `/DecodeParms` pass the direct-only rule
and the shape rule above. If any object stream container fails that check,
`written_as` is `Unknown` (`unreadable`) for every subpath in the document, even
on pages that never read an entry of that container. Neither a Pattern colour space with
a base nor a pattern whose colour QPDF does not read as PDFium reports refuses
the walk. A move alone still refuses it. A path whose construction would hold
more than 20,000 subpaths in the walk's temporary list of one path's subpaths
also refuses the walk.

`paths()` gives one `Unknown` with reason `invalid-in-file` for the whole page
where QPDF's reading of the content finds one of the operators below with
operands that are not what ISO 32000-1 allows in **type and count** (type and
count only: no value range is applied and no sign or zero rule is added to
`w`; the detail of the `Unknown` is `<op> with operands ISO 32000-1 does not
allow` for that operator `op`). The operators and operands checked are: `w`
(one number); `J` and `j` (one whole number each — an integer or a finite
whole-valued real such as `1.0`; PDFium renders `0.0`, `1.0` and `2.0` on
`J` and `j` pixel-identically to `0`, `1` and `2`, substituting nothing,
measured on PDFium 161.0.8216.0); `M` (one number); `d` (an array
of any number of numbers and a number, with no count cap); `g` and `G` (one
number); `rg` and `RG` (three numbers); `k` and `K` (four numbers); `cs` and
`CS` (one name); `sc` and `SC` (one to four numbers); `scn` and `SCN` (any
number of numbers — a DeviceN space may have more than four components — with
an optional trailing name, at most one name); `m` and `l` (two numbers); `c`
(six numbers); `v` and `y` (four numbers); `re` (four numbers); `cm` (six
numbers); `Do` (exactly one name — a `Do` whose operands are not exactly one
name is itself a fault here); and `h`, `q`, `Q`, `S`, `s`, `f`, `F`, `f*`,
`B`, `B*`, `b`, `b*` and `n` (no operands). Operators outside this list,
text operators and inline images are not checked by this rule. The operands
of an operator here are those QPDF collects since the previous operator (the
count is the total number of them; at most seven are passed to the callback),
so tokens written before an operator count toward its operands: a bare
string before `m` gives `m` three operands, and `[1 0 R] 1 2 3 4 5 6 7 /X Do`
gives `Do` nine operands, not one name. `0x80` and
`0xFF` are read as white space in this scan, as PDFium reads them, by parsing
a copy of the stream's decoded bytes with each of those two bytes replaced
by a space where any is present (the space replacement does not change the
length of strings or comment lines). Such a copy of a stream is made at most
once per `paths()` call in the scan's scratch document, however many times
the form is drawn.

A raw byte `0x0B` splits tokens for QPDF, which takes it for white space, where
PDFium does not take it for white space. In the same copy for this scan, every
`0x0B` byte is replaced by `0x01` as well, a byte that is white space for
neither engine, so QPDF's parser on the copy does not split tokens at `0x0B`
either. Byte lengths, string lengths and inline image offsets do not change.
Where QPDF read two tokens across `0x0B` — such as `3` and `w` in a stream
writing `5 w 3`, then `0x0B`, then ` w 10 10 30 30 re B`, which QPDF reads as
`3 w` while PDFium draws with line width 0 — the scan now finds `w` with
operands it does not allow (there `w` with no number operand) and gives
`Unknown` with reason `invalid-in-file` and detail `w with operands ISO
32000-1 does not allow`. A `0x0B` byte right after `w` (`3 w` then `0x0B`)
likewise joins `w` into another token in the copy, which the scan does not
check — as PDFium also read no `w` there — and leaves the page's answer
unchanged (line width stays 1.0 on `3 w` then `0x0B` then ` 10 10 30 30 re S`,
measured on PDFium 161.0.8216.0). The colour rules for `0x0B` in this section
are unchanged.

For the resource lookup of a `Do` only, a name read on the copy can hold
`0x01` in place of a raw `0x0B` of the stream. When the stream's decoded
bytes hold neither a raw `0x01` byte nor the escape `#01`, each `0x01` in a
`Do` name on the copy came from raw `0x0B` (raw `0x01` and `#01` are the only
other sources of a decoded `0x01` in a name, and neither is rewritten by the
copy's byte replacement): the name is then looked up in `/XObject` with each
such `0x01` read back as `0x0B` — the name PDFium reads — in the drawing
context and its fallback. A `Do` name on the copy with no `0x01` is looked up
by its bytes unchanged (a name written `/X#0B` therefore looks up the name
holding `0x0B`). Where the decoded stream holds raw `0x0B` together with a
raw `0x01` byte or `#01` and a `Do` name on the copy contains `0x01`, the scan
cannot tell which original byte that `0x01` stood for and refuses the page:
`paths()` gives whole-page `Unknown` with reason `unreadable` and detail
`QPDF cannot read the content to check path operands` (as for an exception in
that scope's scan). The copy, its byte lengths and every other operator's
check do not change.

The rule runs on **every page**, whatever `page_uses_pattern` answers
(`True`, `False` or `None`). It covers the page's content (its `/Contents`
parts joined with a space as PDFium joins them) and the form XObjects it draws
by `Do` down to 40 levels (a `Do` is followed into a form only when its one
name operand names a form stream in `/XObject` of the drawing context with
fallback to the page's resources), and each selected normal appearance stream
of the page's `/Annots` entries (selected as in `appearances()`) and its `Do`
forms within 40 levels. A selected appearance that is not a stream, and any
unselected state of `/AP /N`, is not scanned. On a scope that **sets a pattern
colour** — the page's scope when `page_uses_pattern` is `True`, or an
annotation's own appearance scope when that appearance's `uses_pattern` is
`True` (an annotation is judged by its own appearance's flag, never by the
page's pattern flag) — a fault in one of the **colour operators** (`g`, `G`,
`rg`, `RG`, `k`, `K`, `cs`, `CS`, `sc`, `SC`, `scn`, `SCN`) is **exempt**: the
scan notes the first such fault of the scope and **continues past it**,
stopping only at the first fault in a listed **non-colour** operator. An
exempt colour fault keeps the documented answer of the colour rules above
(the colour rules speak only of colours) and is skipped when findings are read, so it
never hides a later non-colour fault — whether later in the same scope or
in a later scope. A fault in any non-colour listed operator — including line
width `w`, `cm` or geometry `m`/`re` — gives whole-page `Unknown`
`invalid-in-file` on every page, pattern or not, and on an annotation's
scope whatever colour outcome the pattern rules above give that annotation.
On a scope that does not set a pattern colour, a colour-operator fault is
not exempt, and the first fault in scan order of that scope applies.

The scan runs in a fresh QPDF view of its own prepared with `_prepared(view)`
(like the text view), never in `_unwalked` or a shared view, and is closed in
`finally`. Warnings QPDF gives when opening and preparing that view are
drained before scanning, as in the text view, and every warning drained from
it (and from its scratch streams) stays in local lists, never entering
`Document.warnings` (`self._warnings`) or changing another fact. Warnings
during the scan — a mis-read warning or a content parse warning included —
are likewise drained and discarded locally and **leave the page to the
answer the rules above give**: a mis-read warning alone does not make the
page's paths and
images unknown as a whole (the paragraph above in this section), and a
content parse warning is not made a refusal here either (boundary below).
**Only an exception in the scan** during that scope's scan (for example a
stream QPDF cannot decode while reading its bytes, or a failure to open,
prepare or read the page of the scan's view) makes that scope `unreadable`
with detail `QPDF cannot read the content to check path operands`, giving
`paths()` one whole-page `Unknown` with reason `unreadable` (regardless of
pattern colours) — **except** that an `unreadable` finding of an
annotation's scope is skipped where that annotation's facts are already
unknown by the rules above (for example where QPDF cannot decode the
appearance stream): there the annotation's documented placeholder — one
unknown path and one unknown image beside the page's facts — stands.
Among findings, non-skipped `unreadable` findings take precedence in scan
order, then the first non-exempt `invalid-in-file` finding in deterministic
scope order (page scope first, then selected appearances in `/Annots`
position order, and within a scope its noted first colour fault before the
non-colour fault that stopped its walk); colour-exempt findings are skipped
while looking for that first non-exempt fault, so a non-exempt fault in
another scope still makes the page unknown. `images()` neither runs this
scan nor changes its answer, and `paths()` keeps an earlier whole-page
`Unknown` from the checks above where it already fails before giving paths.

Where QPDF stops at a parser limit with content left unread ("Limits",
#311), the pattern check leaves every colour of that content unknown.
The operand scan raises an exception at such a stop, so the same rule for
an `unreadable` scope applies even when QPDF saw no faulty operand.

The scan handles hidden operators and inline image data differently.

- **Content parse warnings and hidden operators (#297 and #317).** A
  content parse warning alone leaves the operand scan's answer unchanged.
  The scan uses the check in "Limits" (#297) on the bytes it scans for
  operands. Where PDFium ends a dictionary or an array before QPDF does
  and reads an operator in the part QPDF takes into the operand or into
  the null it reads for an unclosed operand, the scan raises an exception
  in that scope. This applies even when QPDF gives no warning, the
  operator is outside the list above or its operands are valid. The rule
  above for an `unreadable` scope applies, including the exception for
  an annotation whose facts are already unknown.
  For `<< 1 n 5 w (3) w 10 10 30 30 re B`, `paths()` gives one `Unknown`
  for the page with reason `unreadable` and detail `QPDF cannot read the
  content to check path operands`. An unfinished `<< 1` after the last
  path hides no operator and by itself leaves that path known.
  `images()` is unaffected.
- **Inline image data ended early by QPDF:** QPDF ends an inline image's
  data at an `EI` token it reads while PDFium reads the data length its
  header declares. Where raw inline image data holds `EI` followed by
  operator-like bytes (for example ` EI (3) w `, or `0xFF` bytes around
  `EI`), the scan can find an operand fault in bytes PDFium draws as
  image data and refuse the page with `invalid-in-file`. Rare, and kept
  as a boundary here.

Where a pattern colour is set in a content, the colour of a path's fill, or of
its stroke, is known only where QPDF reads that colour as PDFium reports it.
QPDF reads the colour set last for that side by `g` or `rg`, or `G` or `RG`
for the stroke, with one or three numbers, each within 0 and 1, times 255 and
rounded half up; and black where none was set. Any other operator that sets a
colour or a colour space for the side — `k`, `cs`, `sc`, `scn` and their
stroke counterparts — leaves its colour unread. `q` and `Q` save and restore
what QPDF reads, a `Q` without its `q` is ignored; a form starts from the
colours where it is drawn, and what it sets ends with it; an appearance starts
from black. A form is read where PDFium draws it: its `/Subtype` the name
`/Form` or the string `(Form)`. The colour is known where PDFium reports the
one QPDF reads, red, green and blue, and that colour is neither of those
PDFium makes up for a pattern: the grey of 191 of a coloured tiling pattern,
and the white of a shading pattern or of numbers in a Pattern colour space,
which are not read anywhere in a content that sets a pattern colour, whether
QPDF sees that pattern or not; else it is unknown. A content selects a Pattern
colour space also where `cs` or `CS` selects `/DeviceGray`, `/DeviceRGB` or
`/DeviceCMYK` and its resources give `/DefaultGray`, `/DefaultRGB` or
`/DefaultCMYK` as one, which PDFium then uses, and where it selects an array
whose family is the string `(Pattern)` and a base follows; `g`, `rg` and `k`
set their colour as it is (measured).

The paths are those PDFium makes: one for each painting operator (`S`, `s`,
`f`, `F`, `f*`, `B`, `B*`, `b`, `b*`) whose path holds a rectangle, or a line
or a curve drawn from a current point; none for `n`, or for a line without a
current point (measured). The parts of a page's `/Contents` are read as PDFium
joins them, with a space between them, so that a comment at the end of one
part runs on into the next. Where a pattern colour is set, QPDF's paths of the
content, forms read where they are drawn, are taken with PDFium's one for one
in drawing order, and each must be painted alike, its fill mode and its stroke
as PDFium gives them, and start at the same point, which PDFium holds in
single precision: to a millionth of its value, or a ten-thousandth near 0.
Every colour of the content is unknown where QPDF reads more or fewer paths
than PDFium makes, stopping once it reads more, or a path painted otherwise or
from another first point; where a painting operator ends a path that is a move
alone, with or without `h`, of which PDFium makes a path or none by the caps
and the operator; where QPDF warns as it reads the content or a form it draws
(apart from relaxed duplicate-key warnings of #195, "Limits");
where it reads an operator ISO 32000-1 does not name (a token such as `1..5`,
which PDFium may read as a number), or one of those it reads for the paths and
the colours with operands PDFium does not take so (a move with a name, `n`
with an operand); where a content stream holds a raw byte `0x0B` outside every
string token's span, which QPDF takes for white space and PDFium does not. By
the consent of the maintainer of 2026-12-23 (#195, recorded in the issue
comment), a raw `0x0B` byte inside the byte span of a string token does not by
itself make colours unknown. The span is token-level on the decoded bytes of each stream on its own:
the page's content (its `/Contents` parts joined with a space as PDFium joins
them, read as one joined stream) and each form stream as it is drawn, so a
`0x0B` in one form's string relaxes only what that string's span covers. A
string token is a literal string `(...)` with nested parentheses and escapes
or a hexadecimal string `<...>` written outside an inline image (string
tokens within a `TJ` array or a `BDC` dictionary included). Strings in an
inline image's header never count as string tokens for this rule, and where
the stream holds a raw `0x0B` byte a `BI` outside strings refuses this rule's
relaxation: header strings and an unfinished inline image (a `BI` without
`ID`/`EI`) never hide a `0x0B` from the rule. Where the stream holds no `0x0B`
byte this rule changes nothing; QPDF consumes an unfinished `BI`
without `ID`/`EI` without emitting an operator, so the colours of such a
stream are read as they are without this rule. Every raw `0x0B` outside
a string token's span keeps the rule, also next to delimiters where the
engines were measured to read alike (the maintainer's rule: "outside a
string, the rule stays"). Byte `0x0B` inside inline image data is outside
string tokens, and inline images themselves still make colours unknown
regardless of `0x0B`. The text readers do not change: a string with a byte
`0x0B` gives the same `glyphs()`, `words()` and `lines()` values as before
("Glyphs, words and lines", including the bullet above that already counts
only `0x0B` outside strings and comments);
where it holds an inline image, or `BI`, `ID`
or `EI` alone (QPDF ends an image at the first `EI`, PDFium after the data its
dictionary declares); where `Do`, `cs`, `CS`, `scn` or `SCN` takes a name of
more than 84 bytes, which may be written with more than the 254 bytes after
its slash that PDFium reads; where `scn` or `SCN` sets a pattern that is not a
coloured tiling pattern or a shading pattern, or one with components; and
where a Pattern colour space with a base colour space is selected — PDFium
reports such a pattern's colour through the base colour space (measured).
Where the page's `/Contents`, one of its parts, or a form the pattern check
meets before it finds a pattern colour is an object stream's entry that QPDF
reads as a dictionary and PDFium as a stream ("Limits"), QPDF cannot tell
whether a pattern colour is set, and every colour of the content is unknown.

Reason: PDFium reports a colour of its own for a pattern colour, that pdfacts
cannot tell from a colour the file sets, and gives no colour space; QPDF reads
the operators that set a colour, and PDFium's report confirms each colour QPDF
reads (measured, 2026-10-06). Known gap: where QPDF and PDFium read the tokens
or the objects of a file otherwise without either one warning — PDFium takes
bytes 0x80 and 0xFF for white space, QPDF does not; PDFium takes `21 1 R` for
object 21 written as `21 0 obj`, QPDF for null; an object listed twice in one
cross-reference section ("Object identity") — an operator that sets a pattern
colour or a colour space, or a `Q` that restores one, can be hidden from QPDF.
Where PDFium then reports the grey of 191 or white for a path, its colour is
still unknown; any other colour PDFium reports there can be given as a known
one, as it reports for an uncoloured pattern or a Pattern colour space with a
base, or the colour it keeps where a Pattern colour space is selected without
a pattern, which paints nothing. The pattern check that decides whether a
pattern colour is set has the same gap where QPDF sees no pattern colour at
all: a content whose operators are set apart by 0xFF has its pattern colour
unseen by QPDF, and its colours given as PDFium reports them (measured,
2026-10-06).

The page's paths and images are unknown as a whole, with that reason, where
QPDF's values are all unknown, where the engines see the page differently
(its object number is unknown), where `/Annots` is not an array, and where
the engines count different annotations: without QPDF, an appearance cannot
be checked and a colour not judged ("Object identity" names this exception).

The entries of a page's `/Annots` are held to `max_items_per_page`, and so
are its paths and images together; above it the page is refused with
`LimitExceededError` before more is read. Where the paths and images exceed
it, reading stops at the first one beyond, and `found` is the limit plus one.

Not applied: clip paths and optional content; a path is given as the content
draws it. Not given: shadings painted with `sh`, the cells of patterns, the
glyphs of Type 3 fonts, text.

## Fonts

Fonts installed on the host are ignored. Only fonts embedded in the file and
the engine's built-in substitutes are used. This is the only policy in M1; the
parameter exists so that another policy can be added without changing the
interface.

PDFium's font configuration belongs to the process, so one process has one
policy. It is installed before the first document is opened, and
`engine_info()` names it in `font_policy`, because it changes the facts.

PDFium stands two variable fonts in for the fonts that are neither embedded nor
one of the standard 14, and leaves them as the glyph drawn last needed them.
Before each page is loaded, pdfacts measures both, and where they are not as it
set them, sets them again to the weight and width they have before anything is
drawn, as near as PDFium can be told; so what was read or rendered before, by
pdfacts or by other code in the process, does not change the glyphs of
`TextRules.V1` (#241). The limits:

- The measurement takes three glyphs of each font; a change it does not see is
  not set back.
- PDFium sets the fonts where it makes an outline it has not kept, and keeps it
  by glyph, weight, width and slant while a font that uses it is open. pdfacts
  makes one with a slant of its own, which it measures after: where as many
  slants in a row as it tries are already kept, as a file can write them, the
  page is not read (`EngineError`). The first time, a setting counts only where
  the measurement sees it change, in each of the two fonts, the sizes of the
  glyphs a setting to other weights made. The slants begin at a place of their
  own in each process.
- Where the font without serifs has no `/Widths`, `N` and `Ñ` are a thousandth
  of the font size narrower than in a process that has drawn nothing, and each
  moves the glyphs after it as far.
- What PDFium measures while it draws a page, the text of a pattern or of an
  annotation's appearance in such a font, is measured after what the page drew
  before it, and PDFium keeps what it drew: `render()` of such a page can give
  other pixels the second time.

Reason: 28 of 104 files gave different glyph facts on macOS and Linux. With
host fonts ignored, all 104 were identical on macOS arm64, Linux arm64 and
Linux x86_64, compared at 0.001 pt.

The text of `TextRules.V2` reads no font program but the clear-text part of
an embedded Type 1 program, for the encoding it declares. The metrics of the
standard 14 fonts and the glyph names it takes are Adobe's, extracted from the
Core 14 AFM files and the Adobe Glyph List and shipped with pdfacts
(`THIRD_PARTY.md`); no host font and no engine font is used.

## Object identity

An annotation is identified by page index and its index in the page's
annotation array. The object number comes from QPDF at the same index. PDFium
does not expose object numbers. The mapping held for all 7934 widgets of the
104 corpus files (7935 on the 109 files of the first measurement, five of
them test files).

The corpus contains no damaged files, and on a damaged file the two engines may
recover different page trees or annotation lists. Therefore the mapping is
checked at run time:

| When | Check |
| --- | --- |
| on open | both engines report the same number of pages |
| on open, before the object streams | both engines read the file as encrypted, with the same revision of the security handler (`/R`), or both as not. QPDF takes `/Encrypt` from the newest trailer only, PDFium from the newest trailer that writes it, so an update whose trailer leaves it out hides the encryption from QPDF, which reads the file as not encrypted, or cannot open it where it needs an object stream to find the pages, while PDFium decrypts it (measured). Where this does not hold, every value from QPDF is unknown for the document; the facts read through PDFium are given as usual, though PDFium may be the engine that reads the encryption wrongly, where the cross-reference gives it another encryption dictionary than QPDF (the known gap below; measured). The check compares `/R` only. Where the newest trailer writes `/Encrypt null` or a reference to no object, neither engine decrypts the file: both read the encrypted bytes, `open()` gives the facts of those bytes with nothing to say so, and `recover()` refuses such a file (measured) |
| on open | every object stream the cross-reference names can be read, and its header names every object once, never object 0, at the index the cross-reference gives. QPDF keeps the last of two objects with one number and finds an object by the number in the header; PDFium takes what sits at the index. Where this does not hold, every value from QPDF is unknown for the document |
| on open | the object offsets in an object stream's header lie before the end of its data, none is repeated, and they increase in header order. Where this does not hold, every value from QPDF is unknown for the document, `invalid-in-file` (#220) |
| on first need of a value from QPDF or of the document's warnings, cached (rule A) | refused (every value from QPDF unknown for the document, `engines-disagree`, with a detail saying what was found, while facts read through PDFium such as `visible_box`, `TextRules.V1` and rendering are given as usual) where any of these holds; excused as stated below. Excused (never refused by rule A): a run of 256 number characters or fewer; a run of number characters of any length lying wholly inside a single-line hex string (a `<` not preceded by `<`, then only hex digits, space, tab, form feed or NUL with no CR or LF, then `>`); a cross-reference entry at byte offset 0; and, in an object span, bracket or delimiter nesting, an unclosed string and a span ending before `stream` or `endobj` (those are not findings by themselves). Refused — (1) raw number-character runs: a run of PDF number characters (`0`-`9`, `+`, `-`, `.`) longer than 256 bytes anywhere in the file's raw bytes, in comments, literal strings and uncompressed stream data included; stated over-refusal boundary examples refused by this rule include an unfiltered RGB `#333333` image area of 86 pixels wide or more, a grey image's 257 equal pixels of value 48–57, an ASCIIHex image area on one unwrapped line, 300 dot leaders or 300 dashes in uncompressed comments/XMP/attachments, 512 zeros of a Type 1 font on one line and hex strings wrapped at 512 digits; (2) header, object span and object stream checks: PDF header origin starting after byte 1023, without `%PDF-x.y` there, or where QPDF gave its missing-header warning at open; an object stream holding compressed objects that does not decode cleanly; a header token of an object stream of more than 256 bytes (detail names the stream and token byte length; a token past 4,300 digits is refused at open as `invalid-in-file`); an uncompressed object of the latest cross-reference at non-zero offset whose span does not open with the matching `n g obj` header (PDF comments count as white space); a reference `n g R` in an uncompressed span or compressed slot whose number the cross-reference gives with another generation and not with `g` (signs and leading zeros read by value); or a number token of more than 256 bytes inside a compressed slot; (3) open-time mis-read warnings: where QPDF warned during `open()` (only warnings from `open()`, never from later reads) that it mis-read the trailer, the catalog, a node of the page tree or an object writing `/Kids` with `#xx` escapes decoded — EXCEPT from this open-warning check warnings ending `expected endobj`, warnings of a name with a stray `#` that QPDF keeps (in the trailer too), relaxed duplicate-key warnings of #195 and duplicated-key warnings generally. The verdict is computed once on first need and cached, so read order cannot change it |
| before a value from QPDF is used for a page or an annotation | the object at the same position is the same in both engines. For a page, PDFium not exposing object numbers, that means the same visible box, within 0.001, and the same rotation. QPDF's visible box is its media box, US letter where it has none it can use, intersected with its crop box, corners in order; its rotation is taken modulo 360, and a value that is not a multiple of 90 counts as 0. For an annotation: PDFium reads a widget at the same index, and the widget's own dictionary agrees: rectangle, flags, /T, /AS, /Parent, /V, /DV, /TU, /FT; the page's annotation counts are equal |

For this rotation rule a `/Rotate` that is not an integer, such as `(90)`, is
not a multiple of 90 either, so it counts as 0 under the same rule.

Rule A also applies when a name contains a raw `0x0B` or its slash
immediately follows that byte in the current trailer, the catalog or the
page tree (#316). QPDF takes the byte as white space. Where `/Count`
is followed by `0x0B` and `1`, QPDF reads a count of one and PDFium
reads a single name. The two engines can select different pages with the
same visible box, rotation and page count, without a warning from QPDF
(measured on a synthetic file). The check covers the trailer dictionary
of a table or cross-reference stream and the objects reached in the
page-tree walk, including indirect `/Kids` arrays, page dictionaries and
objects held in object streams. It skips comments, strings, stream data
and objects outside that walk. An escape `#0B` does not split a token.
The separate rules for names in content streams are unchanged.

When a check fails, the values that depend on it are unknown and the reason is
stated. Facts read through PDFium are returned as usual, except paths and
images, whose appearances cannot be checked without QPDF ("Paths and images").

The inspection is an exception to the check before a value from QPDF is used
for a page or an annotation: it reads through QPDF alone, and gives the pages
and the page and annotation index of an entry as QPDF reads them, unchecked
("Inspection"; decision of the maintainer, 2026-10-04).

No PDFium call gives an object number, so the check of the object streams is
made on QPDF's side alone. Measured: all 104 corpus files pass it; 93 of them
use object streams. All 104 pass the check of the encryption too; 14 of them
are encrypted.

Measured on both corpora (#220): none of the 168 corpus files that open
writes a number of more than 256 bytes or a reference with another
generation; the longest number is 16 bytes long, of 377437 references read.
Measured on both corpora with rule A as stated above (104 form files and
64 of 67 general files that open; all 171 inputs hash-verified): all 168
files that open have no rule A finding and give `trailer_size`, `glyphs(V2)`,
`paths()`, `images()` and warnings identical to those before the change
(comparison of `895875e` with `17a1561`). These include all 12 signed files
with zero-padded hex `/Contents` and the form-corpus file with entries at
cross-reference offset 0.

With the name check (#316), all 171 files in the two corpora opened or
failed to open as at `811262d`. The 104 forms and 64 general files that
opened gave the same trailer sizes, fields and warnings. On their 1,566
pages the references, geometry, `glyphs(V2)`, paths, images, annotations
and widgets were unchanged.

A known gap (measured): the cross-reference itself can make the engines
resolve one object number to different objects. An object listed twice in one
section is read by QPDF from the first entry and by PDFium from the last; an
`/XRefStm` in the oldest section is read by QPDF only. The check of the object
streams does not see this; those of the encryption and of the page count see
it only where the engines then read another revision of the security handler
(`/R`), or another number of pages. Where it happens to a page, QPDF's values
of the page can describe another object than PDFium's; no corpus file does it.
`recover()` writes such a file, and a file the check of the object streams
refuses, as QPDF reads it, without a note.

Reason: a wrong object number is worse than none. A later change to the file
would address the wrong object.

A reference (`PageRef`, `AnnotationRef`, `FieldRef`, `ObjectRef`, `GraphicRef`,
`GlyphRef`) is valid for exactly the bytes it was read from. The bytes
`recover()`, `decrypt()` or an `EditSession` give are another file, with
references of its own.

The `kind` of an `AnnotationRef` is the `/Subtype` as text, decoded for every
reader as names are ("Text strings and names"). So an annotation has equal
references in `annotations()` or `widgets()` and in `paths()` and `images()`,
but where a check above fails: `widgets()` then withholds the object number,
which is unknown there alone.

A field written directly into `/Fields` or a `/Kids` has no object number. Its
`FieldRef.path` tells it from others: its index in `/Fields`, then one index
for each `/Kids` on the way. Where a widget itself holds such a field, its
place in the field tree is not looked for, and `path` is unknown, `not-read`. A
field with an object number has no `path`.

References are equal where all their fields are, the detail of an `Unknown`
among them. Where a part is unknown, two equal references need not stand for
the same object.

A `GlyphRef` counts the glyphs its rule set reads, and names it in `rules`:
`TextRules.V1`, or `V2` for the glyphs of `V2` and of `V3`, which are the same
codes in the same order.

## Annotations

`annotations(document, page_index)` gives the annotations of a page other
than widgets, in the order of the page's `/Annots`, each with its place and
its object, its `/Rect` as the file writes it, its `/F`, its `/Contents`
decoded as "Text strings and names" decodes, its `/C` colour, the
appearance its `/AP` selects as the widget reader selects a widget's, and
the object its `/P` names (`written_page`). A
widget is the form reader's (`widgets()`), not this one's.

An entry is listed only where its `/Subtype` is a name with bytes other
than `Widget`: one without a `/Subtype`, or with a name a `#` leaves
without bytes, is not — a widget reader assumes its subtype, a general one
cannot. The page's annotation count is compared between the engines and
held to `max_items_per_page` as `widgets()` holds it, over the whole
`/Annots` array, widgets included.

| Value | Rule |
| --- | --- |
| rect | `/Rect` as QPDF reads it, four numbers, in user space; unknown, `invalid-in-file`, where absent or not four numbers. PDFium is not asked: it gives zeros for a `/Rect` it cannot use, as for a widget's |
| annotation_flags | `/F`, an integer from 0 to 2^32 - 1; 0 where absent, the value ISO 32000-1 (12.5.2) gives it, as `paths()` and `widgets()` give it; unknown, `invalid-in-file`, where not an integer or outside 32 bits |
| contents | `/Contents` decoded as "Text strings and names" decodes; None where absent; unknown, `invalid-in-file`, where it is not a string |
| colour | `/C`, 0, 1, 3 or 4 numbers each from 0 to 1, as the widget reader reads a colour of `/MK`, each number given as the nearest float and its range checked on that float; None where absent; unknown, `invalid-in-file`, where it is not such an array. PDFium's colour interface does not answer `/C` (measured, 2026-10-09), so the colour is as written, like a widget's `/V` |
| appearance | the appearance QPDF selects as PDFium draws it, with the object it is written in (`ref`, an `ObjectRef`), its `/BBox`, in the appearance's own space, and its `/Matrix`, as a PDF matrix; None where `/AP` selects none, and None for the parts the selected stream does not name; unknown, `invalid-in-file`, where a part is written and is not exactly four, or six, finite numbers — a boolean is no number, and one bad part leaves the others and the object known; unknown, `unreadable`, where QPDF cannot tell which one PDFium draws |
| written page | the object `/P` refers to, as written: an `ObjectRef` where it is a dictionary, whether or not it is the page that lists the annotation, or a page at all; None where `/P` is absent, null or refers to no object; unknown, `invalid-in-file`, where it is anything else; unknown, `unreadable`, as below. The page that lists the annotation is `ref.page_index` |

`/P` is read in a view of the file of its own, so that a warning that QPDF
mis-read what it refers to makes this value alone `unreadable`, and is not among
the document's. A view that has warned so is closed, and a document opens at
most 8 for its annotations: a value that would need a ninth is `unreadable`, and
the detail says so.

Where QPDF has warned, once the page is read, that it mis-read an object of
the file (by the definition and #195 duplicate-key relaxations of "Limits",
as for `glyphs()`), the
annotations of the page are unknown as a whole, `unreadable`: a value QPDF
gave up on can look absent, and a list whose entries were lost cannot be
told from a whole one (#201). That holds for the whole document from the
warning on, wherever the object lies: a content stream that writes `/Length`
twice, read by `glyphs()` with V2 or V3 for another page, makes the annotations
unknown that were known before it. A name with a stray `#` is no such object: it
is kept, and is a name without bytes ("Text strings and names"). A reference
to an object the file does not have is null and so stays absent, and QPDF's
warnings are kept with the document's. Where every value from QPDF is unknown ("Object identity"),
the annotations of the page are that unknown, as the widgets are.

Not read: the geometry annotations carry beyond `/Rect` (`/QuadPoints`,
`/InkList`, `/Vertices`); the action of a Link's `/A` (the inspection's
active content lists it); the `/Parent` of a Popup beyond its object
reference; writing any annotation.

`pdfacts.appearances(document, page_index, max_bytes)` gives every
appearance stream that the `/AP` of an annotation of the page names,
including those of widgets, as a tuple of `AppearanceStream` items. Items
follow the order of `/Annots`. Within one annotation they follow the normal
entry `/N`, then the rollover entry `/R`, then the down entry `/D`. Within a
states dictionary they follow the state names in byte order of their names.

Where the page's list of annotations is unknown, `appearances()` gives the
same unknown as `annotations()`. An unknown of QPDF's file values or of the
page's object number is forwarded unchanged (its reason and detail are kept,
so `invalid-in-file` and `engines-disagree` both occur there). Otherwise
`invalid-in-file` holds where `/Annots` is not an array (and QPDF has lost no
value), `engines-disagree` where the two engines count different numbers of
entries, and `unreadable` where QPDF has already warned that it misread an
object of the file. It also
gives the errors of `pages[i]` and raises `LimitExceededError` for
`max_items_per_page` when the page's list of annotations is over that limit.
`appearances()` does not run the appearance selection of `annotations()`.
An unknown or an error that only reading an annotation's own entries or
selecting its appearance would meet in `annotations()` is not shared.
`/AP` and its streams are read in quiet views of this call, and their warnings
do not enter the document's warnings. The entries come from the `/Annots` list
already checked above; a failed `/Annots` listing never gives `()`. Where a
failed entry (one QPDF warns of while reading it) cannot give an `AnnotationRef`
with its subtype name — the entry itself resolved to null or a non-dictionary
with a warning, or its `/Subtype` failed with a warning — `appearances()` gives
one whole-call `Unknown` with reason `unreadable`, never `()` and never only
the other entries' items. Where QPDF gives **any warning while planning the
page's appearances** (during planning steps that resolve the page, its
ancestors, `/Annots`, annotation entries, `/AP` or object streams — including
an entry's or `/AP`'s warning emitted while a shared object stream or ancestor
is resolved, where per-object attribution is not exact), every planned
appearance item of that page is given the documented failed row: `kind` None,
`state` None, `ref`, `bbox` and `matrix` None, and `data` unknown `unreadable`
(detail saying QPDF warns while an appearance stream is read). Its `annotation`
and item count follow the planned holders and `/Annots` places. The deadline `deadline_seconds` is checked
before returning items even when the page was already loaded (`LimitExceededError`).

- `annotation` is the `AnnotationRef` of the annotation, with the object
  number and generation QPDF reads. For a non-widget it equals the reference
  `annotations()` gives. For a widget it equals the one `widgets()` gives it
  where `widgets()` keeps the object number. Where a check fails and
  `widgets()` withholds the object number and generation, `annotation` keeps
  the numbers QPDF read. A widget with `/F` 4294967297 is such a case.
- `kind` says whether the stream is the normal, rollover or down appearance
  (`AppearanceKind`). It is None where the `/AP` itself is no dictionary or
  warned while it was read, and where the annotation entry itself warned
  while it was read.
- `state` is the state's `Name` for an entry of a states dictionary. It is
  also that name where the entry names no stream, so `/Yes` with value `5`
  keeps `Yes`. It is None where the stream stands directly under `/N`, `/R`
  or `/D`, where the item is about `/AP` itself or about a `/N`, `/R` or `/D`
  entry that is not a states dictionary, where the whole states dictionary
  could not be read, and where the state key has no bytes (holds a null byte,
  as `/A#00B`). An empty state key `/` gives a `Name` with `raw=b""`, not None.
- `ref` is the `ObjectRef` of the stream. It is None where no stream is named
  by the item, where the object named is not a stream, or where the item's
  reading failed: a failed reading never gives a known reference.
- `bbox` and `matrix` are the stream's `/BBox` and `/Matrix` by the rules of
  `AnnotationAppearance`, and are None where no stream is named or where the
  item's reading failed. On those rows `ref`, `bbox` and `matrix` are all None.
  An absent `/BBox` or `/Matrix` on a stream whose reading step stayed silent
  is None with a known `ref`.
- `data` is the stream's bytes read under the bound, or an `Unknown`.
- `max_bytes` bounds all stream data read in one call together, and it is
  read by the same stream and filter rules as `scripts()`. A stream that
  several items name is read, held and counted once. One that does not fit
  what is left, or has another filter, a predictor or `/F`, is unknown,
  `not-read`, and later streams are still read where they fit. The bound is
  on the decoded bytes read — each distinct stream counted once, not on the
  sum of bytes in every item's `data` field — so `/N` and `/R` naming one
  3-byte stream with `max_bytes` 3 give both items those three bytes (Flate is
  decoded to at most one byte beyond what is left per stream), not on
  compressed input size, and is spent in canonical stream object-number order so it too does
  not depend on `/Annots` order. Damaged or truncated Flate data is unknown,
  `unreadable` in `data` while `ref`, `bbox` and `matrix` stay (the stream's
  own QPDF step stayed silent). Filter caches live only inside the view
  that made them and are discarded with that view.
- Absent, failed and value are three separate outcomes of every reading in
  this path, never two. Absent means the entry is not written, is `null`, or
  is a dangling reference that QPDF reads as null without warning; an absent
  entry or `/AP` gives no items in the intermediate plan. Failed means QPDF
  warned while reading it; a failed reading is never absent. Value means the
  reading finished without a warning. Only where planning the page's shared
  plans finished with no warning does an item keep its own value or
  `invalid-in-file` result: an `/AP` that is no dictionary, an entry under
  `/N`, `/R` or `/D` that is neither a stream nor a states dictionary, or a
  state value that is read cleanly without warning and is no stream gives
  one item with `data` unknown, `invalid-in-file`. Each `/AP` is read in its
  own quiet step during planning, and no step reuses a view
  in which an earlier step warned. Once **any warning QPDF gives during
  planning** occurs on the page (resolving the page, its ancestors,
  `/Annots`, entries, `/AP` or object streams), the intermediate shared plans
  are used **for counting only** — `max_items_per_page` is checked against
  their arithmetic `total_items` before any row is built — and the returned
  rows for **every planned item of the page are failed rows** (`kind`, `state`,
  `ref`, `bbox` and `matrix` None, `data` unknown `unreadable`, detail
  saying QPDF warns while an appearance stream is read). Neither clean
  siblings nor earlier keys keep their streams or earlier results after a
  planning warning: clean or `null` or dangling siblings stay absent in the
  intermediate plan (so they contribute no rows themselves), and a `/AP` or
  states dictionary that warned contributes its planned item count, whose
  returned rows are the same failed rows. Only after planning has finished
  without any warning are rows read for stream data; stream-data steps then
  run in their own quiet views and a warning there affects only the rows
  naming that stream (`unreadable` with `ref`, `bbox` and `matrix` None).
  These warnings stay in the quiet views and cost no other fact of the page.
- Nothing is inferred from a step that was not run. Wherever the eight quiet
  views of the call run out, whether while planning entries or while reading
  stream data, `appearances()` as a whole gives one `Unknown` with reason
  `unreadable` whose detail says that the quiet views for this call are spent
  (no item is made up with a kind not read, and no already-read item is kept
  beside unrun ones). Planning and stream-reading steps run in one canonical
  sequence independent of `/Annots` order (content/object canonical keys of
  plans, and distinct candidate streams once each in object-number order), and
  rows are placed back in `/Annots` order afterwards with each entry's own
  place as `annotation.annotation_index`. Permuting `/Annots` therefore never
  changes what any step reads or whether views run out: it permutes the items
  accordingly, gives the same whole-call unknown where views run out, and
  repeated calls on a document give the same answer.
- `max_items_per_page` bounds the number of items, and is checked before any
  item is built, any per-place product is retained or any stream data is read
  (unless the views-spent `Unknown` of the call was already reached while
  planning the shared plans). The count is computed by arithmetic: for each
  canonical holder group, the item count of its segments (a states plan's
  non-absent entries, or 1 for a failed states dictionary, stream or failed
  segment) times the number of `/Annots` places in that group, summed over the
  groups; no product is kept for that count. Plans are made once per canonical
  plan key and shared by every place with that key: for an indirect annotation
  the key is its object and generation; for a direct annotation in `/Annots`
  the key is its written byte span in the file, never an array index, so
  identical direct entries share one plan and distinct direct entries are
  planned in canonical key order rather than `/Annots` order. For a direct
  entry the raw byte span is bound to the resolved `/Annots` only when the
  page's raw dictionary has exactly one `/Annots` key (its `#xx` spelling
  decoded, never the first of several `/Annots` keys matched by length alone)
  and, where `/Annots` is an indirect array, the raw `/Annots` value in the
  page is a reference to that array's object and generation. Raw array bytes
  are read locally without resolving `/Annots` entries: for an uncompressed
  object at its header-adjusted offset (QPDF's xref offset, which QPDF counts
  from `%PDF-`, plus the `%PDF-` header's byte position) with exact
  `<num> <gen> obj` at that spot and PDF white space and `%` comments as
  separators and never searching ahead, or from a Flate or unfiltered object
  stream without a predictor whose header entry for that object index holds
  that object number. The header origin is accepted only when the `%PDF-` header starts at byte 1023 or earlier (bounded by start offset, independent of version spelling, so e.g. `%PDF-001.7` at 1023 is accepted) and QPDF did not warn `can't find PDF header` on open; otherwise raw spans are unbound for uncompressed objects. Raw spans of compressed objects in an object stream are read from the decoded object-stream bytes and use no file offsets, so they are bound without the header origin (a rejected origin leaves them known). Where raw byte spans
  cannot be read or bound unambiguously and a direct entry needs one,
  planning never falls back to array positions: `appearances()` gives one
  whole-call `Unknown` with reason `unreadable` whose detail says the written
  bytes of `/Annots` could not be bound unambiguously. An indirect `/AP`'s
  kind and states plans are keyed by the `/AP` object and the `/N`, `/R` or
  `/D` letter (a states dictionary that is itself an indirect object is keyed
  by its own object), not by each annotation's key, so all annotations naming
  one `/AP` object share one kind plan, one states plan and one segment tuple:
  a broken child of that states dictionary is not planned afresh per
  annotation and never spends a fresh set of quiet views per annotation.
  State and `/AP` steps use canonical cache keys separate from the path walked
  in a view, so a representative holder's array index never changes plan
  order. Without the item limit a small file can ask for very many: one that
  names the same `/AP` of 100 states in 100 annotations asks for 10,000.

## Forms

### Text strings and names

A text string of the file, such as a field's name or label, is decoded as
ISO 32000-2 7.9.2.2 says: UTF-16BE after the bytes FE FF, UTF-8 after
EF BB BF, PDFDocEncoding otherwise. UTF-16LE after FF FE is read as well,
as both engines read it. Language escape sequences (U+001B, a language
code, an optional country code, U+001B) are removed from the Unicode
forms; an escape that is not closed is removed with all that follows it.
What does not decode becomes U+FFFD: an odd last byte, a lone surrogate,
invalid UTF-8, and the bytes 0x7F, 0x9F and 0xAD, which PDFDocEncoding
leaves undefined. Decoding never fails.

Reason: PDFium gives U+0000 for the undefined bytes, keeps lone
surrogates and drops invalid UTF-8; pikepdf gives U+FFFD for the
undefined bytes and fails on invalid UTF-8 (measured). U+FFFD marks what
the file holds without making up a character.

A name, such as an appearance state, is returned as its exact bytes and
as text: UTF-8 where the bytes are valid UTF-8, Latin-1 otherwise, with
the encoding stated. Reason: 59 appearance states in the corpus are
Latin-1 bytes and no valid UTF-8; PDFium decodes every name as a text
string, which garbles UTF-8; filling a form writes the exact bytes back.

A name that writes a `#` not followed by two hexadecimal digits is not a name
ISO 32000-2 allows (7.3.5), and has no bytes: QPDF holds a NUL in place of the
`#`, and PDFium reads the two characters after it as hexadecimal digits, one
that is none as 0, and keeps a `#` among the name's last two characters
(measured). A value that is such a name is unknown, invalid in the file. Where
one of an annotation's appearance states is such a name, which appearance
PDFium draws is not known, since it may select that state, and the
annotation's graphics are unknown ("Paths and images"); where its `/Subtype`
is such a name and PDFium draws it, no graphics of the page are known, as
where it has none.

A name that an operator of a content stream looks up in the resources, the
name `Do`, `gs`, `cs`, `CS`, `scn`, `SCN` or `Tf` takes, is read by PDFium
with no more than the first 254 bytes after its slash as it is written: it
cuts a longer one and looks up what is left, where QPDF looks up the whole
name (measured by rendering with PDFium 161.0.8216.0 for these operators and
for `sh` and the properties of `BDC`, with names of 254, 255 and 256 bytes,
#291). Where a stream gives such an operator a name written with more than 254
bytes after its slash, what rests on the lookup is not taken from QPDF: after
`Do`, `gs` or `Tf`, the text `TextRules.V2` and `V3` read from the content is
unknown, `unreadable`; after `Do`, `cs`, `CS`, `scn` or `SCN`, the colours of
the page are unknown, as where QPDF cannot read its content (the colours of
glyphs already were, for such a name has more than 84 bytes); and after `Do`,
`gs`, `scn`, `SCN` or `Tf`, `max_forms_per_page` refuses the page with
`LimitUncheckedError`. A long name no operator looks up, such as the tag of
`BMC`, changes nothing, and no fact rests on QPDF's lookup of the names of
`sh`, `BDC` or `DP`.

### Fields and widgets

`pdfacts.widgets(document, page_index)` returns the widgets of one page,
`pdfacts.fields(document)` the terminal fields of the document, depth first
from `/AcroForm /Fields`. Every value comes from QPDF: the file content, read
through its raw objects. PDFium is asked one thing per widget: whether it
reads a widget at the same index of the page's `/Annots` whose own
dictionary agrees — rectangle, annotation flags, `/T`, `/AS`, `/Parent`,
`/V`, `/DV`, `/TU`, `/FT`, and the page's annotation counts are equal. Only
the widget's own dictionary is compared: values inherited from a parent
field, `/Opt` and the appearance streams are not. Where
the check fails, every fact of the widget is unknown with the reason
`engines-disagree`, and the detail names the attribute that differs; where a
widget appears on one side only, the same unknown says so. Where QPDF has
warned that it mis-read an object of the file, the widgets of the page are
unknown as a whole, `unreadable`, as its other annotations are
("Annotations", #201). Where neither the rectangle nor the own `/T` could be compared, nothing identifies the widget
and the check fails. PDFium holds rectangles as 32-bit floats, so corners are
compared within 0.001 plus a millionth of the larger magnitude, and its flag
field is signed, so an integer `/F` is compared as written, modulo 2^32, and
an absent one as 0. Texts are compared after
deleting U+0000, U+FFFD and lone surrogates, `/AS` only for names of at most
85 bytes (PDFium keeps 255 bytes of a name's syntax), and no name without bytes
("Text strings and names"). The cross-reference
itself is not checked; the object-stream check of `open()` secures what
PDFium cannot see, and the cross-reference remains a known gap (see "Object
identity").

The contents, the colour, the appearance and the written page of a widget
follow the table of "Annotations". They are not compared with PDFium, and all
four are read in the view `/P` is read in there, together: where QPDF mis-reads
an object one of them needs, or no view is left, these four are `unreadable` for
that widget, and its other values stay. Where the check of the widget fails,
they are unknown as its other values are.

A widget's `covered_by` lists the original zero-based places in the page's
`/Annots` strictly after this widget, in ascending order without repeats.
It includes every later widget or other annotation whose rectangle
intersects the widget's with positive area, except that an entry whose
readable flags set Hidden or NoView is not involved and its rectangle
is not read for this check.
Rectangles that only touch and non-dictionaries do not count. PDFium can
supply missing artwork, so an entry needs no saved normal stream,
decoration or value to count.

An empty tuple means no later annotation may paint over this widget.
A listed entry need not paint opaque ink or change a pixel. Array order
does not determine final visibility across annotation kinds. With forms
initialised, PDFium draws widgets again above ordinary annotations, so
even a later opaque Square can leave the widget visible. `Page.render()`
continues to omit widgets. The reader does not render the page.

The fact is unknown with reason `invalid-in-file` where the widget's own
rectangle or that of an annotation involved is not readable, or where
an annotation involved is a dictionary
that names no `/Subtype` as a name, for whether such an entry paints is not
decidable from the file, `unreadable` where the NoZoom or the NoRotate flag
stands on the widget or on an annotation involved, for what a viewer paints
then depends on its scale and rotation, or where the normal appearance of
an annotation involved is not decided. With a normal state dictionary,
an empty `/AS` name leaves selection to the usual fallback starting at `/V`.
A nonempty name with no matching stream or a non-name `/AS` makes coverage
unknown even if PDFium selects a stream from a string. This matters only for a
positive-area overlap when neither Hidden nor NoView is set.
The reason is `engines-disagree` where the engines disagree on the widget
or on a widget annotation at or after its place — only a widget can be one
the engines disagree on, for the other annotations come from QPDF alone —
for such an annotation could hold another rectangle.

The terminal field of a widget is its own dictionary when it has `/T` or no
`/Parent`, else its `/Parent`. A widget also carries `kid_index`, its
zero-based place in the `/Kids` of that terminal field, as the field tree
holds it. It is `None` where the widget is its own terminal field (a merged
field and widget), and unknown where the widget's `field` is unknown, with
the same reason, and where the link does not hold as this section defines
it: a widget claimed by more than one field, or whose own place in `/Kids`
is not one place, has no such index. There `field` may stay known with
unknown facts, as an invalid tree node gives. The index comes from the
place in `/Kids` alone, never from the position on the page, the order of
`/Annots`, the spelling of a state name or the export value. Inheritance
of `/FT`, `/Ff`, `/V`, `/DV` and `/Opt` (for buttons) starts at the terminal
field; `/Opt` of a choice field is not inherited. A widget's field is unknown
as a whole when its `/Parent`
chain loops or holds something that is not a dictionary, when the chain is
longer than 33 dictionaries, when the terminal field's node in the field tree
was not followed (the tree is deeper than 32 levels there), or when the link
does not hold: the parent's `/Kids` must list the widget once, every
entry of the `/Kids` must be a widget dictionary, the widget must not itself
be a field node of the tree, and the terminal field must be a terminal node
there. Names are the non-empty
partial names joined with `.`; a partial name holding `.` makes the name
unknown. A field has a written name besides: `written_name` is the
non-empty partial names joined with `.`, also where one of them holds a
period; where `partial_names` is unknown, it is that unknown. Where
`name` is known, `written_name` is equal to it. Two different fields can
have one written name, so a caller that uses it as an identity compares
`ref` or `partial_names` as well.
Unknown field flags make the type unknown. A pushbutton has no
value. The value and the default value of a signature field, and those of a
text field written as a stream, are not read: they are unknown, `not-read`.
Where the field tree node
is structurally invalid, every fact of the field but its reference and
`in_form` is unknown. `in_form` is true when the terminal field is a node of
the tree, whatever else the tree holds; false when there is no `/AcroForm`;
unknown when the tree is invalid or cut, or the terminal field has no object
number. A `Field` returned by `fields()` that has an object number equals the
`field` of every widget of it whose check passed.

A terminal field's `kid_count` is the number of entries in its own
`/Kids` array, including widgets on no page's `/Annots`. An empty array
gives zero. An absent array gives `None`, as for a merged field and widget
without `/Kids`. A non-array value, an entry other than a widget dictionary,
a repeated entry or an invalid field-tree node gives `invalid-in-file`
with the case in the detail. The whole-answer rules for a cut tree or
a broken widget link still apply. The count is the same through `fields()`
and `Widget.field`. A caller can compare the set of known `kid_index`
values across all pages with `set(range(kid_count))` for a known count
to check whether every place is represented.

A loop through `/Kids` in an otherwise readable, uncut field tree makes
the whole `fields()` answer `Unknown` with reason `invalid-in-file`.
Reaching a field again after finishing its descendants is not a loop.

Where QPDF gives a warning while building the field tree in a view opened
for that build — resolving `/AcroForm` or `/Fields`, walking any node or
`/Kids` or `/Parent`, reading `/V`, `/DV`, `/Ff` or any other entry, or
converting a value to its plain form — `fields()` gives one `Unknown` with
reason `unreadable` (detail `QPDF warns while reading the field tree of
/AcroForm`) for the whole call, never partial known values beside an unread
one. A clean `null` or missing `/AcroForm` still gives `()`; a clean `null` or
missing `/V` on a tree built without warnings still gives `value` `None`; and
`/Fields` written as `null` or missing and read without warning still gives
the `invalid-in-file` of a non-array `/Fields`. The tree is built once in a
QPDF view of its own and kept, so the answer does not depend on whether
`widgets()` or another reader ran first or on how often `fields()` is called.
Every warning that view gives is drained and recorded before the view closes,
on every exit path including exceptions. A warning that QPDF mis-read an
object while that view opens counts as a warning of the tree too: opening
resolves the catalog, the root of the page tree and the object stream each is
in, QPDF warns of an object only once, and its message does not say which
value was lost, so a warning that has nothing to do with the form also makes
the call `Unknown`. A duplicated key that "Limits" relaxes (#195) is no such
warning, in the tree or while the view opens: the field reads the last value,
as both engines do. QPDF's warning that
a name has a stray `#` (`name with stray # will not work with PDF >= 1.2`) is
drained and recorded too, and does not by itself make the whole call
`Unknown`: QPDF keeps the name as written, and a name that has no bytes keeps
its own `invalid-in-file` value answer above ("Text strings and names",
`test_invalid_names.py`).

Entries of a page's `/Annots` are counted before any is read, against the
`max_items_per_page` limit; the deadline is checked when `widgets()` or
`fields()` begins.

## Inspection

`inspect(document)` reports what QPDF reads of the file's structure and its
active content: the trailer's `/Size`, the objects by kind, each page's
`/Contents` with the `/Length` each of its streams writes, the encryption, and
the actions, the XFA and the embedded files. Every value is read through QPDF,
with its recovery off as `open()` reads ("Damaged files"); none through
PDFium.

The inspection reads every object of the file, those an object stream holds
included, from views of its own, opened for the call and closed after it, and
of the pages nothing but their objects, so that it changes no other answer of
the document. Its time and memory grow with what those objects hold as
decompressed. `max_bytes` bounds the file, not what its streams decompress to;
`max_objects` bounds the objects the cross-reference lists, not the direct
objects one of them holds; `max_items_per_page` does not apply. One object can
hold hundreds of thousands (measured on macOS arm64, in several runs: a file
of 7 kB whose one object, in an object stream, holds an array of 320,000
dictionaries took 5 to 16 s; one of 28 kB whose one object holds a million
actions so, 18 to 43 s, the process then holding 0.9 to 1.1 GB). The deadline
is checked when `inspect()` begins, and again before it reads every object a
second time for the active content; a separate process per document is the
guard, as for an engine call ("Limits"). The inspection has no limit of its
own (decision of the maintainer, 2026-10-03).

Where every value from QPDF is unknown ("Object identity"), every part of the
inspection is, with the same reason, and it has no warnings. Where QPDF
warned, reading every object, that it mis-read one, a warning that names an
object and its offset ("Limits"), the object counts, the pages and the active
content are unknown, unreadable: QPDF reads such an object as null and drops a
key whose value it reads as null, so a page's `/Contents` or an action can
look absent. The encryption is given where QPDF found it, but an entry of it
that QPDF finds absent is then unknown, unreadable, for it may be one QPDF
dropped; so are the crypt filters of `/CF`, and a method that rests on an
entry or a crypt filter QPDF does not find. Whether the file is encrypted at
all is checked against PDFium when it is opened: QPDF drops the trailer's
`/Encrypt` where it reads the dictionary as null, and PDFium may decrypt the
file all the same; the engines then disagree, and every value from QPDF is
unknown (measured). Where the pages QPDF found are not the objects the file's
page tree lists, the pages are unknown, unreadable, and so are the actions and
the entries that name them, which are listed in the order of the pages. A
page, and the page and annotation index of an entry, are as QPDF reads the
page tree and each page's `/Annots`: the inspection reads through QPDF alone,
and checks none of them against PDFium as a value from QPDF is checked before
it is used for a page or an annotation ("Object identity", which names this
exception). The warnings QPDF gave while it read are given each once, in the
order it gave them.

A page names what its `/Contents` names by an index: a stream or an indirect
array that several pages name is listed once, and a stream that an array names
many times is read once, so that what the file shares is not multiplied
(measured: 100 pages naming one array of 20,000 entries, a file of 2 kB, took
6.2 s listed for each page, 0.2 s listed once). A content stream's `/Length`
is given as written, an integer that leads to `endstream` (QPDF reads no
other); one below 0, which QPDF reads as 0, warning of no mis-read object, is
unknown, invalid (measured); in an encrypted file it is the length of the
encrypted data, which with AES holds 16 bytes of initialization vector and 1
to 16 bytes of padding (81 of the corpus's 948 content streams).

The encryption is the dictionary's entries as written, named by its object
(none where the trailer holds it directly), with the crypt filters `/CF`
defines, in the order of their names' bytes, and the `/CFM` of each, and the
length of QPDF's key. An entry of another type than ISO 32000-2 gives it (a
name, `/CF` and each crypt filter a dictionary, a stream not counted as one,
`/Length` an integer, `/EncryptMetadata` a boolean) is unknown, invalid:
PDFium reads `/StmF`, `/StrF` or `/CFM` written as a string as the name, QPDF
as absent, and `/CF` written as a stream as its dictionary, QPDF as none
(measured). `/V`, `/R` and `/P` are integers, and `/V` is 1, 2, 4 or 5: QPDF
opens no file otherwise (measured). The permissions are the bits of `/P` as
ISO 32000-2, Table 22, names them, True where the bit is 1; revision 2 defines
bits 3 to 6 only, and the others are None there; bit 10, extraction for
accessibility in ISO 32000-1, is one ISO 32000-2 no longer uses and has
writers set. They are reported, not enforced. The method of a handler of `/V`
1 or 2 is RC4, which it uses without crypt filters (Table 20). Of `/V` 4 or 5
it is that of the crypt filter `/StmF`, `/StrF` or `/EFF` names as written:
identity where it names `/Identity` or is absent (an absent `/EFF` names what
`/StmF` names); otherwise as the `/CFM` of the crypt filter `/CF` defines by
that name gives it (Table 25): RC4 for `/V2`; AES for `/AESV2` and `/AESV3`,
with a key as long as `/V` makes it, for both engines decrypt either so
(measured); unknown, invalid, for another name, or where `/CF` defines no such
filter. `/CFM /None`, its default, leaves the decryption to the security
handler; the standard security handler defines none, and the engines take such
a filter differently (measured: PDFium decrypts it as RC4, so a file encrypted
with RC4 and not one encrypted with AES; QPDF names its method "none" or
"unknown", and decrypts neither, but one encrypted with AES whose `/CFM` is
`/None`), so the method is unknown, the engines disagreeing. So is it where
`/CF` defines a filter by the name `/Identity`: PDFium takes `/Identity` for
the identity filter, QPDF for that filter (measured). PDFium opens no file
whose `/StmF` and `/StrF` name different filters (it reads a string written
there as the name), name a filter other than `/Identity` that `/CF` lacks, or
are both absent, so `open()` refuses those. Neither engine heeds `/EFF`: each
decrypts an embedded file with the method of `/StmF` (measured), so where
`/EFF` names another filter, the engines read embedded files otherwise than
the method the file gives for them. Whether the user's and the owner's
password matched is of the password given to `open()`, no password being the
empty one; both, where the two are the same.

Active content is listed in full, with no verdict: which kinds matter is the
caller's to decide (decision of the maintainer, 2026-10-02). An action is
listed once, with its kind (`/S`, a name as "Text strings and names" gives
names; unknown, invalid, where it is no name) and the object it is written in:
its own, or the one that holds it. An entry that names an action to run is
listed once, with its place, the object its dictionary is written in and its
event, as ISO 32000-2, 12.6.3, names them: the catalog's `/OpenAction` and the
events WC, WS, DS, WP and DP of its `/AA`; the JavaScript name tree; the
events O and C of a page's `/AA`; an annotation's `/A`, but a Movie
annotation's, and the events E, X, D, U, Fo, Bl, PO, PC, PV and PI of its
`/AA`, with the annotation's page and index; the events K, F, V and C of a
field's `/AA`; an outline item's `/A`. A key of `/AA` that is no event of its
place runs nothing and is no entry.

The fields are the dictionaries of `/AcroForm`'s `/Fields` and of their
`/Kids`, those of its `/CO`, the widget annotations the pages list, and the
`/Parent` of each: PDFium takes a widget outside `/Fields` for a field once a
page is loaded, and MuPDF runs the C of each field of `/CO` (measured; read).
An entry is listed where it is written. PDFium reads a field's events from the
nearest `/AA` up its `/Parent`, MuPDF each event, an annotation's too, from
the nearest `/AA` that holds it (measured; read); the listing gives each `/AA`
where it is written and leaves that reading to the caller. The events of an
annotation written in a field that no page lists are listed with no page, as
MuPDF reads them for the field's widgets.

In the active content, a stream is read as its dictionary wherever a
dictionary is read. PDFium does so for the action of `/OpenAction` and of a
link's or an outline item's `/A`, and for a page's `/AA`; not for a `/Next`, a
value of the name tree or an annotation (measured). MuPDF reads every stream
as its dictionary (read).

An action that no entry names is listed too: every object is read, and a
dictionary whose `/S` names one of the action types of ISO 32000-2, Table 201,
or whose `/Type` is `/Action`, is an action wherever it is written (the
trailer of a cross-reference table, which is no object, aside). In the corpus,
48 of 1287 actions are such: 47 in objects no path from the trailer reaches,
one the `/A` of an annotation only the structure tree names. A name is
compared as its bytes.

Each action, each `/Next` and each `/EF` is listed once and named by its
index, and each entry once; a value written as an object of its own that many
dictionaries name, an action's `/S`, an annotation's `/Subtype`, a crypt
filter or its `/CFM`, is read once: what the file shares is not multiplied,
however a caller takes the values. The actions come in the order the entries
reach them, each followed by those its `/Next` names, depth first, then those
no entry reaches, in object order; the entries in the order: the catalog's,
the name tree's, each page's followed by its annotations', the fields', the
outline's.

The XFA is the streams of `/AcroForm`'s `/XFA`, a stream or those of an array;
unknown, invalid, where it is neither, or an array but not of pairs of a
packet's name, a string, and its stream (ISO 32000-2, Table 224). An embedded
file is a stream a file specification's `/EF` names; a stream typed
`/EmbeddedFile` that none names is not one (each of the corpus's 38 XFA
streams is so typed).

Not read: a page's presentation steps (`/PresSteps`, ISO 32000-2, 12.4.4.2),
whose actions are among those no entry names; the related files of a file
specification's `/RF`. Where the cross-reference makes the engines read one
object number as different objects ("Object identity", a known gap), the
inspection gives what QPDF reads.

An action of kind `ResetForm` or `SubmitForm` has its `/Fields` and
`/Flags` as `fields` and `flags`, as written; for every other kind, and where
absent, both are None. `fields` holds a string for each string written in the
array, decoded as "Text strings and names" states, and an `ObjectRef` for each
reference to an object the file has, whatever it is. Bit 1 of the flags turns the list from the
fields taken into the fields left out (ISO 32000-2, 12.7.6.2 and 12.7.6.3), so
neither is read without the other. A `/Fields` that is no array or holds
anything else, a null or a reference to one too, is unknown, `invalid-in-file`, and so are `/Flags`
that are no integer; each for itself alone.

`scripts(document, max_script_bytes=N)` gives the script of each action of kind
`JavaScript`, in the order of `actions`, and is unknown where `actions` is. A
script is text the file brings: it is decoded and given back, never run,
searched or judged.

- `max_script_bytes` bounds all scripts of the call together, counted in bytes after
  decoding by the filter and before decoding as text. A script several actions
  share counts once. One that does not fit what the scripts before it left is
  unknown, `not-read`, and no more than one byte past what is left is decoded to
  find out; the scripts after it are read where they fit. The bound is one of
  what is decoded: the bytes of each stream as the file holds them are read
  whole.
- A stream is read where it has no filter, or one `/FlateDecode` without a
  predictor. With any other filter the bound could not be held, and a stream
  whose data is in another file (`/F`) is not opened: `not-read`. Flate data
  that is damaged or ends early is `unreadable`, never the part decoded; bytes
  after its end are passed over.
- An action without `/JS`, or with one that is neither a string nor a stream,
  is `invalid-in-file`.

## Three answers

| Answer | Meaning | How it is expressed |
| --- | --- | --- |
| absent | the check was done and the file does not contain it | `None`, or an empty collection |
| unknown | the check could not be done on this file | `Unknown(reason)` |
| unsupported | this version of the library cannot do the check at all | the capability table; calling the feature raises an error |

A check that could not be carried out is unknown. It is never reported as
absent, and a value is never made up to fill the gap.

A single unknown value does not discard the facts around it.

An unknown value is `pdfacts.Unknown`, with one of four reasons:

| Reason | Meaning |
| --- | --- |
| `engines-disagree` | the two engines describe the object differently |
| `unreadable` | the value could not be read from the file |
| `invalid-in-file` | the file contains a value that the PDF specification does not allow |
| `not-read` | pdfacts does not read values of this kind; a later version may |

`not-read` is one value of a fact this version gives, whatever the file;
unsupported is a capability this version lacks as a whole.

An unknown value refuses to be used as a boolean: `if value:` raises
`TypeError`, so that it cannot silently count as true. Test it with
`isinstance(value, Unknown)`.

The capability table, `pdfacts.capabilities()`, lists every capability and
whether this version has it. A capability is True only once it is implemented.

## Errors

An error about the input, a limit, a password, the state of a document, or an
engine that fails while it reads is a `PdfactsError`. A wrong argument is not:
it raises `TypeError` or `ValueError`, and a page index outside the document
raises `IndexError`. The attributes of a `PdfactsError` are given as keywords
and are readable under the same names.

| Error | Parent | Attributes | Raised when |
| --- | --- | --- | --- |
| `InputError` | `PdfactsError` | - | never directly |
| `EmptyInputError` | `InputError` | - | the input has 0 bytes |
| `NotPdfError` | `InputError` | - | there is no `%PDF-` in the first 1029 bytes |
| `DamagedFileError` | `InputError` | `detail` | there is a header, and the engine cannot load the file |
| `PasswordRequiredError` | `PdfactsError` | `password_was_given` | a password is needed, or the one given is wrong |
| `LimitError` | `PdfactsError` | `limit`, `allowed` | never directly |
| `LimitExceededError` | `LimitError` | `found` | a limit was exceeded |
| `LimitUncheckedError` | `LimitError` | `reason` | a limit was set and could not be checked |
| `RecoveryFailedError` | `PdfactsError` | `detail` | recovery did not produce a usable file |
| `NotEncryptedError` | `PdfactsError` | - | `decrypt()` was given a file both engines read as not encrypted |
| `DecryptionFailedError` | `PdfactsError` | `detail` | `decrypt()` refused the file, or its result failed a check |
| `FillFailedError` | `PdfactsError` | `detail` | a field fill is refused or fails verification |
| `OverlayFailedError` | `PdfactsError` | `detail` | page placement is refused or fails verification |
| `FlattenFailedError` | `PdfactsError` | `detail` | form flattening is refused or fails verification |
| `UnsupportedError` | `PdfactsError` | `capability` | a feature was asked for that this version does not have; every capability of this version is available, so it does not occur |
| `ClosedError` | `PdfactsError` | - | a document or page was used after it was closed |
| `ConfigurationError` | `PdfactsError` | - | the runtime was configured with another font policy than the one it started with; there is one policy, so it does not occur |
| `EngineError` | `PdfactsError` | `engine`, `detail` | an engine failed in a way none of the above describes |

The number 1029 is the 1024 bytes that PDFium accepts before the header
(measured: it refuses 1025) plus the five bytes of `%PDF-`.

A limit that could not be checked does not count as passed; that is why
`LimitUncheckedError` exists.

`MemoryError` is never caught and never wrapped, nor is `KeyboardInterrupt`.
Every other exception an engine raises while it reads, of pikepdf or of
pypdfium2, is raised as `EngineError`. A message QPDF writes to pikepdf's
logger, such as one about a page tree it repairs, is not an error and not
among a document's warnings; Python's logging prints it to standard error
where nothing else handles it.

In 0.4.0, `add()` also accepts `Fill` and
`FlattenForms`. Opening, reading and limit errors still apply.

- Use a separate session on the saved bytes for
  [flattening](#flattening-forms). `apply()` checks for `FlattenForms`
  first, regardless of operation order. Mixing flattening modes or
  including any other kind of operation raises `FlattenFailedError`.
  Repeating the same mode counts once.
- A session can fill [checkboxes](#filling-checkboxes), [text](#filling-text),
  [radio groups](#filling-radio-buttons) and [choices](#filling-combo-boxes-and-lists)
  together. In a session without `FlattenForms`, combining a fill with
  `Rewrite` or `Decrypt` raises `FillFailedError` on `apply()`.

From 1.1, the two session rows below describe calls without overlays.
`add()` also accepts `PlaceImage`, `PlaceMark` and `PlaceText`. After input
classification, an overlay
selects [placement](#placing-content) before any form operation.
Mixing the two raises `OverlayFailedError`.

What each entry raises (measured, 2026-10-06):

| Entry | Errors |
| --- | --- |
| `open()` | `TypeError` for `data` that is not `bytes`, a `password` that is not a string or None, `limits` that are not `Limits` or None; `ValueError` for a password holding a NUL or not writable as UTF-8; `EmptyInputError`, `NotPdfError`, `DamagedFileError`, `PasswordRequiredError`; `LimitExceededError` for `max_bytes`, `max_pages`, `max_objects`; `LimitUncheckedError` for `max_objects` and `max_forms_per_page` where they cannot be checked; `EngineError` otherwise, for example for a security handler PDFium does not support |
| `recover()` | the argument errors of `open()`; `EmptyInputError`, `NotPdfError`, `PasswordRequiredError`; `RecoveryFailedError` where QPDF cannot rebuild the file or the result fails a check, never `DamagedFileError`; `LimitExceededError` for `max_bytes`, `max_pages`, `max_objects`, `deadline_seconds`; `EngineError` |
| `decrypt()` | every error of `open()`, then `NotEncryptedError`, `DecryptionFailedError`, the errors of `pages[i]` for a page of the input, `LimitExceededError` for `deadline_seconds`, `max_items_per_page`, `max_render_pixels`, and `EngineError` |
| `EditSession(data, *, password=None)`, `add(operation)` | `TypeError` for non-bytes data, a positional password or another invalid call shape. `add` accepts `Rewrite`, `Decrypt`, `Fill` and `FlattenForms`, otherwise raises `TypeError`. |
| `EditSession.apply(*, limits=None)` | `TypeError` for invalid call shape or password or limits type, `ValueError` for invalid password content. Then `EmptyInputError`, `LimitExceededError` for `max_bytes`, or `NotPdfError` for a missing header. Flattening takes precedence over filling. Both form families retain opening, reading and limit errors. Conflicts, unsupported operations within the selected family and verification failures raise `FlattenFailedError` or `FillFailedError` respectively. Otherwise an empty or rewrite-only session has the errors of `recover()`, and decryption those of `decrypt()` plus rebuild errors when combined with `Rewrite` (see below). |
| `pages[i]`, iterating `Document.pages` | `TypeError` for an index that is not an `int`, a `bool` or a slice too; `IndexError` outside 0 to `page_count - 1`, a negative index too; `ClosedError`; `DamagedFileError` ("Damaged files"); `LimitExceededError` for `deadline_seconds` and `max_forms_per_page`; `LimitUncheckedError` for `max_forms_per_page`; `EngineError`. A page already given raises only `ClosedError`. Iteration stops at the first page that raises |
| `widgets()`, `annotations()`, `paths()`, `images()`, `glyphs()`, `words()`, `lines()` | `TypeError` where the first argument is no `Document`; the errors of `pages[i]`; `LimitExceededError` for `deadline_seconds`, also for a page already given, and for `max_items_per_page`; for `glyphs()`, `words()` and `lines()`, `ValueError` where `rules` is neither a `TextRules` nor one's value |
| `scripts()` | `TypeError` where the first argument is no `Document` or `max_script_bytes` no `int`; `ValueError` for a negative `max_script_bytes`; the errors of `inspect()` |
| `appearances()` | `TypeError` where the first argument is no `Document` or `max_bytes` no `int`; `ValueError` for a negative `max_bytes`; the errors of `pages[i]`; `LimitExceededError` for `deadline_seconds`, also for a page already given, and for `max_items_per_page`; `EngineError` |
| `fields()`, `inspect()` | `TypeError` where the argument is no `Document`; `ClosedError`; `LimitExceededError` for `deadline_seconds`; `EngineError` |
| `Page.render()` | `ClosedError`; `TypeError` for a scale that is not a number or a region that is not a `Rect`; `ValueError` for a scale that is not finite and above 0, a pixel format that is no `PixelFormat`, a region without area on the page, a page of more pixels than PDFium addresses at this scale, or less than a pixel left; `LimitExceededError` for `deadline_seconds` and `max_render_pixels`; `EngineError` |
| `Document.page_count`, `trailer_size`, `pages`, entering `with`; `Page.index`, `ref`, `geometry` | `ClosedError` |
| `Document.warnings` | `ClosedError`, `EngineError` |
| `Document.close()`, leaving `with` | `EngineError` where an engine fails to close; the document is closed all the same, and a further `close()` does nothing |
| `configure()` | `ValueError` for a name that is no `FontPolicy`; `ConfigurationError`, which does not occur in this version |
| `require()` | `ValueError` for a name that is no `Capability`; `UnsupportedError`, which does not occur in this version |
| `capabilities()`, `engine_info()` | none |
| `Limits`, `Rect` and the other facts, built by a caller | `TypeError` or `ValueError` for a value of the wrong type or range |
| `Matrix.apply()`, `apply_rect()`, `then()`, `inverse()` | `TypeError` for an argument of another type; `ValueError` where the result has a number beyond a float, and for `inverse()` where the determinant is 0 or beyond a float |

When a forms or decoded content byte limit requires a pre-load count,
`pages[i]` and iteration also raise `LimitExceededError` if the length of
`/Annots` exceeds `max_items_per_page` (#692).

With `max_content_bytes_per_page` set (#213), `open()` also raises
`LimitUncheckedError` if QPDF's values are unknown for the whole document.
This includes the file-wide check for engine disagreement (#220). If both
page limits need those values, the error names `max_forms_per_page` first.
When a page is first read, `pages[i]` and readers that use it can raise
`LimitExceededError` or `LimitUncheckedError` for the byte limit (see
"Limits").

A `Document`, a `Page` and a `Pages` are not copied and not pickled:
`copy.copy()`, `copy.deepcopy()` and `pickle` raise `TypeError`, for a copy
would share the engines' handles with the original.

`close()` closes the engines' documents and then lets go of the input's bytes
and of its password. It erases nothing: the caller's own bytes and strings are
the caller's, and what an engine copied is the engine's. An interrupt goes up,
and a further `close()` finishes what it left open; only one that strikes inside
pypdfium2, just before PDFium is called, leaves PDFium's copy of the document in
memory. A document dropped without `close()` stays in memory until Python's
garbage collector has found it and a call follows that asks an engine, such as
`open()`, which closes it. A read that runs in another thread meanwhile gives
its result, or `ClosedError` where it still had to ask an engine. Threads and processes are described in
`docs/architecture.md`, "Process-wide constraints".

A password is given to both engines as PDFium takes it (decision of the
maintainer, 2026-10-04): first as the UTF-8 of its text; where that does not
open the file and the text is not ASCII, as PDFium converts it for the file's
revision, and QPDF is given the same bytes, which count only where the file's
`/R` and `/V` are both of the revisions they are for (measured). Converted
bytes that hold a NUL where it counts, in their first 32 below revision 5,
are not given to QPDF, which reads a password up to its first NUL: they would
open a file whose password is what precedes the NUL, which PDFium refuses
(measured). From revision 5 on, QPDF takes the first 127
bytes of a password and PDFium all of them, so no longer password, text or
converted, counts there (measured).

| Revision | Converted to |
| --- | --- |
| 2, 3, 4, where a password is bytes | the low byte of each character's code: a Latin-1 letter stays as it is, and a character beyond Latin-1 stands for another, so `€uro` opens a file whose password is `¬uro`, and not one whose password is `€uro` written in PDFDocEncoding |
| 5, 6, where a password is UTF-8 | its UTF-8 bytes read as Latin-1 and written as UTF-8 again: `pässwörd` also opens a file whose password is `pÃ¤sswÃ¶rd` |

Four known gaps (measured). Where one of a file's passwords is the UTF-8 of
the text given and the other the bytes PDFium converts it to, PDFium can
match the owner password where QPDF matches the user password, so that the
inspection reports the user password matched. From revision 5 on, a file
whose password is longer than 127 bytes opens in PDFium alone. Below revision
5, a file whose password bytes hold a NUL, which pikepdf does not write,
opens in PDFium given a text whose low bytes they are, and not in QPDF
(measured at revision 2). In
these two, every value from QPDF is unknown, `decrypt()` refuses the file,
and `recover()` the password. A file whose `/V` and `/R` disagree, one below
5 and the other not, QPDF reads by `/V` and PDFium by `/R`: QPDF can open it
given a text that PDFium refuses, and `recover()` then raises
`RecoveryFailedError`.

Errors can be pickled with their attributes and their notes, so that they
cross process boundaries intact.

`Unknown`, `UnsupportedError` and `require()` accept a member of their enum
or its value, for example `"rendering"`, and reject anything else with
`ValueError`. The `reason` of `LimitUncheckedError` has to be an `Unknown`.

## Damaged files

`open` does not change what it reads. A file that the engine cannot load is
reported as damaged. Recovery is a separate, explicit step: the caller asks
for recovered bytes and opens those.

| Case | Result |
| --- | --- |
| recovery succeeds | new bytes; warnings raised during recovery are returned with them |
| recovery fails | an error; never an empty document |

Reason: recovery rewrites the file. Object numbers may change and the bytes and
their hash do change. Facts read from recovered bytes describe the recovered
file, so the caller has to hold those bytes.

Where rule A has made every value from QPDF unknown, `recover()` and
`EditSession.apply()` on an empty or rewrite-only session write QPDF's reading
and verify the rewritten file as `open()` opens it (#220). When QPDF's rewrite
removes what rule A refuses — for a reference whose generation the
cross-reference does not give, QPDF reads null and writes null — the result
passes verification and gives no separate warning about rule A on the input.
When what rule A refuses survives the rewrite — a number of more than 256
bytes is written again in the output — verification refuses it with
`RecoveryFailedError`, because the recovered file gives warnings, for
`recover()` and for an empty or rewrite-only session alike.

A recovery can lose pages, or objects a page uses, and still succeed, and the
library cannot tell: the engine that rebuilds the file has repaired its page
tree before anything can be read, so the number of pages the damaged file was
meant to have is not known. The result states its own page count; a caller
who knows how many pages to expect compares the two. Whether a partly
recovered file is acceptable is the caller's decision.

A known gap (measured): QPDF reads a file whose trailer it cannot find as
unencrypted, since the trailer names the encryption dictionary. Where the
dictionary is left, recovery fails; where the cut took it too, nothing tells
that the file was encrypted, and the result is an unencrypted file whose
strings and streams are still encrypted. Numbers are not encrypted, so its
page geometry holds. Of the 14 encrypted forms in the corpus, 13 keep the
dictionary at the start of the file.

Another known gap (measured, QPDF 12.4.4): where the `/N`, `/First` or
`/Filter` of an object stream is a reference to an object in another object
stream, QPDF can refuse to read the first while it rewrites the file, and its
objects are missing from the result of `recover()` and of `Rewrite`. The
result's warnings name the object as "needed to read another object stream".
`open()` reads such a file whole. The forms of the corpus lose nothing.

These count as files the engine cannot load:

| Case | Reason |
| --- | --- |
| the file does not end with `%%EOF` and white space: there is no `%%EOF`, or anything but white space follows the last one | a file cut short can end in an earlier revision's cross-reference table, which the engines then read without a word; so can a file with bytes appended |
| PDFium can read the file only by rebuilding its cross-reference table | that is a repair |
| PDFium finds no page, or no page dictionary for one of the pages it counts | an empty page tree, a missing one and one that names no object look the same to PDFium; the count comes from `/Count` and can promise pages that are not there |
| part of a revision, an object, a cross-reference section or a trailer, follows the end of the last whole revision where QPDF reads the file to: the last `startxref` cannot be read, or the last update is unfinished. A comment that holds what looks like one of them counts too | the engines read the revision before without a word (#32) |
| after the end of the last whole revision, the last `startxref` whose offset can be read names another section than that revision's, one in a comment too: an earlier revision's table, another table, or an object | the engines follow it there instead of to the last revision's section, and where that is an earlier revision's table they read that revision without a word (#44) |

A known gap (measured): the test does not know comments, and it finds the
first-page trailer of a linearized file only where at most one object lies
between the linearization dictionary and the first-page cross-reference
section. So a comment holding what looks like an object, a cross-reference
section or a trailer after the last revision, and a linearized file with two
or more objects in that place, count as damaged. No corpus file has either,
and QPDF writes neither. A `startxref` in a comment counts, since both
engines read one. In crafted layouts the engines disagree and the test
passes the file: PDFium also reads an offset followed by a point, a plus or
a minus sign, such as `392.0`, and one that names more than 64 bytes of
white space before a table; and where a `startxref` stands in the comment
between another `startxref` and its offset, the engines read different
ones. There `open()` warns.

A page counts as damaged when it is read, and reading it raises
`DamagedFileError` while the other pages are read as usual (iterating
`Document.pages` raises there too and stops; the pages after it are read by
their index), when PDFium's visible box for it is not finite (the file writes
a real number beyond what PDFium holds) or has no area, or when the boxes the
file writes leave no area: a flat crop box, or a media box that is flat or
that, intersected with the crop box, has no area. PDFium puts in US letter for
a flat media box, ignores a flat crop box and answers `(0, 0, 0, 0)` for a
crop box outside the media box; none of these is a box the file writes. The
file's boxes are read through QPDF, so the flat cases are seen only where QPDF
can read the page.

A known gap (measured, PDFium 161.0.8216.0): PDFium can read a box as flat, or
its edges moved, where the file writes another. It holds a box's numbers as
floats of 32 bits, so `100.000001` becomes `100`, `33554433` becomes
`33554432` and `-2147483649` becomes `-2147483648`; an integer that such a
float holds exactly, `4294967296` for one, is read as written. QPDF reads
every such box as written. Where the engines then disagree, the page's values from QPDF are unknown; the page is
not counted as damaged, and its geometry is what PDFium makes of the box: US
letter for a flat media box, the media box for a flat crop box, neither of
which the file writes. QPDF reads integers from -2^63 to 2^63 - 1; outside,
it drops the page, the page counts differ, and every value from QPDF is
unknown.

Measured: every one of the 104 intact corpus files ends with `%%EOF` and white
space, has a cross-reference table PDFium accepts as written, and has a page
dictionary for every page. None of them has part of a revision, or a
`startxref`, after its last whole revision. A linearized corpus form cut at
60 % opened in PDFium, which rebuilt its table. PDFium looks for `startxref` in
the last 4096 bytes, so more than about 4 KB of white space after `%%EOF` makes
it rebuild the table, and the file counts as damaged.

## The edit session

`EditSession(data, *, password=None)` requires bytes. The password is
keyword-only. `add(operation)` returns the session and rejects unsupported
operation types immediately. `apply(*, limits=None)` validates the password
and limits, then checks for empty input, excess input bytes and a missing
PDF header, in that order. This classification precedes conflict checks
and does not require opening the document.

The next paragraphs cover sessions containing only `Rewrite`, `Decrypt`,
`Fill` and `FlattenForms`. For overlays see [Placing content](#placing-content).

For all four operations, neither the order of the operations nor naming
one twice changes the result. Conflicting requests fail in either order.

Any `FlattenForms` selects flattening first. Identical modes collapse.
Conflicting modes or any other operation alongside flattening raise
`FlattenFailedError`. Otherwise compatible `Fill` requests can mix. A fill
with `Rewrite` or `Decrypt` raises `FillFailedError`. Both form families
open and read the input and verify the new copy. See the sections below
for the supported inputs and verification requirements.

For sessions with no form operations, `Rewrite` and `Decrypt` run the code
of `recover()` and `decrypt()` respectively, with their checks, errors and
limits. An empty session or rewrites alone use `recover()`. Any `Decrypt`
selects the decryption path, with or without a `Rewrite`. An unencrypted
input raises `NotEncryptedError`. The `Rewrite` counts where
`open()` refuses the input as damaged. Without it that is the session's
`DamagedFileError`; with it the input is rebuilt first, as recover() rebuilds
it, and what was rebuilt is opened, decrypted and checked as decrypt() does
with any input. What QPDF reported while it rebuilt is returned as the
result's warnings, for pages may be lost there; where the decryption fails
afterwards, it is a note on the error. A file that `open()` accepts is not
rebuilt, also where a page of it is damaged: the page's `DamagedFileError`
stands.

The result of a session with a `Decrypt` is not encrypted; one with
`Rewrite` alone keeps the input's encryption. The same input gives the same
bytes again, except where the result is encrypted.

`max_bytes` holds the input, not what is rebuilt from it or written.
`deadline_seconds` counts from the start of `apply()`, over all steps. The
other limits hold as in recover() and decrypt(), for a rebuilt file as for any
input. `apply()` leaves the session as it was: it can be applied again, and an
operation added later counts from then on.

### Filling checkboxes

In 0.4.0 (#348), a session of one or more
`Fill(field_ref, value)` operations checks (`True`) or clears (`False`)
AcroForm checkboxes. Construction requires a `FieldRef` and an actual
`bool`, otherwise it raises `TypeError`. Take the reference from `fields()`
on the exact input. An object number and generation identify a terminal
field only within that file. A reference cannot detect reuse with another
file that happens to have a field at the same address.

Identical requests collapse to one. Conflicting requests for one field
fail in either order. Combining `Fill` with `Rewrite` or `Decrypt` fails
explicitly. Recovery can change the targets and decryption has its own
verification contract. A failed session returns no bytes. The session
retains its operations and the original input.

- The field needs an indirect reference, a unique, nonempty qualified
  name and a known writable checkbox type under the usual inheritance
  rules. Every widget must link to the field tree. The target's widgets
  must be indirect and occur once each on the pages, either merged with
  the field or exactly its `/Kids`. Separate widgets cannot carry their
  own `/FT`, `/Ff`, `/V`, `/T` or `/Kids`. They need a rectangle with area
  and known flags without ReadOnly or Locked. A written `/P` must agree
  with the page.
- Each target widget needs exactly two distinct normal appearance streams
  of subtype `/Form` in its `/AP /N` states dictionary, with usable bounding
  boxes and matrices. One state is `Off`. The other must have the same
  nonempty name on all the field's widgets, at most 85 bytes so that the
  widget reader compares it with PDFium. Existing field and widget states,
  where present, must agree and name one of the two states.
- QPDF writes the selected name's exact bytes to the terminal field's
  `/V` and every widget's `/AS`. The default `/DV`, unrelated fields and
  appearance streams are left alone. There is no appearance generation,
  flattening, script execution or calculation of dependent fields.
- The save is a deterministic full rewrite. Encrypted files, XFA,
  `/NeedAppearances`, signature fields, nonzero `/SigFlags`, catalog
  `/Perms`, signature dictionaries and `/ByteRange` entries are refused.
  This checks for indicators in the current file. It does not validate
  signatures or examine superseded revisions.
- The result reopens without a password. Both reads require usable object
  identity, page count, trailer size and no document or writer warnings.
  Fields are paired in tree order and widgets by page and position in
  `/Annots`. Object numbers can change. The checks compare the fields,
  page geometry, widget links, rectangles, flags, states and export values,
  and the target pairs' decoded bytes, boxes and matrices. Each written
  widget must select the expected stream by its reference in the new file.
  This verifies the selection. Only a viewer that draws widgets can show
  what the existing appearances look like.

`apply()` raises `FillFailedError` on a refused change, a writer failure or
failed verification. The errors of opening the input and reading the form,
including password, engine and limit errors, still apply. `max_bytes`
holds the input. One deadline covers planning, writing and verification.
Page, object, pre-load and annotation count limits apply on both reads.
On each page holding a target, `appearances()` has an 8 MiB decoded data
budget shared across that page's appearances. If either target state
cannot be checked within it, the fill fails. No page is rendered.

### Filling text

In 0.4.0 (#350), `Fill` also accepts an actual
`str`. It sets or replaces plain text in a single-line AcroForm field.
`""` writes an empty string. A string on a checkbox or a boolean on a
text field fails at `apply()`. Other value types raise `TypeError` on
construction. Text and checkboxes can share a session in either order.
The same reference, conflict, link, signature, encryption, XFA, warning,
limit and full-rewrite checks as for checkboxes apply to the whole batch.
Any refusal, including failure to verify one widget, fails the session.

- A text target needs a unique writable terminal field of type `/Tx`.
  The only supported field flags are Required, NoExport, DoNotSpellCheck
  and DoNotScroll, in any combination including none. Required concerns
  submission. It does not prevent clearing a value. Multiline, password,
  file selection, comb and rich text are outside this operation. The
  writer runs no scripts and submits nothing.
- The nearest `/DA`, `/Q` and `/MaxLen` on the field or its ancestors
  apply, with at most 128 levels including the terminal field. The form
  supplies any remaining `/DA` and `/Q` defaults. Alignment defaults to
  left. A separate widget cannot override these settings. The default
  appearance, at most 1024 bytes, selects one font and size with `Tf`,
  optionally with a device grey, RGB or CMYK fill colour. The default
  colour is black. The font name must resolve in the form's `/DR /Font`.
- The font must be a standard Latin Type 1 face from the Helvetica,
  Times or Courier families without an embedded program or custom widths.
  Each new appearance has a private WinAnsi instance of that same face.
  This leaves shared fonts and their encodings intact. Each character
  needs an exact Windows-1252 code, a WinAnsi glyph whose Adobe name
  maps back to that character and a known width for the selected face.
  Controls, line breaks and unrepresentable characters fail. There is
  no substitution, wrapping or truncation. A positive integer `/MaxLen`,
  when present, and a ceiling of 4096 characters both apply.
- Each widget needs a visible, unrotated rectangle with positive sides
  at most 100,000 units long. The writer uses the declared size or, for
  size zero, fits a size up to 12 units rounded down to thousandths.
  Nonempty text must fit at 4 units or larger. The fit reserves space
  for a solid border, side bearings, glyph advances and the full height
  of the standard font box including accents. The line is centred
  vertically. `/Q` selects left (0), centre (1) or right (2).
- The fit accepts a caller-supplied ceiling: the keyword-only
  `max_auto_size` of `Fill`, a `numbers.Real` from 4 through 12 — a
  `Decimal` is not a `numbers.Real`, and raises `TypeError`. The stored
  ceiling is the one every writer uses, rounded down to thousandths at
  construction. Where it is
  given, it replaces the 12 of the bullet above wherever a size is fitted
  — single-line text, multiline text and the labels of combo boxes and
  lists — and the rounding down to thousandths and the 4-unit floor apply
  to it as they do to 12; it never enlarges text beyond what fits. Where
  the effective default appearance declares a positive size, that size is
  used and the ceiling has no effect. The field's `/DA` keeps size 0: only
  the new appearance stream carries the fitted size, so a viewer that
  regenerates the appearance fits on its own terms. Requests for the same
  field must agree on the ceiling, compared after the rounding, so 8.1234
  and 8.1239, both stored as 8.123, agree. A ceiling that is no
  `numbers.Real`, or is a bool, raises `TypeError` on construction; one
  that is not finite, lies outside the range, or that a float cannot hold,
  raises `ValueError`; with a boolean value or a radio name, `Fill` raises
  `TypeError`.
- With no existing normal appearance the writer can paint a simple
  `/MK` background and solid border. Otherwise it accepts a single Form
  stream with a zero-origin box and absent or identity matrix. It keeps
  simple device-colour path decoration and replaces a final `/Tx BMC`
  through `EMC` span of plain text, or adds one if only decoration
  exists. A decorated box must match the rectangle within 0.1 unit on
  each axis. Unmarked existing text, other drawing inside the span,
  state dictionaries, rollover and down appearances, rotations and
  unsupported syntax fail. Each old and new text stream is limited to
  64 KiB, with up to 8 MiB of new streams per page in addition to the
  existing read checks on both files.
- The terminal `/V` is a UTF-16BE string with a byte order mark. The
  default `/DV` is untouched. Each widget gets a fresh `/AP /N` Form
  stream. The saved file must reopen with the requested field values
  and matching widget links. The verifier checks the terminal entry,
  resolved defaults, selected stream reference, box, matrix, decoded
  commands and font resources against the plan. Clearing leaves no
  text-showing operator. This checks the saved appearance structurally.
  No viewer regeneration or rendering is part of the operation.

### Choosing a font

In 0.4.0 (#352), the keyword-only argument
`Fill(ref, text, font=...)` selects the face for the new normal
appearances. Omitting it or supplying `None` keeps the rules under
"Filling text". A boolean value with a font, or a font other than an
actual `str`, `bytes` or `None`, raises `TypeError` on construction.
Requests for the same field must agree on both the value and the
choice of font. Unsupported choices fail the whole session with
`FillFailedError` on application.

The override still needs a supported default appearance for its size
and colour. It replaces only the face, so the original name need not
resolve to a usable font. The writer leaves the original `/DA`, shared
`/DR`, defaults and other fields alone. The override is local to this
edit. Specify it again when replacing or clearing the value. The field
and widget checks, inherited alignment and length, fit, single-line
scope, deadline and verification rules above still apply.

- A name selects one of the twelve standard Latin faces by exact PDF
  base name without a slash. Examples include `Helvetica`, `Times-Roman`
  and `Courier-Bold`. The usual WinAnsi and Adobe glyph checks apply.
  No font is fetched or looked up by host name.
- Bytes require the optional `fonts` extra. Supply a trusted, complete
  static TrueType program with monochrome `glyf` outlines. The caller
  is responsible for permission to embed and distribute it. The writer
  checks the program checksum and the OS/2 embedding flags. It accepts
  installable or editable embedding, including the no-subsetting bit
  (`fsType` 0, 8, 256 or 264). It embeds the full original bytes. This
  can increase the output size substantially. A clear does not embed a
  program for the cleared widget. A font collection, variable, colour
  or CFF font, unavailable metrics or unsupported map fails the fill.
- Supported input with a supplied program is printable ASCII, U+00A1
  through U+00FF except the soft hyphen, U+3400 through U+4DBF and
  U+4E00 through U+9FFF, plus `，。、！？：（）《》`. Every character needs
  its own Unicode mapping to a nonzero glyph ID, a positive horizontal
  advance and a usable outline except for space. The writer uses the
  actual horizontal metrics, ink overhang and font box, with advances
  rounded to thousandths of an em. It does no shaping, kerning,
  bidirectional layout, normalization or fallback.
- At most 16 MiB per program and 32 MiB of distinct programs per batch
  are accepted, with at most 4096 distinct characters per program.
  Character maps use formats 0, 4, 6 or 12, at most 32 encoding records,
  65,536 groups per format 12 map and 262,144 codes across distinct
  subtables. Compound expansion permits eight levels, 64 components and
  65,536 outline points per glyph. The checks bound supported inputs.
  They do not validate arbitrary fonts for safe use by another viewer.
- A batch shares one Type 0 font per distinct program across its
  nonempty targets. `Identity-H` codes are one-based CIDs assigned in
  Unicode order. The CIDFontType2 descendant carries explicit widths,
  a CID-to-glyph map and a descriptor with the full `/FontFile2`. A
  `/ToUnicode` map records every code. A prior unfiltered font stream
  with identical bytes can be reused across edits even when its old
  maps differ. Reading candidate programs is limited to 32 MiB.
  Reopening checks the actual dictionaries, links, widths, maps,
  program bytes and selected commands. Object numbers may change.
- An explicit choice also accepts a narrow additional border layout.
  It uses a single named three-component ICC stroke and an opaque
  graphics state, followed by a translated rectangular path along
  the box edges. The stroke width counts towards the fit. Commands
  and resources are preserved, with the graphics settings and decoded
  profile checked again on reopen. Each profile is limited to 64 KiB
  stored and decoded, with at most 128 distinct profiles per read.
  The writer does not convert the profile to a device colour.

### Subsetting a font

In 0.4.0 (#354), the keyword-only argument
`subset=False` keeps the behaviour under "Choosing a font".
`Fill(ref, text, font=program, subset=True)` requests a TrueType subset
for this session. A non-boolean `subset` or `True` without font bytes
raises `TypeError` on construction. The same font, character, layout,
fit, deadline and verification checks apply to the original input.

- Supply the complete, trusted program with the `fonts` extra installed.
  The caller must have permission to subset, embed and distribute it
  and meet any notice requirements. Only `fsType` 0 or 8 is accepted,
  even on a clear. The no-subsetting bit rules out this mode. A failed
  subset request raises `FillFailedError` without falling back to the
  whole program or another face.
- Requests using identical bytes in one session must agree on the mode,
  including clears and repeated requests for a field. A conflict fails
  the whole session. Nonempty fields share one subset per source program,
  covering their combined characters, all required components and glyph
  zero. A clear adds no glyphs and embeds no program for that widget.
  The 16 MiB per program and 32 MiB per batch limits apply separately
  to the input programs and the resulting programs.
- The PostScript name gains six uppercase letters and a plus sign.
  The original name must fit in 56 characters for a nonempty subset.
  The tag derives from the input program and sorted characters, skipping
  tags already present in the file or assigned earlier in field order.
  The Type 0 font, descendant, descriptor and embedded PostScript name
  agree. The writer preserves the original font dates and global bounds.
- Placement and widths use the original metrics. CIDs stay in Unicode
  order. The writer reopens the subset to check its checksum, rights,
  names, character coverage, glyph count, outlines and horizontal metrics,
  and takes the new glyph IDs from it. Reopening the PDF checks the actual
  program bytes, dictionaries, links, widths, CID-to-glyph map,
  `/ToUnicode` and widget commands.

Use the original bytes again in a later session. A new subset leaves
earlier resources in use by other fields intact. Editing fields together
can save space. A subset need not make every file smaller.

### Filling multiline text

In 0.4.0 (#356), `Fill(ref, text)` also
supports plain multiline AcroForm text. "Filling text" above describes
the single-line case, which still refuses explicit line breaks and
overflow. The field decides which case applies. No argument changes
the field type or its flags.

- Use the nearest `/Ff` on the terminal `/Tx` field or its ancestors.
  Bit 13 (4096) selects multiline layout. The other supported flags
  are the same as for single-line text. Read-only, password, file
  selection, comb, rich text and unknown flags still fail.
- The terminal `/V` keeps the exact input. CR, LF and CRLF each start
  one new display line. Keep leading, consecutive and trailing empty
  lines, and every space. Count the original characters towards
  `/MaxLen` and the 4096-character limit, so CRLF counts as two.
  Other controls, including tabs, are unsupported. An empty string
  clears the field. A value consisting only of line endings still
  needs room for all its blank lines.
- A soft wrap changes only the widget appearance. Pack each line
  from the start, using glyph advances. Treat each space, Han character
  and supported East Asian punctuation mark as a separate unit. Group
  each remaining run, including Latin letters, digits and ordinary
  punctuation, into one unit. Move a unit that does not fit to a new
  line. Split a run wider than an empty line at the last character that
  fits, repeating as necessary. Spaces can occupy a line of their own.
  There is no hyphenation or language-specific punctuation handling.
- Each widget uses its own box and the existing colour and decoration
  rules. Reserve the declared border and allow for a wider painted
  stroke in the retained decoration. Keep the single-line horizontal
  padding and fit allowance. Align each line separately with `/Q`.
  The first font box starts 0.05 units below the inside top edge.
  Reserve the full font box for every line, with baseline spacing of
  the greater of its height and 1.2 em. Leave at least 0.05 units at
  the bottom.
- Keep a positive declared size. For size zero, choose the largest
  fitting size from 4 through 12 units in steps of 0.001, independently
  per widget. A nonempty value fails below 4 units. A glyph too wide
  for one line or any line beyond the available height fails the entire
  session. The writer never clips, truncates or relies on scrolling.
- A caller-supplied ceiling (`Fill`'s `max_auto_size`) replaces the 12
  here, as "Filling text" says.
- "Choosing a font" and "Subsetting a font" also apply here. Line
  endings consume no character codes and require no glyphs. A widget
  containing only line endings neither shows text nor embeds a program.
  Other widgets share a supplied program across single-line and multiline
  fields in the same batch, including when subsetting.

The existing limits, signature and permission checks, atomic save and
verification apply. The session checks the deadline between multiline
widgets. Reopening checks the original value including line endings,
widget links, defaults, font resources and exact appearance commands
including the position and codes of every displayed line.

### Filling radio buttons

In 0.4.0 (#358), `Fill(field_ref, value)`
also accepts a `Name`. Use the terminal radio field's reference and an
appearance state from one of its widgets' `states`. Selection compares
the name's exact bytes, including any bytes that share a text decoding
with another name. Strings remain text values and booleans remain
checkbox values. Font options apply only to text.

- A writable `/Btn` field needs the effective Radio flag. It may also
  have Required, NoExport and NoToggleToOff. Other flags, including
  RadiosInUnison, fail the session. Required concerns submission.
  NoToggleToOff forbids an explicit `Off` request, even on a fresh form.
  Selecting the current option again keeps it selected.
- The field and all its widgets must meet the checkbox rules for identity,
  ownership, permissions, placement and normal appearance pairs. A group
  can have a single widget. Invisible, Hidden or NoView widgets fail.
  Separate widgets cannot carry `/Opt` or `/DV`. Each widget needs `Off`
  and one on name of 1 to 85 bytes. On names must be distinct across
  the group. A normal stream's `/Resources`, if present, must be a
  dictionary.
- An effective `/Opt` must hold one string per widget in `/Kids` order.
  Export strings may repeat. Neither these strings nor the position of
  a widget identifies the state to select. A present `/V` or `/DV` must
  name an option or `Off`. Each `/AS` must already select the corresponding
  appearance for `/V`. An absent `/V` is allowed only with every `/AS`
  explicitly `Off`.
- QPDF sets the terminal `/V` and the chosen widget's `/AS` to the
  requested on name. Every other widget gets `/AS /Off`, including on
  other pages. Clearing writes `/Off` to the field and all its widgets.
  The writer uses each widget's reference even when page order differs
  from `/Kids` order. It retains the existing appearances.
- A session can mix radio, checkbox and text fills. The same conflict,
  document, limit, warning and full-rewrite checks apply to the entire
  session. The checkbox verification also applies to radio groups, with
  each widget checked against its own expected state. On reopen the
  writer checks the terminal entry, child order, export bytes, defaults,
  flags and inherited values. It compares the targeted widgets' `/AP`,
  `/MK` and `/BS` dictionaries, including shared resources and stored
  streams, independently of object numbers. This additional check on
  each read allows 8 MiB of keys, scalar values and stored stream data,
  65,536 visits and nesting through depth 32 across the batch. External
  streams or exceeding these bounds fail the session. The existing
  per-page decoded appearance limit still applies.

### Filling combo boxes and lists

In 0.4.0 (#359), `Fill(ref, option)` accepts
a `ChoiceOption` from the target field's `options`. Both its export and
its display text must match. A tuple selects the given options, with
more than one allowed only on a MultiSelect list. The empty tuple
clears either kind of choice field. Strings still fill text fields,
booleans checkboxes and names radio groups. The font and subset options
for text also apply to choice labels.

- Use a writable `/Ch` field. Combo selects a non-editable dropdown,
  otherwise the field is a list. Required, NoExport and CommitOnSelChange
  are supported. Required concerns submission. No action runs. ReadOnly,
  Edit, Sort, MultiSelect on a combo box and all other flags fail.
  The checkbox rules for identity, ownership, permissions and placement
  apply. The text widget rules for visibility, style, decoration and
  appearance streams apply as well. A choice field with `/MaxLen` fails.
- The terminal `/Opt` must hold 1 to 4,096 strings or pairs of strings.
  Count both exports and labels towards 65,536 decoded characters.
  Duplicate exports, duplicate labels, empty strings, U+0000 and U+FFFD
  fail. Each displayed label must have visible text. The field's present
  value and default must name known exports in option order, without
  repetition. Only multi-select lists can have arrays of values. A
  present `/I` must match the value's zero-based indices in increasing
  order. A present `/TI` must index a list row. Neither ancestor fields
  nor separate widgets may provide `/Opt`, `/I` or `/TI`. Separate widgets
  cannot supply a default either.
- A repeated pick within one tuple fails. Requests for the same set of
  options with the same font settings collapse to one in either order.
  QPDF writes the original export bytes to the
  terminal `/V`, a string for one pick and an array for several, in
  option order. It writes the matching `/I` array. Clearing removes both
  entries, so `field.value` becomes None. Clearing fails if an ancestor
  would supply a stale `/V`. Defaults stay in place.
- The normal appearance of a combo box shows its selected label on
  one line with room on the right for the dropdown control. Clearing
  removes the text. A list shows whole rows starting at `/TI`, with white
  text on blue for selected rows and the declared colour otherwise.
  The top index is the smallest that keeps all picks visible together
  in every widget. Clearing resets it to zero and leaves the labels
  visible. Only the writer's marked list highlights may be replaced
  inside a variable-text span. Other artwork follows the text rules.
- Use the single-line font and fit rules for the selected combo label
  or all list labels together, including off-screen options. Each field
  permits 4,096 label characters in that set, without line breaks.
  An automatic list size must fit the widest label and the span from
  first to last pick. If any widget cannot fit the selection, the session
  fails. The same font bytes may serve text, combo and list fields in one
  batch, with one shared character map. Only label characters contribute
  to the map for a choice field.
- A caller-supplied ceiling (`Fill`'s `max_auto_size`) applies to the
  fitted labels, as "Filling text" says.
- All fills share the existing conflict, document, deadline, warning,
  appearance budget and full-rewrite checks. Reopening verifies the
  terminal entries, positions in `/Kids`, original option and default
  bytes, flags and inherited values. Checking these declarations on each
  read has the same 8 MiB, 65,536 visit and depth 32 bounds as the radio
  resource check, counted separately for all choice fields in the batch.
  The text appearance checks compare the saved normal stream, including
  the actual label and highlight commands, and its font resources against
  the plan. Any failure discards the entire result.

### Flattening forms

In 0.4.0 (#362), `FlattenForms()` makes
a separate copy of the complete AcroForm with its selected normal
appearances painted into the pages. Use a fresh `EditSession` on the
saved bytes. Repeating the operation in the same session counts once.
Combining it with `Rewrite`, `Decrypt` or `Fill` fails in either order.
The session keeps the original interactive file. A file without
verifiable terminal fields is refused.

**What can be flattened**

- Text, combo boxes, lists, checkboxes and radio groups need known
  types, flags and readable values. Password and file-selection text
  fields are excluded. Each terminal field and widget must be indirect.
  A widget must occur once in page `/Annots` and agree with any written
  `/P`. It must be the field itself or one of its exact `/Kids`. Every
  terminal field needs at least one widget. Parent links must agree,
  even across pages and when the page and child orders differ.
- Only widgets with Print set and at most ReadOnly in addition are
  supported (`/F` 4 or 68). Ordinary page marks appear on screen and
  on paper. Hidden, Invisible, NoView, ToggleNoView, nonprinting,
  locked, NoZoom and NoRotate widgets therefore fail the whole operation.
  Rectangles on a widget page must be known. A widget may not overlap
  another widget or a retained annotation. Widget rotations, actions,
  optional content and widget opacity or blend overrides are unsupported.
- Text and choice widgets need one normal Form stream without states.
  Buttons need `Off` and one on name of 1 to 85 bytes. Checkboxes use
  the same on name across widgets and radio buttons distinct ones.
  Each explicit `/AS` must select the state required by `/V`. An absent
  value permits only off widgets. The selected stream must agree with
  the appearance reader. The copy shows the saved artwork. There is no
  regeneration, check of the spelling painted by a text stream against
  its field value, or reproduction of hover, focus and pressed states.
- The full-rewrite restrictions under [Filling checkboxes](#filling-checkboxes)
  also apply, including encryption, XFA, signature indicators and
  `/NeedAppearances`. Tagged documents, optional content configurations,
  calculation order, field and page additional actions, catalog action
  dictionaries and document JavaScript name trees are excluded.

**Placement and verification**

On each widget page the writer makes private copies of the effective
resources dictionary and its XObject dictionary. It assigns fresh
names to the selected Form streams in page annotation order. A save
of the graphics state precedes the existing content streams. A new
stream ends any current path and restores that state before making
each new call in a separate saved state. This isolates existing
transforms, clipping and colours. The original streams stay in order.

For each call, transform the four corners of the appearance `/BBox`
by its `/Matrix` (identity if absent). Scale and translate the enclosing
rectangle to the widget `/Rect` in default user space. The Form applies
its own matrix once. The existing crop, page rotation and unit still
apply to the whole page. The matrix must be invertible. All three
rectangles require sides of at least 0.001 units and coordinates within
±1,000,000. Placement scales range from 0.000001 to 1,000,000, with
translations within ±1,000,000.

Content checks require balanced graphics, text and marked content
scopes and locally resolved resource calls. The writer also checks
retained annotation appearances on the same page so a new name cannot
activate a previously missing XObject. Unsupported cases include
inline images, pattern paints, optional content spans, transparency
groups, graphics state soft masks or fonts, default colour space
substitutions, Type 3 font selections and uncertain stream or resource
bindings. Text must have a local font selection before it is shown.

QPDF removes the widget entries and catalog `/AcroForm` in one
deterministic full rewrite. Other annotations stay in order. The
result must reopen without fields or widgets and agree on page count
and geometry. The writer compares a fingerprint of the planned page
entries with one read independently from the saved copy. This covers
the placement commands, original contents, effective resources,
selected artwork and nested streams, and retained annotations. Shared
objects are numbered by first visit and page references by page index
so file object numbers may change. Both reads and the writer must be
free of warnings.

**Limits and failures**

The input byte limit, common deadline, limits on both reads and
8 MiB per-page appearance budget follow the checkbox rules. A widget
page permits 1,024 annotations in total and 4,096 content streams.
The additional syntax check handles unfiltered and simple Flate
content only, up to 8 MiB decoded per stream and per joined page,
32 MiB across the document. Its budget is 250,000 operators and
retained appearance visits combined, 64 open scopes and 16 levels
of nested Forms. Field traversal permits 32 child levels. The page
fingerprint on each side permits 262,144 visits, depth 32 and 64 MiB
of keys, scalar data and stored stream bytes.

`FlattenFailedError` reports an unsupported operation, writer error
or failed verification. Ordinary opening, reading and limit errors
still apply. No partial result is returned. The operation does no
rasterization. It does not sanitize the file, prevent future edits,
remove unrelated interactive features or establish PDF/A conformance.

### Flattening tagged forms

Version 0.4.0 adds a supported case to the tagged
document exclusion in [Flattening forms](#flattening-forms) (#364).
Use the same `FlattenForms()` operation. The visibility, signature,
action, appearance, layering and verification rules above still apply.
In this tagged case an explicit `/SMask /None` turns masking off.
An actual soft mask, another key with the same four-byte prefix,
a graphics state font or a graphics state with more than 64 entries
is refused. Untagged documents keep the previous checks.

- The catalog must declare `/Marked true` in `/MarkInfo` without
  `/Suspects true`. The structure root and elements must be indirect.
  Elements occur once in the logical tree and their `/P` links must
  agree with that tree. The role map cannot redefine `/Form`.
- The parent number tree may use sorted `/Nums` or nested `/Kids`
  with exact, disjoint, ordered `/Limits`. Keys and marked content
  identifiers (MCIDs) are nonnegative integers below 2³¹. A written
  `/ParentTreeNextKey` must exceed all keys. Every page needs a distinct
  `/StructParents` key for an existing array. Every other key must
  belong to one annotation on a page.
- Each non-null array slot must point to the exact structure element
  that names that page and MCID, by integer child or page `/MCR`.
  The ID must occur once in the page content, in a `BDC` with direct
  properties or a named property list. The check runs in both
  directions, including on pages without widgets. IDs in nested artwork,
  stream-specific references and conflicting page declarations fail.
  In static mode only (#500), a page `/MCR` with exactly `/Type`,
  `/Pg` and `/MCID` can name a different page from its element.
  Its explicit page applies to that item alone, as specified by
  [ISO 32000-1:2008, Table 324](https://opensource.adobe.com/dc-acrobat-sdk-docs/standards/pdfstandards/pdf/PDF32000_2008.pdf#page=569).
  Both pages must belong to the document. Integer children and page
  references without `/Pg` still use the element's page. Verify each
  mark against its own page content and exact parent array slot.
  Preserve both page declarations and the original child order.
  This exception never applies to object references.
- An annotation with a `/StructParent` must have a single matching
  `/OBJR` in the element identified by that key. The page on the object
  reference or its containing element must agree with the annotation's
  actual page. For each widget that reference must be the sole child of
  a standard `/Form` element without a namespace override. The reference
  may contain only `/Type`, `/Obj` and `/Pg`. An unlinked widget in a
  tagged document is refused because it has no verified logical position.

In page annotation order, append the widget's existing Form element
to the page parent array. Its new index is the MCID. Existing entries,
including empty slots, stay in place. Enclose that widget's painting
commands in `/Form << /MCID … >> BDC` and `EMC`. Replace the original
object reference at its logical position with an `/MCR` naming the
page and new ID. Keep the single-child or array form of `/K`. Write the
surviving keys in one sorted `/Nums` node, omitting only the former
widget keys. The next-key declaration stays as written.

Verification reconstructs the associations from the saved tree, page
streams and remaining annotations. The fingerprint also covers the
catalog language and marking information, page keys, the entire
structure tree with the planned replacements, reading order, existing
text attributes and parent mappings. There is no generation of labels
or check of the accuracy of the original text, and no claim of PDF/UA
conformance.

Each structural walk allows 131,072 visits combined across number tree
nodes, their child or number array entries, pages, parent array slots,
annotations, logical children and planned widget replacements. The
number tree permits 16 levels below the root and the logical tree 24.
At most 2,048 number tree keys may remain. The existing graph limits
include the structure tree. The syntax budgets apply independently
on each read, including the added calls on the second read.

### Flattening blank text fields

Version 0.4.0 adds one exception to the normal
appearance requirement in [Flattening forms](#flattening-forms) (#365).
An untagged form can contain a plain empty text field with no artwork
on **any** of its widgets. Removing these widgets adds no drawing or
resource call for them. The original page remains visible there.
Other fields still use their selected normal streams. All visibility,
geometry, overlap, ownership, action, document, warning and saved
page checks apply to the whole file.

- Every terminal field in such a document must have a distinct,
  nonempty, printable fully qualified name without U+FFFD. PDFium can
  draw another field's value under a shared name, including when it
  drops invalid UTF-8 bytes from a name.
- At the field and every ancestor, each written `/FT` must be `/Tx`.
  Each `/V` and `/DV` must be absent or a string of zero bytes, even
  when overridden. Whitespace, a byte order mark alone and rich text
  fail. Allowed flags are ReadOnly, Required, NoExport, Multiline,
  DoNotSpellCheck and DoNotScroll. A written `/MaxLen` must be positive
  and `/Q` must be 0, 1 or 2. A written `/DA`, including a form default,
  must use the single font selection and optional device colour syntax
  of text filling. No font lookup or text generation is needed.
- The reader must find no normal appearance, state or state list.
  The writer also checks the dictionaries as written against QPDF's
  resolved keys. The widget must omit `/AP` entirely. An explicit null,
  dangling reference, empty dictionary, unreadable stream or missing
  state cannot establish absence. `/MK` may be an empty dictionary.
  A border, background, caption, action or accessibility label such
  as `/TU` blocks the exception. A tagged widget still needs real
  artwork for its marked content reference.
- The accepted widget keys are `/Type` (Annot), `/Subtype`, `/F`,
  `/Rect`, `/P`, `/MK` and `/Parent`. A merged field and widget can also
  carry the field entries above and `/T`. Separate field dictionaries
  in the chain can carry those field entries, `/T`, `/Parent` and `/Kids`.
  The form dictionary can contain `/Fields`, a `/DR` dictionary, `/DA`,
  `/Q`, `/SigFlags` and `/NeedAppearances` under the existing restrictions.
  Each distinct widget or field dictionary examined for this exception
  costs one visit from the 250,000 syntax budget.

An `/AS /Off` checkbox with only an on stream stays unsupported.
PDFium can show an outline even when the appearance reader finds
no selected stream. A real selected `Off` stream is painted as before.

### Disabled soft masks in form flattening

In 0.4.0, #368 extends the disabled-mask
exception in [Flattening tagged forms](#flattening-tagged-forms) to
untagged forms. This supersedes only the untagged exclusion of an
explicitly disabled mask. It applies to graphics states called by
`gs` in checked page content and Form streams, including nested artwork.

The resource path and graphics state dictionary must resolve as written.
When `/SMask` is present the value must be the direct name `/None`,
the state must have at most 64 entries with matching raw and resolved
keys, and a written `/Type` must be `/ExtGState`. Both kinds of document
refuse actual masks, null or dangling mask entries, graphics state
fonts and other keys beginning with `/SMas` or `/Font`. PDFium dispatches
on the first four bytes. The 64-entry restriction still applies to
tagged states without a mask. Untagged states without a mask keep their
previous size limits. No state is removed or rewritten by this check.

### Local opening views in form flattening

In 0.4.0, #369 supersedes only the catalog
action dictionary exclusion in [Flattening forms](#flattening-forms).
An `/OpenAction` dictionary can request a single explicit destination
in this PDF. The writer preserves it without executing it. Previously
supported non-dictionary destinations keep their existing treatment.

The dictionary must contain `/S /GoTo`, `/D` and at most the optional
`/Type /Action`. The two names must be direct. The dictionary and
destination array can each be direct or indirect. Their written keys
and references must agree with the resolved objects. There is no
`/Next`, external file, named target or other action entry, even
one hidden by a null or missing reference. A written but unresolved
opening action fails.

The first item of the destination must reference a page in the document.
The remaining items have exactly one of these forms.

| View | Arguments after the direct view name |
| --- | --- |
| `/Fit` | none |
| `/FitV` | left |
| `/XYZ` | left, top, zoom |

Each argument must be a literal null or a direct number with at most
20 token bytes and magnitude at most 1,000,000. Zoom cannot be negative.
References in this check permit up to ten bytes each for object and
generation numbers. The saved dictionary is validated again and compared
as part of the page fingerprint. The comparison uses the target's page
index, so renumbering preserves identity and a null stays distinct from
zero.

For this exception the full-rewrite dictionary walk also refuses
`/AA`, `/JS`, `/JavaScript` and JavaScript action types, even outside
the form. An `/A` entry in the form or field tree is unsupported.
Existing signature, calculation, visibility, structure, resource,
warning and limit checks still apply. The copy may retain unrelated
interactive features.

### Overlapping blank text widgets

In 0.4.0, #370 supersedes the overlap
prohibition in [Flattening forms](#flattening-forms) only for a pair
of text widgets that both pass the complete
[blank field checks](#flattening-blank-text-fields) in an untagged
document. Their rectangles may intersect or coincide.
Either widget can belong to a field with several widgets.

The planner keeps every rectangle, including those awaiting the
writer's blank text checks. Each new widget is checked against every
earlier widget and every retained annotation. An intersection with
a painted widget or retained annotation still fails in either order.
An unchecked button missing a stream cannot qualify. Touching edges
alone remain allowed.

Before saving, the writer must prove both widgets blank, including
their original dictionaries, field ancestry and group consistency.
All syntax budgets, document restrictions and saved-copy checks apply.
The pair adds no drawing. Existing page artwork stays underneath and
painted widgets keep their relative annotation order.

### Explicitly off checkboxes and page shading

In 0.4.0, #374 adds three independent
exceptions to [Flattening forms](#flattening-forms).

- Checkboxes with different on names require a separate field that
  itself declares `/FT /Btn` and `/V /Off`. Every child must explicitly
  select `/AS /Off`. Each normal state dictionary must bind `Off` and
  exactly one other name to distinct, readable Form streams. The on
  names must be distinct across the entire group. The raw check permits
  escaped spaces in the known unused name key of an inline `/AP /N`
  dictionary. Only the selected Off streams are placed. A missing
  state, a default or an inherited Off value cannot supply this proof.
  Uniform checkboxes, radio selection and interactive filling keep
  their previous state rules.
- A button widget may repeat its immediate field's own `/FT`, `/Ff`
  or `/V`. The parent must declare `/FT /Btn`. Each repeated entry must
  match in both type and value, using direct names for type and value
  and direct integers for flags. The written child list and parent
  links must agree with the complete group found on the pages.
  Other ownership exclusions still apply.
- Page content outside text objects may contain `BX /name sh EX`
  with exactly those operators and operands. The name must resolve
  locally to an axial shading dictionary with four coordinates,
  DeviceRGB or a three-component ICC profile, and an RGB exponential
  function or a stitching function with up to 64 sampled parts.
  Checks cover the resource binding and shape. The writer preserves
  the original content and resources without evaluating functions or
  validating profile data. Nested, incomplete and extended sections
  and sections in Form streams remain unsupported.

The usual visibility, action, structure, work, stream and saved-copy
checks apply to all three cases.

### Locating a flattening refusal

In 0.4.0, #375 adds context to
`FlattenFailedError.detail` without changing which forms can be
flattened. The message describes the first failed check in processing
order. It is for people and its wording may change. It does not list
every problem in a file.

Page and annotation positions start at zero. The annotation position
counts all entries in the page's `/Annots` array, including links.
An input position refers to the interactive file. Structure checks
report positions in the file being checked, which can also be the
reopened copy. MCIDs and parent keys are the actual slot numbers and
number tree keys.

- A missing normal state is identified for a checkbox only when the
  widget explicitly selects `/Off` and the known normal states lack
  a match. Missing or unknown state information alone cannot establish
  this. The reader does not infer a blank appearance.
- An `/AA` entry indicates additional actions. A script indicator
  identifies a key or action kind. Neither observation establishes
  execution. An unsupported opening action dictionary and an unsupported
  destination array are distinguished where the check reaches them.
  No action is followed or executed for diagnostics.
- An unlinked widget can be located in the annotation array. An
  unclaimed parent entry is identified by its key. After the logical
  walk, a remaining page slot lacks a matching logical child and a
  remaining annotation lacks a matching `/OBJR`. Page slots are reported
  first, in page and MCID order, then annotations in page and array
  order. The check assigns no missing owner.

The added context uses fixed descriptions and positions already known
to the checks. It omits field names, document text, URLs and action
payloads. Positions can still identify parts of a particular file.
Review diagnostics before sharing them.

### Page groups with matching RGB artwork

In 0.4.0, #378 makes a narrow exception
to the transparency group exclusion in [Flattening forms](#flattening-forms).
It applies to a page with widgets. The page keeps its own group and
original content. The new placements follow that content after the
graphics state has been restored.

- The group must specify `/S /Transparency` and an explicit
  `/CS [/ICCBased …]`. Isolation and knockout must be absent or
  false. The profile must be an indirect stream with integer `/N 3`,
  without an alternate space or custom range. Its stored and decoded
  sizes are each limited to 1 MiB. The decoded bytes count against
  the document syntax budget. The check covers the size, signature,
  RGB display and XYZ header, version 2 or 4 and a bounded tag table
  with white point, RGB primaries and tone curves. It does not validate
  the transforms, select a replacement profile or convert colours.
- Each painted widget must use a plain Form with a single local colour
  space referring to that **same profile object**. Matching byte content
  in a different stream is insufficient. Every fill and stroke requires
  an explicit selection and three components in range, tracked separately
  through saves and restores. Only simple path artwork is supported.
  Up to 16 local graphics states may specify normal blending, full opacity,
  no soft mask, no alpha source or overprint, overprint mode 0 or 1 and
  Boolean stroke adjustment. Unknown entries, device colour overrides,
  text, images, shading and nested calls in the appearance are excluded.
- The original page may directly invoke a Form outside a text object
  with a matching group, empty resources and only a leading setting
  (`TL`), `q`, an empty `BMC EMC` span and `Q`. This draws nothing.
  It cannot be used as widget art or reached via another Form. A cached
  check is specific to the stream's role and the page's profile.

The writer checks written and resolved bindings, then rechecks the
group and placed resources by page and placement name on reopen.
The existing fingerprint covers the exact calls, group, profile bytes
and shared references. All other restrictions and budgets still apply.

### A pressed Off stream and a missing normal state

In 0.4.0, #379 adds a note to the
[missing normal state diagnostic](#locating-a-flattening-refusal).
When an explicitly off checkbox has no matching normal state, a
readable `/AP /D /Off` stream on that widget cannot supply it. The
pressed appearance is for interaction. Even an apparently blank
rectangle on screen does not establish a safe normal appearance.

The note requires a stream reference and decoded bytes from the same
bounded appearance read on the same annotation. It says nothing about
what the stream paints. An unreadable or over-budget stream, a rollover
appearance, another state or a neighbouring widget cannot trigger it.
Absence of the note does not prove that the file lacks a pressed stream.

Provide a saved form with the intended normal `/AP /N /Off` artwork
and consistent field and widget states. Flattening still refuses the
whole form when the required normal appearance cannot be verified.
It never uses the pressed stream as a fallback or draws a replacement
border.

### Compatible flattening

In 0.4.0, #382 makes one opt-in exception
to the saved artwork requirement in [Flattening forms](#flattening-forms)
and the [pressed Off rule](#a-pressed-off-stream-and-a-missing-normal-state).
`FlattenForms()` and `FlattenForms(mode="strict")` keep those rules.
`FlattenForms(mode="compatible")` may draw a missing normal Off
state as an inset frame. Static mode has a separate
[hairline rule](#checkbox-hairlines-in-static-copies).
The mode is keyword-only. Identical operations collapse. Conflicting
modes or any other operation in the same session fail in either order.
To fill first, save the fill and start a new session on its bytes.

**When generation is allowed**

- An unchecked checkbox has an explicit widget `/AS /Off` and an
  `/AP /N` dictionary with exactly one readable on Form and no Off
  entry. An absent dictionary, a null, broken or undecodable normal
  entry or a missing widget state cannot qualify. Existing selected
  artwork takes precedence. The on, pressed and rollover drawings supply
  no marks or colours for the new drawing.
- A top-level `/FT /Btn` field either is the widget or has an exact set
  of widget children with matching parent and page links. Only the common
  field flags are supported. Each of `/V` and `/DV` must be absent or
  the name `/Off`. Absence remains absence. No value is inferred. No
  export array or inherited declarations from higher fields are allowed.
  Names of fields on the form must be printable, distinct and nonempty.
- Every sibling must explicitly select Off. On names must all agree or
  be pairwise distinct, with 1 to 85 bytes each under the raw name checks.
  Existing Off drawings in such a group stay in use. Repeated button
  declarations on children must match the directly written field entries.
  Both the original syntax and the resolved dictionaries are checked.
- Generated boxes count as painted for overlap, structure and resource
  checks. They cannot be drawn on a page with a transparency group.
  Tagged boxes need the same verified structure links as saved artwork.
  The existing document, action, visibility, warning, placement and
  limit checks apply to the whole operation. All appearance rows on a
  page requiring generation must be readable within the page budget.
  The new check also rejects damaged pressed or rollover bindings.
  It does not interpret their drawings. The form dictionary is limited
  to the entries allowed for blank text. Other extensions can block
  generation even on a form whose remaining widgets have saved artwork.

**What is drawn and reported**

Use an isolated vector Form with an empty resource dictionary and
the widget's width and height in default user space. A solid rectangular
stroke lies entirely inside the widget, inset by half its width.
The default width is one user unit and the default colour is DeviceGray
0.5. The centre is transparent unless a background is specified.
A solid `/BS` can supply `/W` from 0.001 up to, but excluding, half the
shorter side. `/MK` may supply `/BC` and `/BG` as direct device grey,
RGB or CMYK arrays. An empty background is transparent. A string `/CA`
caption for the on state draws nothing here. Zero rotation is supported.
Refuse a transparent border, legacy `/Border`, dashes, icons and other
unsupported decoration. Drawing coordinates and components use up to
six decimal places. A viewer may show different colours, omit the
background or draw a screen-width outline across the rectangle edge.

Charge the generated bytes alongside the distinct input appearance
streams against the 8 MiB page budget and include them in the syntax
and resource checks. On reopen verify the named Form, its box, empty
resources and exact drawing bytes against the original plan, as well
as the page placements, structure and other saved entries.
`Edited.generated_appearances` is a keyword-only tuple of indirect
input widget `AnnotationRef` values in increasing page and annotation
order, each once. It is empty for strict flattening, any flattening
without generation and other operations. The receipt belongs
to the checked edit result. Input facts and QPDF warnings stay unchanged.

### Structure-only strikeout

In 0.4.0, #384 adds a second case for
`FlattenForms(mode="compatible")`. It qualifies only the requirement in
[Flattening tagged forms](#flattening-tagged-forms) that every annotation
key belong to a page annotation. The default and explicit strict calls
still refuse an unclaimed key.

Static mode also supports this pair under the same conditions (#567).
It checks the pair during the existing static storage walk. The entire
active graph must satisfy the strikeout spelling rules, including unused
states. Both visit limits apply and each object stream is charged once.
`StaticLoss.retained_strikeouts` reports one for this pair and zero
otherwise. The count discloses hidden review information without including
names or annotation text in the receipt.

- There may be exactly one additional parent-tree key. Its indirect
  standard `/Annot` element must occur once in the logical tree, with a
  matching parent and an explicit page. Its direct `/K` array holds a
  direct `/OBJR` followed by one integer MCID. The object reference
  contains only its type and target. The original indirect page parent
  array at that MCID must identify the same element. The existing
  content on that page must declare the ID exactly once.
- The target is an indirect `/StrikeOut` with that `/StructParent`,
  flags 4, one rectangular quadrilateral and an RGB colour. Its sole
  normal appearance is a self-contained Form with the same box,
  translated to the origin, and one horizontal RGB stroke. Only
  the optional PDF procedure set is supported in its resources. The
  annotation can have direct string author, subject, name, contents,
  creation date and modification date entries.
- The indirect `/Popup` has flags 28, an explicit `/Open false` and
  a reciprocal parent link. Both objects have bounded positive
  rectangles. Neither has a page pointer or appears in any page's
  annotation array. No new annotation, page call or logical child
  is made for either. Both remain reachable through their existing
  structure links, including metadata and stored drawing bytes.
- Verify written references and resolved objects across the active
  cross-reference table, including objects outside the logical tree.
  Check reference counts for the element, original page array, number
  tree nodes, pair and appearance. Refuse extra owners, unsupported
  entries, unlinked widgets, action dictionaries and script indicators.
  A direct layout attribute dictionary on a structure element may
  contain only its owner, box, placement and line height. Opening
  actions are outside this exception.
- Limit this extra check to 4,096 cross-reference entries. Direct
  values may nest 32 levels. Their visits, the trailer and the
  repeated page membership checks share the 131,072 structure visits.
  Charge each referenced object stream once and the retained appearance
  against the existing 32 MiB decoded budget. Each is limited to 8 MiB
  stored and decoded, with at most 4,096 entries per object stream.
  The simple stroke program is limited to 1,024 decoded bytes.
  All other placement, warning, document and resource checks still apply.

On reopen, reconstruct the association and repeat these checks.
Compare the key, page and MCID, and verify the full structure
fingerprint including logical order, shared identities and artwork
across object renumbering. This retention adds nothing to
`Edited.generated_appearances`. The copy retains data that ordinary
page display does not show. Flattening does not sanitize or redact it.

### Static form copies

In 0.4.0 (#386), `FlattenForms(mode="static")`
is a separate choice for a snapshot of saved normal appearances. It
supersedes the field action refusal only for the bindings below. It is
never a fallback. The default, explicit strict and compatible modes keep
their rules. Identical operations collapse. Different modes or combining
flattening with another operation fail in either order. The interactive
input stays unchanged.

**What the copy shows**

The original subset requires printable, visible, selected normal
artwork even for an empty text field. For later exceptions see
[screen-only text](#screen-only-text-in-static-copies),
[checkbox hairlines](#checkbox-hairlines-in-static-copies) and the blank
text rules below. The operation paints that artwork without
evaluating scripts or formatting values.
Painted text need not match a field value or a viewer's display after
processing a keystroke or format event. Review the saved appearance
before sharing it. Flattening cannot sanitize or redact a document.

**Which interactions may be removed**

- Only untagged forms containing uniquely named, indirect, merged text
  fields and checkboxes are supported. Each widget must occur once in
  the top-level field array and once on its declared or verified page.
  The form and those arrays cannot be shared. No other annotations are
  supported. The ordinary field flags are allowed, plus Multiline,
  DoNotSpellCheck and DoNotScroll for text. Passwords, file selection,
  rich text and split field trees are excluded.
- Only a text widget's direct `/AA` dictionary can bind actions. Its
  nonempty set of events is limited to `/K` and `/F`. Each value must
  reference a different indirect dictionary containing `/S /JavaScript`,
  a direct `/JS` string and optionally `/Type /Action`. The string is
  opaque. Each action must have exactly one incoming reference from
  that event. A matching plain definition with **zero** incoming
  references has no trigger and can disappear in the full rewrite.
  It adds no receipt entry. Shared definitions, chains, script streams,
  extra events, ambiguous declarations and other actions fail the copy.
- Check the written and resolved object graphs, including unlisted
  objects and references from the trailer. Match the complete set of
  action objects and the event, owner, page, position and target of each
  binding against an independent action walk. Opening views, name trees,
  outlines, embedded files and additional page or document actions are
  excluded. Conservative key checks can reject unrelated uses of the
  same names. The existing signature, encryption, XFA, visibility,
  layering, warning, placement and resource restrictions still apply.
- On each read require a conventional trailer and at most 4,096 active
  cross-reference entries with no compressed objects. Allow 131,072
  visits to written values and references, nesting at most 32 levels.
  Existing document, appearance, content and deadline limits also apply.
  On reopen, verify removal of the form, widgets, action objects and
  script bindings, including detached definitions. Verify page geometry,
  placement commands, appearance bytes and resources against the plan
  across renumbering. Any failure discards the entire result.

**Receipt**

`Edited.removed_actions` is an immutable tuple, empty by default.
Each `RemovedAction` identifies one input `widget` by `AnnotationRef`,
its `event` (`"K"` for keystroke or `"F"` for format) and `kind`
(`"JavaScript"`). Order is by input page and annotation, then keystroke
before format. Nothing points to an action index in the copy. The
receipt includes no script, URL, field name or value. Check it before
sharing. It is independent of warnings and `generated_appearances`.

### Blank text in static copies

The blank text extension (#388) extends
[Static form copies](#static-form-copies) in two places. Static mode
can omit a proven blank text widget's drawing, and a form with such
a widget can use the packed representation below. All other #386
requirements remain. Default, strict and compatible calls keep their
existing rules.

**What disappears**

- Apply the checks in [Flattening blank text fields](#flattening-blank-text-fields)
  to the merged, indirect, uniquely named text widget and form defaults.
  The widget must be visible and printable. Both the original syntax
  and the resolved values must establish absence of `/AP` and `/AS`.
  Each of `/V` and `/DV` must be absent or a direct string of zero
  bytes. A null, dangling reference, byte order mark, whitespace, rich
  text, border, background or other decoration fails this proof.
  `/MK` can be an empty dictionary. Use the existing selected artwork
  whenever present. Only the [hairline rule](#checkbox-hairlines-in-static-copies)
  permits missing checkbox artwork in static copies.
- A blank widget can also carry the verified `/AA` entries of #386.
  Count each removed keystroke or format binding in input order,
  even on an entirely blank form. Never run an action. Paint nothing
  and add no appearance call for a blank widget. Retain the page
  underneath, including where two independently verified blanks overlap.
- On these forms a written `/TU` must be a direct string. It is
  non-painted metadata. **A static copy loses the interactive tooltips
  and field accessibility labels**, including those of painted siblings.
  Never infer a field value from a label or put it in a diagnostic
  or removal receipt. This is a visual snapshot, without any guarantee
  of redaction, sanitization or preservation of form accessibility.

**Packed inputs**

- Require one revision, generation zero for active objects and an
  active cross-reference stream at `startxref`. A forward `/Prev` can
  identify one additional stream for the lower range. Require complete,
  disjoint coverage, one contiguous range per section, at most 4,096
  positions including free entries. Compare each decoded record with
  the engine table, including object offsets, container numbers and
  slot indices. Count references from each section once. The active
  section also supplies the trailer and adds no second set of edges.
- For each object stream, verify its direct header declarations,
  strictly ordered offsets, exact slot boundaries and both directions
  of membership. Every slot holds one complete value and has one
  matching active record. Walk every written and resolved value,
  including detached definitions. Reject extra containers, shared
  references to the containers, unsupported filters and ambiguous
  or stale slots.
- Streams in this check may be unfiltered or use one direct
  `/FlateDecode`. A cross-reference stream can also use PNG Up
  prediction with one record per row. Limit each container to 8 MiB
  stored and decoded. Charge each once against the 32 MiB syntax
  budget, including the row filter bytes before undoing prediction.
  The existing graph, declaration, document and deadline limits apply.
  Save a conventional copy and repeat the form and action removal
  checks on reopen. Compare the actual page contents, resources,
  placements and geometry against the plan, including pages on which
  no widget contributed a drawing. A failure returns no copy.

### Static field and page plans

In 0.4.0 (#390), the following rules extend
[static form copies](#static-form-copies) and [blank text in static
copies](#blank-text-in-static-copies). They supersede only the draft
restrictions on field shape and flags, exclusive action targets, absent
links, opening views, empty outlines and packed inputs described below.
Default, strict and compatible calls keep their rules and refusal order.

**What a caller loses**

Every successful static snapshot has an immutable `Edited.static_loss`.
Other operations leave it at `None`. `StaticLoss` reports the number of
terminal fields and widgets removed, verified blank widgets left without
paint, direct alternate names (`/TU`) lost and widgets without logical
links on tagged pages. Count each live declaration once, including a label
on a parent field with multiple widgets. The form's names, values,
defaults, options, tooltips, accessibility labels and editing behaviour
are no longer available as form data. The copy can still contain that
information elsewhere. Keep the original.

`Edited.removed_actions` retains its input widget references and event
order. `StaticLoss.field_actions` lists each separate terminal field's
triggers as `RemovedFieldAction` with its input `FieldRef`, event and
kind, in object and generation order, keystroke before format. Count
each binding even if targets coincide. No event is inferred for a child
from its parent. Neither receipt includes field text or action payloads.
A retained opening view has no removal entry.

**Ownership and appearance**

- Join the checked page placements to the complete indirect field tree.
  Each child occurs once with the exact parent. Require one incoming
  field-tree edge per node, one backlink per child and one annotation
  slot per widget. Verify every edge in the written and resolved graphs,
  including indirect arrays. Additional paths from retained objects or
  unlisted dictionaries fail, with the limited exception for
  [unused text declarations](#unused-text-declarations-in-static-copies)
  below. Separate field and annotation arrays cannot be shared.
  Other page annotations remain outside this static subset.
- Accept ordinary text fields, checkboxes, radio buttons, combos and lists
  with verified selected normal appearances. Check inherited type, flags
  and length, actual child membership and button state. Use the existing
  placement and resource checks. A saved appearance can differ from its
  stored value or a viewer's formatted display. Never infer text or use
  pressed or rollover paint. A direct, unused On key with escaped spaces
  may recur in direct appearance state dictionaries when Off is selected.
- Apply the blank proof through every ancestor even when a nearer value
  shadows it. A blank text widget may have a checked default appearance
  declaration. A comb field needs a positive effective integer maximum
  length at most 65,535 and cannot also be multiline. No nonempty value
  or default, decoration, state, malformed appearance or mixed presence
  within one field qualifies for omission.
- A merged text widget, separate terminal text field or its widget may
  own the direct keystroke and format bindings of #386. An empty direct
  event dictionary on a separate widget is allowed only alongside the
  parent's checked bindings. Definitions can be shared for the same
  event only if every incoming reference is accounted for. Compare every
  owner, event and target against the independent action walk. Reject
  other bindings, chains, execution requests and unresolved declarations.

**What the copy preserves**

- A separately owned indirect catalog opening action may specify the
  previously supported explicit local GoTo page view. Verify both ends
  of this edge and fingerprint the destination by page position on both
  reads. An indirect empty outline dictionary with only its type and
  zero count may remain. No script runs and no destination is followed.
  Nonempty outlines, name trees and general navigation remain excluded.
- Accept tagged pages only with a verified page tree of marks and
  **no** widget associations. Check all page parent keys, logical
  children, physical marked content and number-tree slots in both
  directions. Require absence of widget structure keys, object links
  and competing Form roles. A layout attribute on a verified structure
  element is distinct from an action. Compare printable UTF-8 role
  names of at most 127 bytes against their indirect role map by exact
  bytes. This exception does not apply to resource or operator names.
  Keep the original structure, marks and order without creating a
  position for the new paint. The result can lose accessible information
  and makes no PDF/UA claim.
- The packed proof of #388 also applies to fully painted forms. An
  object stream may extend another verified active object stream at
  an earlier byte offset, or a later one in the same save under the
  [revision checks](#revisions-in-static-copies) below. Count exactly
  those references. Check every slot independently, with the same
  single-revision, size, nesting, work and decoding limits. Reject
  unproved histories or aliases.
- Reopen the conventional result. Reconstruct the surviving graph,
  compare structure, page geometry, commands, streams and resources,
  and repeat the action and form removal checks. Signature, encryption,
  visibility, overlap, warning, budget and deadline rules still apply.
  Any disagreement discards the whole result.

### Screen-only text in static copies

In 0.4.0 (#475, approved 2026-12-28), static mode can
preserve a visible text widget that does not print. Its flags must be
absent or integer zero. Require a verified, saved normal Form on a
page without a transparency group, in PDF 1.5 through 1.7 or 2.0
without existing optional content. Keep all other checks. Never infer
a blank, normalize a marker or generate a drawing for this case.
Buttons and other modes retain their visibility rules.

Add one optional content group with View ON and Print OFF, base state
ON, and separate View and Print usage applications. On each affected
page copy the property list and require an unused `/PdfactsScreen`
name. Wrap only the corresponding Form calls in `/OC` marked content
inside any reading position. Other uses of the same stream keep their
own visibility. Keep all original artwork bytes and page geometry.

On reopen check the exact planned catalog, group owners, resources and
commands. Report each original widget in `StaticLoss.screen_only_widgets`
in page and annotation order, empty when absent. A reader ignoring layer
print settings may print these widgets. For visual acceptance compare
the untouched inert display overlay and a separate print control with
Hidden added only to the independently verified screen-only slots.
Retain all other overlays and check the control graph before rendering.

### Explicitly colorless text and grouped screen markers

In 0.4.0 (#502, approved 2026-12-28), only static
copies have these two exceptions to [blank text](#blank-text-in-static-copies)
and [screen-only text](#screen-only-text-in-static-copies).

- A printable text widget with no `/AP` or `/AS` can carry two local
  dictionaries that explicitly specify no color. Require exactly
  `/BS << /S /S /W n >>` and `/MK << /BC [] /BG [] >>`, in either
  key order. The supported widths are direct integers 1 through 4
  with at most ten token bytes. Both arrays must be direct and empty.
  Even `[0]` specifies paint. Missing colors, additional keys, a dash
  pattern or a separate `/Border` cannot establish this exception.
- Each dictionary can be direct or an indirect dictionary with
  exactly one incoming reference, from this widget in this role.
  Check the original keys, references, values and array contents
  against the resolved objects, including packed definitions and
  references from objects outside the field tree. Continue to require
  absent or byte-empty text and defaults throughout the field ancestry.
  Keep all other blank checks, including visibility, ownership,
  interaction, overlap and tag checks. Omit the drawing and count
  the widget once in `StaticLoss.blank_widgets`.
- On an already supported RGB ICC or DeviceRGB transparency group
  page, a screen-only text widget can keep a saved empty marker.
  Require a direct `/AP` with just `/N` referencing the typed Form,
  the existing grouped marker resource checks, and exactly
  `/Tx BMC EMC` with allowed whitespace in at most 256 decoded
  bytes. Bound the direct stored length to 4,096 bytes and require
  complete decoding, even if a printable widget uses
  the same stream. Check the empty text and decoration declarations
  for this use. The colorless pair above is also allowed here.
  No other screen artwork gains permission on a grouped page.
- Preserve the original Form bytes, placement and any reading position.
  Keep the View ON, Print OFF wrapper around this call only and list
  the input widget in `StaticLoss.screen_only_widgets`. This typed
  marker contributes neither a blank omission nor a normalized marker.
  Verify the saved graph, including layer settings and actual calls,
  on reopen. Default, strict and compatible behavior is unchanged.

### Terminal names in static copies

The change (#468) extends the printable-name requirement for
static copies only, including forms with verified blank widgets. A
decoded terminal component may contain one control from U+0001 through
U+0017, after at least one character. Ancestors must be printable.
Keep rejecting NUL, U+FFFD, unknown names and duplicate full names.

When any name needs this extension, require every component to contain
a non-whitespace character. Check the original qualified name and the
spellings obtained by dropping the control, replacing it with a space,
or truncating at the control. Also check the trimmed spaced and truncated
names, including outer spaces on printable names. A truncated full name
must still contain a non-whitespace character. A spelling can repeat
within one terminal, never across terminals. Shared widgets still refer
to a single field. This check neither renames a field nor places its name
in a receipt. Forms with printable names throughout keep the existing
comparison. The default, strict and compatible calls are unchanged.

### Revisions in static copies

The change (#392) extends the packed input rules
of [Blank text in static copies](#blank-text-in-static-copies) to a
bounded sequence of saves. Only static copies use these rules.

- Accept up to 16 complete revisions with cross-reference streams.
  The first can have two disjoint sections. Each later revision names
  the immediately preceding one. Sparse index ranges must be ordered
  and disjoint. The combined table covers every position at every
  revision. Free rows can point only to other free rows or zero.
  Active generations remain zero. A replacement keeps its storage
  kind. A free object number cannot be reused.
- Require the same catalog reference throughout. Where file identifiers
  exist, the permanent one stays fixed. The second can change between
  saves. Both parts of a split section must agree. A superseded
  document information reference must still identify ordinary metadata.
- Every compressed slot must belong to a record from the revision
  that introduced its container. Match the final table to QPDF in
  both directions, including each compressed object's slot. An older
  value needs a later replacement to cease owning its references.
  Check superseded values for protection markers. Never follow their
  old field or action references when planning the current copy.
- In static copies only, an object stream can use `/Extends` to refer
  to a verified active object stream in the same save in either byte
  order (#470, approved 2026-12-28). A target in a different save must
  still be earlier. Bind each stream to the save that first claims its
  slots and verify its position within that save. Repeating a row in
  a later section does not transfer ownership. Check every incoming
  reference. Reject self references and cycles anywhere in the graph,
  including disconnected components. An extension imports no slots.
- Retain the 4,096-position bound. Charge decoded rows and superseded
  values to the existing work budget. Keep the existing stream,
  declaration, signature and deadline checks. The independent copy
  contains the current snapshot and does not preserve revision history.
  Keep the original for that history. A failure returns no copy.

### Isolated parent index records in static copies

In 0.4.0 (#611), account for the page, annotation and
logical owners before dropping any unclaimed parent index entries.
Check written and resolved references, direct numeric keys and ranges,
and exclusive ownership through the number tree. Count incoming edges
from all active definitions, including objects outside the catalog.
Accept at most 64 such entries under the existing traversal limits.

- A sparse indirect array of up to 4,096 slots may contain literal nulls
  and distinct indirect dictionaries with just a direct role name and
  an empty literal title. Require at least one title per array and at most
  4,096 titles in total. Infer no role or page from these names.
- An unmapped Link element may point through one direct object reference
  to a private, unlisted link annotation with the matching parent key.
  Require the verified borderless shape, no page or appearance, and one
  exclusive HTTP or HTTPS action with no image map or successor. Never
  visit the target. An annotation listed on a page cannot use this rule.

Remove the verified records from the copy, including private annotation
contents and actions. Report counts in `discarded_parent_entries`,
`discarded_structure_titles` and `discarded_unlisted_links`. Keep the
original for this metadata. Preserve surviving keys and the next-key
declaration. Reopen the result and reject leftover disconnected records.
Ordinary modes and the separate structure-only strikeout rule are unchanged.

### Data cell spans in static copies

In 0.4.0 (#607), a logical table data cell can retain
a single direct `/A` dictionary with a literal `/O /Table` and one or
both of `/RowSpan` and `/ColSpan`. Require direct integers from 1 through
4,096 with at most ten bytes per token. No other entries are allowed
in this form of the dictionary.

Verify the `TD` element under a `TR` in a `Table`. One intervening
`THead`, `TBody` or `TFoot` between row and table is allowed. Each role
must be direct and unmapped. Verify logical children and backlinks,
then compare the structure and original spans again after reopening.
Do not infer a header scope, fill in missing dimensions or repair a
table. Existing scoped and summary attributes keep their own checks.

### Navigation and marked content in static copies

The change (#393) extends the [static field and page
plans](#static-field-and-page-plans) to retained links, outlines
and linked widgets. It leaves the opening view rules and the three
ordinary calls unchanged.

- The remaining page annotations must be indirect links with known
  owners and no additional events. Keep an existing link without a
  target inert. Permit one destination or one separately owned action.
  Keep a web action only on a link, with a direct HTTP or HTTPS address
  of at most 4,096 bytes and no image map. Never fetch or follow it.
  **The link can still be clicked in the copy.**
- A retained link whose stored address has no scheme is kept without its
  click action (#612, approved 2026-12-29). The removal is limited to one
  exclusive indirect URI action with exactly `/S` and `/URI`, naming a
  direct, nonempty address of at most 4,096 bytes that contains no colon,
  whatever the byte values. No catalog base, alternative destination,
  additional action, chain or sharing is permitted — the catalog base
  condition covers an explicit null entry too. Exclusivity covers the
  complete graph: the action object must have exactly one incoming edge,
  the link's own `/A`, so a dormant alias anywhere in the file keeps the
  refusal. The bytes are never decoded to infer a protocol, resolved or
  visited. The annotation stays with every visible and structural
  attribute; only the `/A` entry goes, so the link becomes inert like one
  without a target. Count each removal once in
  `StaticLoss.discarded_link_actions` beside `retained_links`, never
  above it, and verify the count against the file. Other unsupported
  addresses and actions remain refusals.
- Keep the existing printable ASCII addresses. For a non-ASCII address
  (#473, approved 2026-12-28), require a canonical UTF-8 host in NFC.
  Use dot-separated labels of 1 to 63 characters. Allow Latin uppercase
  and lowercase letters, ASCII digits and interior hyphens only.
  Exclude credentials, ports and escapes in this authority. Require
  printable ASCII without spaces after the host, beginning with a slash,
  question mark or number sign if present. Preserve the string bytes
  exactly. Readers may display the host differently.
- For local navigation require the actual page in this document, a
  supported view (`Fit`, `FitH`, `FitV` or `XYZ`) and literal parameters.
  Names must be unique strings in a single sorted destination leaf.
  Verify both directions of the outline tree, each count and the order
  of siblings. Limit the walk to 4,096 entries and depth 24. A separate
  obsolete subtree must point back to the same outline root without
  any incoming edge from outside the subtree. Only local jumps are
  permitted there. Verify that none survive.
- Check every retained action against the independent action inventory
  before and after the rewrite, including the new annotation positions.
  Compare destinations by page position across renumbering. Compare the
  actual links, names, bookmarks, opening view and viewer preferences.
  `StaticLoss.retained_links` counts link annotations, including inert
  ones. `retained_bookmarks` counts reachable entries, including children
  of closed nodes. `discarded_bookmarks` counts removed obsolete entries.
  No receipt contains a title, target or script.
- If the widgets have logical associations, require one verified object
  reference for each. Replace each reference with a marked placement at
  the same logical position. A page parent array may also identify a
  figure outside the logical order. Require a unique owner and slot,
  matching physical figure mark, page, alternate and actual text and
  layout attribute. Preserve the existing omission from the reading
  order. Do not repair or infer a relationship.
- On a page with a verified ICC transparency group a text appearance
  with empty resources can consist solely of a `/Tx BMC EMC` marker
  pair in at most 256 bytes. Require absent or empty values and defaults
  throughout that field's ancestry. Preserve the stream and placement.
  Artwork still requires the colour and graphics-state checks. A button
  highlight mode never selects a pressed drawing for the copy.

### Process sets on empty ICC text appearances

In 0.4.0 (#609), a static copy can also keep an empty
text marker on a verified RGB ICC transparency page when the direct
resources contain only a direct `/ProcSet [/PDF]`. Require a direct
`/AP` with only `/N` referencing one exclusively owned, typed Form.
Check the text owner, empty values and defaults throughout the ancestry
and the blank decoration rules for the placement. Keep the existing
screen-only restrictions.

Require the entire program to be `/Tx BMC EMC` with allowed whitespace.
Check the direct stored length up to 4,096 bytes and complete decoding
within 256 bytes. Preserve the call, Form and process set and verify
them again on reopen. No other declaration or painted content qualifies
under this rule. The original empty-resource case keeps its own checks.

### Reading positions in static form copies

In 0.4.0 (#399), keep the position of each verified
widget in its Form structure element. Page order determines the new
marked content IDs. The original slot in the logical children determines
where each reference belongs, including when several widgets share
a direct array of children. Preserve other children and their order.
Each widget still needs a unique annotation slot, parent key, object
reference and matching page. Reject partial widget linkage, non-Form
associations, indirect arrays with multiple children to replace and
ambiguous owners. Leave unrelated marks and the existing role map alone.

A linked text widget without an appearance must pass the same blank
proof as an unlinked one, including its ancestors. Give it an empty
marked sequence with no paint or replacement text. Include it in
`StaticLoss.blank_widgets`. Keep the original structure label if present.
The form's own tooltip and alternate name still disappear. Neither the
empty sequence nor the retained tag guarantees what a screen reader says.

Layout attributes on verified elements can also retain a writing mode
(`LrTb`, `RlTb` or `TbRl`), numeric text and end indents and baseline
shift, nonnegative width, height or text decoration thickness, and
a three-component text decoration colour with each component in
[0, 1]. Keep these attributes in the saved structure. Reopen and
check logical order, page marks, parent arrays and the stored graph.
Default, strict and compatible calls keep their existing rules.

### Text editing resources in static copies

A static snapshot (#400) can remove local editing
resources (`/DR`) with an empty text widget. These defaults disappear
with the field. Its saved appearance, if any, keeps its own resources.
Do not promote editing resources to the page, substitute a font or
generate a value. Removing a reference does not erase the resource
if the document still uses it elsewhere.

- Accept a direct dictionary of font and encoding maps with 1 to 16
  bindings in each present map. Each entry must resolve to the checked
  indirect object. Limit fonts to Type 1 declarations with a base name,
  optional name and optional named encoding or a reference to an
  encoding in that widget's map. Check that binding for each widget.
  A separate encoding has only its type and a direct Differences array
  of up to 512 items. Each range starts at a byte code and contains
  at least one name, without exceeding code 255.
- Require the same ancestor, value, event and decoration checks as
  for a verified blank. Without an appearance the widget contributes
  to `StaticLoss.blank_widgets`. With an appearance require a single
  saved normal Form containing only a `/Tx BMC EMC` sequence and
  whitespace in at most 256 decoded bytes. Keep the stream and
  placement, including when several verified widgets use it. It is
  neither an omitted drawing nor newly generated artwork.
- Preserve the full object, resource, action and saved-copy checks.
  The three ordinary calls retain their rules.

### Static copies on DeviceRGB group pages

In 0.4.0 (#402), static mode also accepts a page
transparency group with the explicit name `/DeviceRGB`. Check the
written and resolved entries. Isolation and knockout must be absent
or false. Keep the original group and page content. Exclude device
colour overrides, nested groups and generated appearances. The
existing ICC and ordinary mode rules remain unchanged.

- The original page content runs inside a graphics save and restore.
  Require balanced scopes. Each placement starts from the restored
  state, with initial black fill and stroke. Verify a plain saved Form
  with empty resources or just `/ProcSet [/PDF]`. Permit opaque path
  painting with the initial black or explicit black or white in
  DeviceGray. Track fill and stroke through saves and restores.
  Exclude other colour selections, blend or opacity changes, shading,
  text, images and nested calls in the placed artwork.
- A saved text or combo box on these pages can instead have one local
  font and a clipped text object (#503, approved 2026-12-28). Require
  a single normal Form with one incoming reference, identity matrix,
  direct resources and the PDF and Text procedure sets. Check the
  resource name against the single indirect WinAnsi TrueType font.
  Require matching descriptor and base names, nonsymbolic flags, a
  direct width array covering the declared range, and exclusive
  descriptor and font program references. Check the complete decoded
  program within both font and aggregate limits, its static monochrome
  table directory and embedding flags. This does not certify individual
  glyph outlines or substitute a font from editing defaults.
- Require a rectangular clip inside the Form box within a saved
  graphics state in a single `/Tx` sequence. A white rectangle inside
  the box may precede the sequence. Require explicit black DeviceGray
  text, a positive size and one or more `Td` and `Tj` pairs with origins
  inside the clip and nonempty strings in range. Limit the decoded
  artwork to 64 KiB and numeric tokens to 12 bytes. Keep the entire
  stream, including any background when every code is a space. The
  stored appearance remains authoritative. No text is regenerated.
  Viewers can antialias page text and form text differently.
- An empty text marker is a separate case. Require the exact nonpainting
  sequence and the empty text and decoration checks of the preceding
  section for each widget. Preserve the stream. Never infer blankness
  from an unused font or a procedure set.
- Repeat the group and artwork checks against the actual placement
  names in the saved copy. Compare the complete group, resources and
  content with the plan. No colour conversion or rasterization occurs.

### Static appearance selection

In 0.4.0 (#396), static snapshots can add a
missing Form subtype to an empty text marker on a page without a
transparency group. A separate [single-space case](#intersecting-markers-and-saved-spaces-in-static-copies)
also requires an ungrouped page. Default, strict and compatible calls keep their existing rules.

Select the normal appearance against the verified field owner and the
widget's position in the page annotations. A saved Form keeps its
drawing. A [verified blank without artwork](#blank-text-in-static-copies)
has no placement and counts towards `StaticLoss.blank_widgets`. A saved
marker **has** a placement, even though it paints nothing. Preserve the
same coordinates, page resources and any established reading position.
Do not assign a position to an independently unlinked widget.

For an empty marker without `/Subtype` require all the following.

- Use the static text field and blank declaration checks, allowing the
  marker binding and an independently verified structure association.
  Check every level of the field chain. Require absent or byte-empty
  current and default values, supported flags and no decoration. Keep
  the checks for alternate names, triggers, visibility and geometry.
- The widget has a direct `/AP` with just `/N`, an indirect stream with
  exactly one incoming reference. Reject null or unresolved subtypes,
  state selectors, aliases and alternative appearances. The stream
  dictionary has a direct bounding box, optional direct matrix and
  optional `/Type /XObject`. Its direct resources may contain only
  `/ProcSet [/PDF]` and a direct font dictionary with at most 16
  indirect Type1 or TrueType font dictionaries. The marker uses none.
- Require a direct length of 1 to 4,096 bytes. Accept unfiltered data
  or a single complete Flate stream without parameters. The entire
  decoded content is at most 256 bytes and consists of `/Tx BMC EMC`
  with only spaces, tabs, CR or LF as whitespace. Apply the existing
  content, resource and document budgets.

Bind a private copy under a fresh page resource name. Add only
`/Subtype /Form` to the stream dictionary. Preserve the original stored
bytes, including compression. On reopening, resolve the saved binding,
repeat the marker and ownership checks, and compare the actual
placement, contents, resources, structure and navigation with the plan.
`StaticLoss.normalized_markers` is a tuple of input `AnnotationRef`
values in page and annotation order, empty by default. These widgets
do not count as omitted blanks or generated artwork.

A missing normal Off state requires the separate
[hairline proof](#checkbox-hairlines-in-static-copies). A pressed or
rollover drawing cannot establish the normal outline.

**Interaction with reading positions, editing resources and page groups**

A linked blank keeps its empty marked sequence even though there is
no drawing to place. A linked marker keeps a Form call in its own
sequence. Preserve each logical slot independently, including when a
Form element also contains other children. All widgets of one text
field still have to agree on the presence of normal artwork.

Check widget-local editing defaults independently for both cases.
An editing font name never resolves an appearance resource, even if
the names coincide. On a DeviceRGB or ICC transparency group page,
the existing group rules still require a saved Form subtype. An
otherwise eligible untyped marker on such a page stops the copy.

### Intersecting markers and saved spaces in static copies

On 2026-12-28 the maintainer approved these static extensions (#537).
Use the same bounded storage walk, blank and appearance checks, shared
resource graph, placement fit and saved-copy verification. Neither
case generates a drawing or counts as an omitted blank. The two
receipts below list original widgets in page and annotation order.
Both default to empty. Ordinary modes retain their existing restrictions.

- Two intersecting widgets may retain their calls if each is a printable
  merged text widget with no parent, value, default, state or actions.
  Require a private typed normal Form with the exact nonpainting marker
  sequence above. Apply the same dictionary and data limits, permitting
  a literal `/FormType 1`. Require an ungrouped page and verified blank
  declarations without decoration. Keep checking both boxes against all
  other annotations and any generated outline clearance. Record each
  participating widget once in `StaticLoss.overlapping_markers`.
- For a top-level text terminal with separate children, a direct value
  consisting of a single ASCII space, zero field flags and no default or
  events, a missing normal Form subtype can be supplied. Require printable
  children on ungrouped pages with no child values, actions, decoration or
  alternate views. Each must own a private normal stream. Check **every**
  sibling drawing, preserving its own bytes, resources and placement.
- Use the marker's length, filter and numeric bounds. Require an identity
  matrix, a single local font, and a PDF procedure set optionally including
  Text. Within one Tx marked sequence require one text object, one font
  selection, black device gray, one bounded position and one show of exactly
  the stored space. Allow a repeated black selection or a saved graphics
  state with a rectangular clip inside the box. Never infer absence of ink
  from the character. Verify the name and size in each widget declaration
  and allow automatic size on the terminal. The selected font must be the
  same indirect dictionary on all siblings and in the form defaults.
- Require the existing nonsymbolic embedded TrueType descriptor, widths,
  program size, table directory and embedding rights checks. Here the
  unchanged program can have either the numeric signature or the legacy
  `true` signature. Filling and grouped text keep their numeric requirement.
  Require positive advance at code 32 and a private MacRoman encoding
  dictionary with direct ordered differences that leave code 32 unchanged.
  Account for the global binding, selected uses and unused references
  in verified private markers. Refuse all other incoming edges.
- Check removable editing resources separately. Each untyped widget
  has a local editing map without the painting key. Keep every selected
  resource intact and add only `/Subtype /Form`. Bind the category to the
  saved-copy check and repeat the drawing and font checks on reopen.
  `StaticLoss.normalized_spaces` reports the affected widgets, including
  the loss of their editing defaults. Report no values or font names.

### Detached widget lists in static copies

In 0.4.0 (#405), a static copy can omit
one unreferenced duplicate of a verified page's widget list. Count
each such array once in `StaticLoss.discarded_widget_lists` and
count the actual fields, widgets and triggers as before. Other
flattening modes keep their rules.

- Require a separate indirect array containing only references, in
  exactly the order of every annotation on a nonempty page containing
  only widgets. Check the written references, including generations,
  against the resolved objects. A live annotation, field or child
  array cannot qualify.
- Count all incoming references before classifying a list. Even a
  reference from another unused object disqualifies it. Reject a
  second duplicate for the same page. Account separately for the
  edges from the verified duplicate. The field tree, annotation slots,
  parent links and logical associations must still agree exactly.
- The same checks cover active objects in conventional files,
  object streams and supported incremental revisions. Keep the
  existing limits and verify the saved graph without any widgets.
  No appearance, field value or action is inferred from a duplicate.

### Stored Off appearances in static copies

In 0.4.0 (#408), a static copy uses
the widget's actual normal Off drawing under two further conditions.

- A top-level checkbox field with distinct On names across its
  children can have no value or default. Require no parent, value,
  default or options on the field. Each child must explicitly
  select Off and have exactly two distinct verified normal streams,
  one for Off and one for its unique On name. Require exact agreement
  on the field, its children and all selected streams. This rule
  supplies no field value.
- When a button explicitly selects Off, the unused name in a direct
  normal state dictionary may contain high bytes. Require a direct
  appearance dictionary containing only normal, down and rollover
  maps. All present maps must be direct, with the same two names
  and distinct stream targets within each map. Compare the unused
  name as PDF name bytes after decoding escapes, without interpreting
  it as text. Bound this spelling to 254 bytes after the slash and
  the decoded name to 85 bytes. Exclude bytes below 32 and byte 127.
  This allowance applies only to the matching unused dictionary
  key. Other names keep their existing checks.

Neither condition permits a missing normal Off stream, down or rollover
artwork in its place, or a generated outline. Default, strict and
compatible copies keep their previous rules.

### Saved checkbox overprint in static copies

In 0.4.0 (#566, approved 2026-12-28), static mode
has one exception to the overprint exclusion for grouped artwork.
It applies only to a checkbox explicitly selecting its normal Off
stream. Check the written and resolved state map, two distinct streams,
field and widget agreement and each placement, even on a cache hit.
The default, strict and compatible modes keep their previous rules.

- Require the existing RGB ICC transparency group proof. The Form
  has an identity matrix and one local ICCBased colour space bound
  to the very same indirect profile as the page group. Resolve both
  graphics state names in the Form, even if the page reuses the names.
  Require exactly two local states and no other resources.
- Both states explicitly declare `/Type /ExtGState`, Normal blending,
  no soft mask, both opacities one, alpha source false and stroke
  adjustment true. The fill state sets `/OP` and `/op` false and
  `/OPM 1`. The outline state sets both flags true and `/OPM 0`.
- Accept only a short program (at most 2,048 decoded bytes) selecting
  the local space and white `1 1 1`, applying the fill state and filling
  a rectangle with `re f`. It then selects the same stroking space
  and black `0 0 0`, sets width, miter limit, miter join, butt cap
  and solid dash in order, applies the outline state and strokes
  the identical rectangle with `re S`. Require positive dimensions,
  a width above zero and below both dimensions, miter limit at least
  one and a centreline strictly inside the ordered Form box. Keep
  the original clipping of the stroke. No extra operators, scopes,
  transforms, unused bindings or alternate artwork qualify.
- Retain the original program, profile, flags, aliases and placement.
  Verify their bindings again on reopen. No colours are converted.
  `StaticLoss.overprint_widgets` lists each original widget once in
  page and annotation order. It defaults to an empty tuple. Include
  the same saved checkbox pattern on ungrouped pages. There the
  receipt identifies the local three-component ICCBased declaration
  and retained bytes without requiring a group or a new profile decode.
  Other ungrouped artwork keeps its existing rules.

This receipt covers only this pattern. An empty tuple cannot rule out
other uses of overprint. The pinned preview can look identical after
a flag changes. Neither display nor print preview verifies colour
separations or physical press output.

### Checkbox hairlines in static copies

In 0.4.0 (#482, approved 2026-12-28), static mode can
draw a missing normal Off outline only under the following conditions.
Saved normal artwork always wins. The default and strict modes still
require it. Compatible mode keeps its [inset frame](#compatible-flattening).

- Require an unambiguous top-level checkbox with zero field flags and
  no export array. The field can be merged with its widget or own
  a complete group. Check the original declarations and resolved
  objects, including packed entries, field membership, page slots and
  any repeated child declarations. Both `/V` and `/DV` must be absent
  or the name `/Off`. Never infer a value. Every sibling selects
  `/AS /Off` explicitly. On names must all agree or all be distinct.
- At each missing state require `/F 4` and direct `/AP` and `/N`
  dictionaries with exactly one readable normal On Form. Keep the
  existing raw name and stream checks. Match the unused name as bytes
  (1 to 85 decoded bytes), including in any direct down or rollover
  maps. Their keys may only be Off and that On name, with distinct
  stream references within each map. Never use another state's ink.
  Refuse damaged or null entries, a missing selector or any uncertainty.
- Require no `/Border`, `/BS`, background, border color, icon or
  rotation. An `/MK` dictionary can carry a string On caption and
  zero rotation. Require an unrotated unit-scale page without default
  color-space overrides. Exclude transparency groups except for the
  [DeviceCMYK case](#hairlines-on-devicecmyk-pages). Use an ordered
  rectangle with at most six fractional digits and both sides greater
  than two user units. Reserve one additional user unit on each side
  inside the visible page and against all other annotation rectangles.
  Apply the clearance to both outlines of a neighboring pair.
- After restoring page graphics, stroke the exact widget rectangle
  in annotation order using isolated `q 0 w 0.666667 G x y width height re S Q`.
  Leave the interior transparent. Keep any verified marked-content slot
  around this command. Never create a reading position or a layer for it.
  The width is a device hairline. Physical print thickness and the
  appearance at arbitrary zoom depend on the device and viewer.
- Charge the stroke to the page appearance budget and the shared
  content and work limits. Keep all visibility, action, ownership,
  document protection and saved-copy checks. Bind the input page,
  annotation index and indirect identity to the exact byte interval
  in the planned suffix. Reopen and check that interval and the entire
  page graph. An identical drawing elsewhere cannot substitute.
- Report each original widget once in `Edited.generated_appearances`
  in page and annotation order, independently of `Edited.removed_actions`.
  A generated widget counts as painted. It cannot count as a blank,
  normalized marker, screen-only widget or text trigger owner.

### Hairlines on DeviceCMYK pages

The exception (#593, approved 2026-12-29) applies only to
static copies. Keep every checkbox check above. Require at least one
generated hairline on the page. Other widgets on the page may only be
verified blank omissions. Never use a saved placement in this group.

- Require a transparency group with explicit `/CS /DeviceCMYK` and
  absent or false isolation and knockout. Require direct local resources
  and direct colour and XObject dictionaries when present. Keep the
  original graphics and restore the page state before adding any stroke.
- A page colour dictionary may hold up to 64 named spaces. Each must
  point to a singly referenced Separation array with a printable ASCII
  colourant of 1 to 127 bytes other than `All` or `None`. Escaped spaces
  are allowed only at the colourant position of a verified array.
  Require a CMYK alternate and a direct type 2 tint function with
  exponent one, unit domain, four unit ranges and two four-component
  endpoints in those ranges. Keep all names and parameters.
- A directly called Form with its own matching group must have a single
  owner. Check its local Separation and the path program, including
  explicit single-component tints, graphics saves and restores and any
  opaque normal states with overprint off. Zero text leading may occur
  without text painting. No nested group can reuse this permission.
- Repeat the checks on reopen. Compare the original content, resources,
  group and shared references along with the exact added intervals.
  Report the affected subset of `generated_appearances` once in input
  order in `StaticLoss.cmyk_hairlines`, empty by default. Display and
  print preview cannot verify physical line widths or separations.

### Unused text declarations in static copies

In 0.4.0 (#504, approved 2026-12-28), an unused text
field can still point to a live, empty text widget. Check the current
object inventory even after multiple saves. Never reconstruct a former
form or infer an earlier value.

- Require an indirect dictionary with no incoming references anywhere
  in the current inventory, including unused objects. Its only entries
  are a literal `/FT /Tx`, integer `/Ff`, direct nonempty strings `/T`,
  `/TU` and `/DA` of at most 1,024 bytes each and a direct `/Kids`
  array containing exactly one indirect reference. Check the written
  and resolved entries. No value, default, appearance, action or
  extension is allowed.
- Independently verify the child as a merged root text field and a
  printable widget with a logical link. Require annotation flags 4,
  matching field flags, the same direct default appearance bytes and
  an absent or empty direct appearance characteristics dictionary.
  Allow only the type, subtype, page, rectangle, annotation flags,
  structure key, names and the specified style and type entries.
  Require the complete blank proof and an empty marked sequence at
  the original position. Nothing in the unused record can supply a
  parent, field name, action, style or page mark.
- Count exactly one additional incoming edge per affected widget.
  A second declaration or a discarded page list targeting that same
  widget fails. Verify all live memberships independently. The saved
  inventory allows no leftover fields, including unused declarations.
- Report `StaticLoss.discarded_field_declarations` and
  `StaticLoss.discarded_field_alternate_names` separately. Each
  accepted record loses one auxiliary name. Both counts default to
  zero and exclude live fields and labels. Bind the count to the
  planned graph and verify it on reopen. Never report name bytes.

Default, strict and compatible copies keep their existing rules.

### Detached text in static copies

In 0.4.0 (#411), a page parent array can point to
a separate text subtree outside the logical reading order. Preserve
each slot, its page, the stored child order and the absence of a link
to the document's reading order. Do not attach, move or create text.

Follow the parent references to a separate root, then check every
child and backlink. Require indirect elements on a single page,
a depth of at most 24 edges and the existing structure work budget.
Sections and paragraphs can group other elements. A leaf must be a
paragraph or span with one or more marked content IDs. A paragraph
requires a physical paragraph mark. A span accepts a span or paragraph
mark. Each ID must occur exactly once in the page content and point
back to that leaf through the same page array. An element can use a
single role mapping or a named layout class. Preserve both bindings.

Reject repeated elements, extra incoming references and branches containing
annotation or widget references. Reject missing physical marks except for
the isolated positions described below. Verify the structure again
after reopening and compare it with the original plan. The detached figure check and the rules for default, strict
and compatible copies remain unchanged.

### Paragraph layout outside the reading order in static copies

In 0.4.0 (#613), a detached paragraph checked as above
may carry one layout dictionary. Require a literal, unmapped `/P`
role without a class or page of its own. Its single `/K` reference
must lead to an indirect, unmapped `/Span` with an explicit page,
a backlink to that paragraph and one literal integer child. Match
the span to its page parent slot and exactly one physical `/Span`
or `/P` mark. A verified named layout class on the span may remain.
A role mapping or class cannot supply the paragraph or its layout.

Require the paragraph's `/A` to reference an indirect dictionary
owned by that paragraph alone. Both the written and resolved entries
must be exactly `/O /Layout`, a positive numeric `/LineHeight` and
`/TextAlign` set to `/Start`, `/End`, `/Center` or `/Justify`. All three
values must be direct. Reject namespace ambiguity, additional routes
through the structure root, parent index or branch, and action entries.
Use the same bounded storage and structure walks on both reads.

Preserve the layout, reference sharing, page content, child order
and absence from the logical tree. Never create a reading position.
Count each such paragraph once in `StaticLoss.detached_layout_paragraphs`,
zero when absent. Assistive readers may skip this text. Check the
reading order before distributing the copy.

### One-step role mappings for detached paragraph layout

In 0.4.0, #616 extends only the literal paragraph role
requirement in #613. The one-step mapping in #411 can also identify
a paragraph with layout. Its direct custom `/S` name must match a key
in the structure root's indirect `/RoleMap` exactly. The value must be
the literal name `/P`, with no further mapping. An enclosing section
can likewise use a direct mapping to `/Sect`. Check the original name
bytes after decoding escapes, including every space. Keep the limits
of 254 written and 127 decoded bytes per custom name.

Check the map's sole owner across all active definitions, including
unreachable ones. Reject standard types used as custom roles, namespace
ambiguity, indirect names or targets, and chains into or out of a
binding on this path. Preserve the map and every element's original
role, hierarchy and page binding. Repeat the checks on reopening.

The page-bound child must still be a literal `/Span`. The layout,
class, ownership and physical mark checks remain in force. Count
literal and mapped paragraphs together in
`StaticLoss.detached_layout_paragraphs`. Neither acquires a reading
position. Assistive readers may skip these paragraphs.

### Detached page artifacts in static copies

A page can mark painted content as an artifact while its parent array
identifies an element outside the reading order (#510).
Preserve the painted content, index and existing role map together.
This leaves the original tagging inconsistency in the copy. Never add
the artifact to the reading order or treat it as an empty text slot.

Require one indirect owner referenced only by its page slot. Its only
entries must be `/S /Artifact`, the matching page reference and the
literal integer child index. Require a one-step mapping from `/Artifact`
to `/P` without remapping paragraph, span or section roles. The page
must contain exactly one matching `/Artifact` sequence with a direct
property dictionary containing only that marked content ID. A physical
paragraph cannot substitute for the artifact. Reject any logical owner,
named property list, second owner or additional reference for the slot.
Verify the same bindings on reopen. The rules for logical content,
detached text and figures, and the other flattening modes are unchanged.

### Numbered artifacts at null parent positions

In 0.4.0 (#535, approved 2026-12-28), static copies can
also preserve an existing numbered page artifact with no owner. Require
the same direct property dictionary and literal role mapping as above.
The ID must occur once on that page, at an explicit null within the
original page array. Reject shared parent index containers, unresolved
references, other physical uses on that page and any logical claim.
Another page may use the same number independently.

Keep the drawing and null in place. Append any new widget marks after
the full original array. Compare the page positions, parent keys and
IDs again on reopen. Report the number of these marks in
`StaticLoss.unowned_artifacts`, zero when absent. This preserves the
original structure defect without creating a reading position. Unmarked
nulls and artifacts with existing owners do not contribute to this count.

### Artifact text in the reading order

In 0.4.0 (#592, approved 2026-12-29), only static copies
can preserve this existing conflict. A page marks text as an artifact
while a live Part includes the same ID in the reading order. Keep both
declarations. Readers may skip the text. Report one per such sequence in
`StaticLoss.logical_artifacts`, zero when absent. Never include the text in
the receipt or add a reading position for it.

Require a single physical `/Artifact` sequence on that page for the ID,
with a direct property dictionary containing only the integer `/MCID`.
Allow only text objects, text state, positioning and showing operators in
the sequence. Require at least one nonempty string shown with a selected
font. Reject nested marks and other drawing operations within the sequence.
This identifies text instructions without inferring the characters or
their visibility.

The existing page parent slot must point to a unique live `/Part` with
an explicit matching page and a literal integer child, alone or in a
direct `/K` array. Reject an indirect integer, a marked content reference
in its place, a namespace declaration on the root or owner, and role
mappings for `/Part` or `/Artifact`. Require the original parent index
containers and the logical path to have no extra incoming references,
including from unused objects. Each path element has one incoming
parent edge and one backlink or parent index entry per child.

Reconstruct the physical mark and ownership on reopen. Compare the page,
parent key, ID, path from the structure root, child index and count along
with the original content bytes and structure graph. Existing null slots,
detached owners and widget placements retain their separate checks.

### Isolated text positions in static copies

In 0.4.0 (#471, approved 2026-12-28), a page parent
array can reserve a position for an isolated text span with no physical
mark. Preserve this existing structure defect and report the count in
`StaticLoss.isolated_text_slots`, zero when absent.

Require one indirect, unremapped Span outside the logical tree with
only its explicit page, a single literal integer child matching its
array position, a named Layout class and an optional StructElem type.
The layout may specify a numeric line height and a standard text
decoration. Require exactly one incoming reference from the page
parent array. Reject an ancestor, a second owner, a widget link, text,
alternate text or any other payload. A span with a physical mark still
requires the usual checks and does not count as an empty position.

Keep the position reserved when assigning widget marks. Never add
page content or a reading position for the span. On reopen recheck
the owners, layout and page content and compare all missing positions
by page index, parent key and marked content ID as well as the count.
Other flattening modes keep their existing rules.

### Text editing events in static copies

In 0.4.0, #413 extends the event and storage
rules of [static form copies](#static-form-copies) and
[static field and page plans](#static-field-and-page-plans). Only
explicit static mode discards these events.

- A verified text widget or separate terminal text field can carry
  validation (`/AA` entry `/V`) as well as keystroke and format actions.
  The event key is distinct from the field's stored value `/V`.
  Never run the action, infer its result or draw a replacement value.
  Keep all the checks on saved artwork and proven blanks.
- Within each owner, report each discarded binding once, in the order
  `K` (keystroke), `F` (format), `V` (validation). Omit absent events.
  Keep the widget and field lists separate. Neither one reports the
  script, the text or a validation result. The action kind remains
  `JavaScript`.
- In addition to a direct string, the action's `/JS` may reference
  a private, nonempty stream. Verify the written reference, object
  number and generation. Require a single binding to the action and
  a single incoming reference to its stream across the entire input.
  Require a direct length and allow only an optional single
  `/FlateDecode`, by name or in a one-element array. Reject parameters,
  incomplete data and bytes following the compressed member. Bound
  both the stored and decoded sizes by 8 MiB and the remaining budget.
  Charge the decoded bytes to the shared 32 MiB budget.
- Check the bindings against the independent action inventory. Reject
  calculation, action chains, aliases across event kinds, detached
  script streams claimed by another object and unverified owners.
  Reject a saved copy with a remaining field trigger or script action.
  Ordinary, strict and compatible flattening keep their previous rules.

### Focus events on blank text widgets (#591)

In 0.4.0, static copies may remove a private focus
script from a printable merged text widget. The maintainer approved
this extension on 2026-12-29. A focus event is an annotation trigger.

- Require a verified blank omission, no saved appearance or primary
  action, print flag 4 and a direct `/AA` dictionary. Check the
  effective text type and all values and defaults in the parent chain.
  No separate child widget or field can supply this binding.
- Require a single indirect JavaScript action for `/Fo` and exactly
  one incoming reference across the active definitions. The same
  private payload, stream limits and chain exclusions apply as for
  [text editing events](#text-editing-events-in-static-copies).
  Match the annotation inventory by page, position, owner, event and
  action identity. Never execute the action.
- Report `Fo` once after any `K`, `F` and `V` for the widget in
  `Edited.removed_actions`. Keep it out of the separate field list.
  Changes that required focus are unavailable in the saved view.
  The other flattening modes keep their rules.

### Primary widget visibility actions in static copies (#520)

The maintainer approved one
exception to the restrictions on primary widget actions and action
chains. Only explicit static mode can discard the following click.
Keep the opening view. Never run or simulate an instruction, match a
target to a field or change which artwork is visible because of it.

- Start at the literal `/A` of a verified input widget at its page and
  annotation index. Require a current indirect reference to a dictionary
  with `/S /Hide` and a direct string `/T`. Treat its 1 to 4,096 bytes
  as opaque and charge them to the shared 32 MiB budget. The only other
  entries allowed are `/Type /Action`, a direct boolean `/H` (default
  true) and a single `/Next` reference to another such dictionary.
- Require one to 32 instructions. Check the original declarations,
  resolved objects and generations, including packed definitions.
  Every instruction must have exactly one incoming edge across the
  whole input, including dormant definitions. Account for all Hide
  dictionaries once. Refuse detached instructions, direct or array
  successors, extra keys, cycles, aliases and mixed sequences. Keep
  the existing storage, depth and work limits.
- Check every slot, action reference, successor and boolean against
  the independent action inventory. Bind the input evidence to the
  saved-copy check. No discarded binding or instruction may remain.
  Keep verified navigation and the existing rules for field events,
  permissions, flags, saved artwork, blank omissions and generated
  outlines. A generated checkbox may have its own click. The mixed
  blank pair of #518 still requires widgets without events.
- Report one `RemovedAction` per click in `Edited.removed_actions`,
  with the input `AnnotationRef`, event `A`, kind `Hide` and an ordered
  tuple `hide` of booleans. True means hide and false means show.
  `hide_count` and `show_count` count instructions. No target, field
  name or payload appears in the receipt. Keep input page and annotation
  order, then `A`, `K`, `F`, `V` at each widget. The tuple defaults to
  empty for text events. Separate field receipts stay unchanged.

### Reset clicks and document scripts in static copies (#536)

On 2026-12-28 the maintainer approved the following static-only exceptions
for a copy of the saved view. Never execute actions, reset a value or
predict what a document script would display. Keep the existing rules for
field events, drawings, navigation, permissions and resource limits.
Refuse action chains and combinations with Hide instructions here.

- A merged terminal widget without `/AA` can carry a primary `/A`
  reference to a private indirect ResetForm action. Require exactly
  `/S /ResetForm`, integer `/Flags 1`, a direct nonempty `/Fields` array
  of distinct direct strings and optionally `/Type /Action`. The names
  specify **exclusions**. Bind each to one live terminal by the original
  dot-joined component bytes and the decoded full name. Require printable
  names with nonblank parts, no embedded separator in a component and
  at most 4,096 bytes per name. Charge both indexes and exclusion strings
  to the shared budget. Count every incoming reference, even unused ones.
  With verified resets, a separate merged blank text widget without a
  primary action may have a direct empty event dictionary.
- Independently, the catalog's exclusive indirect `/Names` may hold
  the passive `/AP` collection below and a single `/JavaScript` collection.
  Apply the same leaf, key, storage and combined pair limits. Require
  exactly one script pair pointing to an exclusive indirect action with
  `/S /JavaScript`, a direct string `/JS` and optionally `/Type /Action`.
  Remove only that collection from the index. Check the retained index
  and its drawings on reopen.
- Match the original trigger slots and definitions against the independent
  action inventory. Verify reset flags and exclusion order, and the script
  leaf and action identity. Refuse shared actions or surviving definitions.
  Report each reset in input order as a `RemovedAction` with event `A`,
  kind `ResetForm`, empty `hide` and its count in `reset_exclusions`.
  Count a discarded document script in `StaticLoss.discarded_document_scripts`.
  Both counts default to zero. Report no names or payloads. The saved
  view can differ from a viewer's display after running scripts.

### Passive name indexes and bookmark presentation in static copies

In 0.4.0 (#409), the following rules extend
[static navigation](#navigation-and-marked-content-in-static-copies).
Default, strict and compatible calls keep their existing behaviour.

- A catalog `/Names` dictionary may contain `/Dests`, `/AP` or both.
  Require an exclusively owned indirect dictionary and a separate,
  exclusively owned indirect leaf for each collection. Each leaf holds
  only a direct, nonempty `/Names` array of pairs. Limit the two leaves
  together to 4,096 pairs. In each, require strictly increasing direct
  string keys of 1 to 4,096 bytes, compared as bytes. Check the written
  slots, resolved objects and incoming references. A key may occur in
  both collections. Only `/Dests` can resolve a named jump.
- Each appearance value must be an indirect Form stream owned solely
  by its index slot. Verify every definition, including unused ones.
  Require a positive-area bounding box, an invertible matrix if present,
  direct numeric arrays, a direct length and at most one Flate filter
  without parameters. The direct resources may contain `/ProcSet [/PDF]`
  and up to 64 direct graphics states in a direct `/ExtGState` map.
  Allow only the state type, normal blend, false alpha-is-shape and
  stroke and fill alpha in [0, 1]. Apply the usual Form content,
  resource and work checks. Limit both stored and decoded data to
  8 MiB per stream within the shared budgets. Keep the original stream
  bytes and resources in the catalog. Never select one of these
  definitions as a widget drawing or place it on a page.
- Bookmark `/C` may be a direct array of three literal numbers in
  [0, 1]. The style `/F` may be a literal integer from 0 to 3, covering
  italic and bold. Preserve the presence or absence of both entries.
  Reopen and check the actual graph, including keys, stream bindings,
  bookmark styles, titles, order and destinations by page position.
- In addition to isolated obsolete subtrees at the outline root, a
  live parent with children may have one unreachable old sibling list.
  Require one head, reciprocal links through the tail, the same parent
  and complete coverage of the old siblings. Verify each descendant
  list, count and parent link. Apply the same depth and item bounds
  across both walks. Every obsolete item must have its own verified
  indirect local jump. Reject incoming edges from outside the obsolete
  component, including references from other unused objects. Never
  reconnect a list or repair a target. Count every omitted item once
  in `StaticLoss.discarded_bookmarks` and verify its removal.

Other name collections, unsupported attachments, script indexes, remote jumps,
action chains and ambiguous ownership still prevent a static copy.
Retained web links can still be clicked. No action runs during copying.
For a verified link without a scheme (#612), only its click action is
removed. The address may still appear in page or annotation text.

### Retaining a private embedded file in a static copy (#587)

A verified catalog index may keep one opaque attachment. This exception
to the initial static exclusions applies only to the following structure.

- Require an indirect catalog `/Names` dictionary with an indirect
  `/EmbeddedFiles` leaf and optionally a separate verified `/Dests` leaf.
  Charge the single direct key and value pair to the shared index budget.
  Its direct string key identifies an index slot only. The value references
  an indirect `/Type /Filespec` dictionary. Require byte-equal direct
  `/F` and `/UF` strings, each 1 to 4,096 bytes, and a direct `/EF` with
  just `/F` pointing to an indirect stream. No other specification keys.
- Prove each of the four distinct objects has exactly one incoming edge
  at its prescribed slot. Count references in the complete current graph,
  including unreachable definitions. Check both written and resolved
  bindings and the independent embedded file inventory on each read.
  Extra owners, associated files, external references, additional file
  specifications and unresolved entries prevent a copy.
- Require direct stream entries for `/Length`, `/Filter /FlateDecode`,
  a subtype name, `/DL` and a `/Params` dictionary. Only the optional
  `/Type /EmbeddedFile` may accompany them. Parameters contain a nonnegative
  integer `/Size` equal to `/DL`, a 16-byte `/CheckSum` and nonempty
  `/CreationDate` and `/ModDate` strings of at most 4,096 bytes each.
  These direct values are declarations only. Neither size nor checksum
  verifies the contents.
- Check the stored length, stream boundaries and raw bytes independently
  on each read. Charge at most 8 MiB against the shared 32 MiB budget.
  Compare the entire retained graph across renumbering, including names,
  metadata and stored bytes. Never extract, decode or execute the file.
  Rendering controls omit the name tree. The actual copy keeps it.

`StaticLoss.retained_embedded_files` counts zero or one retained file.
Recipients can access that file and its metadata. Review attachments
separately before distribution. Flattening makes no safety claim.

### Exact custom text roles in static copies (#417)

A static copy can keep escaped spaces in the keys of a verified
indirect structure role map and in a structure element's matching
`/S` name. Compare decoded name bytes exactly, including leading,
trailing and repeated spaces. Do not trim or normalize the label.
Require printable UTF-8 with a non-space character, no replacement
character and valid hex escapes. The name after the slash may use
at most 254 written bytes and 127 decoded bytes.

Each such key, even if unused, must map directly to `/P`, `/Span`,
`/Sect`, `/H` or `/H1` through `/H6`. The target cannot itself be
remapped. Check the associations and reading order again after saving.
This allowance does not extend to other names or change how form
elements are identified.

### Parent declarations in static copies (#418)

Count each direct alternate name (`/TU`) on a grouping field once in
`StaticLoss.alternate_names`, just as for terminal fields and widgets.
Do not pass a label down to each descendant. If the total exceeds the
sum of terminal fields and widgets, the loss receipt cannot represent
it. Refuse the copy before writing.

A field without a page widget of its own may repeat the annotation
print flag `/F 4` only when every immediate child is a verified page
widget and has its own explicit `/F 4`. Require direct integers on both
levels. This includes separate widgets of a terminal field and merged
field widgets under a group. Never inherit an annotation flag. The
checks for field flags (`/Ff`), empty values and visible artwork still
apply independently.

### One identity for a split initial table

In 0.4.0, #416 extends
[Revisions in static copies](#revisions-in-static-copies) only for the
lower rows of the first save. The primary cross-reference stream can
supply both `/Root` and `/Info` when the other stream omits **both**.
The following checks apply together in that case.

- The first `startxref` for a complete save names the primary stream.
  Its direct `/Prev` points forward to the second stream within the same
  save. That stream has no `/Prev`. The two ranges meet without a gap
  or overlap and cover the entire initial table, including free rows.
- Each stream indexes its own position. Compressed rows must name an
  object stream in their own range. Neither live nor superseded values
  may refer to either cross-reference stream. The catalog and document
  information references must already have live rows in this save.
- Each stream supplies a direct `/ID` array of two nonempty direct byte
  strings. Both strings must match the corresponding bytes in the other
  stream. A later trailer cannot supply missing entries or resolve a
  disagreement. A later revision must still link to the preceding
  primary stream and meet the existing history and protection checks.

The usual checks on stream contents, object slots, the effective table,
permissions, signatures, warnings and limits still apply. The opening
rules and default, strict and compatible copies are unchanged.

### Obsolete bookmarks between live siblings (#423)

A static copy may omit an unreachable run whose first and last
entries still point to live neighbours. First verify the complete
live outline and its reciprocal links. If every obsolete sibling at
a live parent has a previous sibling, start each run at the entry
whose previous sibling is live. Require the same parent throughout,
reciprocal links within the run and a final link to the current
successor of that live sibling. The two live neighbours must still
link directly to each other.

Several separate runs may refer to the same pair of neighbours.
Never use a discarded item as a live endpoint or infer a historical
order between runs. Check all descendants, local actions, incoming
references and counts under the same budgets as the live outline.
Require complete coverage and no incoming edge from outside a run
and its descendants. Count each omitted entry once in
`StaticLoss.discarded_bookmarks`. Verify the surviving outline on
reopen without reconnecting any old item.

### Historical structure roles in static copies (#424)

For a superseded structure element, a static copy may read a top-level
`/S` name with spaces or non-ASCII bytes under the spelling limits of
[exact custom text roles](#exact-custom-text-roles-in-static-copies-417).
Require the same decoded bytes on the current element at the same
object reference, a verified current mapping and an explicit reference
to the same page. This applies both to ordinary objects and to slots in
object streams, including intermediate saves.

The old dictionary may contain only `/S`, `/Pg`, `/P`, `/K`, `/Type`,
`/A` and `/C`. Require a non-null `/K`, a generation-zero parent
reference distinct from the element and, if present, `/Type /StructElem`.
Never follow a former parent or reuse an earlier mapping. Check the
entire old value for protection markers. No other old slot receives
this name allowance. Reading order and page marks still have to agree
in the current structure and the saved copy.

### Empty private form declarations in static copies (#421)

In 0.4.0, static mode can discard up to 16
empty private dictionaries from the active `/AcroForm`. This extends
only the form-level declarations allowed in a static copy. The same
verified inventory applies to saved artwork, blank text widgets and
empty text markers.

- A private key consists of four uppercase ASCII letters, an underscore
  and 1 to 32 ASCII letters or digits. Compare PDF name bytes after
  decoding escapes. Duplicate spellings of the same key fail. The name
  conveys no authority to interpret the dictionary or infer a value.
- The catalog must identify exactly one form. Require the complete
  written and resolved key sets to agree, including for a direct form
  or a form in an object stream. Each private value must be a **direct**
  dictionary with zero entries in both views. Reject even an indirect
  empty dictionary, a null, an unresolved reference or a dictionary
  with a hidden null entry.
- The ordinary declarations remain `/Fields`, `/DR`, `/DA`, `/Q`,
  `/SigFlags` and `/NeedAppearances`. Their existing checks still apply,
  including the checks on default appearance, alignment and resources
  for empty text. The exception permits no new field or widget keys,
  actions, calculation order, XFA, signatures or ambiguous bindings.
- `StaticLoss.discarded_empty_extensions` counts each omitted dictionary
  once per form. The count defaults to zero and never contains a name
  or value. Empty entries can still carry application-specific meaning.
  When the count is positive, bind it to the saved-copy check and compare
  the remaining catalog, document information and page entries as well
  as the planned page contents, resources, links and structure. Retain
  the existing graph and byte limits.

Default, strict and compatible copies keep their existing rules.

### Bookmarks associated with logical elements (#426)

In a static copy a live outline item may have a direct reference
`/SE` to an indirect element already verified in the logical tree.
Require an explicit `/Pg` on that element. The item must have a direct
local `/Dest` array naming the same page. Apply the existing destination
rules. An action, a name or an entry outside the reading order cannot
supply this association. An obsolete bookmark cannot use it either.

When such a reference exists, compare the outline after the planned
structure, including the widget substitutions. On reopening, resolve
the links to the actual elements in the saved structure. Comparing
the page alone would miss a move to a different heading on that page.
Keep the same graph budgets, counts and removal checks.

### Repeated text declarations on separate widgets (#432)

For a static copy, a separate widget may repeat its immediate terminal
field's literal `/FT /Tx`, its literal integer `/Ff` or both. The field
must itself declare `/FT /Tx`. The two flag values must agree if the
widget repeats the flags. Neither an ancestor nor the default zero can
supply a missing declaration. Check each sibling independently, whatever
the order of the field and page arrays.

On such a terminal field's widgets a direct `/Q 0` may state the usual
left alignment when the field, its ancestors and the form all omit
`/Q`. Keep the checks on values, blank text, markers, ownership and
saved artwork. A separate widget cannot provide a text value. Default,
strict and compatible copies keep their existing rules.

### Separate blank text widgets in static copies (#518)

A single separate widget may specify a direct integer `/Q 1` under the
same alignment and type checks as `/Q 0` above. Require one child,
no `/AP`, no border style and the full blank proof. No text is laid
out. Count the omission in `StaticLoss.blank_widgets`.

An immediate top-level `/Tx` field may also have exactly two printable
widgets on different pages, one without an appearance and the other
with a private normal Form of length zero. Require both to pass the
blank text and decoration checks, without local alignment, inherited
alignment, borders or widget events. Only the saved child may repeat
an empty string value. Its default appearance and alternate label, if
present, must match the parent. Keep the saved call, its position and
its direct resources, either empty or matching its verified editing
resource map. Require an unfiltered Form with no other views or states.
Even whitespace in the stream falls outside this exception.

Only the omitted sibling contributes to the blank count. An optional
direct modification date on the saved child (`D:` followed by fourteen
digits) disappears with the widget. Report its removal in
`StaticLoss.discarded_widget_dates` without disclosing the timestamp.
Do not infer a date or a value for the other widget. Default, strict
and compatible copies keep their previous checks.

### Equal encoding tables in static copies (#534)

In 0.4.0, keep the existing checks for identical references.
Only two comparisons may also accept distinct indirect encodings.

- For a text widget's editing defaults (#400), a Type 1 font may point
  to a different encoding from the local map. Require a single local
  binding and one distinct dictionary target across the widget's fonts
  in this case. Never look up a missing binding in the form defaults.
- For the saved zero-byte Form of a blank pair (#518), compare each
  encoding under its original key with the widget's editing map. All
  map keys and font references must still match exactly. Keep the
  original Form, its call and its own resource bindings.

For distinct objects require exactly a literal `/Type /Encoding` and a
direct `/Differences` array of 2 to 512 items on both sides. Check each
active definition against the written slots, including packed objects.
Each range starts with a direct integer byte code written in at most
ten bytes, followed by one or more direct names of 1 to 127 bytes.
Require increasing, nonoverlapping ranges ending by code 255. Compare
all items in order, integers by value and names by decoded bytes.
Even unused names and the placement of range starts must agree.

Account for every incoming edge to these tables and the Type 1 fonts
that refer to them. Count direct widget and form default maps, verified
zero-byte resources and the font maps of verified markers normalized
under #396. Count a shared font's own encoding edge once. An unexplained
edge, even from an unreachable definition, prevents the copy. The form
defaults contribute only to ownership accounting. Apply the existing
storage and work limits. Reopen and verify the retained tables, font
bindings, sharing and reference counts across renumbering. Do not
substitute a font, change artwork or merge equal objects. Default,
strict and compatible copies keep their previous rules.

### Private reset defaults in static copies (#447)

In 0.4.0, a terminal text or choice field can own a
nonempty indirect string as its reset default (`/DV`). The terminal
must also declare a nonempty direct string as its current value
(`/V`). Nonempty here means at least one byte. Check the original
reference and generation against the resolved object. Require exactly
one incoming reference across the active objects and trailer, even
for a packed string. A second reference from an unused dictionary
also prevents the copy.

Apply this check once per terminal, including one with separate
widgets or an inherited field type. Every widget still needs verified
saved normal artwork. An indirect default cannot establish a blank
field or qualify a marker without a Form subtype. It cannot supply
a missing drawing. The current and default strings may differ. Neither
is painted in place of saved artwork. The reset value disappears as
form data along with the other editing declarations. The receipt
contains neither string. Default, strict and compatible modes keep
their existing rules.

### Structure identifiers in static copies (#450)

In 0.4.0, a static copy can retain an identifier index
on the catalog's live structure root. Require a single exclusively
owned indirect `/IDTree` leaf containing only a direct `/Names` array.
Apply the [passive index](#passive-name-indexes-and-bookmark-presentation-in-static-copies)
rules for nonempty sorted byte strings and share the 4,096-pair limit
across the three collections. The syntax limit of 4,096 array entries
per leaf still applies. An identifier cannot resolve a named jump.

Every pair must identify a distinct indirect element in the reading
order whose direct `/ID` string has exactly the key's bytes. Include
every such identifier once. Count the parent slot, the index slot,
each child backlink or parent-tree entry and every validated bookmark
association. An extra alias, even outside the catalog, prevents a copy.
A detached tree cannot supply the index or a target.

Keep the index through widget replacement. On reopening, verify its
ownership and targets against the planned structure after renumbering.
No identifier bytes enter the receipt. The default, strict and compatible
rules are unchanged.

## Placing content

`PlaceMark(page_index, rect, kind, *, colour=DeviceColour((0.0,)))`
draws on a page, whether or not it has form fields. Give a zero-based
integer page index, a positive-width, positive-height `Rect` in user
space and a `MarkKind`. The whole rectangle must fit in the page's
`visible_box`. Marks turn with the page on display. The colour is device
grey, RGB or CMYK. A transparent colour or zero dimension raises
`ValueError` at construction. Wrong argument types, including a boolean
page index, raise `TypeError`.

Measure each pair from the lower left corner as fractions of width and
height. Let `s` be the shorter side.

- `CHECK` runs from (0.15, 0.55) through (0.40, 0.25) to (0.85, 0.80).
- `CROSS` runs from (0.15, 0.15) to (0.85, 0.85) and from
  (0.15, 0.85) to (0.85, 0.15).
- `FILL` fills the rectangle inset by 0.15 times `s` on all four sides.

Both stroked marks use round caps and joins and a width of 0.12 times
`s`. A session paints each mark in the order added, including repetitions,
above the original page content. Viewers draw annotations, including
widgets, above that content. Placing a mark does not change a field value.

`PlaceImage(page_index, rect, image)` takes the same page index and
rectangle as a mark. It stretches the image to fill that rectangle in user
space. Choose its proportions to preserve the aspect ratio. The image
turns with the page. Give PNG or JPEG bytes. The session checks the
32 MiB input limit and the 40,000,000 pixel limit before decoding. It
treats a Pillow decompression bomb warning as an error and checks the
deadline before and after decoding.

An 8-bit grey or RGB JPEG keeps its original bytes under `/DCTDecode`.
CMYK and Adobe-inverted JPEGs are refused. PNG samples, including palette
entries, become 8-bit grey or RGB under `/FlateDecode`. Alpha becomes a
grey soft mask. For greyscale transparency the key and samples are
compared at the same precision. The writer checks PNG chunk order and
CRCs through IEND. The compressed data must end cleanly and yield exactly
the scanline bytes required by the header, including the filter byte on
each row of each nonempty interlace pass.

A 16-bit PNG, animated PNG (APNG, even with a separate default image),
fully transparent image or unsupported format raises `OverlayFailedError`
on application. Placement also refuses PNG and JPEG input if Pillow's
`ImageFile.LOAD_TRUNCATED_IMAGES` is enabled. It leaves that setting alone.

`PlaceText(page_index, at, text, *, font, size, subset=False,
colour=DeviceColour((0.0,)))` places one line. Give the first glyph's baseline origin
as a `Point` in `at`. The line runs along the user-space x axis
and turns with the page on display. The page index and colour rules are
the same as for marks. Give 1 to 4096 characters without CR or LF and
a finite size from 1 to 1000 inclusive. Violating these bounds raises
`ValueError` at construction.

Give the name of a standard Latin face, such as `Helvetica`, for text
that maps to its WinAnsi glyphs. Alternatively, with `pdfacts[fonts]`,
give the bytes of a static TrueType font that you may embed. The
[font rules for filling text](#filling-text) apply, including character
coverage, embedding permissions, 16 MiB per program and 32 MiB for
each of the input and output batches. A session uses one character map
per distinct program across its pages. Only font bytes allow
`subset=True`. All uses of the same program must agree on subsetting.

The text box is the union of the line metrics box and each placed
glyph's outline box. The metrics box extends right from the origin by
the sum of the advances, from the scaled descent below the baseline to
the scaled ascent above it. For each glyph, scale its bounds by the font
size and position them at its own origin. Standard Latin faces use the
Adobe Core 14 AFM `B` values. TrueType uses the outline coordinates in
`glyf`. For horizontal placement include both the outline's x range
and the range of the same width starting at the left side bearing in
`hmtx`. Placement refuses an unproved origin, including a composite
that takes its metrics from a component. An empty space contributes
only its advance. Missing bounds prevent placement. The whole union
must fit in the visible area. An unsupported character, unavailable
font metrics or failed embedding prevents the
write. Existing font names keep their meanings. The page gets a private
font dictionary with new names starting at `/PdfactsF1`, skipping names
already in use.

Use marks, images and text together in an `EditSession` across pages.
They paint in the order added. For other operations, chain sessions on
the saved bytes. Opening, reading and
limit errors still apply. After input classification, `apply()` raises
`OverlayFailedError` for mixing overlays with other operations, a page
or rectangle out of range, signed or encrypted input, or a write it cannot verify.

The writer reads a page's original streams as one sequence. It counts
top-level graphics state saves (`q`) and restores (`Q`) without counting
those inside form XObjects. An uncertain walk or a restore without a
save prevents placement. Inline image headers, data spans and endings
must agree. A clipping instruction (`W` or `W*`) must end with a path
painting or ending operator before another clip or the end of the page.
A restore, scope ending or stream boundary does not complete it.
An unmatched marked-content, text or compatibility delimiter
also prevents placement. The writer puts a new `q` stream before the
original streams. If `d` saves remain open, the last stream restores
`d + 1` states, ends any pending path and draws the placements. An
inherited resource dictionary is copied onto the page. Image names start
at `/PdfactsIm1` and skip existing XObjects. The page gets its own copy
of the XObject dictionary.

The session reopens the full rewrite. It checks the page count, every
page's content and resources, including the original stored stream bytes
in order, and the added streams. On marked pages it checks the original
paths and each new path's geometry, opaque paint and absence of dashes
through `paths()`. The saved suffix must match the planned operators in
order, including the device colours. Reopening must establish page
identity again, with unchanged geometry and each requested rectangle
inside the visible box. Annotation paths follow the new paths.
Verification compares resource graphs across object
renumbering and refuses graphs beyond its bounds (8 MiB of values, 65,536
nodes and depth 32). New image and mask stream bytes and the checked
batch of embedded font programs have separate byte allowances.

For images the session reconstructs the expected commands from the
requested rectangles, assigned image names and any intervening marks or text.
It checks the saved commands, image and mask dictionaries and stored
bytes against that request. Through `images()` it checks the original images
and one additional image per placement, before annotation appearances.
Pixel dimensions and colour space must agree and each corner must match
the rectangle within a relative tolerance of 1e-6.

Each text object resets character and word spacing, leading and rise
to zero, horizontal scaling to 100 percent and render mode to 0 (fill).
The session checks the saved commands against each ordered run through
the end of the stream, including the resets, font name, size and exact
device colour. Both glyph readers check render mode 0. V2 checks size
within a relative tolerance of 1e-6 and an opaque fill. It also checks
the display channels for grey and RGB to within 0.501 of one 8-bit step.
For CMYK the session checks the device components without predicting a
display conversion.

On each page receiving text, both `TextRules.V2` and `TextRules.V1` must
give the original glyphs followed by exactly the placed characters in
order. V2 checks each origin within 0.01 user-space units on each axis
and reads embedded characters back through `/ToUnicode`. V1 checks the
characters through PDFium. This uses glyphs even on a rotated page,
where V1 words exclude turned text. If either read cannot confirm the
characters, the session refuses the write. A failed check returns no file.

## Decryption

`open()` reads an encrypted file as it is: the engines decrypt what they read.
Decryption is a separate, explicit step, like recovery ("Damaged files"):
`decrypt()` has QPDF write the file anew without encryption, checks the result
against the input, and returns the new bytes for the caller to open.

| Case | Result |
| --- | --- |
| the file is encrypted, and the result passes the checks | `Decryption`: the new bytes and their page count |
| both engines read the file as not encrypted, and nothing below says it may be encrypted | `NotEncryptedError` |
| `open()` refuses the file, or a page of it is damaged ("Damaged files") | the error of `open()`; `PasswordRequiredError` where a password is needed or wrong |
| the file is refused, or the result fails a check | `DecryptionFailedError`; never a file that did not pass |

Reason: decryption rewrites the file. The bytes and their hash change, and
facts read from the decrypted bytes describe the decrypted file, so the caller
has to hold those bytes.

Either password decrypts the file: the user password, which is empty where a
file sets only an owner password and then need not be given, or the owner
password; how a password is given to the engines, "Errors" states.

The permissions, the bits of `/P`, are not enforced: the inspection reports
them ("Inspection"), and the result has none, since it is not encrypted
(decision of the maintainer, 2026-10-02).

The input is opened as `open()` opens it, with its errors and its limits.
`decrypt()` then refuses a file in these cases, asked in this order:

| Case | Reason |
| --- | --- |
| every value from QPDF is unknown for the input, whether or not it is encrypted | the engines read its encryption otherwise, or QPDF does not read the file as PDFium does ("Object identity"); what QPDF would write could not be checked |
| neither engine reads the file as encrypted, and QPDF finds an encryption dictionary that the catalog does not reach | a newest trailer that writes `/Encrypt null`, or a reference to no object, hides the encryption from both engines (measured); the strings and streams may be encrypted with nothing to decrypt them |
| neither engine reads the file as encrypted, and QPDF warns that it mis-read an object | the object may be the encryption dictionary: where its object header is broken, neither engine decrypts the file (measured) |
| a crypt filter that `/StmF`, `/StrF` or `/EFF` names is neither absent, nor `/Identity` where `/CF` defines no filter of that name, nor defined in `/CF` with the `/CFM` `/V2`, `/AESV2` or `/AESV3` | the engines decrypt the others otherwise, or may (decision of the maintainer, 2026-10-04): without `/CFM`, PDFium decrypts with RC4 where QPDF writes the data as it is and reports nothing; with a filter named `/Identity` in `/CF`, QPDF decrypts and PDFium reads the data as written; with `/CFM /None`, QPDF warns that it may decrypt improperly (measured). Both engines decrypt `/AESV2` and `/AESV3` whatever `/R` says (measured) |
| an object reached from the catalog or `/Info` is one the engines decrypt otherwise: a stream whose `/Filter` names `/Crypt` and whose `/DecodeParms` give a `/Name`; a stream `/Type /XRef`; a dictionary whose `/Contents` is a string, an array or a dictionary, that PDFium takes for a signature, its `/Type` or, without `/Type`, its `/FT` being the name `/Sig` or a string that decrypts to `Sig`, and that QPDF does not, which takes only the name `/Type /Sig` with `/ByteRange`; under `/EncryptMetadata false`, the catalog's `/Metadata`, a string, an array, a dictionary or a stream, unless `/V` is 4 or more and it is a stream `/Type /Metadata` with `/Subtype /XML`; a string in an object the trailer holds directly, a direct `/Info` for one | QPDF takes the crypt filter `/DecodeParms` name, `/Identity` leaving the stream as written, where PDFium does not; QPDF leaves a stream `/Type /XRef` as written, PDFium decrypts it, and a cross-reference stream of the file is found through `startxref`, not referred to; PDFium leaves the `/Contents` of such a dictionary as written, QPDF decrypts it (measured for a string; no function of PDFium reads an array or a dictionary there, and they are refused alike); PDFium leaves the catalog's `/Metadata` as written whatever it is, QPDF only a stream of that type, and below `/V` 4 none, as it ignores `/EncryptMetadata` there; a string the trailer holds directly has no object number to decrypt it by, and QPDF leaves it as written where PDFium decrypts it (measured; decision of the maintainer, 2026-10-04). A `/Crypt` filter without `/Name`, as a corpus file writes on its metadata, both engines read alike (measured) |
| QPDF reports anything while it reads the file or writes it | it decrypts a stream only when it writes it, and says where it may decrypt improperly |

The checks (decisions of the maintainer, 2026-10-04): the result has to open
as `open()` opens a file, without a password; both engines have to read it as
not encrypted; its trailer has to have a usable `/Size`; and neither the
input nor the result may give a warning. For each page, the result has to give
what the input gives:

| Compared | Read by |
| --- | --- |
| the page's geometry: its visible box, rotation and user unit | both engines, as `open()` reads a page |
| for each entry of `/Annots`: whether it is a widget, its rectangle, its flags, `/T`, `/AS`, `/V`, `/DV`, `/TU` and `/FT` and their types, and the type of `/Parent` | PDFium |
| the characters of the page's content, as `glyphs()` reads them: each one's Unicode value, whether PDFium could not map it and whether it is a hyphen, its origin, matrix, font size and loose box, in content order, invisible text too | PDFium |
| the pixels of the page rendered in RGB, its annotations drawn as PDFium draws them by default | PDFium, at scale 1 where the page is at most 2^22 pixels there, else at the scale at which its width and its height in pixels, each plus one, multiply to 2^22: rounded up, a page of any shape is then at most 2^22 pixels |

For the document, the result has to give the input's fields, as QPDF reads
them for `fields()` and `widgets()` ("Fields and widgets"; decision of the
maintainer, 2026-10-05). First the field tree from `/AcroForm /Fields`: each
node with the nodes its `/Kids` name, the node it was reached through, whether
its `/Parent` names that node and whether it is reached twice; the nodes
`/Fields` names, whether the tree is valid and whether it was followed to its
end. Then, page by page, whether `/Annots` is an array, and each widget of it:
its index there; its own entries `/Rect`, `/F`, `/AS`, `/MK /BC`, `/MK /BG`,
`/BS /W` and `/BS /S`, the keys of its `/AP /N`, and whether its `/AP`, `/MK`
or `/BS` is written as none of them may be; the field dictionaries of its
`/Parent` chain, and whether the chain loops, is cut or meets a `/Parent` that
is no dictionary; the entries of the `/Kids` of its own `/Parent`, which of
them are widgets and where the widget stands among them. A field dictionary is
compared by its entries `/T`, `/TU`, `/FT`, `/Ff`, `/V`, `/DV` and `/Opt`, by
whether it has `/Kids` and is a widget, and by the object it is: objects are
compared by the order in which they are first met, the tree's first, so that
what QPDF numbers anew compares the same, and a widget, a field or an entry of
`/Kids` that is another object, or one written directly, does not. An entry is
compared as `fields()` and `widgets()` read it: a string, a name, a number or a
boolean as written, an array to two levels of arrays, a dictionary or a stream
as such. A page that QPDF does not read as PDFium does ("Object identity") is
compared as `widgets()` gives it, by its unknown object number. Reason: PDFium
reads the widgets of a page, of a widget's `/Parent` its type alone, and no
field without a widget. Given a result whose `/Fields` lost its last field,
the checks of each page passed in each of the 13 encrypted corpus files with
fields (measured, 2026-10-05).

A page of the result that is damaged where the input's is not fails the
checks. Object numbers are not compared: QPDF numbers the objects of the
result anew. Every page of the 14 encrypted corpus files renders the same,
pixel for pixel, before and after, and gives the same characters (measured,
2026-10-04); each file passes the checks of its fields, 1314 nodes of the
field trees in all (measured, 2026-10-05).

Reason for the characters: where AES-encrypted data ends in inconsistent
padding, PDFium strips the last block by its last byte alone and QPDF strips
nothing (measured), so the end of a stream decrypts otherwise, and text in
invisible rendering mode changes where the rendering does not (decision of
the maintainer, 2026-10-04).

A known gap: the checks compare no other entry of an annotation, such as a
comment's `/Contents` or a link's `/URI`, and no entry of `/AcroForm` but
`/Fields`, such as `/DA`, `/DR` or `/XFA`. They see a string or a stream only
as the characters, the rendering or one engine's reading of the annotations
and the fields shows it: the metadata, an embedded file, a script or an
outline not at all, and the strings of the fields as QPDF decrypts them, in
the input and in the result alike. Where the engines decrypt
one of these
otherwise, as they do damaged AES data, inconsistent padding at its end for
one, the checks do not see it, nor a difference too small to change a pixel at
the scale rendered. What
the engines were found to decrypt otherwise is refused before QPDF writes,
read as QPDF reads the file: an encryption dictionary that one
cross-reference section lists twice, of which QPDF reads one and PDFium
another ("Object identity", a known gap), is not seen (measured).

The limits apply as for `open()`, to the input and to the result, with these
exceptions: `max_bytes` applies to the input only; `deadline_seconds` counts
from the start of `decrypt()`, checked as `open()` checks it, once the file is
written, after each page of the check and after the fields of each page; the
field tree is read whole, as `fields()` reads it. `max_items_per_page` holds
the entries of each page's `/Annots` that the checks read, as each engine
counts them, and the page's characters, as `glyphs()` holds them;
`max_render_pixels` applies to the renderings of the check.

The result keeps the object streams the input has and gets none more; it is
not linearized, and its XMP metadata is left as it is. Its `/ID` keeps the
first part of the input's and gets a second made from its content, so the same
input gives the same bytes, whichever password was given. A signature in the
input no longer matches the bytes of the result.

## Limits

The library checks what it can check between two engine calls:

| Limit | Checked |
| --- | --- |
| size in bytes | before opening |
| number of pages, number of objects | after opening, before any page is read |
| number of items per page | while facts are collected |
| deadline | between pages |
| pixels of one rendering | before the engine is called |
| content streams PDFium parses for one page | before PDFium loads the page, for its geometry, a rendering or its annotations |

The number of objects `max_objects` checks is the larger of the trailer's
`/Size` and the number of objects QPDF's cross-reference holds: QPDF reads any
of these whatever `/Size` says, with a warning where `/Size` is not one more
than the highest object number (measured).

A known gap (measured, 2026-10-03): for the check of object streams ("Object
identity"), `open()` decodes the object streams the cross-reference names,
each whole, before `max_objects` is checked; it stops at the first that fails
the check. That takes memory with the decoded size of the largest of them,
about three times that size, and time with their decoded sizes together: a 98
KB file whose one object stream decodes to 100 MB made `open()` take about 320
MB more at its peak. The objects of an object stream may be compressed, so
`max_bytes` does not bound this; a separate process per document is the guard,
as for the time and memory of an engine call (below).

Time and memory cannot be enforced from inside a running engine call. They are
the caller's responsibility; a separate process per document is the
recommended way.

Loading a page is one such call: PDFium parses the page's content and every
form it draws, down to 40 levels. A page of a few kilobytes whose forms each
draw the next twice makes that call take about 1 GB at 18 levels and 3 GB at
20, and a form that draws itself twice makes it not return (measured).
`max_forms_per_page` is checked before PDFium loads a page. QPDF counts the
content streams PDFium would parse for the page, rendered with its
annotations:

- each form each time it is drawn, down to 40 levels below the content that
  draws it; one drawn deeper counts once and is not parsed;
- a tiling pattern once, when first used, a soft mask group once per
  fallback resource context, and each Type 3 font the page can reach, as
  below;
- for each annotation, each stream of its normal appearance, hidden
  annotations too;
- a page's content and an appearance each start their own 40 levels; a
  pattern, a soft mask group and a glyph procedure are counted as if they did
  too, which can only count more.

Each of these that is counted once is counted once for the page, however
often the forms that use it are drawn; drawing them in another order, with the
state each drawing inherits unchanged, does not change the count (#266).

For `Do` and `gs` where the operand at the name's place is not a name (or
none stands there), the count refuses the page with `LimitUncheckedError`
when PDFium could parse something from that operand: for `Do`, where a form
stands in `/XObject` of the stream's resources or of those it falls back on;
for `gs`, where a state in `/ExtGState` of either resources holds a mask
`/G` group under any key whose first four bytes are `SMas` (found through the
names the file writes, with the 32-key bound below, looked up by key without
listing a state's entries). PDFium takes both operands with `GetString` and
the last operand: a string gives its bytes and looks up a name of those exact
bytes (not cut short like a name token), a boolean gives `true` or `false`,
and numbers, arrays, dictionaries, `null` or no operand give the empty name,
which PDFium was measured to find nothing for even when an empty name key
exists. Refusing non-name operands wherever such forms or mask groups stand
refuses some of these harmless cases too, which can only refuse more
(measured with PDFium 161.0.8216.0 rendering and page objects, 2026-12-25,
#271).

Both `max_forms_per_page` and `max_content_bytes_per_page` use this
check. If the page walk refuses a non-name operand, the error names the
byte limit when it is set, otherwise the form limit. The check lists the values of
each resource group they examine, `/XObject` for `Do` and `/ExtGState` for
`gs`, in the stream's resources and those it falls back on. This can
resolve unselected objects. The Type 3 check already resolves the states
themselves (#266). Within each state, `gs` checks only keys beginning
with `SMas` and their masks' `/G` values. In synthetic files with inherited
resources, a malformed unused XObject and a malformed `/G` under an
unselected state's `/SMasExtra` each added one QPDF warning to
`Document.warnings` with a string operand. Naming the intact resource or
leaving both limits unset added none. The misread took precedence in the
error, caused the next page to be refused too and made `annotations()`
on an already counted page return `Unknown`. A refusal for the operand
alone names the operator and resource in the error and adds no warning
(measured 2026-12-25, #271).

When `gs` names a state, the count checks every key beginning with the four
bytes `SMas` that the file writes in that state, by key and not only
`/SMask`, and counts each mask `/G` group found under the same rules as an
`/SMask` group above. A `Tf` whose operand is a string selects a font for
PDFium by the string's bytes, the way a name does; where it selects a Type 3
font the glyph procedures are already counted by the Type 3 reachability
rule below, inside forms and with inherited resources alike, so a string
operand of `Tf` is not refused by itself (name operands over 254 bytes after
the slash stay refused under the overlong-name rule above) (measured
2026-12-25, #271).

A Type 3 font the page can reach counts 257 times its largest glyph
procedure, once per page however often and wherever it is used (#266). The
page reaches each Type 3 font in a `/Font` of the resources a counted stream
uses or falls back on, and each one the array of an `/ExtGState` there refers
to under a key whose first four bytes are `Font`, which PDFium takes as
`/Font`, whether or not it is selected; a font written in place is one font for the
object that holds it and its place in that object. 257 is every code and one
parse more, which PDFium was measured to make where it loads them all. Where a
glyph procedure of such a font holds `Tf`, `gs`, `Do`, `sh`, `scn` or `SCN`
among its bytes, in a comment or a string too, it may make PDFium parse another
stream, and the page is refused with `LimitUncheckedError`; any other procedure
parses itself only and counts 1 (read in PDFium's source and measured,
2026-12-24).

Names are looked up as PDFium looks them up: in a stream's own `/Resources`;
without them, a form uses those of what draws it, an appearance the page's, a
soft mask group those its context falls back on, the page's or a Type 3
font's, a glyph procedure those of its font or of where the font was
selected, a pattern none; where the resources in use lack the
kind of name (`/XObject`, `/Font`, ...), PDFium looks in the page's, except for
a pattern. Where PDFium reads leniently, so does the count (measured,
2026-10-01): a stream's dictionary wherever a dictionary is expected, and a
`/Subtype` written as a string as well as a name. PDFium was measured to take
a stream's dictionary at `/Resources`, at a group of names and at `/AP`, not
at an `/ExtGState` or a font; taking it everywhere counts the same or more,
never less. A page's resources are inherited through the page tree, and the
parts of `/Contents` are read as one stream. The name an operator uses is
taken next to it, as PDFium takes it, and the bytes 0x80 and 0xFF, which PDFium
reads as white space and QPDF as part of a token, are read as white space: a
name ends at one, and an operator is told after one (read in PDFium's source
and measured, 2026-12-24). Outside the tokens of content, the page is refused
with `LimitUncheckedError` instead. Where a key of a dictionary the count
reads, or its `/Subtype` or `/Type`, holds 0x80 or 0xFF, written as the byte
or as `#80` or `#FF`, which QPDF gives alike: PDFium ends the name there. And
where an inline image may end elsewhere for PDFium than where QPDF ends it,
while the resources the stream uses or falls back on hold a form, a Type 3
font, a soft mask group or a tiling pattern: an unfiltered image whose size
PDFium takes from its header must end there, followed only by white space,
and the data of any other image must not hold `EI`, nor the rest of the
stream an `EI` that ends no image for QPDF. The size is not taken where an
entry of the header is written with more than 255 bytes, of which PDFium
keeps the first 255, and an `ID` with no `BI` header before it, where QPDF
begins an image and PDFium does not, is such an image too, and so is an `ID`
after a header of an odd number of items, which PDFium takes for the value of
the last entry (read in PDFium's source and measured, 2026-12-24).

The Type 3 font check looks up keys beginning with `Font` in each graphics
state it examines. To decide whether anything counted is reachable when the
end of an inline image is uncertain, the count also checks for soft masks
under keys beginning with `SMas`. These checks look up the names the file
writes, without listing the other entries of the state. If the file writes
more than 32 names with the relevant prefix besides `/Font` or `/SMask`
itself, a page that needs that set of keys is refused with
`LimitUncheckedError`. The names a file writes, there and for the bytes
0x80 and 0xFF, are read in each object the cross-reference places, from its
offset after the header to where the object closes, and in each object
stream; where objects that do not close would have the file read more than
four times, a page that needs those names is refused with `LimitUncheckedError`.
Where PDFium parses less, the count is an upper bound.
PDFium parses only the appearance it selects.

A warning of QPDF counts here as one that **it mis-read an object of the
file** where the warning names an object and its offset in the form `(object N
G, offset O)` (which includes `object stream S (object N G, offset O)`), and is
not one of the relaxed duplicate-key warnings below. Warnings that do not name
an object and an offset in that form do not count under this rule: those naming
only an offset, or `(content, offset O)`, or `(trailer, offset O)`, page-tree
repairs of the walked view, and recoveries of a content stream.

**Reading order within a document (#269).** QPDF warns of an object
mis-read when it first reads the object in a given view. A later call
using that view cannot tell whether a missing key was absent from the
file or lost in that read. Readers that share a QPDF view therefore take
earlier object mis-reads into account. For example,
after `glyphs()` with V2 encounters a wrong stream length on page 1,
`annotations()` and `widgets()` on page 0 can return `Unknown` with reason
`unreadable` even if they succeeded before. A page that still needs a form
count can fail with `LimitUncheckedError`. Answers already returned stay
as they were. Readers with a view of their own, such as `fields()`, follow
the rules of that view.

For independent answers, open the same bytes in a fresh `Document` for
each question. Each read still takes account of warnings raised while
opening that document and during the read itself.

**Duplicate keys and `0x0B` (#195).** By the consent of the maintainer of
2026-12-23 (recorded in the #195 issue comment), two conventions are relaxed,
only as far as the engines were measured to read alike:

- **Duplicate keys in uncompressed objects at header byte 0 (and in `/Encrypt`
  as stated here).** Relaxed is a warning that meets all of these conditions:

  1. Its whole text is QPDF's sentence `dictionary has duplicated key /K; last
     occurrence overrides earlier ones` (where `/K` is QPDF's printed key
     text, which may itself contain line ends or the suffix text) in the object
     form `(object N G, offset O): ` beginning with the exact stream prefix
     `stream <input> ` (a missing prefix or an `object stream S ` prefix never
     relaxes). The match is of the whole sentence from end to end, never a
     substring: anything before the prefix or after the suffix (another
     warning included) makes it not relaxed. Content-form warnings
     (`(content, offset O)`) never relax.
  2. Its key meets the non-empty plain name rule and its object's location,
     container and structure meet the bounds below (round 8):
     - The file's PDF header starts at byte 0 (`%PDF-` at byte 0 of the file):
       any prefix before the header refuses: the warning counts as a mis-read.
     - The object is a type-1 entry (an uncompressed object) of the latest
       cross-reference section's xref table — never a type-2 object-stream
       entry. Its `N G obj` header stands **at exact byte `entry.offset`** of
       the file, with only PDF white space and `%` comments as separators
       between `N`, `G` and `obj`, and a delimiter or end of file after `obj`:
       no search ahead or around is done, and any mismatch refuses.
     - In the written bytes of that dictionary, the key occurs at least twice
       with one identical raw spelling of 1 to 84 raw bytes (after `/`, before
       decoding): never empty (`/`), every byte in `0x21..0x7E` and none `#`
       (`0x23`) — so no `#xx` escape at all. Any spelling with `#`, different
       spellings and keys whose decoded bytes QPDF prints with U+FFFD keep
       counting. The containing dictionary's own bytes are scannable from its
       opening `<<` to its closing `>>` into complete name-value pairs.
     - From the end of that exact `N G obj` header, the object's value span is
       verified by `_value_at` (its `end` after one complete well-formed PDF
       value, `vend`), and that span (the outermost value after `N G obj`, or
       the value span up to `>>` for a stream dictionary, so opaque stream
       bytes after `stream` are not scanned as brackets) has bracket and
       dictionary nesting depth of at most 32, counting `<< >>` and `[ ]`
       outside strings, hex strings and comments and ending back at depth 0.
       The warned dictionary's span (`O - 2` to its closing `>>`) must lie
       inside that verified value span (`vs <= O - 2` and `dend <= vend`).

  3. Both duplicated values in those bytes (every duplicated occurrence's
     value) are **plain decimal integers with an optional `-` and at most 7
     ASCII digits** (`-1234567` allowed): no `+` sign, no real number, no
     reference (`N G R` or signed `+6 0 R`, `6 -0 R`, standalone `R` or a
     reference inside anything), and no other value kind. Names, booleans
     (`true`/`false`), `null`, strings (literal or hex), arrays and
     dictionaries are not relaxed as duplicated values because the smallest
     rule measured for the corpus duplicates does not need them. Anything
     else counts as a mis-read, with the answers a mis-read gives,
     `LimitUncheckedError` under `max_forms_per_page` among them, at any depth. Objects in object streams and
     dictionaries in content streams never relax, whatever their values.
     References inside values are never resolved or verified (refusal over
     verification, as for #169). Integer bounds of 7 digits and `-` only
     follow measured engine differences outside them (raw CR vs LF and large
     rotation/rect numbers on earlier reviews; nesting above 32 here). Every
     refusal leaves the duplicate counted as a mis-read, with the answers a
     mis-read gives.

  Where those hold, the warning no longer counts as QPDF mis-reading an
  object anywhere that rule is used: `glyphs()`, `words()` and `lines()` of
  `V2` and `V3` that are `unreadable` where QPDF mis-read an object;
  `annotations()`, `widgets()` and `fields()` where a value may be lost
  (`annotations()` of a non-array `/Annots` then gives `invalid-in-file`
  `/Annots is not an array` rather than `unreadable`); the widget values read
  in `/P`'s view; the stream count and `max_forms_per_page`;
  `page_uses_pattern` and the colours of `paths()` and `images()`; `inspect()`
  (the `misread` flag of its structure and of its active content, and what is
  unknown there); and `decrypt()`'s mis-read check. `recover()` has no
  mis-read check: it rebuilds the file, reopens it and fails
  (`RecoveryFailedError`) if the rebuilt file gives any warning at all,
  relaxed duplicate-key warnings included, so `recover()`'s behaviour is not
  relaxed by this rule.

  Kept as mis-read as before are the other warnings that come with a wrong or
  null last `/Length`: `expected endstream` and `stream dictionary lacks
  /Length key`, which name their object and offset and are not this sentence.
  Also kept unchanged are QPDF's non-name key warnings in content
  (`expected dictionary key but found non-name object; inserting key
  /QPDFFakeN`) and inline image header duplicate handling (where QPDF gives
  no native duplicate-key warning in its warning queue). A name with a stray
  `#` is still treated by its own rule above (does not lose a value for
  annotations, widgets or fields, though it still counts as mis-read for
  `misread`-based rules).
  For a warning naming the `/Encrypt` encryption dictionary's own uncompressed
  object (`object M G` in `(object M G, offset O)`), the encryption-key set is
  exactly `/R`, `/P`, `/Length` and `/Filter`, and conditions 1 to 3 above
  (header at byte 0, type-1 xref entry, exact header at xref offset, verified
  span and the integer-only value rule) must also hold. Consequently, when
  `/Encrypt` is uncompressed at header byte 0, `/R`, `/P` and `/Length` — whose
  values are small integers — relax, on Step 1b's measured identical results
  in both engines in all orders (where `/CF /StdCF /Length` is written it masks
  the outer `/Length`, so outer `/Length` is relaxed on identical results in
  all orders, not on "both take last"). `/Encrypt` inside an object stream
  never relaxes. `/Filter` (whose values are names such as `/Standard`) does
  not meet the integer-only value rule and keeps counting, as do `/O` and `/U`
  (never in the four-key set, even when written with integer values), `/V`,
  `/StmF`, `/StrF` and `/CFM`, and any key outside the four-key set. Where
  `/R`, `/P` or `/Length` has a wrong value last and both engines then refuse
  the password, `open()` still raises what both engines' refusal gives.
  The places PDFium was blind to — `/Pages` inheritance for a page written
  directly inside `/Kids`, `/Subtype` of an indirect annotation, inline field
  dictionaries, and `/Size` in the trailer — already differ between the
  engines with one key written once; duplication adds nothing to that, so
  they follow this same mis-read relaxation rule and their existing handling
  is unchanged (a direct page QPDF converted to an indirect one still fails
  the page-objects-as-written check; a trailer `/Size` warning in
  `(trailer, offset O)` never counted as an object mis-read and is unchanged).
- **Duplicate keys while reading content and in object streams.** Content-form
  duplicate-key warnings (`content stream objects stream N G (content, offset
  O): ...` from inline `BDC` property lists or any inline dictionary of a
  content stream) never relax: they count as warnings while reading the
  content for `V2`/`V3` text (`glyphs()`, `words()`, `lines()`) and for the
  path-by-path colours QPDF confirms where a pattern colour is set; both are
  then unknown, as for every warning there that is not relaxed. Object-form warnings that meet conditions 1 to 3 above (for
  example `/Length` written twice on an uncompressed font stream's dictionary
  at header byte 0) do not count when QPDF gives them while reading content;
  non-eligible duplicate-key warnings (object-stream objects included) and
  every non-duplicate warning (`QPDFFakeN`, `expected endstream`, `stream
  dictionary lacks /Length key`, other mis-reads) count as warnings there. Every warning drained from
  the joined content stream's scratch queue is collected into that step's
  warnings without filtering: even a duplicated key whose decoded
  name contains an object marker such as `/(object 1 0, offset 1)` therefore
  leaves V2/V3 text `unreadable` (`QPDF warns while it reads the content`).
- **Warnings still given.** A relaxed warning that QPDF gives in the
  document's main QPDF views is kept in `Document.warnings` (each distinct
  message once, as QPDF's warnings are collected there). Otherwise
  #195 changes nothing in `Document.warnings`: content warnings of a
  joined scratch content stream are not newly moved into `Document.warnings`,
  warnings QPDF gives only inside a quiet per-value view are not among
  `Document.warnings`, and `inspect()`'s separate warnings stay in
  `Inspection.warnings` (they are not moved into `Document.warnings`).
  `recover()` and `decrypt()` warning lists are unchanged; only what counts as
  a mis-read of an uncompressed object changes.

Where QPDF reaches a parser limit and leaves anything beyond white space
and comments after its last item, `max_forms_per_page` refuses the page
with `LimitUncheckedError` (#311). PDFium can draw what follows. For example,
after 15 stray `>>` tokens QPDF stops at its default error limit and misses
every `/Fx Do` that follows. Errors add up across the joined parts of
`/Contents`. The last error itself can be the unread item, so even a stream
that ends with its fifteenth `>>` is refused. pdfacts leaves QPDF's
process-wide limits as it finds them.

Where QPDF cannot count, because it cannot open the file, the check of object
streams failed, the engines read the encryption differently, the engines count
different pages, the pages QPDF found are not the file's, it cannot read one
of the content streams, its parser warns that it mis-read an object by the
definition and #195 relaxations above; a name with a `#00`, an integer
beyond 64 bits, a wrong or missing `/Length`, a broken hex string (measured,
2026-10-01) — a name without bytes ("Text strings and names") that the name
operand of `Do`, `gs`, `scn`, `SCN` or `Tf` of a content stream writes,
refused as a mis-read object is: QPDF's warning about it names the content
stream and an offset, not in the form that names an object, and where
`/Contents` is an array no warning reaches the document (measured, 2026-10-03)
— or the two engines read an object differently, the entry of an object stream
whose body is a stream object, which QPDF reads as a dictionary and PDFium
parses as a stream (measured, 2026-10-01), a set limit makes `open()` or the
page fail with `LimitUncheckedError`. QPDF warns of an object it mis-read only
when it reads it, and its warnings gather as it reads the file, so a page that
could be counted at first can be refused once another page was read, as a
colour can become unknown ("Paths and images"). Reading every object when the
file is opened would end that, but it costs time and memory with the size of
every object once decoded, many times that size (measured, 2026-10-02: a 4 MB
array takes about 270 MB more), and the objects of an object stream may be
compressed, so that `max_bytes` does not bound it; so QPDF reads what the
pages read. The warnings that do not name an object and its offset in that
form stay countable — the page-tree repairs of the walked view, the recoveries
of a content stream. General corpus file 48 gives 16 duplicate `/Length`
warnings when its contents are read. They fall under #195 and do not by
themselves prevent counting. A name without bytes is refused for itself,
not for its warning. Before it reads the first entry of the page's
`/Annots`, the count compares the array's length with `max_items_per_page`
and raises `LimitExceededError` where the length exceeds it (#692);
otherwise it reads every entry. It may add QPDF's warnings about content
streams to the document's warnings, and pikepdf warns of content that ends
inside a string; where the caller makes warnings errors, such a page cannot be
counted. Counting takes memory with the size of the page's content, up to
about twice what loading the page takes (measured: 1.2 GB against 0.6 GB for a
`/Contents` listing one stream 300 times), and time with that size and the
places a stream without `/Resources` is drawn; the deadline is checked after
it. A known gap: a page is counted before the engines' views of it are
compared, and where the two engines read different objects (see "Object
identity") the count can miss what PDFium parses.

Among the recoveries of a content stream, one refuses the page: a dictionary
or an array written as an operand of content that PDFium ends before QPDF
does. PDFium gives a dictionary up at the first word that is not a name where
a key belongs, or that begins no value it reads (an operator, or a closing
bracket), and ends an array at the `]` of an array inside it, whose `[` it reads
as nothing; then it reads on as content, where QPDF takes the words up to the
dictionary's `>>`, or the array's own `]`, into the object, or, where none
follows, the rest of the stream into one null (read in PDFium's source and
measured, #297). Where those words, read as PDFium reads content, hold an
operator, `max_forms_per_page` refuses the page with `LimitUncheckedError`:
`<< 1 /Fx Do /Fx Do` and `[ [ 1 ] /Fx Do ]` count no form where PDFium draws
two and one. Operands alone refuse nothing, for the `>>` or `]` that ends the
object for QPDF is PDFium's last operand before the next operator, a null, as
in `[ [ 1 ] (a) ] TJ`; nor does an array left open, which both engines read to
the end. A known gap remains where QPDF reads more than PDFium: a hex string
holding a byte that is not a hexadecimal digit is ended there by QPDF and read
on by PDFium to its `>` or the end of the stream, so that `<41 / /Fx Do` counts
a form PDFium does not draw (measured, #297). Where QPDF stops at a parser
limit with content unread, a set `max_forms_per_page` raises
`LimitUncheckedError` (#311).

The numbers are passed in by the caller. The library has no built-in defaults.

A service that takes files from strangers should set them. These values let
through every file of the project's two corpora that opens, 168 files with 1566
pages, with the same text and paths as without limits (measured, #212):

| Limit | Value | The largest in those files |
| --- | --- | --- |
| `max_bytes` | 20 MiB | 5.0 MiB |
| `max_pages` | 500 | 171 |
| `max_objects` | 100,000 | 20,770 |
| `max_items_per_page` | 50,000 | 10,611 |
| `max_forms_per_page` | 5,000 | 1,016 |
| `deadline_seconds` | 180 | 71, for every reader on every page of one file, on a busy machine |

For #212's measurement one exception held: 16 pages of one file raised
`LimitUncheckedError` with `max_forms_per_page`, for QPDF mis-read an object
there, and without the limit their `TextRules.V2` text was unknown, `unreadable`.
Since #195's relaxation (measured at 6257f66, the change that merged it, on
169 of the 171 corpus files, the two others not at hand, with
`max_forms_per_page` 5,000 and `max_items_per_page` 50,000), no page of
those corpora raises `LimitUncheckedError` in that count (0 such pages; the
same 10 files fail to open with or without the limits), and those 16 pages
now have known `TextRules.V2` glyphs and words, with glyph counts equal to `V1`
on all 16. `LimitUncheckedError` still applies wherever QPDF warns of mis-reading
an object by the rule above.

What the limits do not hold:

- What a stream decodes to, except for the content streams visited by the
  page walk when `max_content_bytes_per_page` is set (#213). That limit is
  off by default. It leaves images, font files, object streams and total
  process memory unbounded. The operators of a content are read one after
  another and take no memory each, but the different names they use do, and one
  array is held as a whole: an array of 8 MiB takes about 1 GiB (measured).
  That limit bounds such an array only by bounding the content it stands in.
- The number of operators in a content, and so the time it takes to read.
- An object stream is decoded before `max_objects` is checked, a page's content
  before `max_forms_per_page` is.
- `deadline_seconds` counts from the start of `open()`. It is checked before a
  page is loaded or rendered, when a reader begins, during the
  pre-load walk of `/Annots` and after the forms are counted. A running
  engine call cannot be interrupted.

So such a service reads each file in a process of its own, and ends it from
outside beyond a time and a memory.

For annotations, the number of items is the length of the page's `/Annots`,
checked before any entry is read. This `max_items_per_page` check also
applies when counting forms or decoded content bytes before loading the
page. That walk checks the deadline before each block of 128 annotation
entries. The deadline is also checked when
`widgets()` or `fields()` begins.

`Limits.max_content_bytes_per_page` (`int | None`, `None` by default, #213)
bounds the decoded bytes of the content of one page that the pre-load walk
visits, summed over that walk. It is off when it is `None`: no stream is sized
or decoded for it and no walk runs that would not run without it. Like the
other count limits it takes a positive `int` (`0` or a negative number raises
`ValueError`; a `bool`, a `float` or another type raises `TypeError`, and
large `int` values beyond `sys.maxsize` are accepted and clamped inside the
inflater).

What is counted is the decoded content of the content streams of the page and
of the streams the walk of `max_forms_per_page` visits, in that walk and as
often, under the name-lookup, resource, `/Subtype` and `0x80`/`0xFF` and
inline-image rules stated above for `max_forms_per_page`:

- the page's own content: the decoded bytes of all stream parts of `/Contents`
  summed together (the single spaces PDFium puts between parts when joining
  them belong to no stream and are not counted);
- each form each time it is drawn, down to the 40 levels below the content
  that draws it; a form drawn deeper than 40 levels counts once and is not
  parsed by PDFium, so its bytes are not counted here;
- each tiling pattern once per pattern stream, each soft mask group once per
  group and fallback resource context — the same once-for-the-page keys as
  `max_forms_per_page` above — and each Type 3 font the page can reach as
  **257 times its largest procedure's decoded bytes** (`256 + 1 = 257`, the
  same multiple `max_forms_per_page` uses for its form count: PDFium parses
  a glyph procedure again for each code that shows it, and 257 bounds that
  work as it bounds `max_forms_per_page`'s count). Each procedure stream's
  size is measured once to find the largest; one procedure stream named
  under several `/CharProcs` names is one procedure stream of that size,
  multiplied by 257 and not by the number of names;
- for each annotation, each stream of its normal appearance once for that
  annotation (hidden annotations too), so two annotations that share one
  appearance stream each add its bytes.

So the number bounds both the largest single counted content stream and the
sum of all of them on the page. Images, fonts and every other stream outside
this walk are not counted, and the number of forms is not bounded by this
limit.

When and where it is checked: at the same places as `max_forms_per_page`,
before PDFium loads the page — before the page is given by `pages[i]` or
iteration and so before its geometry, a rendering, `paths()`, `images()`,
text, `annotations()` or `widgets()` reads the page. Like `max_forms_per_page`
a page that passes is remembered for that document and not walked again, and
a page that raises is not remembered as passed. The deadline is checked after
this walk, as after the count. In the walk a stream's decoded byte size is
taken **before QPDF parses it** into operators and arrays (and before page
content parts are joined or decoded for parsing). Either limit alone starts
this pre-load check: with only `max_forms_per_page` set it is the unchanged
count of #266 above; with `max_content_bytes_per_page` set (alone or together
with `max_forms_per_page`) it is this walk, and with only
`max_content_bytes_per_page` set the form count never refuses a page. With
both set one walk checks both and stops at whichever limit is passed first in
the walk.

How one stream's size is found: its raw data, decrypted and not
filter-decoded, is read with QPDF (`read_raw_bytes`), so its size is bounded by
the file's size:

- With no `/Filter` or an empty `/Filter` array: the size is the length of the
  decrypted raw bytes.
- With `/FlateDecode` (alone, or last in a filter list after ASCII filters):
  the data is inflated in pieces of at most 64 KiB that are counted and
  dropped, never holding the whole decoded content and never inflating more
  than what is left of the limit plus one byte. A `/Predictor` other than the
  integer 1 in a `/DecodeParms` dictionary of the stream makes the size
  undetermined (`LimitUncheckedError`) and is refused when `/DecodeParms` is
  read, before the stream is inflated for sizing and before PDFium loads the
  page: QPDF pads an incomplete last row to a whole row and allocates row
  buffers of `/Columns`, so pre-predictor bytes do not bound decoded size
  (measured: 13 inflated bytes with `/Columns 200000000` took 813 MiB to
  1.6 GB at page load; even empty Flate data allocates row buffers). A
  `/Predictor` of 1 or an absent `/Predictor` is ordinary Flate. Flate data is damaged for this limit when
  `zlib` raises an error on it, when its end is missing
  (`eof` not reached after all input was fed), or when bytes other than one
  line end follow the end of the Flate stream. One line end — LF (`\n`), CR
  (`\r`) or CRLF (`\r\n`) — is accepted there because `/Length` of real
  files often counts it (measured on the general corpus). Damaged Flate data
  makes the size undetermined when it is reached before the limit is passed,
  and gives `LimitExceededError` when the limit was already passed earlier.
- `/ASCIIHexDecode` and `/ASCII85Decode` are accepted alone, in filter lists
  of them, and before a single `/FlateDecode` at the end of a list. They are
  decoded whole in the order the list gives for decoding (EOD `>` or `~>`,
  or end of data). ASCIIHex output is no larger than its input; ASCII85
  output can grow fourfold (`z` becomes four zero bytes), so ASCII85 output
  is at most four times the input's byte length (and at a following ASCII85
  step in a list up to fourfold of that input again). Without a following
  Flate, the counted size is the length of that decoded
  output; with Flate last, that output is inflated in pieces as above. Data
  that is not valid ASCIIHex or ASCII85 under those rules makes the size
  undetermined.
- Every other filter (`/LZWDecode`, `/RunLengthDecode`, an image filter such
  as `/DCTDecode`, `/Crypt`, an unknown filter name), a list with
  `/FlateDecode` anywhere but last or with two `/FlateDecode` entries, a
  `/Filter` that is not a name or an array of names, a non-name entry in such
  an array, an external filter `/FFilter`, or a stream with `/F` whose data
  is in another file leaves the size undetermined.

Errors raised, with their attributes:

- When a stream pushes the counted sum past the limit the walk stops at once
  and the page is refused with `LimitExceededError`: `limit` is
  `"max_content_bytes_per_page"`, `allowed` is the limit and `found` is
  `allowed` plus one, because the walk stops at the first stream that passes
  what is left and does not count the bytes after it (`LimitExceededError`
  documents `found` so). A file at the limit — counted bytes exactly equal to
  `max_content_bytes_per_page` — passes and is read as without the limit.
- When a size is undetermined, or when QPDF cannot walk the page as
  `max_forms_per_page` counts (a stream QPDF cannot read, a warning it
  mis-read an object under the rule above, a name without bytes or a name
  written with bytes QPDF and PDFium split differently, as above), the page
  is refused with `LimitUncheckedError`: `limit` is
  `"max_content_bytes_per_page"`, `allowed` is the limit and `reason` is an
  `Unknown` with reason `unreadable` whose `detail` says which cause applied.
  Neither error loads the page in PDFium. At `open()`, where every value from
  QPDF is unknown, `open()` raises `LimitUncheckedError` with `reason` equal
  to that `Unknown` and `limit` `"max_forms_per_page"` when that limit is also
  set and `"max_content_bytes_per_page"` when only this one is set.
- With both limits set and `max_forms_per_page` passed first in the walk, the
  page is refused with `LimitExceededError` with `limit` equal to
  `"max_forms_per_page"`, `allowed` equal to that limit and `found` equal to
  the form count at the stream where the walk stopped.

What remains per byte of content that fits: while pdfacts sizes one stream it
holds that stream's raw decrypted bytes once, at most the size of the file,
and decoded Flate bytes only in pieces of at most 64 KiB; ASCIIHex and
ASCII85 outputs are held whole before sizing, where ASCIIHex output is no
larger than its input and ASCII85 output can grow fourfold (`z` becomes
four bytes), so one ASCII85 decoding step can hold up to four times the raw
stream's byte length (and a further ASCII85 step up to fourfold of that
again) — memory bounded by a multiple of file size rather than by this
content limit. Exact sizes found are kept as small integers for the rest
of the walk so a form drawn many times is sized once. After a stream's size fits, QPDF still parses
its operators and arrays and PDFium still parses the page. QPDF builds an
array in a content stream whole before it hands operators out, at about 130
bytes of memory for each byte of content in an array (measured in #213: an
array of 4 million numbers in about 8 MB of content). Bounding content bytes
bounds that array memory only by bounding what it is multiplied from. The
limit does not bound the memory of images, fonts or other streams, the number
of distinct names in a content or array, object streams decoded at `open()`,
or the time any step takes, and an outer memory and time bound on a separate
process per document remains necessary (SECURITY.md).

Measured largest values on the two corpora (measured 2026-12-25): a page's value
is the sum of its counted bytes above, obtained from this walk per page with
the byte limit set far above any page, without loading the page in PDFium;
each corpus file was opened with its `password` from `general.csv` where that
manifest gives one and without a password for the forms corpus. On the forms
corpus the largest value one page needs is **1,746,566 bytes**: all 104 files
opened and all 467 pages had a determined size, with 0 undetermined pages. On
the general corpus the largest value one page needs is **2,664,256 bytes**: 64
of the 67 files opened (the 3 that did not fail with `DamagedFileError` with
or without this limit) and all 1,099 of their pages had a determined size,
with 0 undetermined pages. These are the same 168 files and 1,566 pages that
open in the table above. Setting `max_content_bytes_per_page` to a corpus's
largest value refuses 0 pages of that corpus (`0` `LimitExceededError` and
`0` `LimitUncheckedError` over `pages[i]`, `paths()` and `images()`, and
`paths()` and `images()` equal to without this limit); setting it to
2,664,256 on both corpora likewise refuses 0 of the 1,566 pages and changes
no `paths()` or `images()`. With the limit off (`None`), every page's
`paths()`, `images()`, `ref` and geometry and every open result were the same
as before this limit was added, on all 171 manifest entries, the 3
`DamagedFileError` open failures included.

## Rendering

A page or a region of it is rendered at a given scale to grey or RGB. The
result is raw bytes with width, height and row length. No type of an imaging
library appears in the public interface.

Where use of a contradictory embedded TrueType font is confirmed as in
"Glyphs, words and lines" (#344), `Page.render()` raises `EngineError`
(`engine="pdfium"`) for the whole page, including a request for a region.

What is drawn is the page's content and the normal appearances of its
annotations, as PDFium draws them by default: an annotation's appearance is
drawn, also one flagged invisible (`/F` bit 1), and for some annotations
without an appearance, such as a square, PDFium draws one of its own; not
drawn are an annotation flagged hidden (`/F` bit 2) or not to be viewed (bit
6), a pop-up, and every widget, so form fields are not drawn (measured,
2026-10-06).

With `Page.render(widgets=True)`, PDFium draws the form layer for display
after the page, with the same scale and clip. The first preview opens a
third document from the same bytes and password, used only for previews.
Its form environment has no active callbacks. Preview requires a PDFium
build with no optional flags, including no V8 or XFA. On the synthetic
forms measured on 2027-01-01, `/AS /Yes` drew the black square supplied
for that state. An empty `/Off` appearance and a hidden widget (`/F 2`)
left the area white. A missing state name drew a border with a white
centre. A text field with a value and no appearance drew ink with
`/NeedAppearances` both true and false.

Rendering changes no fact. PDFium adds an appearance to an annotation of some
kinds that has none as it draws it: a square, a circle, ink, a highlight, an
underline, a squiggly or struck-out line, a text note, free text (measured,
2026-10-06); a document that drew it would give it as a path and an image from
then on. So pages are drawn through a document of their own, which pdfacts
opens from the same bytes and password when a page is first rendered, and
every fact is read from a document that never draws.

The region is given in user space, like every fact, and is cut to the
displayed page; the scale is pixels per user space unit. Pixel coordinates
count columns and rows from the top left corner. A bitmap whose
`display_region` is `(rx0, ry0, rx1, ry1)`, in display space, at scale s
carries `display_to_pixel`, `Matrix(s, 0, 0, -s, -rx0·s, ry1·s)`:
column = (x - rx0)·s, row = (ry1 - y)·s.
The engine decides how it rounds the size of the bitmap and the edges of the
region, and it places points in 32-bit floating point. On a page of up to
2^20 pixels a side, its own transform to the pixels differs from
`display_to_pixel` by up to about one pixel, and where the page, the region
and the scale give whole pixels by no more than one step of those floats, 1/8
pixel at most; the edges of what it fills may snap to whole pixels, further
off. On larger pages the difference grows with the page's size in pixels, to
tens of pixels near the 2^31 pixels a side that the engine addresses
(measured: 4 pixels at 4·10^8, 28 at 2·10^9).

## Digest

The digest is a tool under `bench/`. It is not part of the public interface.
It serves two purposes: comparing platforms, and noticing what an engine
upgrade changes.

Exact values are hashed, and platforms are compared by hash. A float is
written as the shortest text that reads back to the same number, negative zero
as zero; nothing is rounded. `bench/digest.py` states the encoding.

| Measurement | Result |
| --- | --- |
| PDFium, unrounded values, Linux arm64 against Linux x86_64 | glyph, path and widget digests identical for all 104 forms |
| PDFium, unrounded glyph values and page geometry, host fonts ignored, macOS arm64 against Linux arm64 and Linux x86_64 | identical for all 104 forms (M1 gate, 2026-09-29) |
| PDFium, values rounded to three decimals, host fonts ignored, macOS against Linux | identical for all 104 forms |
| the reference engine, word coordinates rounded to three decimals, macOS against Linux | identical for 83 of 104 forms |

The last row shows that rounding does not make nearly equal values hash
equally: two values on either side of a rounding boundary still differ.

The second row is the measurement of the M1 gate. This section had laid down
beforehand what it would decide: unrounded digests identical on all three
platforms mean that exact values are hashed; had they differed, platforms would
be compared fact by fact with a tolerance, not by hash.

## Navigation

### Destinations and links

`links` selects Link annotations in /Annots order. Its page checks and item
limit are those of `annotations`. Rectangles and /QuadPoints are in page
user space, in written order even on a rotated page. A missing /QuadPoints
gives None. An invalid array or more than 65,536 quadrilaterals gives Unknown.

QPDF supplies the written destination, either an array (page reference,
view name and numbers or None), a Name or raw string bytes. Resolution
uses the actual pages of this file. The parameters of XYZ, Fit, FitH,
FitV, FitR, FitB, FitBH and FitBV stay in target user space and array
order. A null means unchanged. PDFium reports it numerically as zero,
so QPDF alone distinguishes null from zero.

A key is looked up by bytes in both /Names /Dests and the catalog /Dests.
Neither takes precedence. Targets must agree on the exact object, view,
numeric values and null positions before conversion to floats. Name tree
keys must increase strictly in byte order across all leaves. Each child
must be indirect and give /Limits. The root may omit /Limits. Wherever
present, /Limits must match the first and last keys found under that node.
A mismatch makes the resolution Unknown(invalid-in-file).
Conflicting definitions, missing names, cycles,
shared nodes and non-page targets leave the resolution unknown. The walk
allows depth 64 (root zero) and 65,536 nodes and entries combined, including
legacy entries. Exceeding either bound leaves resolution unknown.

A link with both /Dest and /A has an invalid target. QPDF supplies the
action kind and the data for GoTo (a destination) and URI (a string).
URI strings must be 7-bit ASCII. Percent escapes stay intact. Other bytes
give Unknown(invalid-in-file) for the URI. Other actions give only their
kind. /Next chains and arrays and additional actions are unread. Nothing
is executed, visited or opened.
PDFium checks the resolved page, view, URI bytes and quad points where
available. Differences give Unknown(engines-disagree) for that value.
Numeric comparisons allow relative error 1e-6 or absolute error 1e-7
for PDFium's single precision.

### Bookmarks

`outline` returns the /Outlines items in pre-order, including descendants
of closed items. No /Outlines or no /First gives an empty tuple. QPDF
follows /First and /Next and checks /Parent, /Prev and /Last. A cycle,
shared child, inconsistent chain, depth above 64 (top level zero) or
more than 65,536 items makes the whole outline unknown.

QPDF supplies object references. Only the sign of /Count is used. Its
magnitude is not checked against the number of descendants. A leaf has no
open state. With children, positive means open and negative means closed.
A missing, zero or invalid count leaves this state unknown. Targets follow
the rules for links, except that no target gives None. Conflicting /Dest
and /A affect only that item's target. PDFium checks the structure, decoded
titles and resolved destinations. Different structure makes the whole
outline unknown. A title or destination disagreement affects that value.

### Page labels

`page_labels` gives None when the catalog has no /PageLabels. The caller
chooses any fallback numbering. QPDF reads the number tree in file order.
Keys must be page indices ascending strictly from zero. Each child must
be indirect and give /Limits. The root may omit /Limits. Wherever present,
/Limits must match the first and last keys found under that node. A cycle,
shared child, inconsistent /Limits, invalid tree, depth above 64 (root zero) or
more than 65,536 nodes and entries combined gives Unknown(invalid-in-file) for
the whole tree.

A range dictionary may omit /Type. If present it must be /PageLabel.
A wrong type gives Unknown(invalid-in-file) only within that range.
Each range starts at /St (default 1, minimum 1). The text prefix /P stands
alone without /S. D appends a decimal number, R or r a Roman numeral from
1 through 3999, A or a repeated letters (A through Z, AA through ZZ, then
AAA and so on). Letter suffixes longer than 4096 characters and larger
Roman numbers give Unknown(not-read) for the page. Invalid range values
leave the affected labels unknown. PDFium checks each readable label.
A different string gives Unknown(engines-disagree) for that page.

## Metadata

### Document information

`document_info` reads the trailer's /Info dictionary through QPDF. An
absent dictionary or entry gives None. An invalid dictionary gives
Unknown(invalid-in-file). TextValue keeps the string bytes. Malformed
text and replacement characters give invalid-in-file for its text,
even inside language escapes. Validation precedes escape removal.
PDFium checks decoded Title, Author, Subject, Keywords, Creator, Producer,
CreationDate and ModDate when available. A difference makes only that
field Unknown(engines-disagree). QPDF alone supplies /Trapped (the names
True, False or Unknown) and the remaining keys, sorted by name bytes.
Custom values other than strings give Unknown(not-read).

Dates start with four year digits and may add month, day, hour, minute
and second in order, two digits each. The D: prefix is optional. The
offset is absent, Z or a sign and HH'mm' with optional last apostrophe.
Invalid syntax or calendar values give Unknown(invalid-in-file). For a
date string, even an unknown result retains the bytes as `written`.
Only reason and detail determine equality and hashing of unknowns.
Omitted components stay None. Only `instant()` defaults them to January,
day one and zero time components. Without an offset the instant is
unknown. Z means zero offset.

### XMP and comparison

`xmp_metadata` returns None for an absent catalog /Metadata. It requires
an XML stream with /Subtype /XML. QPDF reads the packet under the same
decryption agreement rules as for metadata in decryption. A disagreement
gives Unknown(engines-disagree). The decoded bytes must fit the nonnegative
integer max_bytes. Plain streams and single Flate streams without a
predictor are supported. An unsupported filter or excess gives not-read.

The packet retains the exact decoded bytes. XML is read as UTF-8 or
BOM-marked UTF-16. Before parsing, an encoding declaration must agree
with the bytes, including any stated UTF-16 byte order. Unsupported
encodings, NUL, DOCTYPE, entity declarations, include tags and processing
instructions with targets other than `xml`, `xpacket` and
`adobe-xap-filters` are rejected. Targets match exactly, including case.
The reader ignores `adobe-xap-filters` instructions. The preflight check
also applies inside comments. The XML parser allows 64 nested elements
including the root. Unsafe, malformed or deeper packets give
invalid-in-file. No reference is followed.

Read one RDF graph, either bare or directly inside an XMP xmpmeta
wrapper. Only its direct Description children supply document properties.
Nested descriptions do not contribute. Under ISO 16684-1:2012, clause 7.4,
top-level descriptions share one `rdf:about` value, either empty or the
packet's AboutURI. In catalog metadata that shared value identifies the
document. The reader accepts a missing `rdf:about` on a lone Description.
With multiple descriptions, every one must supply the same value.
Different values, including a mix of empty and nonempty values, or a
missing value in that group give Unknown(invalid-in-file) for the packet.

Legacy unqualified `about` counts as `rdf:about`. Both forms may appear
together only if their values agree. Conflicting forms, any other
unqualified attribute on a direct Description, `rdf:ID`, `rdf:nodeID`
or an explicit XML base on the wrapper, graph or description also give
Unknown(invalid-in-file) for the packet.

RDF names and properties are identified by the full IRI formed by
concatenating namespace and local name. Different splits of the same
IRI denote the same term. Two qualified rdf:about attributes invalidate
the packet even if their values agree.
Conflicting values of a mapped property make that property unknown.
The reader skips unmapped child elements without checking whether they
are legal RDF predicates. For example, an `rdf:about` child cannot name
the subject and does not invalidate a separate Producer value.

Dublin Core title and description take the x-default Alt text. Creator
takes the Seq in order. Attribute forms supply a single text or one creator. PDF
Keywords, Producer and Trapped and XMP CreatorTool, CreateDate, ModifyDate
and MetadataDate take simple values. Empty literals remain empty.
Language is inherited from xml:lang until overridden or reset by an empty
value. Alt items match x-default ignoring ASCII case in the tag only.
Different texts for that tag make the property unknown. Other literals,
including creator names and attribute values, are unknown if they have
an effective language. Resource references, other qualifiers, structured
literals, mixed text around arrays or items, and conflicting occurrences
make only that property unknown. Date duplicates are compared as text
before parsing, so conflicting invalid spellings have no selected value.

Dates retain the UTF-8 bytes of the property text,
including fractional seconds. Read year, optional month and day, then
optional T and hour:minute with optional seconds and decimal fraction.
Z and signed HH:MM are offsets. An absent offset remains None.

`compare_metadata` keeps both values. Title maps to title, Author to
creators joined with a semicolon and one space, Subject to description,
Creator to creator tool and the two dates to create and modify dates.
Keywords, Producer and Trapped map by name. Compare text after NFC only,
without trimming or folding case. Never split Author. Compare dates by
instant with the defaults above when both offsets are known. Otherwise
a difference in components present on both sides gives False and equality
is unknown. Missing or unknown values leave equality unknown.

## Editing pages

Use a separate edit session on an unsigned, unencrypted input. Mixing
page edits with any other family, a page index outside the document or
a failed verification raises `PageEditFailedError`. No bytes are returned
on failure. The session's input classification and limits still apply.

`RotatePage(page_index, quarter_turns)` adds clockwise turns of 90 degrees
on display. Use 1, 2 or 3, or their negatives for counterclockwise turns.
Other integers raise ValueError. Turns accumulate from the effective
/Rotate, including an inherited value, or zero when absent. A written
rotation must be a readable integer multiple of 90. The result is a
local /Rotate of 0, 90, 180 or 270.

`CropPage(page_index, box)` sets a local /CropBox in default user space
before rotation. The Rect must have positive width and height (ValueError
otherwise). It may touch the effective /MediaBox but cannot extend past
it. Outside rectangles and a second crop on the same page are refused.
Both operations require integer indices starting at zero. Wrong types,
including booleans for integers, raise TypeError.

Cropping does not remove content. The writer leaves /TrimBox, /BleedBox
and /ArtBox unchanged. Readers clip them to the crop box under
ISO 32000-1, 14.11.2.

The session reopens the copy and checks the page count, order and geometry.
On every page QPDF reads the effective media box, crop box and rotation,
and whether the crop and rotation are local. Only the requested settings
may change. PDFium checks rotation and the visible intersection, and reads
local crop boxes before intersection. Box comparisons between engines
allow 0.001 user units per coordinate.

Before relying on inheritance on input or output, the session checks
the page tree. The root must have no /Parent. Each child must be an
indirect object listed once, with a /Parent pointing back to its actual
owner. The leaves must match the engine's pages in order. The check
allows one million child entries and intermediate nodes to depth 256.
Crop containment uses the exact decimal coordinates sent to the writer
and the exact media bounds read by QPDF. Both are checked again on
reopening. The engine comparison tolerance never expands the media box.

A graph digest checks every page's effective resources and other entries,
including content streams, annotations and print boxes. It excludes the
parent pointer and the three geometry keys checked separately. It compares
stored stream bytes, dictionary entries and array order, identifying pages
by position and shared objects by first occurrence across renumbering.
The graph check refuses more than 65,536 visits, depth over 32 or more
than 8 MiB of values and keys.

### Selecting pages

Use `SelectPages(page_indices)` alone. Its tuple gives the zero-based
input indices in output order. An empty tuple or a repeated index raises
ValueError. Repetition would require new page and annotation identities.
A non-tuple or a non-integer index, including a boolean, raises TypeError.

The writer keeps the selected page objects and places inherited /Resources,
/MediaBox, /CropBox and /Rotate on them before rebuilding the page tree.
It never invents a missing crop or rotation. On reopening, all four
attributes must be local where present. Unsupported entries on discarded
intermediate nodes or rebuilt navigation trees are refused.

Reordering keeps the pages named in tags and form fields. Deleting a
page that those objects still need is refused. The session checks the
original references before rebuilding any container. It refuses a
retained path to an omitted page's /Annots array (even an empty one),
any annotation in it or any ancestor of a widget through /Parent.
A direct entry shares the identity of its slot in the containing object.
A field need not list the widget in /Kids for this check to apply.

On reopening, the session looks for the omitted annotations throughout
the graph reachable from the trailer. It compares subtype and rectangle
with the corners put in order. For a widget it also compares the full
field name in two forms, raw bytes and decoded text. Each joins the
nonempty /T parts from the root with periods. The session validates
each entire string before removing Unicode language escapes. Invalid
encodings and replacement characters prevent verification. There is
no case folding or normalization. With matching subtype and rectangle,
either form of the name suffices to refuse the result, even for two
distinct widgets. Object numbers can change on rewrite.
Each scan allows 256 parent levels, one million field visits and 8 MiB
of subtype and field name bytes. An unreadable identity or a cycle in
the parent chain prevents verification.

`Edited.carried` gives a `PageSelectionReport` for every selection. Its
`page_map` gives the new index of each input page, or None for a deletion.
The remaining entries describe what changed on account of deleted targets.

- A link on a kept page loses its whole annotation if its explicit or
  named destination was deleted. `removed_links` lists the original
  AnnotationRefs in input order. Annotations on omitted pages go with
  their pages and are not listed separately.
- A bookmark keeps its title, position and children. If it loses its
  destination or GoTo action, `cleared_bookmarks` lists the title path
  from the top of the outline. Paths are in outline order and can repeat.
- `removed_destinations` lists deleted keys in /Dests and the /Names
  destination tree as bytes without a name's slash, sorted and listed
  once per key. A remaining name tree has bounds from its retained keys.
- `removed_open_action` reports a deleted opening destination or GoTo.
  Other opening actions stay. No action is executed.

A kept page keeps its label. Each run of consecutive input pages from
one original label range starts a range in the copy, adjusting /St for
numbered labels. Prefix-only labels keep their prefix. A document without
/PageLabels stays without it.

An unknown link destination, outline, bookmark title or destination,
named destination or page label prevents verification. If a bookmark
loses its target, the catalog's /Outlines must be the only reference
into the outline from outside it. Within the outline only verified
parent, child and sibling links may refer to its items or root.
Label entries allow only /Type, /S, /P and /St, even in discarded ranges.
A discarded destination dictionary may contain only /D. A discarded
GoTo action may contain only /Type, /S and /D. This excludes /Next.

The session walks references from the original trailer before writing,
after rebuilding and again on the reopened bytes. It follows arrays and
stream dictionaries without decoding stream data. Before writing, it
checks the planned deletions against the original entries, including
inherited resources even where every page overrides them. For a link
being removed, it checks the other entries separately from the lost
target. A reference to a removed page, an annotation left on one
or a removed destination in another local GoTo is refused with its path.
The walk allows one million entries, depth 256 and paths of up to 8,192
characters.

On reopening, both engines count the pages. The geometry and graph
checks above use the requested order and allow the reported link losses.
The graph also checks retained catalog data including the outline,
opening action and destination entries. The navigation readers check links,
bookmarks and labels against the input facts mapped to the new indices.
The session also checks the label range boundaries, styles, prefixes and
starting numbers.

### Carrying form fields

From 1.6, the following AcroForm slots are exceptions to the restrictions
on widget ancestry above. Widgets on omitted pages are also listed
separately. Each removed widget leaves its terminal field's /Kids. A
merged field and widget leaves its parent's /Kids or the top-level
/Fields. A terminal field that loses all its widgets leaves the tree,
as does each parent left with no children. The session removes entries
for deleted fields from the calculation order /CO.

The four additional tuples of `PageSelectionReport` are empty when the
corresponding operation made no change.

- `removed_widgets` gives pairs of the input AnnotationRef and the full
  field name, in input page and /Annots order.
- `removed_fields` gives the full names of deleted fields in depth-first
  /Fields and /Kids order, parents before their children.
- `reduced_fields` gives pairs of full name and remaining widget count,
  in the same field order, for terminal fields that lost some widgets.
- `removed_calculation_entries` gives full names in input /CO order,
  including repeated entries.

The session checks the original graph before removing any slot. A tree
edit requires unambiguous membership and reciprocal links. An alias
to a rewritten array or an unsupported reference to a removed field,
widget or page prevents the edit. A structure element referring to a
deleted page is still unsupported. A widget outside the field tree can
leave with its page under the original ownership checks. This alone
does not count as removal of a field from the tree.

The reference check includes unlisted widgets and links on omitted
pages. Every edit to the field tree, including a reduction alone,
checks action targets before writing and on reopening. The slot
determines each use of a dictionary. The session checks every use
before skipping a repeated object. An indirect object cannot serve
two roles. The one exception is a merged terminal field and widget.
It must occupy a root field slot without a /Parent or a child slot
with a reciprocal /Parent, have no /Kids, have the name /Widget as
/Subtype and occur in exactly one page annotation slot. A separate
widget in /Kids and /Annots serves the same widget role in both.
Every /CO entry must identify a field in the field tree.

A dictionary cannot override a slot check by declaring a different
type. Keys in appearance state maps, resource name maps, Type 3
character procedure maps and named destination maps are user names.
The session checks their values according to the map, even for names
such as /T or /AA.

The checks include /Fields in ResetForm and SubmitForm, /T
in Hide and actions in /Next chains. A reference to a deleted field,
a string matching its raw or strictly decoded full name, or an
unreadable target prevents the edit. Strings match complete field
names only. A field-only dictionary target must have a readable name
and ancestry and be the retained field itself in /AcroForm /Fields
or its tree. A dictionary target of Hide must identify an annotation
or widget in a retained page's /Annots. The session does not rewrite
these actions.

Selection refuses /AcroForm/XFA. If a whole field would be removed, it
also refuses a /Names/JavaScript tree or a JavaScript action under /A,
/AA or /OpenAction, including /Next chains and arrays. Reducing a field
without removing any field does not trigger this refusal. No script is
executed.

A reduced field needs one page placement per remaining widget. A radio
button or checkbox needs a remaining normal appearance stream for its
/V state and for each retained widget's own /AS on that widget, where
present. State names are compared by their bytes. Checkboxes may
share an on-state. For radios the session also checks which original
kid is on, using /AS even without /V. Losing the selected kid or an
ambiguous selection prevents the edit, even if another kid has the
same on-state. A non-Off /V must agree with the selected kid.
When a button has /Opt, the session removes the same slots as in /Kids.
This requires a local array with one string per kid. Choice field
options stay unchanged.

The reopened graph must contain no removed field, comparing both raw
and decoded full names as for widgets. A match in either spelling can
therefore prevent selection even for distinct fields. The session
checks inherited field types through /Parent and follows field /Kids
even when an extra /Subtype is present. Each field child must point
back to the exact owner through /Parent. A shared /Kids array is
checked for each owner. The session compares `fields()` and
each kept page's `widgets()` with the projected input facts, including
inherited types, values and flags, names, states and exports.
Page and annotation positions, covering positions, kid indices and kid
counts reflect the reported removals and page order. The graph check
binds references across object renumbering and checks the retained
arrays against the original object identities.
