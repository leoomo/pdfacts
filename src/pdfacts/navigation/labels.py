"""Page labels in the order of the document."""

from __future__ import annotations

from pdfacts.core.document import Document
from pdfacts.core.strings import decode_text_string
from pdfacts.core.values import Unknown, UnknownReason


def _roman(n: int) -> str:
    parts = []
    for unit, digits in (
        (1000, "M"),
        (900, "CM"),
        (500, "D"),
        (400, "CD"),
        (100, "C"),
        (90, "XC"),
        (50, "L"),
        (40, "XL"),
        (10, "X"),
        (9, "IX"),
        (5, "V"),
        (4, "IV"),
        (1, "I"),
    ):
        repeat, n = divmod(n, unit)
        parts.append(digits * repeat)
    return "".join(parts)


def _suffix(style, n):
    if style is None:
        return ""
    if style == b"D":
        return str(n)
    if style in (b"r", b"R"):
        if n > 3999:
            return Unknown(UnknownReason.NOT_READ, "Roman page number exceeds 3999")
        numeral = _roman(n)
        return numeral.lower() if style == b"r" else numeral
    if style in (b"a", b"A"):
        repeats, letter = divmod(n - 1, 26)
        if repeats >= 4096:
            return Unknown(UnknownReason.NOT_READ, "letter page number exceeds 4096 characters")
        return chr(style[0] + letter) * (repeats + 1)
    return Unknown(UnknownReason.INVALID, "unknown page label style")


def page_labels(document: Document) -> tuple[str | Unknown, ...] | None | Unknown:
    """One printed label per page, or None if the catalog omits /PageLabels."""
    if not isinstance(document, Document):
        raise TypeError("expected a pdfacts document")
    count = document.page_count
    with document._access() as access:
        if access.qpdf_unknown is not None:
            return access.qpdf_unknown
        ranges = access.label_ranges(count)
        if access.lost_a_value():
            return Unknown(UnknownReason.UNREADABLE, "QPDF warns while reading page labels")
        if ranges is None:
            return None
        if isinstance(ranges, str):
            return Unknown(UnknownReason.INVALID, ranges)
        result = []
        for i, r in enumerate(ranges):
            end = ranges[i + 1].index if i + 1 < len(ranges) else count
            prefix = decode_text_string(r.prefix)
            for page in range(r.index, end):
                if r.error:
                    result.append(Unknown(UnknownReason.INVALID, r.error))
                    continue
                suffix = _suffix(r.style, r.start + page - r.index)
                if isinstance(suffix, Unknown):
                    result.append(suffix)
                    continue
                label = prefix + suffix
                other = access.page_label(page)
                if other is not None and other != label:
                    result.append(
                        Unknown(UnknownReason.ENGINES_DISAGREE, f"different labels for page {page}")
                    )
                else:
                    result.append(label)
        return tuple(result)
