"""glyphs(), words() and lines(): a page's text.

The rules are those of docs/conventions.md, "Glyphs, words and lines". With
TextRules.V1: the characters PDFium reads from the page's content, in content
order, made into glyphs, words and lines by pdfacts.text.glyphs and
pdfacts.text.layout. From TextRules.V2 on: the codes the content shows, read
on QPDF's tokens, made into glyphs, words and lines likewise; with
TextRules.V3 the rotated glyphs take part in the words and lines.

Called one after another, they read a page once for one rule set: the last
page read is kept with its glyphs, words and lines until another is read or
the document is closed.
"""

from __future__ import annotations

from dataclasses import replace

from pdfacts.backends.protocols import ContentText, TextPaint
from pdfacts.core.document import Document, FeatureAccess
from pdfacts.core.errors import EngineError, LimitExceededError
from pdfacts.core.text_rules import TextRules
from pdfacts.core.values import Unknown, UnknownReason
from pdfacts.text.glyphs import Glyph, content_glyphs_of, glyphs_of, set_fill_colours
from pdfacts.text.layout import Line, Word, words_and_lines

__all__ = ["glyphs", "lines", "words"]

_TOO_DEEP = "a form lies deeper than PDFium reads forms: its text is not on the text page"
_PATTERN = Unknown(
    UnknownReason.UNREADABLE,
    "the content sets a pattern colour, for which PDFium gives none that can be used",
)
_UNSCANNED = Unknown(
    UnknownReason.UNREADABLE,
    "whether the content sets a pattern colour cannot be read, or QPDF and PDFium may differ on it",
)
_PAINTS_TOO_DEEP = Unknown(
    UnknownReason.UNREADABLE, "a form lies deeper than PDFium reads forms: its text has no colour"
)
_HYPHENS = ("-", "\u00ad")

_Read = tuple[tuple[Glyph, ...], tuple[Word, ...], tuple[Line, ...]] | Unknown


def glyphs(
    document: Document, page_index: int, *, rules: TextRules | str = TextRules.V1
) -> tuple[Glyph, ...] | Unknown:
    """The page's glyphs in content order, by the rule set `rules`; or why
    they are unknown. V1 gives Unknown (unreadable) for confirmed use of
    an embedded TrueType program under a contradictory font subtype.

    Raises TypeError, ValueError for `rules`, the errors of `pages[i]`, and
    LimitExceededError for deadline_seconds and max_items_per_page
    (docs/conventions.md, "Errors").
    """
    read = _read(document, page_index, rules, coloured=True)
    return read if isinstance(read, Unknown) else read[0]


def words(
    document: Document, page_index: int, *, rules: TextRules | str = TextRules.V1
) -> tuple[Word, ...] | Unknown:
    """The page's words in content order, by the rule set `rules`; or why
    they are unknown. V1 gives Unknown (unreadable) for confirmed use of
    an embedded TrueType program under a contradictory font subtype.

    Raises TypeError, ValueError for `rules`, the errors of `pages[i]`, and
    LimitExceededError for deadline_seconds and max_items_per_page
    (docs/conventions.md, "Errors").
    """
    read = _read(document, page_index, rules)
    return read if isinstance(read, Unknown) else read[1]


def lines(
    document: Document, page_index: int, *, rules: TextRules | str = TextRules.V1
) -> tuple[Line, ...] | Unknown:
    """The page's lines in content order, by the rule set `rules`; or why
    they are unknown. V1 gives Unknown (unreadable) for confirmed use of
    an embedded TrueType program under a contradictory font subtype.

    Raises TypeError, ValueError for `rules`, the errors of `pages[i]`, and
    LimitExceededError for deadline_seconds and max_items_per_page
    (docs/conventions.md, "Errors").
    """
    read = _read(document, page_index, rules)
    return read if isinstance(read, Unknown) else read[2]


def _read(
    document: Document, page_index: int, chosen: TextRules | str, coloured: bool = False
) -> _Read:
    """The page's text. Its glyphs are `coloured` only for a caller who gets
    them: words and lines hold none, and are not to pay for the colours."""
    if not isinstance(document, Document):
        raise TypeError(f"a document of pdfacts, not {type(document).__name__}")
    rules = TextRules(chosen)
    page = document.pages[page_index]  # the index checks of Document._page
    rotation = page.geometry.rotation
    key = (page_index, rules)
    with document._access() as access:
        last = document._last_text
        if last is not None and last[0] == key:
            _, read, content = last
            if coloured and content is not None:
                paints = _paints(access, page_index, content)
                set_fill_colours(read[0], content.shows, paints)
                document._last_text = (key, read, None)
            return read
        cap = access.max_items_per_page
        if rules is not TextRules.V1:
            unknown = access.qpdf_unknown
            content = access.page_content_text(page_index, cap) if unknown is None else None
            paints = None
            # A page that is refused below is not asked for its colours.
            if coloured and content is not None and content.glyphs and not content.stopped:
                paints = _paints(access, page_index, content)
        else:
            content = None
            characters = access.page_text(page_index, cap)
            conflict = None
            if not characters.stopped and not characters.too_deep:
                scan = access.long_text_string(page.ref)
                if (size := scan.overlong) is not None:
                    # PDFium already dropped the tail. Count codes with the
                    # content reader before reporting the incomplete page.
                    if cap is not None and isinstance(page.ref.object_number, int):
                        if access.page_content_text(page_index, cap).stopped:
                            raise _stopped(cap)
                    conflict = f"a text string of {size} bytes exceeds PDFium's 32767-byte limit"
                elif not scan.complete:
                    conflict = "cannot verify PDFium's 32767-byte text string limit"
                else:
                    conflict = access.font_conflict(page_index)
    if rules is not TextRules.V1:
        read = (
            unknown
            if content is None
            else _from_content(page_index, rotation, content, cap, rules, paints)
        )
    elif conflict:
        read = Unknown(UnknownReason.UNREADABLE, conflict)
    else:
        read = _from_pdfium(page_index, rotation, characters, cap)
    if not coloured and content is not None and content.glyphs:
        document._last_text = (key, read, content)
    else:
        document._last_text = (key, read, None)
    # A close() while the facts were made has found nothing to release.
    if document.closed:
        document._last_text = None
    return read


def _stopped(cap: int | None) -> LimitExceededError:
    if cap is None:  # raised, not asserted: python -O removes an assert
        raise AssertionError("the backend stops only at a cap")
    return LimitExceededError(limit="max_items_per_page", allowed=cap, found=cap + 1)


def _from_pdfium(page_index: int, rotation: int, text, cap: int | None) -> _Read:
    """TextRules.V1: PDFium's characters."""
    if text.stopped:
        raise _stopped(cap)
    if text.too_deep:
        return Unknown(UnknownReason.UNREADABLE, _TOO_DEEP)
    found = glyphs_of(page_index, rotation, text.characters)
    made_words, made_lines = words_and_lines(page_index, found)
    return found, made_words, made_lines


def _paints(
    access: FeatureAccess, page_index: int, content: ContentText
) -> tuple[TextPaint, ...] | Unknown:
    """What PDFium makes of the operators that show the page's text, or why
    the colours of all of it are unknown."""
    pattern = access.text_uses_pattern(page_index, content.colours)
    if pattern is None:
        return _UNSCANNED
    if pattern:
        return _PATTERN
    try:
        paints = access.page_text_paints(page_index)
    except EngineError as error:
        # The text is read without PDFium: what it cannot read costs the colours.
        return Unknown(UnknownReason.UNREADABLE, f"PDFium cannot read the page: {error.detail}")
    return _PAINTS_TOO_DEEP if paints is None else paints


def _from_content(
    page_index: int,
    rotation: int,
    text: ContentText,
    cap: int | None,
    rules: TextRules,
    paints: tuple[TextPaint, ...] | Unknown | None,
) -> _Read:
    """TextRules.V2 and V3: the codes of the content. A glyph is a hyphen at
    the end of its line where its text is a hyphen or a soft hyphen and no
    glyph of its line that is not white space comes after it. `paints` is None
    where nobody asks for the glyphs, whose colours are then set later."""
    if text.stopped:
        raise _stopped(cap)
    if text.unread is not None:
        reason, detail = text.unread
        return Unknown(UnknownReason(reason), detail)
    found = content_glyphs_of(page_index, rotation, text.glyphs)
    made_words, made_lines = words_and_lines(page_index, found, rules)
    for line in made_lines:
        index = made_words[line.words[-1]].glyphs[-1]
        if found[index].text in _HYPHENS:
            found[index] = replace(found[index], hyphen=True)
    if paints is not None:
        set_fill_colours(found, text.shows, paints)
    return tuple(found), made_words, made_lines
