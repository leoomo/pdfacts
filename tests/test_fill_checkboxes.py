"""Checkbox filling on synthetic files built from the bytes of each state (#348)."""

from __future__ import annotations

import io
import zlib
from dataclasses import FrozenInstanceError

import pikepdf
import pypdfium2
import pytest

import pdfacts as p
from pdfacts.core import runtime
from synthetic.builder import build, stream
from synthetic.encryption import encrypt

# The on appearance paints a black square over the middle of the white Off one.
BOX = b"/Type /XObject /Subtype /Form /BBox [0 0 20 20] /Resources << >>"
WHITE = b"1 g 0 0 20 20 re f"
MARK = WHITE + b" 0 g 3 3 14 14 re f"
ON = b"X#20#23#2F#E4"
RAW = b"X #/\xe4"


def _objects(*, split=False, on=ON, flags=0):
    """Two pages. The box is object 20. The other field holds the text 'Kept'."""
    widget = (
        b"/Type /Annot /Subtype /Widget /F 4 /Rect [10 10 30 30] /AS /Off"
        b" /AP << /N << /Off 40 0 R /" + on + b" 41 0 R >> >>"
    )
    field = b"/FT /Btn /Ff %d /T (accept) /V /Off /DV /" % flags + on
    page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 80 40] /Resources << >> /Annots [%s] >>"
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [20 0 R 30 0 R] >> >>",
        2: b"<< /Type /Pages /Count 2 /Kids [3 0 R 4 0 R] >>",
        3: page % b"20 0 R 30 0 R",
        4: page % b"",
        20: b"<< " + field + b" " + widget + b" >>",
        30: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (note) /V (Kept) /Rect [40 10 70 30] >>",
        40: stream(WHITE, BOX),
        41: stream(MARK, BOX),
    }
    if split:
        objects[1] = objects[1].replace(b"[20", b"[19")
        objects[19] = b"<< " + field + b" /Kids [20 0 R] >>"
        objects[20] = b"<< /Parent 19 0 R /T (both) /Kids [21 0 R 22 0 R] >>"
        objects[21] = objects[22] = b"<< /Parent 20 0 R " + widget + b" >>"
        objects[3] = page % b"21 0 R 30 0 R"
        objects[4] = page % b"22 0 R"
    return objects


def _ref(number=20, generation=0):
    return p.FieldRef(object_number=number, generation=generation, path=None)


def _fill(data, checked=True, *, ref=None, limits=None, password=None):
    operation = p.Fill(_ref() if ref is None else ref, checked)
    return p.EditSession(data, password=password).add(operation).apply(limits=limits)


def _visible(data):
    """Ask PDFium to draw the widgets. Page.render() deliberately omits them."""
    runtime.start()
    with runtime.engine(), pypdfium2.PdfDocument(data) as document:
        document.init_forms()
        page = document[0]
        try:
            bitmap = page.render(may_draw_forms=True, draw_annots=True, grayscale=True)
            try:
                return bitmap.buffer[20 * bitmap.stride + 20]
            finally:
                bitmap.close()
        finally:
            page.close()


def _check(result, raw, split):
    assert isinstance(result, p.Edited)
    assert result.warnings == () and result.page_count == 2
    with p.open(result.data) as document:
        box, other = p.fields(document)
        assert box.name == ("accept.both" if split else "accept")
        assert box.type is p.FieldType.CHECKBOX
        assert box.value.raw == raw
        assert box.default_value.raw == RAW
        assert other.value == "Kept"
        for index in range(2 if split else 1):
            widget = p.widgets(document, index)[0]
            assert widget.field == box
            assert widget.state.raw == raw
            states = {a.state.raw: a for a in p.appearances(document, index, 1000)}
            assert states[RAW].data == MARK and states[b"Off"].data == WHITE
            assert widget.appearance.ref == states[raw].ref
        assert document.warnings == ()
        return box.ref


@pytest.mark.parametrize("split", [False, True])
def test_check_and_uncheck_with_new_references(split):
    source = build(_objects(split=split), 1)
    with p.open(source) as document:
        original = p.fields(document)[0]
        assert original.ref == _ref()
        checked = _fill(source, ref=original.ref)
        assert original.value.raw == p.fields(document)[0].value.raw == b"Off"
    new_ref = _check(checked, RAW, split)
    assert new_ref != _ref()
    unchecked = _fill(checked.data, False, ref=new_ref)
    _check(unchecked, b"Off", split)


@pytest.mark.parametrize("on", [b"Mark", ON])
def test_a_renderer_with_widgets_enabled_draws_the_selected_stream(on):
    source = build(_objects(on=on), 1)
    assert _visible(source) == 255
    checked = _fill(source)
    assert _visible(checked.data) == 0
    with p.open(checked.data) as document:
        ref = p.fields(document)[0].ref
        assert document.pages[0].render().data[20 * 80 + 20] == 255
    assert _visible(_fill(checked.data, False, ref=ref).data) == 255


@pytest.mark.parametrize(
    "syntax, raw", [(b"1", b"1"), (b"H#C3#A4kchen", "Häkchen".encode()), (b"a#28b#29", b"a(b)")]
)
def test_exact_name(syntax, raw):
    edited = _fill(build(_objects(on=syntax), 1))
    with p.open(edited.data) as d:
        assert p.fields(d)[0].value.raw == p.widgets(d, 0)[0].state.raw == raw


def test_fill_is_a_strict_immutable_operation():
    op = p.Fill(field_ref=_ref(), value=True)
    assert op == p.Fill(_ref(), True)
    with pytest.raises(FrozenInstanceError):
        op.value = False
    for value in (1, 0, "yes", None):
        with pytest.raises(TypeError):
            p.Fill(_ref(), value)
    with pytest.raises(TypeError):
        p.Fill(20, False)


def test_preserve_stored_appearance_data():
    objects = _objects(on=b"Mark")
    compressed = zlib.compress(MARK, level=1)
    objects[41] = stream(compressed, BOX + b" /Filter /FlateDecode")
    result = _fill(build(objects, 1))
    with pikepdf.open(io.BytesIO(result.data)) as document:
        normal = document.Root.AcroForm.Fields[0].AP.N
        assert normal.Off.read_raw_bytes() == WHITE
        assert normal.Mark.Filter == pikepdf.Name.FlateDecode
        assert normal.Mark.read_raw_bytes() == compressed


def test_order_independence_and_conflict():
    objects = _objects()
    objects[30] = objects[20].replace(b"accept", b"extra")
    data = build(objects, 1)
    a, b = p.Fill(_ref(), True), p.Fill(_ref(30), False)
    first = p.EditSession(data).add(a).add(b)
    result = first.apply()
    assert result == first.apply() == p.EditSession(data).add(b).add(a).add(a).apply()
    with p.open(result.data) as d:
        assert [f.value.raw for f in p.fields(d)] == [RAW, b"Off"]
    for ops in ((a, p.Fill(_ref(), False)), (p.Fill(_ref(), False), a)):
        with pytest.raises(p.FillFailedError, match="conflicting"):
            p.EditSession(data).add(ops[0]).add(ops[1]).apply()


@pytest.mark.parametrize("op", [p.Rewrite(), p.Decrypt()])
def test_combinations_explicitly_refused(op):
    fill = p.Fill(_ref(), True)
    for first, last in ((fill, op), (op, fill)):
        with pytest.raises(p.FillFailedError, match="combined"):
            p.EditSession(build(_objects(), 1)).add(first).add(last).apply()


@pytest.mark.parametrize("flags", [1, 1 << 15, 1 << 16])
def test_inherited_read_only_radio_and_pushbutton(flags):
    with pytest.raises(p.FillFailedError, match="read-only|checkbox"):
        _fill(build(_objects(split=True, flags=flags), 1))


@pytest.mark.parametrize(
    "ref",
    [_ref(20, 1), _ref(21), _ref(30), p.FieldRef(object_number=None, generation=None, path=(0,))],
)
def test_not_an_addressable_checkbox(ref):
    with pytest.raises(p.FillFailedError):
        _fill(build(_objects(), 1), ref=ref)


@pytest.mark.parametrize("entry", [b"/XFA []", b"/SigFlags 1", b"/NeedAppearances true"])
def test_unsupported_form(entry):
    objects = _objects()
    objects[1] = objects[1].replace(b"/Fields", entry + b" /Fields")
    with pytest.raises(p.FillFailedError, match="XFA|signature|NeedAppearances"):
        _fill(build(objects, 1))


@pytest.mark.parametrize(
    "entry", [b"/Perms << >>", b"/Other << /Type /Sig >>", b"/Other << /ByteRange [0 1 4 5] >>"]
)
def test_signature_indicators_outside_the_form(entry):
    objects = _objects()
    objects[1] = objects[1].replace(b"/Pages", entry + b" /Pages")
    with pytest.raises(p.FillFailedError, match="signature"):
        _fill(build(objects, 1))


def test_encrypted_even_with_password():
    encrypted = encrypt(build(_objects(), 1), user="user", owner="owner")
    with pytest.raises(p.PasswordRequiredError):
        _fill(encrypted)
    with pytest.raises(p.FillFailedError, match="encrypted"):
        _fill(encrypted, password="owner")


@pytest.mark.parametrize(
    "obj, before, after",
    [
        (22, b"/AP", b"/Missing"),
        (22, b"/Off 40 0 R", b"/Off (not a stream)"),
        (21, b"/Off 40 0 R", b"/Extra 40 0 R /Off 40 0 R"),
        (21, ON, b"Other"),
        (21, b"/Off 40 0 R", b"/Off 41 0 R"),
        (4, b"22 0 R", b""),
        (4, b"22 0 R", b"22 0 R 22 0 R"),
        (22, b"/AS /Off", b"/AS /Missing"),
        (22, b"/AS /Off", b"/AS /Off /V /Off"),
        (22, b"/Parent 20", b"/Parent 30"),
        (21, b"/F 4", b"/F 64"),
        (41, b"/Subtype /Form", b"/Subtype /Image"),
        (41, b"/Resources", b"/Matrix [1 0 0 0 0 0] /Resources"),
    ],
)
def test_incomplete_or_ambiguous_widget_set(obj, before, after):
    objects = _objects(split=True)
    assert before in objects[obj]
    objects[obj] = objects[obj].replace(before, after)
    with pytest.raises(p.FillFailedError):
        _fill(build(objects, 1))


def test_limits_hold_the_input_and_both_pages():
    data = build(_objects(split=True), 1)
    for name in ("max_pages", "max_items_per_page", "max_objects", "max_bytes"):
        with pytest.raises(p.LimitExceededError) as raised:
            _fill(data, limits=p.Limits(**{name: 1}))
        assert raised.value.limit == name
    _fill(data, limits=p.Limits(max_bytes=len(data)))


def test_split_field_gets_its_own_value_without_touching_inherited_entries():
    result = _fill(build(_objects(split=True), 1))
    with pikepdf.open(io.BytesIO(result.data)) as document:
        top = document.Root.AcroForm.Fields[0]
        field = top.Kids[0]
        assert bytes(top.V) == b"/Off"
        assert bytes(top.DV) == bytes(field.V) == b"/" + RAW
        assert "/DV" not in field
        for widget in field.Kids:
            assert bytes(widget.AS) == b"/" + RAW
            assert "/V" not in widget


def test_two_different_fields_with_one_name_are_ambiguous():
    objects = _objects()
    objects[30] = objects[30].replace(b"(note)", b"(accept)")
    with pytest.raises(p.FillFailedError, match="ambiguous"):
        _fill(build(objects, 1))


def test_absent_values_can_be_set():
    objects = _objects()
    objects[20] = objects[20].replace(b"/V /Off", b"").replace(b"/AS /Off", b"")
    _check(_fill(build(objects, 1)), RAW, False)


def test_mixed_widget_states_without_a_field_value_are_ambiguous():
    objects = _objects(split=True, on=b"Mark")
    objects[19] = objects[19].replace(b"/V /Off", b"")
    objects[22] = objects[22].replace(b"/AS /Off", b"/AS /Mark")
    with pytest.raises(p.FillFailedError, match="ambiguous"):
        _fill(build(objects, 1), False)


def test_the_existing_identity_check_still_applies():
    objects = _objects()
    objects[3] += b" %" + b"-" * 300
    with pytest.raises(p.FillFailedError, match="identity"):
        _fill(build(objects, 1))


def test_the_appearance_byte_limit_cannot_be_bypassed_by_compression():
    objects = _objects()
    objects[41] = stream(
        zlib.compress(b" " * (8 * 1024 * 1024 + 1)), BOX + b" /Filter /FlateDecode"
    )
    with pytest.raises(p.FillFailedError, match="appearance"):
        _fill(build(objects, 1))


def test_an_extra_signature_field_is_refused_even_when_empty():
    objects = _objects()
    objects[30] = objects[30].replace(b"/FT /Tx", b"/FT /Sig").replace(b"/V (Kept)", b"")
    with pytest.raises(p.FillFailedError, match="signature"):
        _fill(build(objects, 1))


def test_no_partial_write_with_a_bad_second_request(monkeypatch):
    objects = _objects()
    data = build(objects, 1)
    first, last = p.Fill(_ref(), True), p.Fill(_ref(30), False)

    def unexpected(*args):
        pytest.fail("the writer ran before the requests were checked")

    with monkeypatch.context() as patch:
        patch.setattr("pdfacts.backends.qpdf.QpdfDocument.write_checkboxes", unexpected)
        for a, b in ((first, last), (last, first)):
            with pytest.raises(p.FillFailedError, match="checkbox"):
                p.EditSession(data).add(a).add(b).apply()
    _check(_fill(data), RAW, False)


@pytest.mark.parametrize(
    "obj, before, after",
    [
        (20, b"/V /Mark", b"/V /Off"),
        (22, b"/AS /Mark", b"/AS /Off"),
        (22, b"/AS /Mark", b""),
        (19, b"/DV /Mark", b"/DV /Off"),
        (30, b"(Kept)", b"(Lost)"),
        (22, b"[10 10 30 30]", b"[11 10 30 30]"),
        (41, b"3 3 14 14", b"3 3 12 12"),
        (40, b"1 g", b"0 g"),
        (21, b"/Off 40 0 R /Mark 41 0 R", b"/Off 41 0 R /Mark 40 0 R"),
        (1, b"/Fields", b"/NeedAppearances true /Fields"),
        (3, b"/Resources << >>", b""),
    ],
)
def test_wrong_written_result_is_never_returned(obj, before, after, monkeypatch):
    # A complete, independently constructed result with one fault.
    objects = _objects(split=True, on=b"Mark")
    data = build(objects, 1)
    objects[20] = objects[20].replace(b"/T", b"/V /Mark /T")
    for w in (21, 22):
        objects[w] = objects[w].replace(b"/AS /Off", b"/AS /Mark")
    assert before in objects[obj]
    objects[obj] = objects[obj].replace(before, after)
    wrong = build(objects, 1)
    monkeypatch.setattr("pdfacts.backends.qpdf.QpdfDocument.write_checkboxes", lambda *_: wrong)
    with pytest.raises(p.FillFailedError):
        _fill(data)


def test_input_warnings_cannot_be_lost_by_rewriting():
    objects = _objects()
    objects[3] = objects[3].replace(b"/Resources << >>", b"")
    with pytest.raises(p.FillFailedError, match="warning"):
        _fill(build(objects, 1))


def test_written_file_must_open(monkeypatch):
    monkeypatch.setattr("pdfacts.backends.qpdf.QpdfDocument.write_checkboxes", lambda *_: b"%PDF-")
    with pytest.raises(p.FillFailedError, match="does not open"):
        _fill(build(_objects(), 1))


@pytest.mark.parametrize("stage", ["write_checkboxes", "verify_checkboxes"])
def test_writing_and_verification_share_the_deadline(stage, clock, monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    now = [0.0]
    clock(lambda: now[0])
    original = getattr(QpdfDocument, stage)

    def slow(*args):
        result = original(*args)
        now[0] = 4.0
        return result

    monkeypatch.setattr(QpdfDocument, stage, slow)
    with pytest.raises(p.LimitExceededError) as error:
        _fill(build(_objects(), 1), limits=p.Limits(deadline_seconds=3))
    assert error.value.limit == "deadline_seconds"


@pytest.mark.parametrize("limit", ["max_content_bytes_per_page", "max_forms_per_page"])
def test_preload_limits_apply_to_non_widget_content_too(limit):
    objects = _objects()
    objects[4] = objects[4].replace(
        b"/Resources << >>", b"/Contents 50 0 R /Resources << /XObject << /F 51 0 R >> >>"
    )
    objects[50] = stream(b"/F Do /F Do")
    objects[51] = stream(b"q Q", BOX)
    with pytest.raises(p.LimitExceededError) as error:
        _fill(build(objects, 1), limits=p.Limits(**{limit: 1}))
    assert error.value.limit == limit
