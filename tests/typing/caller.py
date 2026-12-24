"""A caller of every public reader, for a type checker in strict mode.

`tools/checks.py` checks this file with mypy --strict against the installed
wheel, so that the types the wheel ships are those a caller sees (#252). It is
not run: what it reads is not the point, only that every call and every
result type-checks without `Any`.
"""

from __future__ import annotations

from collections.abc import Mapping

import pdfacts


def read(data: bytes) -> None:
    pdfacts.configure(font_policy=pdfacts.FontPolicy.EMBEDDED_ONLY)
    pdfacts.require(pdfacts.Capability.RENDERING)
    found: Mapping[pdfacts.Capability, bool] = pdfacts.capabilities()
    info: pdfacts.EngineInfo = pdfacts.engine_info()
    version: str = pdfacts.__version__
    print(found, info, version)

    with pdfacts.open(data, limits=pdfacts.Limits()) as document:
        page: pdfacts.Page = document.pages[0]
        geometry: pdfacts.PageGeometry = page.geometry
        bitmap: pdfacts.Bitmap = page.render(1.0)
        rules = pdfacts.TextRules.V2
        glyphs: tuple[pdfacts.Glyph, ...] | pdfacts.Unknown = pdfacts.glyphs(document, 0, rules)
        words: tuple[pdfacts.Word, ...] | pdfacts.Unknown = pdfacts.words(document, 0, rules)
        lines: tuple[pdfacts.Line, ...] | pdfacts.Unknown = pdfacts.lines(document, 0, rules)
        paths: tuple[pdfacts.Path, ...] | pdfacts.Unknown = pdfacts.paths(document, 0)
        images: tuple[pdfacts.Image, ...] | pdfacts.Unknown = pdfacts.images(document, 0)
        widgets: tuple[pdfacts.Widget, ...] | pdfacts.Unknown = pdfacts.widgets(document, 0)
        annotations: tuple[pdfacts.Annotation, ...] | pdfacts.Unknown = pdfacts.annotations(
            document, 0
        )
        fields: tuple[pdfacts.Field, ...] | pdfacts.Unknown = pdfacts.fields(document)
        scripts: tuple[pdfacts.Script, ...] | pdfacts.Unknown = pdfacts.scripts(document, 1024)
        inspection: pdfacts.Inspection = pdfacts.inspect(document)
        warnings: tuple[str, ...] = document.warnings
        print(geometry, bitmap, glyphs, words, lines, paths, images, widgets)
        print(annotations, fields, scripts, inspection, warnings)
        if not isinstance(glyphs, pdfacts.Unknown):
            for glyph in glyphs:
                reason: pdfacts.UnknownReason | None = None
                print(glyph.box, glyph.font_name, reason)

    recovery: pdfacts.Recovery = pdfacts.recover(data)
    decryption: pdfacts.Decryption = pdfacts.decrypt(data, password="")
    print(recovery, decryption)
    try:
        pdfacts.open(b"")
    except pdfacts.PdfactsError as error:
        print(error)
