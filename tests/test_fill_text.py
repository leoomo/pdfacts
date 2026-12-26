"""Single-line form filling on synthetic PDFs (#350)."""

import io

import pikepdf
import pypdfium2
import pytest

import pdfacts as p
from pdfacts.core import runtime
from synthetic.builder import build, stream
from synthetic.encryption import encrypt

FONT = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
RESOURCES = b"/Resources << /Font << /Body 60 0 R >> >>"
FRAME = b"q 0 G 1 w 0.5 0.5 149 23 re S Q\n"
OLD = b"/Tx BMC q BT /Body 12 Tf 2 6 Td (Old) Tj ET Q EMC"
FORM = b"/Type /XObject /Subtype /Form /BBox [0 0 150 24] " + RESOURCES
TEXT = p.FieldRef(object_number=20, generation=0, path=None)
CHECK = p.FieldRef(object_number=30, generation=0, path=None)


def _objects(*, existing=True, da=b"/Body 12 Tf 0 g", extra=b"", split=False):
    """The first widget is a 150 by 24 text area. A second field is a checkbox."""
    widget = b"/Type /Annot /Subtype /Widget /Rect [10 8 160 32] /F 4"
    if existing:
        widget += b" /AP << /N 50 0 R >>"
    field = b"/FT /Tx /T (town) /DV (Default) " + extra
    if existing:
        field += b" /V (Old)"
    page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 40] /Resources << >> /Annots [%s] >>"
    box = b"/Subtype /Form /BBox [0 0 20 20] /Resources << >>"
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [20 0 R 30 0 R]"
        b" /DR << /Font << /Body 60 0 R >> >> /DA (" + da + b") >> >>",
        2: b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
        3: page % b"20 0 R 30 0 R",
        4: page % b"",
        20: b"<< " + field + b" " + widget + b" >>",
        30: b"<< /FT /Btn /T (accept) /Subtype /Widget /Rect [170 10 190 30] /V /Off"
        b" /AS /Off /AP << /N << /Off 40 0 R /X 41 0 R >> >> >>",
        40: stream(b"1 g 0 0 20 20 re f", box),
        41: stream(b"0 g 0 0 20 20 re f", box),
        50: stream(FRAME + OLD, FORM),
        60: FONT,
    }
    if split:
        objects[20] = b"<< " + field + b" /Kids [22 0 R 21 0 R] >>"
        objects[21] = objects[22] = b"<< /Parent 20 0 R " + widget + b" >>"
        objects[3] = page % b"21 0 R 30 0 R"
        objects[4] = page % b"22 0 R"
    return objects


def _write(data, value, ref=TEXT, **kwargs):
    return p.EditSession(data).add(p.Fill(ref, value)).apply(**kwargs).data


def _ink(data, index=0):
    """Dark pixels in the text interior, excluding the constructed frame."""
    runtime.start()
    with runtime.engine(), pypdfium2.PdfDocument(data) as document:
        document.init_forms()
        page = document[index]
        try:
            bitmap = page.render(may_draw_forms=True, draw_annots=True, grayscale=True, scale=2)
            try:
                return {
                    (x, y)
                    for x in range(23, 317)
                    for y in range(19, 61)
                    if bitmap.buffer[y * bitmap.stride + x] < 170
                }
            finally:
                bitmap.close()
        finally:
            page.close()


@pytest.mark.parametrize("existing", [True, False])
def test_set_replace_clear_multiple_widgets(existing):
    data = build(_objects(existing=existing, split=True), 1)
    ref = TEXT
    for value in ("München (Süd)\\", "ÄÖÜäöüß", ""):
        data = _write(data, value, ref)
        with p.open(data) as doc:
            field, other = p.fields(doc)
            ref = field.ref
            assert field.value == value and field.default_value == "Default"
            assert other.value.raw == b"Off"
            for index in (0, 1):
                widget = p.widgets(doc, index)[0]
                appearance = p.appearances(doc, index, 4096)[0]
                assert widget.field == field and widget.appearance.ref == appearance.ref
                assert appearance.bbox == p.Rect(0, 0, 150, 24)
                commands = appearance.data
                assert commands.startswith(FRAME) == existing
                assert b"Old" not in commands and commands.count(b"/Tx BMC") == 1
                if value:
                    assert b"<" + value.encode("cp1252").hex().encode() + b"> Tj" in commands
                else:
                    assert b"Tj" not in commands
        for index in (0, 1):
            ink = _ink(data, index)
            if value:
                assert len(ink) > 90 and max(x for x, _ in ink) > 90
            else:
                assert not ink


@pytest.mark.parametrize("q,low,high", [(0, 20, 70), (1, 140, 180), (2, 260, 319)])
def test_alignment_and_fixed_colour(q, low, high):
    objects = _objects(extra=b"/Q %d /DA (/Body 10 Tf 0 0 1 rg)" % q)
    data = _write(build(objects, 1), "WW")
    ink = _ink(data)
    assert low < min(x for x, _ in ink) < high
    with p.open(data) as doc:
        commands = p.appearances(doc, 0, 4096)[0].data
        assert b"10 Tf" in commands and b"0 0 1 rg" in commands


def test_auto_size_and_mixed_session_in_either_order():
    data = build(_objects(existing=False, da=b"/Body 0 Tf 0 g"), 1)
    text = p.Fill(TEXT, "W" * 22)
    check = p.Fill(CHECK, True)
    a = p.EditSession(data).add(check).add(text).add(text).apply()
    assert a == p.EditSession(data).add(text).add(check).apply()
    with p.open(a.data) as doc:
        town, accept = p.fields(doc)
        assert town.value == "W" * 22
        assert accept.value.raw == p.widgets(doc, 0)[1].state.raw == b"X"
    ink = _ink(a.data)
    assert min(x for x, _ in ink) < 40 and max(x for x, _ in ink) > 290


@pytest.mark.parametrize("value", ["a\nb", "a\rb", "\x00", "\t", "漢", "🙂", "\ud800", "W" * 20])
def test_unrepresentable_or_overflow_is_atomic(value):
    data = build(_objects(), 1)
    for a, b in (
        (p.Fill(CHECK, True), p.Fill(TEXT, value)),
        (p.Fill(TEXT, value), p.Fill(CHECK, True)),
    ):
        with pytest.raises(p.FillFailedError):
            p.EditSession(data).add(a).add(b).apply()
    with p.open(data) as doc:
        assert p.fields(doc)[1].value.raw == b"Off"


@pytest.mark.parametrize("flag", [1, 1 << 12, 1 << 13, 1 << 20, 1 << 24, 1 << 25])
def test_read_only_and_non_plain_text(flag):
    with pytest.raises(p.FillFailedError):
        _write(build(_objects(extra=b"/Ff %d" % flag), 1), "A")


@pytest.mark.parametrize(
    "extra",
    [
        b"/Q 3",
        b"/MaxLen 1",
        b"/MaxLen (bad)",
        b"/MK << /R 90 >>",
        b"/RV (rich)",
        b"/DA (/Absent 10 Tf 0 g)",
        b"/DA (/Body 10 Tf 2 Tr)",
    ],
)
def test_unusable_layout(extra):
    with pytest.raises(p.FillFailedError):
        _write(build(_objects(extra=extra), 1), "ÖÄ")


@pytest.mark.parametrize(
    "body",
    [
        b"BT (old) Tj ET",
        OLD + OLD,
        b"q 0 0 1 1 re W n " + OLD + b" Q",
        b"BT (/Tx BMC EMC) Tj ET",
        b"/Tx BMC 1 2 3 4 re f EMC",
    ],
)
def test_never_overwrite_unidentified_art(body):
    objects = _objects()
    objects[50] = stream(body, FORM)
    with pytest.raises(p.FillFailedError):
        _write(build(objects, 1), "abc")


@pytest.mark.parametrize("form", [b"/XFA []", b"/SigFlags 1", b"/NeedAppearances true"])
def test_unsupported_forms(form):
    objects = _objects()
    objects[1] = objects[1].replace(b"/Fields", form + b" /Fields")
    with pytest.raises(p.FillFailedError):
        _write(build(objects, 1), "abc")


def test_encrypted_and_wrong_types():
    data = build(_objects(), 1)
    locked = encrypt(data, user="user", owner="owner")
    with pytest.raises(p.FillFailedError, match="encrypted"):
        p.EditSession(locked, password="owner").add(p.Fill(TEXT, "")).apply()
    for ref, value in ((CHECK, "X"), (TEXT, True)):
        with pytest.raises(p.FillFailedError):
            _write(data, value, ref)


@pytest.mark.parametrize("fault", ["value", "stream", "font", "widget"])
def test_verify_every_written_widget(fault, monkeypatch):
    objects = _objects(split=True)
    data = build(objects, 1)
    objects[20] = objects[20].replace(b"(Old)", b"(New)")
    if fault == "value":
        objects[20] = objects[20].replace(b"(New)", b"(Other)")
    if fault == "widget":
        objects[22] = objects[22].replace(b"/AP", b"/Missing")
    if fault == "font":
        objects[60] = FONT.replace(b"Helvetica", b"Courier")
    # Matching /V alone is insufficient. The old stream still says Old.
    wrong = build(objects, 1)
    monkeypatch.setattr("pdfacts.backends.qpdf.QpdfDocument.write_fields", lambda *_: wrong)
    with pytest.raises(p.FillFailedError):
        _write(data, "New")


def test_inherited_alignment_length_and_style_with_own_terminal_value():
    objects = _objects()
    objects[1] = objects[1].replace(b"[20", b"[19")
    objects[19] = (
        b"<< /T (address) /Kids [20 0 R] /FT /Tx /DA (0.25 g /Body 9 Tf) /MaxLen 2 /Q 2 /V (OK) >>"
    )
    objects[20] = objects[20].replace(b"/FT /Tx", b"/Parent 19 0 R").replace(b"/V (Old)", b"")
    source = build(objects, 1)
    data = _write(source, "Öß")
    with pikepdf.open(io.BytesIO(data)) as doc:
        parent = doc.Root.AcroForm.Fields[0]
        assert bytes(parent.V) == b"OK"
        terminal = parent.Kids[0]
        assert bytes(terminal.V) == b"\xfe\xff\x00\xd6\x00\xdf"
        assert b"9 Tf 0.25 g" in terminal.AP.N.read_bytes()
    assert min(x for x, _ in _ink(data)) > 280
    with pytest.raises(p.FillFailedError, match="MaxLen"):
        _write(source, "ÖßX")


def test_the_writing_order_is_independent_of_kids_order():
    objects = _objects(existing=False, split=True)
    objects[22] = objects[22].replace(b"160 32", b"90 32")
    data = _write(build(objects, 1), "Köln")
    with p.open(data) as doc:
        assert p.appearances(doc, 0, 1000)[0].bbox == p.Rect(0, 0, 150, 24)
        assert p.appearances(doc, 1, 1000)[0].bbox == p.Rect(0, 0, 80, 24)


@pytest.mark.parametrize("name", [b"Times-Roman", b"Helvetica-Bold", b"Courier-Oblique"])
def test_font_and_background_without_old_stream(name):
    objects = _objects(existing=False, extra=b"/MK << /BG [1] /BC [1 0 0] >> /BS << /W 1 /S /S >>")
    objects[60] = FONT.replace(b"Helvetica", name)
    data = _write(build(objects, 1), "Äß")
    with pikepdf.open(io.BytesIO(data)) as doc:
        n = doc.Root.AcroForm.Fields[0].AP.N
        assert bytes(n.Resources.Font.Body.BaseFont) == b"/" + name
        assert n.Resources.Font.Body.Encoding == pikepdf.Name.WinAnsiEncoding
        assert b"1 g 0 0 150 24 re f" in n.read_bytes()
        assert b"1 0 0 RG 1 w 0.5 0.5 149 23 re S" in n.read_bytes()
    assert _ink(data)


def test_dots_of_umlaut_are_painted_above_the_letter():
    source = build(_objects(existing=False), 1)
    plain = _ink(_write(source, "u"))
    dotted = _ink(_write(source, "ü"))
    assert plain and dotted
    # From the requested characters. The two dots add ink above the x-height.
    assert min(y for _, y in dotted) + 2 < min(y for _, y in plain)
    assert max(y for _, y in dotted) == max(y for _, y in plain)


@pytest.mark.parametrize(
    "font",
    [
        FONT.replace(b"Helvetica", b"Symbol"),
        FONT.replace(b"Helvetica", b"Nonstandard"),
        FONT.replace(b"Type1", b"TrueType"),
        FONT.replace(b">>", b"/Widths [250] >>"),
        FONT.replace(b">>", b"/FontDescriptor << /FontFile 50 0 R >> >>"),
    ],
)
def test_unproven_glyphs_and_metrics_are_refused(font):
    objects = _objects(existing=False)
    objects[60] = font
    with pytest.raises(p.FillFailedError, match="font"):
        _write(build(objects, 1), "Ä")


def test_shared_stream_and_font_encoding_are_left_alone():
    objects = _objects()
    objects[1] = objects[1].replace(b"30 0 R]", b"30 0 R 31 0 R]")
    objects[4] = objects[4].replace(b"/Annots []", b"/Annots [31 0 R]")
    objects[31] = objects[20].replace(b"town", b"unchanged")
    objects[60] = FONT.replace(b">>", b"/Encoding << /Differences [196 /A] >> >>")
    data = _write(build(objects, 1), "Ä")
    with pikepdf.open(io.BytesIO(data)) as doc:
        town, _, other = doc.Root.AcroForm.Fields
        assert town.AP.N.Resources.Font.Body.Encoding == pikepdf.Name.WinAnsiEncoding
        assert bytes(other.V) == b"Old" and other.AP.N.read_bytes() == FRAME + OLD
        assert list(other.AP.N.Resources.Font.Body.Encoding.Differences) == [196, pikepdf.Name.A]


def test_ap_resource_corruption_alone_fails_verification(monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_fields

    def wrong(self, changes):
        data = original(self, changes)
        assert data.count(b"/WinAnsiEncoding") == 2
        # Same length, so all cross-references still point to the right objects.
        return data.replace(b"/WinAnsiEncoding", b"/BogusEncoding  ", 1)

    monkeypatch.setattr(QpdfDocument, "write_fields", wrong)
    with pytest.raises(p.FillFailedError, match="resources"):
        _write(build(_objects(split=True), 1), "Ä")


def test_conflicting_text_and_post_save_limit():
    data = build(_objects(existing=False), 1)
    for a, b in (("x", ""), ("", "x")):
        with pytest.raises(p.FillFailedError, match="conflicting"):
            p.EditSession(data).add(p.Fill(TEXT, a)).add(p.Fill(TEXT, b)).apply()
    # The checkbox's two one-operation streams fit. The new text stream does not.
    with pytest.raises(p.LimitExceededError) as error:
        _write(data, "Ä", limits=p.Limits(max_content_bytes_per_page=50))
    assert error.value.limit == "max_content_bytes_per_page"


def test_replacing_a_clipped_old_span_cannot_confuse_text_with_operators():
    objects = _objects()
    body = b"/Tx BMC q 0 0 150 24 re W n BT /Body 10 Tf (fake EMC /Tx BMC) Tj ET Q EMC"
    objects[50] = stream(FRAME + body, FORM)
    data = _write(build(objects, 1), "New")
    with p.open(data) as doc:
        span = p.appearances(doc, 0, 4096)[0].data
        assert span.startswith(FRAME) and b"fake" not in span and b"<4e6577> Tj" in span


def test_only_an_undecorated_stream_can_be_resized_to_the_widget():
    objects = _objects()
    other_box = FORM.replace(b"150 24", b"127 24")
    objects[50] = stream(OLD, other_box)
    data = _write(build(objects, 1), "New")
    with p.open(data) as doc:
        assert p.appearances(doc, 0, 1000)[0].bbox == p.Rect(0, 0, 150, 24)
    objects[50] = stream(FRAME + OLD, other_box)
    with pytest.raises(p.FillFailedError, match="does not fit"):
        _write(build(objects, 1), "New")


@pytest.mark.parametrize("flags", [1, 2, 32, 64, 128])
def test_one_unusable_widget_refuses_the_whole_field(flags):
    objects = _objects(split=True)
    objects[22] = objects[22].replace(b"/F 4", b"/F %d" % flags)
    with pytest.raises(p.FillFailedError):
        _write(build(objects, 1), "New")


def test_no_oversized_text_or_unbounded_copy_of_the_old_appearance():
    with pytest.raises(p.FillFailedError, match="4096"):
        _write(build(_objects(), 1), "A" * 4097)
    objects = _objects()
    objects[50] = stream(b" " * 65536 + OLD, FORM)
    with pytest.raises(p.FillFailedError, match="decoration"):
        _write(build(objects, 1), "X")


def test_mixed_session_must_verify_the_checkbox_too(monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_fields

    def wrong(self, changes):
        result = original(self, changes)
        assert b"/AS /X " in result
        return result.replace(b"/AS /X ", b"/AS /Y ")

    monkeypatch.setattr(QpdfDocument, "write_fields", wrong)
    data = build(_objects(), 1)
    with pytest.raises(p.FillFailedError):
        p.EditSession(data).add(p.Fill(TEXT, "New")).add(p.Fill(CHECK, True)).apply()
