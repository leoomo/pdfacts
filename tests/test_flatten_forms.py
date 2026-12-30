"""Whole-form flattening of byte-built synthetic PDFs (#362)."""

import io
import re
from dataclasses import replace
from itertools import permutations

import pikepdf as q
import pypdfium2 as renderer
import pytest

import pdfacts as p
from pdfacts.core import runtime
from synthetic.builder import build, stream
from synthetic.encryption import encrypt
from test_fill_choices import MULTI, REF, A, C, _form
from test_fill_radio import EAST, GROUP
from test_fill_text import CHECK, TEXT

ART = b"0 0 1 rg 10 20 20 10 re f"
BOX = b"/Type /XObject /Subtype /Form /BBox [10 20 30 30] /Matrix [0 1 -1 0 30 -10]"
FIRST = b"q 0.8 g 0 0 120 90 re f Q /PdfactsW0 Do"
LAST = b"2 0 0 2 80 70 cm 0 0 3 3 re W n 0 g"
LABEL = b"0 1 0 rg 0 0 8 8 re f"


def _objects():
    """The matrix gives [0,0,10,20]. Fitting to [20,10,60,70] scales by 4 and 3."""
    return {
        1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [10 0 R] >> >>",
        2: b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 "
        b"/MediaBox [0 0 120 90] /Resources 5 0 R >>",
        3: b"<< /Type /Page /Parent 2 0 R /Annots [13 0 R 11 0 R 14 0 R] "
        b"/Contents [6 0 R 7 0 R] >>",
        4: b"<< /Type /Page /Parent 2 0 R /Annots [12 0 R] /Rotate 90 "
        b"/CropBox [5 5 110 85] /Contents 6 0 R >>",
        5: b"<< /XObject << /PdfactsW0 8 0 R /Inner 8 0 R >> >>",
        6: stream(FIRST),
        7: stream(LAST),
        8: stream(LABEL, b"/Subtype /Form /BBox [0 0 8 8] /Resources << >>"),
        10: b"<< /FT /Tx /T (colour) /Kids [12 0 R 11 0 R] >>",
        11: b"<< /Subtype /Widget /F 4 /Parent 10 0 R "
        b"/P 3 0 R /Rect [20 10 60 70] /AP << /N 15 0 R >> >>",
        12: b"<< /Subtype /Widget /F 68 /Parent 10 0 R "
        b"/P 4 0 R /Rect [50 20 70 60] /AP << /N 15 0 R >> >>",
        13: b"<< /Subtype /Link /Rect [80 10 110 25] /Contents (First) /P 3 0 R /Border [0 0 0] >>",
        14: b"<< /Subtype /Link /Rect [80 40 110 55] /Contents (Second) /Border [0 0 0] >>",
        15: stream(b"/Inner Do", BOX + b" /Resources << /XObject << /Inner 16 0 R >> >>"),
        16: stream(ART, b"/Subtype /Form /BBox [10 20 30 30] /Resources << >>"),
    }


def _flat(data, **kw):
    return p.EditSession(data).add(p.FlattenForms()).apply(**kw).data


def _pixel(bitmap, x, y):
    i = (bitmap.height - y - 1) * bitmap.row_length + 3 * x
    return tuple(bitmap.data[i : i + 3])


def _shown(data, index=0):
    runtime.start()
    with runtime.engine(), renderer.PdfDocument(data) as doc:
        doc.init_forms()
        page = doc[index]
        try:
            bmp = page.render(scale=1, may_draw_forms=True, draw_annots=True)
            try:
                return bmp.to_pil().convert("RGB")
            finally:
                bmp.close()
        finally:
            page.close()


def test_standalone_immutable_and_deterministic():
    data = build(_objects(), 1)
    operation = p.FlattenForms()
    assert operation == p.FlattenForms()
    with pytest.raises((AttributeError, TypeError)):
        operation.value = 1
    edit = p.EditSession(data).add(operation)
    answer = edit.apply()
    assert answer.page_count == 2 and answer.warnings == ()
    assert answer == edit.apply() == edit.add(p.FlattenForms()).apply()
    assert data == build(_objects(), 1)
    with p.open(data) as doc:
        assert len(p.fields(doc)) == 1 and len(p.widgets(doc, 0)) == 1
    for other in (p.Fill(TEXT, "test"), p.Decrypt(), p.Rewrite()):
        for one, two in ((operation, other), (other, operation)):
            with pytest.raises(p.FlattenFailedError):
                p.EditSession(data).add(one).add(two).apply()


def test_flattening_conflict_takes_precedence_over_a_fill_conflict():
    data = build(_objects(), 1)
    for other in (p.Rewrite(), p.Decrypt()):
        for operations in permutations((p.Fill(TEXT, "test"), other, p.FlattenForms())):
            session = p.EditSession(data)
            for operation in operations:
                session.add(operation)
            with pytest.raises(p.FlattenFailedError, match="requires its own session"):
                session.apply()


def test_transformed_appearance_shared_resources_page_graphics_and_annotations():
    data = build(_objects(), 1)
    result = _flat(data)
    assert _shown(data).getpixel((35, 60)) == (0, 0, 255)
    with p.open(result) as doc:
        assert p.fields(doc) == ()
        assert p.widgets(doc, 0) == p.widgets(doc, 1) == ()
        assert [a.contents for a in p.annotations(doc, 0)] == ["First", "Second"]
        assert [a.ref.annotation_index for a in p.annotations(doc, 0)] == [0, 1]
        assert p.annotations(doc, 0)[0].written_page.object_number == doc.pages[0].ref.object_number
        assert p.appearances(doc, 0, 1024) == ()
        first = doc.pages[0].render(pixel_format="rgb")
        assert _pixel(first, 35, 30) == (0, 0, 255)
        assert _pixel(first, 3, 3) == (0, 255, 0)
        assert _pixel(first, 80, 40) == (204, 204, 204)
        second = doc.pages[1].render(pixel_format="rgb")
        assert (second.width, second.height) == (80, 105)
        assert _pixel(second, 35, 50) == (0, 0, 255)
        assert not doc.warnings
    with q.open(io.BytesIO(result), inherit_page_attributes=False) as doc:
        assert "/AcroForm" not in doc.Root
        a, b = [page.obj for page in doc.pages]
        assert [str(o.Contents) for o in a.Annots] == ["First", "Second"]
        assert "/Annots" not in b
        assert [s.read_bytes() for s in a.Contents][1:-1] == [FIRST, LAST]
        assert [s.read_bytes() for s in b.Contents][1:-1] == [FIRST]
        assert a.Contents[0].read_bytes() == b"q\n"
        for page, cm in [(a, b"4 0 0 3 20 10 cm"), (b, b"2 0 0 2 50 20 cm")]:
            commands = page.Contents[-1].read_bytes()
            assert b"Q" in commands and cm in commands and b"/PdfactsW1 Do" in commands
            x = page.Resources.XObject
            assert x.PdfactsW0.read_bytes() == LABEL
            assert x.PdfactsW1.Resources.XObject.Inner.read_bytes() == ART
            assert list(x.PdfactsW1.Matrix) == [0, 1, -1, 0, 30, -10]
        assert set(doc.Root.Pages.Resources.XObject.keys()) == {"/PdfactsW0", "/Inner"}


def filled_form(flags=MULTI, *, split=False):
    objects = _form(flags, split=split)
    objects[30] = objects[30].replace(b"/Subtype /Widget", b"/Subtype /Widget /F 4")
    session = p.EditSession(build(objects, 1))
    for op in [
        p.Fill(REF, (A, C) if flags == MULTI else (C,)),
        p.Fill(CHECK, True),
        p.Fill(GROUP, EAST),
        p.Fill(TEXT, "Ready"),
    ]:
        session.add(op)
    return session.apply().data


def test_mixed_filled_document_and_cross_page_radio():
    interactive = filled_form()
    flat = _flat(interactive)
    with p.open(flat) as doc:
        assert not p.fields(doc)
        for i in range(2):
            assert p.widgets(doc, i) == ()
            bitmap = doc.pages[i].render(pixel_format="rgb")
            if i == 0:
                assert _pixel(bitmap, 180, 20) == (0, 0, 0)
                assert _pixel(bitmap, 20, 60) == (255, 255, 255)
                r, g, b = _pixel(bitmap, 130, 153)
                assert b - r > 60
                assert _pixel(bitmap, 130, 138) == (255, 255, 255)
                assert _pixel(bitmap, 130, 123)[2] > 140
            else:
                assert _pixel(bitmap, 60, 60) == (0, 0, 0)
    with q.open(io.BytesIO(flat)) as doc:
        page = doc.pages[0]
        assert len(page.Resources.XObject) == 4
        assert b"<5265616479> Tj" in page.Resources.XObject.PdfactsW0.read_bytes()
        assert page.Resources.XObject.PdfactsW3.read_bytes().count(b"Tj") == 3
        assert page.Contents[-1].read_bytes().split(b" Do")[0].endswith(b"/PdfactsW0")
    with p.open(interactive) as doc:
        assert len(p.fields(doc)) == 4


@pytest.mark.parametrize("flag", [0, 1, 2, 5, 6, 12, 20, 36, 132, 260, 516, 1028])
def test_unprintable_hidden_or_unsupported_visibility(flag):
    objects = _objects()
    objects[11] = objects[11].replace(b"/F 4", b"/F %d" % flag)
    with pytest.raises(p.FlattenFailedError):
        _flat(build(objects, 1))


@pytest.mark.parametrize(
    "n,before,after",
    [
        (1, b"/Fields", b"/NeedAppearances true /Fields"),
        (1, b"/Fields", b"/XFA [] /Fields"),
        (1, b"/Fields", b"/SigFlags 1 /Fields"),
        (1, b"/AcroForm", b"/Perms << >> /AcroForm"),
        (1, b"/AcroForm", b"/OCProperties << >> /AcroForm"),
        (1, b"/AcroForm", b"/StructTreeRoot << >> /AcroForm"),
        (1, b"/AcroForm", b"/OpenAction << /S /Hide /T (colour) >> /AcroForm"),
        (1, b"/Fields", b"/CO [] /Fields"),
        (1, b"/Fields [10 0 R]", b"/Fields []"),
        (1, b"/Fields [10 0 R]", b"/Fields [10 0 R << /T (orphan) /FT /Tx >>]"),
        (11, b"/AP", b"/OC 5 0 R /AP"),
        (11, b"/AP", b"/MK << /R 90 >> /AP"),
        (11, b"/AP", b"/Other"),
        (11, b"/N 15 0 R", b"/N << /Off 15 0 R >>"),
        (11, b"/Parent 10", b"/Parent 12"),
        (11, b"/P 3", b"/P 4"),
        (11, b"20 10 60 70", b"20 10 20 70"),
        (10, b"/FT /Tx", b"/FT /Tx /Ff 8192"),
        (10, b"/FT /Tx", b"/FT /Sig"),
        (10, b"12 0 R 11 0 R", b"11 0 R"),
        (3, b"11 0 R", b"11 0 R 11 0 R"),
        (3, b"/Contents", b"/Resources null /Contents"),
        (3, b"/Contents", b"/Group << /S /Transparency >> /Contents"),
        (3, b"/Contents", b"/AA << >> /Contents"),
        (5, b"/XObject", b"/ColorSpace << /DefaultRGB /DeviceRGB >> /XObject"),
        (4, b"12 0 R", b""),
        (13, b"80 10 110 25", b"25 20 38 29"),
        (15, b"0 1 -1 0", b"0 1 0 1"),
        (15, b"10 20 30 30", b"10 20 10 30"),
        (15, b"/Subtype /Form", b"/Subtype /Image"),
        (15, b"/Resources", b"/Other"),
        (15, b"/Inner 16", b"/Absent 16"),
        (15, b"/Inner 16", b"/Inner 15"),
        (16, b"/Resources", b"/Matrix [1 0 0] /Resources"),
        (16, b"/Resources", b"/OC 8 0 R /Resources"),
    ],
)
def test_refuse_unsupported_or_ambiguous_documents(n, before, after):
    objects = _objects()
    assert before in objects[n]
    objects[n] = objects[n].replace(before, after)
    with pytest.raises(p.FlattenFailedError):
        _flat(build(objects, 1))


@pytest.mark.parametrize(
    "content",
    [
        b"q",
        b"Q",
        b"BT",
        b"/Tx BMC",
        b"/PdfactsW1 Do",
        b"(broken",
        b"BI",
        b"q Q Q q",
        b"1 0 cm",
        b"/OC /hidden BDC EMC",
        b"/Other << /Type /OCG >> BDC EMC",
        b"/Other /Missing BDC EMC",
        b"BI /W 1 /H 1 /CS /G /BPC 8 ID X EI",
        b"Bogus",
        b"/PdfactsW1\x80Do MP",
        b"/PdfactsW1\xffDo MP",
        b"BT (lost font) Tj ET",
        b"/PdfactsW0 4 Do",
    ],
)
def test_cannot_inherit_or_damage_graphics_state(content):
    objects = _objects()
    objects[7] = stream(content)
    with pytest.raises(p.FlattenFailedError):
        _flat(build(objects, 1))


def test_encrypted_and_limits():
    data = build(_objects(), 1)
    with pytest.raises(p.FlattenFailedError, match="encrypted"):
        p.EditSession(encrypt(data, user="reader", owner="owner"), password="owner").add(
            p.FlattenForms()
        ).apply()
    for name in (
        "max_pages",
        "max_bytes",
        "max_objects",
        "max_items_per_page",
        "max_content_bytes_per_page",
        "max_forms_per_page",
    ):
        with pytest.raises(p.LimitExceededError) as err:
            _flat(data, limits=p.Limits(**{name: 1}))
        assert err.value.limit == name


def test_comments_across_content_streams_do_not_hide_an_unbalanced_save():
    objects = _objects()
    objects[6] = stream(b"q % still inside the comment")
    objects[7] = stream(b"Q")
    with pytest.raises(p.FlattenFailedError):
        _flat(build(objects, 1))


def test_unrelated_annotation_must_not_gain_a_new_resource_binding():
    objects = _objects()
    objects[13] = objects[13].replace(b"/Border", b"/AP << /N 17 0 R >> /Border")
    objects[17] = stream(b"/PdfactsW1 Do", BOX)
    with pytest.raises(p.FlattenFailedError):
        _flat(build(objects, 1))
    own = b" /Resources << /XObject << /PdfactsW1 8 0 R >> >>"
    objects[17] = stream(b"/PdfactsW1 Do", BOX + own)
    with q.open(io.BytesIO(_flat(build(objects, 1)))) as doc:
        page = doc.pages[0]
        assert page.Resources.XObject.PdfactsW1.read_bytes() == b"/Inner Do"
        art = page.Annots[0].AP.N
        assert art.read_bytes() == b"/PdfactsW1 Do"
        assert art.Resources.XObject.PdfactsW1.read_bytes() == LABEL


def test_warning_or_signature_outside_the_form_fails_the_whole_copy():
    objects = _objects()
    objects[1] = objects[1].replace(b"/Pages", b"/Other [<< /ByteRange [0 5] >>] /Pages")
    with pytest.raises(p.FlattenFailedError, match="signature"):
        _flat(build(objects, 1))
    objects = _objects()
    objects[2] = objects[2].replace(b"/MediaBox [0 0 120 90]", b"")
    with pytest.raises(p.FlattenFailedError, match="warning"):
        _flat(build(objects, 1))


def test_shared_form_does_not_bypass_depth_bound():
    objects = _objects()
    objects[15] = stream(
        b"/Inner Do /Chain Do",
        BOX + b" /Resources << /XObject << /Inner 16 0 R /Chain 20 0 R >> >>",
    )
    objects[17] = objects[16]
    objects[16] = stream(b"/End Do", BOX + b" /Resources << /XObject << /End 17 0 R >> >>")
    for i in range(20, 34):
        target = 16 if i == 33 else i + 1
        objects[i] = stream(
            b"/Next Do", BOX + b" /Resources << /XObject << /Next %d 0 R >> >>" % target
        )
    with pytest.raises(p.FlattenFailedError, match="nesting"):
        _flat(build(objects, 1))


def test_page_without_widgets_keeps_inherited_bindings_and_single_stream():
    objects = _objects()
    objects[10] = objects[10].replace(b"12 0 R ", b"")
    del objects[12]
    objects[4] = objects[4].replace(b"12 0 R", b"")
    objects[3] = objects[3].replace(b"/Contents [6 0 R 7 0 R]", b"")
    result = _flat(build(objects, 1))
    with q.open(io.BytesIO(result), inherit_page_attributes=False) as doc:
        a, b = [page.obj for page in doc.pages]
        assert len(a.Contents) == 2 and a.Resources.XObject.PdfactsW1.read_bytes() == b"/Inner Do"
        assert b.Contents.read_bytes() == FIRST
        assert "/Resources" not in b and "/PdfactsW1" not in b.Parent.Resources.XObject


@pytest.mark.parametrize("prop", [b"<< /Lang (en) >>", b"/Info"])
def test_plain_marked_content_is_preserved(prop):
    objects = _objects()
    objects[5] = objects[5].replace(
        b"/XObject", b"/Properties << /Info << /Lang (en) >> >> /XObject"
    )
    data = b"q /Span " + prop + b" BDC 1 g Q EMC"
    objects[7] = stream(data)
    with q.open(io.BytesIO(_flat(build(objects, 1)))) as doc:
        assert doc.pages[0].Contents[2].read_bytes() == data


@pytest.mark.parametrize("bad", [b"/AS /X", b"/AS /Unknown", b"", b"/AS (Off)"])
def test_unselected_or_ambiguous_button_state(bad):
    from test_fill_text import _objects as text_objects

    objects = text_objects()
    objects[30] = objects[30].replace(b"/AS /Off", b"/F 4 " + bad)
    with pytest.raises(p.FlattenFailedError):
        _flat(build(objects, 1))


@pytest.mark.parametrize(
    "before,after",
    [
        (b"4 0 0 3 20 10 cm", b"4 0 0 3 21 10 cm"),
        (b"/PdfactsW1 Do", b"/PdfactsW0 Do"),
        (b"/Matrix [ 0 1 -1", b"/Matrix [ 0 1 -2"),
        (b"0.8 g", b"0.7 g"),
        (b"0 1 0 rg", b"1 0 0 rg"),
        (b"0 0 1 rg", b"1 0 0 rg"),
        (b"(First)", b"(Other)"),
        (b"/Rotate 90", b"/Rotate 00"),
        (b"/Subtype /Link", b"/Subtype /Text"),
    ],
)
def test_saved_page_must_match_the_plan(monkeypatch, before, after):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_flattened

    def corrupt(*args):
        out = original(*args)
        assert before in out.data and len(before) == len(after)
        return replace(out, data=out.data.replace(before, after, 1))

    monkeypatch.setattr(QpdfDocument, "write_flattened", corrupt)
    with pytest.raises(p.FlattenFailedError, match="differ from plan|changed geometry"):
        _flat(build(_objects(), 1))


@pytest.mark.parametrize("unchanged", [True, False])
def test_failure_to_reopen_or_retained_form(monkeypatch, unchanged):
    from pdfacts.backends.qpdf import QpdfDocument

    data = build(_objects(), 1)
    original = QpdfDocument.write_flattened

    def corrupt(*args):
        return replace(original(*args), data=data if unchanged else b"%PDF-")

    monkeypatch.setattr(QpdfDocument, "write_flattened", corrupt)
    with pytest.raises(p.FlattenFailedError, match="retained form|did not reopen"):
        _flat(data)


def test_output_warning_alone_fails_verification(monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_flattened

    def corrupt(*args):
        out = original(*args)
        data = re.sub(rb"/Size \d\d\b", b"/Size 99", out.data)
        assert data != out.data
        return replace(out, data=data)

    monkeypatch.setattr(QpdfDocument, "write_flattened", corrupt)
    with pytest.raises(p.FlattenFailedError, match="warn"):
        _flat(build(_objects(), 1))


@pytest.mark.parametrize("stage", ["write_flattened", "verify_flattened"])
def test_shared_deadline(stage, clock, monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    now = [0.0]
    clock(lambda: now[0])
    original = getattr(QpdfDocument, stage)

    def slow(*args):
        result = original(*args)
        now[0] = 4.0
        return result

    monkeypatch.setattr(QpdfDocument, stage, slow)
    with pytest.raises(p.LimitExceededError) as err:
        _flat(build(_objects(), 1), limits=p.Limits(deadline_seconds=3))
    assert err.value.limit == "deadline_seconds"


def test_byte_limit_holds_the_input_and_content_limit_applies_to_both_reads():
    data = build(_objects(), 1)
    assert len(_flat(data, limits=p.Limits(max_bytes=len(data)))) > len(data)
    limits = p.Limits(max_content_bytes_per_page=140)
    with p.open(data, limits=limits) as doc:
        assert len(p.widgets(doc, 0)) == 1
    with pytest.raises(p.LimitExceededError) as err:
        _flat(data, limits=limits)
    assert err.value.limit == "max_content_bytes_per_page"
