"""A caller of every public reader, for a type checker in strict mode.

`tools/checks.py` checks this file with mypy --strict against the installed
wheel, so that the types the wheel ships are those a caller sees (#252). It is
not run: what it reads is not the point, only the type of each result.
`assert_type` is used, not an annotated assignment, because an assignment
accepts `Any` even in strict mode.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import assert_type

import pdfacts
from pdfacts import Unknown


def read(data: bytes) -> None:
    assert_type(pdfacts.configure(font_policy=pdfacts.FontPolicy.EMBEDDED_ONLY), None)
    assert_type(pdfacts.require(pdfacts.Capability.RENDERING), None)
    assert_type(pdfacts.capabilities(), Mapping[pdfacts.Capability, bool])
    assert_type(pdfacts.engine_info(), pdfacts.EngineInfo)
    assert_type(pdfacts.__version__, str)

    with pdfacts.open(data, limits=pdfacts.Limits()) as document:
        assert_type(document, pdfacts.Document)
        page = document.pages[0]
        assert_type(page, pdfacts.Page)
        assert_type(page.geometry, pdfacts.PageGeometry)
        assert_type(page.render(1.0), pdfacts.Bitmap)
        rules = pdfacts.TextRules.V2
        glyphs = pdfacts.glyphs(document, 0, rules=rules)
        assert_type(glyphs, tuple[pdfacts.Glyph, ...] | Unknown)
        assert_type(pdfacts.words(document, 0, rules=rules), tuple[pdfacts.Word, ...] | Unknown)
        assert_type(pdfacts.lines(document, 0, rules=rules), tuple[pdfacts.Line, ...] | Unknown)
        assert_type(pdfacts.paths(document, 0), tuple[pdfacts.Path, ...] | Unknown)
        assert_type(pdfacts.images(document, 0), tuple[pdfacts.Image, ...] | Unknown)
        assert_type(pdfacts.widgets(document, 0), tuple[pdfacts.Widget, ...] | Unknown)
        assert_type(pdfacts.annotations(document, 0), tuple[pdfacts.Annotation, ...] | Unknown)
        assert_type(pdfacts.fields(document), tuple[pdfacts.Field, ...] | Unknown)
        assert_type(pdfacts.scripts(document, max_bytes=1024), tuple[pdfacts.Script, ...] | Unknown)
        assert_type(pdfacts.inspect(document), pdfacts.Inspection)
        assert_type(document.warnings, tuple[str, ...])
        if isinstance(glyphs, Unknown):
            assert_type(glyphs.reason, pdfacts.UnknownReason)
            assert_type(glyphs.detail, str)
        else:
            for glyph in glyphs:
                assert_type(glyph, pdfacts.Glyph)

    assert_type(pdfacts.recover(data), pdfacts.Recovery)
    assert_type(pdfacts.decrypt(data, password=""), pdfacts.Decryption)
    try:
        pdfacts.open(b"")
    except pdfacts.PdfactsError as error:
        assert_type(error, pdfacts.PdfactsError)


def unknown() -> None:
    # A reason is given as a member or as its value (#272).
    by_value = Unknown(reason="unreadable", detail="why")
    assert_type(by_value, Unknown)
    assert_type(by_value.reason, pdfacts.UnknownReason)
    assert_type(Unknown(pdfacts.UnknownReason.NOT_READ).detail, str)
