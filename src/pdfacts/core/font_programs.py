"""Font preparation shared by form and page writers. No engine handles."""

import hashlib
from bisect import bisect_left
from collections.abc import Callable, Iterable

from pdfacts.backends.adobe_fonts import GLYPH_LIST, STANDARD_FONTS, WIN_ANSI_ENCODING
from pdfacts.backends.protocols import EmbeddedFont
from pdfacts.core.document import Document
from pdfacts.core.errors import FillFailedError


def _subset_tag(data: bytes, characters: str, used: set[str]) -> str:
    """Reserve six capital letters, avoiding existing and planned PDF subset tags."""
    digest = hashlib.sha256(data)
    digest.update(characters.encode("utf-16-be"))
    start = int.from_bytes(digest.digest()[:8])
    for offset in range(len(used) + 1):
        number = start + offset
        letters = []
        for _ in range(6):
            number, digit = divmod(number, 26)
            letters.append(chr(65 + digit))
        tag = "".join(letters)
        if tag not in used:
            used.add(tag)
            return tag
    raise FillFailedError(detail="no available font subset tag")


def programs_for_text(
    document: Document,
    requests: Iterable[tuple[bytes, bool, str, bool]],
    deadline: Callable[[], None],
    *,
    overlay: bool = False,
) -> dict[bytes, EmbeddedFont]:
    """Assign one CID space per distinct caller program in this batch."""
    needed: dict[bytes, set[str]] = {}
    modes: dict[bytes, bool] = {}
    remaining = 32 * 1024 * 1024
    for data, subset, chars, multiline in requests:
        if len(data) > 16 * 1024 * 1024:
            raise FillFailedError(detail="the font exceeds 16 MiB")
        if modes.setdefault(data, subset) != subset:
            raise FillFailedError(detail="conflicting subset modes for one font")
        if data not in needed:
            remaining -= len(data)
            if remaining < 0:
                raise FillFailedError(detail="the fonts exceed 32 MiB")
            needed[data] = set()
        if len(chars) > 4096:
            raise FillFailedError(detail="text exceeds the 4096-character limit")
        # Hard breaks consume field length and line height, never CIDs.
        if multiline:
            chars = chars.replace("\r", "").replace("\n", "")
        for char in chars:
            if not (
                32 <= ord(char) <= 126
                or 0xA1 <= ord(char) <= 0xFF
                and char != "\xad"
                or 0x3400 <= ord(char) <= 0x4DBF
                or 0x4E00 <= ord(char) <= 0x9FFF
                or char in "，。、！？：（）《》"
            ):
                raise FillFailedError(detail="unsupported character or text layout")
        needed[data].update(chars)
        if len(needed[data]) > 4096:
            raise FillFailedError(detail="more than 4096 characters for one font")
    programs = {}
    used = set()
    if any(modes.values()):
        with document._access() as access:
            used.update(access.subset_tags(overlay=overlay))
    output_left = 32 * 1024 * 1024
    for data, unique in needed.items():
        deadline()
        characters = "".join(sorted(unique))
        tag = _subset_tag(data, characters, used) if modes[data] else None
        with document._access() as access:
            programs[data] = access.embedded_font(data, characters, tag)
        deadline()
        output_left -= len(programs[data].program)
        if output_left < 0:
            raise FillFailedError(detail="the resulting fonts exceed 32 MiB")
    return programs


def encoded(
    value: str, face: str, font: EmbeddedFont | None
) -> tuple[bytes, list[int], int, int, int]:
    """Character codes, advances, bottom, top and extra side bearing in 1/1000 em."""
    if font is not None:
        # Characters were checked as a batch. Identity-H maps each
        # two-byte code to the corresponding one-based CID.
        indices = [bisect_left(font.characters, char) for char in value]
        codes = b"".join((index + 1).to_bytes(2) for index in indices)
        widths = [font.widths[index] for index in indices]
        return codes, widths, font.bbox[1], font.bbox[3], font.overhang
    try:
        codes = value.encode("cp1252")
    except UnicodeEncodeError as error:
        raise FillFailedError(detail="text is outside WinAnsi") from error
    _, _, (left, bottom, _, top), metrics, _ = STANDARD_FONTS[face]
    widths = []
    for char, code in zip(value, codes, strict=True):
        glyph = WIN_ANSI_ENCODING[code]
        if glyph not in metrics or GLYPH_LIST.get(glyph) != char:
            raise FillFailedError(detail="the font cannot display a requested character")
        widths.append(metrics[glyph])
    return codes, widths, bottom, top, -left
