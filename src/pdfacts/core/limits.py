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
    """None means no limit. Each is checked as early as it can be."""

    # The size of the input; checked before anything else.
    max_bytes: int | None = None
    # The page count; checked as soon as PDFium has opened the file.
    max_pages: int | None = None
    # The object count: the trailer's /Size, or the number of objects QPDF's
    # cross-reference holds where that is larger, since QPDF reads any of
    # them whatever /Size says; checked as soon as QPDF has opened the file.
    # When the count is unknown, open() raises LimitUncheckedError.
    max_objects: int | None = None
    # Seconds from the start of open() (docs/conventions.md, "Limits").
    # Checked between pages: before a page is loaded, when a reader begins
    # and after the forms are counted; a step that runs is not ended.
    # decrypt() and apply() count from their own start.
    deadline_seconds: int | float | None = None
    # Pixels of one rendering, counted from the region and the scale; checked
    # before the engine is called. Memory grows with the square of the scale,
    # and a running engine call cannot be stopped.
    max_render_pixels: int | None = None
    # Entries of a page's /Annots; checked before any is read.
    max_items_per_page: int | None = None
    # Content streams PDFium parses for one page: each form each time it is
    # drawn, patterns, soft masks and Type 3 glyphs once, the normal
    # appearances of each annotation. Counted by QPDF before PDFium loads the
    # page, since the parsing is one engine call that cannot be stopped. When
    # QPDF cannot count them, the page is refused with LimitUncheckedError.
    max_forms_per_page: int | None = None
    # Decoded bytes of the content streams max_forms_per_page counts and of
    # the page's own content, summed as the same walk visits them. Zero is a
    # valid limit. Checked by QPDF before PDFium loads the page, each stream
    # before QPDF parses it and Flate in pieces that are not held, stopping at
    # the first stream that passes what is left. LimitExceededError.found is
    # the limit plus one; when a size cannot be determined, open() or the page
    # raises LimitUncheckedError.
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
            if field.name == "max_content_bytes_per_page":
                if value < 0:
                    raise ValueError(f"{field.name} must not be negative, not {value}")
            elif value <= 0:
                raise ValueError(f"{field.name} must be greater than 0, not {value}")
