"""Limits the caller sets for one document.

The library has no built-in numbers: a limit that is not given is not
checked (docs/conventions.md, "Limits"). Time and memory inside an engine call
cannot be limited from here; a separate process per document can.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, fields


@dataclass(frozen=True, slots=True, kw_only=True)
class Limits:
    """None means no limit. Each is checked as early as it can be.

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
    """

    max_bytes: int | None = None
    max_pages: int | None = None
    max_objects: int | None = None
    deadline_seconds: int | float | None = None
    max_render_pixels: int | None = None
    max_items_per_page: int | None = None
    max_forms_per_page: int | None = None
    max_content_bytes_per_page: int | None = None

    def __post_init__(self) -> None:
        for field in fields(self):
            value = getattr(self, field.name)
            if value is None:
                continue
            numbers = (int, float) if field.name == "deadline_seconds" else (int,)
            if not isinstance(value, numbers) or isinstance(value, bool):
                kinds = "an int or a float" if float in numbers else "an int"
                raise TypeError(f"{field.name} must be {kinds} or None, not {type(value).__name__}")
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError(f"{field.name} must be finite, not {value}")
            if value <= 0:
                raise ValueError(f"{field.name} must be greater than 0, not {value}")
