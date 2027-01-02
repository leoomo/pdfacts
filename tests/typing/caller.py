"""A caller of every public reader, for a type checker in strict mode.

`tools/checks.py` checks this file with mypy --strict against the installed
wheel, so that the types the wheel ships are those a caller sees (#252). It is
not run: what it reads is not the point, only the type of each result.
`assert_type` is used, not an annotated assignment, because an assignment
accepts `Any` even in strict mode. Use `pdfacts.name(...)` for exported
functions so test_reference.py can check coverage.
"""

from __future__ import annotations

from collections.abc import Mapping
from fractions import Fraction
from typing import assert_type

import pdfacts
from pdfacts import Unknown


def read(data: bytes) -> None:
    assert_type(pdfacts.configure(font_policy=pdfacts.FontPolicy.EMBEDDED_ONLY), None)
    assert_type(pdfacts.require(pdfacts.Capability.RENDERING), None)
    assert_type(pdfacts.capabilities(), Mapping[pdfacts.Capability, bool])
    assert_type(pdfacts.engine_info(), pdfacts.EngineInfo)
    assert_type(pdfacts.__version__, str)

    assert_type(pdfacts.Limits(), pdfacts.Limits)
    limits = pdfacts.Limits(max_content_bytes_per_page=1024)
    assert_type(limits.max_content_bytes_per_page, int | None)
    with pdfacts.open(data, limits=limits) as document:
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
        assert_type(
            pdfacts.find_text(document, 0, "Hi", rules=rules),
            tuple[pdfacts.TextMatch, ...] | Unknown,
        )
        paths = pdfacts.paths(document, 0)
        assert_type(paths, tuple[pdfacts.Path, ...] | Unknown)
        if not isinstance(paths, Unknown):
            for path in paths:
                assert_type(path.written_line_width, float | None | Unknown)
                assert_type(path.matrix, pdfacts.Matrix | None | Unknown)
                assert_type(path.form_depth, int | Unknown)
                assert_type(path.clip_count, int | Unknown)
                assert_type(path.subpaths, tuple[pdfacts.Subpath, ...] | Unknown)
                if not isinstance(path.subpaths, Unknown):
                    for subpath in path.subpaths:
                        assert_type(subpath.written_as, pdfacts.SubpathSource | Unknown)
        assert_type(pdfacts.images(document, 0), tuple[pdfacts.Image, ...] | Unknown)
        assert_type(pdfacts.widgets(document, 0), tuple[pdfacts.Widget, ...] | Unknown)
        assert_type(pdfacts.document_info(document), pdfacts.DocumentInfo | None | Unknown)
        metadata = pdfacts.xmp_metadata(document, 100000)
        assert_type(metadata, pdfacts.XmpMetadata | None | Unknown)
        assert_type(
            pdfacts.compare_metadata(pdfacts.document_info(document), metadata),
            tuple[pdfacts.MetadataComparison, ...],
        )
        assert_type(pdfacts.links(document, 0), tuple[pdfacts.Link, ...] | Unknown)
        assert_type(pdfacts.outline(document), tuple[pdfacts.OutlineItem, ...] | Unknown)
        assert_type(pdfacts.page_labels(document), tuple[str | Unknown, ...] | None | Unknown)
        assert_type(pdfacts.annotations(document, 0), tuple[pdfacts.Annotation, ...] | Unknown)
        streams = pdfacts.appearances(document, 0, max_bytes=1024)
        assert_type(streams, tuple[pdfacts.AppearanceStream, ...] | Unknown)
        if not isinstance(streams, Unknown):
            for stream in streams:
                assert_type(stream.annotation, pdfacts.AnnotationRef)
                assert_type(stream.kind, pdfacts.AppearanceKind | None)
                assert_type(stream.state, pdfacts.Name | None)
                assert_type(stream.ref, pdfacts.ObjectRef | None)
                assert_type(stream.bbox, pdfacts.Rect | None | Unknown)
                assert_type(stream.matrix, pdfacts.Matrix | None | Unknown)
                assert_type(stream.data, bytes | Unknown)
        assert_type(pdfacts.fields(document), tuple[pdfacts.Field, ...] | Unknown)
        assert_type(
            pdfacts.scripts(document, max_script_bytes=1024), tuple[pdfacts.Script, ...] | Unknown
        )
        assert_type(pdfacts.inspect(document), pdfacts.Inspection)
        assert_type(document.warnings, tuple[str, ...])
        if isinstance(glyphs, Unknown):
            assert_type(glyphs.reason, pdfacts.UnknownReason)
            assert_type(glyphs.detail, str)
        else:
            for glyph in glyphs:
                assert_type(glyph, pdfacts.Glyph)
                assert_type(glyph.quad, pdfacts.Quad | Unknown)
                assert_type(glyph.font_name, pdfacts.Name | None | Unknown)
                assert_type(glyph.fill_colour, pdfacts.DisplayColour | None | Unknown)

    assert_type(pdfacts.recover(data), pdfacts.Recovery)
    assert_type(pdfacts.decrypt(data, password=""), pdfacts.Decryption)
    try:
        pdfacts.open(b"")
    except pdfacts.PdfactsError as error:
        assert_type(error, pdfacts.PdfactsError)


def document(data: bytes) -> None:
    document = pdfacts.open(data)
    pages = document.pages
    assert_type(len(pages), int)
    for page in pages:
        assert_type(page, pdfacts.Page)
    assert_type(document.closed, bool)
    assert_type(document.close(), None)


def edit(data: bytes) -> None:
    session = pdfacts.EditSession(data, password=None)
    mark = pdfacts.PlaceMark(0, pdfacts.Rect(0, 0, 20, 20), pdfacts.MarkKind.CHECK)
    image = pdfacts.PlaceImage(0, mark.rect, data)
    assert_type(pdfacts.EditSession(data).add(image), pdfacts.EditSession)
    assert_type(pdfacts.EditSession(data).add(mark), pdfacts.EditSession)
    label = pdfacts.PlaceText(0, pdfacts.Point(0, 20), "AB", font="Helvetica", size=12)
    assert_type(pdfacts.EditSession(data).add(mark).add(label), pdfacts.EditSession)
    assert_type(pdfacts.EditSession(data).add(pdfacts.RotatePage(0, 1)), pdfacts.EditSession)
    assert_type(
        pdfacts.EditSession(data).add(pdfacts.CropPage(0, pdfacts.Rect(0, 0, 1, 1))),
        pdfacts.EditSession,
    )
    selection = pdfacts.EditSession(data).add(pdfacts.SelectPages((0,)))
    report = selection.apply().carried
    assert_type(report, pdfacts.PageSelectionReport | None)
    if report is not None:
        assert_type(report.removed_widgets, tuple[tuple[pdfacts.AnnotationRef, str], ...])
        assert_type(report.removed_fields, tuple[str, ...])
        assert_type(report.reduced_fields, tuple[tuple[str, int], ...])
        assert_type(report.removed_calculation_entries, tuple[str, ...])
    assert_type(session.add(pdfacts.Rewrite()), pdfacts.EditSession)
    assert_type(session.add(pdfacts.Decrypt()), pdfacts.EditSession)
    edited = session.apply(limits=pdfacts.Limits())
    assert_type(edited, pdfacts.Edited)
    assert_type(edited.data, bytes)
    assert_type(edited.page_count, int)
    assert_type(edited.warnings, tuple[str, ...])


def matrix() -> None:
    matrix = pdfacts.Matrix(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    assert_type(matrix.a, float)
    assert_type(matrix.apply(pdfacts.Point(0.0, 0.0)), pdfacts.Point)
    assert_type(matrix.apply_rect(pdfacts.Rect(0.0, 0.0, 1.0, 1.0)), pdfacts.Rect)


def errors(data: bytes) -> None:
    try:
        pdfacts.open(data)
    except pdfacts.DamagedFileError as error:
        assert_type(error.detail, str)
    except pdfacts.PasswordRequiredError as error:
        assert_type(error.password_was_given, bool)
    except pdfacts.LimitExceededError as error:
        assert_type(error.limit, str)
        assert_type(error.allowed, int | float)
        assert_type(error.found, int | float)
    except pdfacts.LimitUncheckedError as error:
        assert_type(error.limit, str)
        assert_type(error.allowed, int | float)
        assert_type(error.reason, Unknown)
    except pdfacts.EngineError as error:
        assert_type(error.engine, str)
        assert_type(error.detail, str)
    try:
        pdfacts.recover(data)
    except pdfacts.RecoveryFailedError as error:
        assert_type(error.detail, str)
    try:
        pdfacts.decrypt(data)
    except pdfacts.DecryptionFailedError as error:
        assert_type(error.detail, str)
    try:
        pdfacts.require(pdfacts.Capability.RENDERING)
    except pdfacts.UnsupportedError as error:
        assert_type(error.capability, pdfacts.Capability)


def unknown() -> None:
    # A reason is given as a member or as its value (#272).
    by_value = Unknown(reason="unreadable", detail="why")
    assert_type(by_value, Unknown)
    assert_type(by_value.reason, pdfacts.UnknownReason)
    assert_type(Unknown(pdfacts.UnknownReason.NOT_READ).detail, str)


def forms(document: pdfacts.Document, data: bytes, ref: pdfacts.FieldRef) -> None:
    fields = pdfacts.fields(document)
    if not isinstance(fields, Unknown):
        for field in fields:
            assert_type(field.kid_count, int | None | Unknown)
    widgets = pdfacts.widgets(document, 0)
    if not isinstance(widgets, Unknown):
        for widget in widgets:
            assert_type(widget.kid_index, int | None | Unknown)
            assert_type(widget.covered_by, tuple[int, ...] | Unknown)
            if not isinstance(widget.field, Unknown):
                assert_type(widget.field.kid_count, int | None | Unknown)
    fill = pdfacts.Fill(ref, "W", max_auto_size=Fraction(17, 2))
    assert_type(fill, pdfacts.Fill)
    pdfacts.Fill(ref, "W", max_auto_size=8)
    pdfacts.Fill(ref, "W", max_auto_size=8.12)
    assert_type(fill.max_auto_size, float | None)
    assert_type(pdfacts.EditSession(data).add(fill), pdfacts.EditSession)
    for operation in (
        pdfacts.FlattenForms(),
        pdfacts.FlattenForms(mode="strict"),
        pdfacts.FlattenForms(mode="compatible"),
        pdfacts.FlattenForms(mode="static"),
    ):
        assert_type(operation, pdfacts.FlattenForms)
        assert_type(operation.mode, str)
        result = pdfacts.EditSession(data).add(operation).apply()
        assert_type(result, pdfacts.Edited)
        assert_type(result.generated_appearances, tuple[pdfacts.AnnotationRef, ...])
        assert_type(result.removed_actions, tuple[pdfacts.RemovedAction, ...])
        assert_type(result.static_loss, pdfacts.StaticLoss | None)
        if result.static_loss is not None:
            assert_type(result.static_loss.field_actions, tuple[pdfacts.RemovedFieldAction, ...])
