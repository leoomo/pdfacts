"""Plain multiline text on synthetic AcroForms with known metrics (#356)."""

import io
import re

import pikepdf as q
import pytest
from fontTools.ttLib import TTFont

import pdfacts as p
from synthetic.builder import build, stream
from test_fill_fonts import OTHER, _font
from test_fill_text import CHECK, FONT, FORM, FRAME, OLD, TEXT, _ink, _objects, _write


def _form(width=35, height=60, *, size=10, flags=4096, extra=b"", second=None):
    """Courier advances are 600. At 10 units a 35-unit box fits five cells."""
    objects = _objects(
        existing=False,
        split=second is not None,
        extra=b"/Ff %d " % flags + extra,
        da=f"/Body {size} Tf 0 0 1 rg".encode(),
    )
    objects[60] = FONT.replace(b"Helvetica", b"Courier")
    for n in (3, 4):
        objects[n] = objects[n].replace(b"200 40", b"200 100")
    for n, (w, h) in (
        [(20, (width, height))] if second is None else [(21, (width, height)), (22, second)]
    ):
        objects[n] = objects[n].replace(b"160 32", f"{10 + w} {8 + h}".encode())
    return build(objects, 1)


def _commands(data, page=0):
    with p.open(data) as doc:
        widget = p.widgets(doc, page)[0]
        row = p.appearances(doc, page, 65536)[0]
        assert widget.appearance.ref == row.ref
        return row.data


def _rows(data, page=0):
    return [
        (float(x), float(y), bytes.fromhex(codes.decode()))
        for x, y, codes in re.findall(
            rb"1 0 0 1 ([\d.]+) ([\d.]+) Tm <([a-f0-9]+)> Tj", _commands(data, page)
        )
    ]


def _lines(data, page=0):
    return [codes for _, _, codes in _rows(data, page)]


def test_exact_value_and_blank_rows_with_mixed_line_endings():
    value = "\r\n A \r\n\rB\n"
    data = _write(_form(height=60), value)
    with q.open(io.BytesIO(data)) as doc:
        field = doc.Root.AcroForm.Fields[0]
        assert bytes(field.V) == b"\xfe\xff" + value.encode("utf-16-be")
        assert bytes(field.DV) == b"Default"
    with p.open(data) as doc:
        assert p.fields(doc)[0].value == value
        assert p.widgets(doc, 0)[0].field.value == value
    # Font top 805/1000 em, top margin .05 and pitch 12.
    assert _rows(data) == [(2, 39.9, b" A "), (2, 15.9, b"B")]
    with pytest.raises(p.FillFailedError, match="fit"):
        _write(_form(height=58), value)


@pytest.mark.parametrize(
    "value, lines",
    [
        ("AB CDE F", [b"AB ", b"CDE F"]),
        (" A   BC  ", [b" A   ", b"BC  "]),
        ("abcdefghijk", [b"abcde", b"fghij", b"k"]),
        ("A abcdefgh", [b"A ", b"abcde", b"fgh"]),
        ("      ", [b"     ", b" "]),
        ("Ö ß\rX\nY\r\nZ", [b"\xd6 \xdf", b"X", b"Y", b"Z"]),
    ],
)
def test_only_the_appearance_soft_wraps(value, lines):
    data = _write(_form(), value)
    assert _lines(data) == lines
    with p.open(data) as doc:
        assert p.fields(doc)[0].value == value


@pytest.mark.parametrize("alignment, first, second", [(0, 2, 2), (1, 2.5, 14.5), (2, 3, 27)])
def test_alignment_is_per_wrapped_line(alignment, first, second):
    data = _write(_form(height=40, extra=b"/Q %d" % alignment), "ABCDEF")
    assert _rows(data) == [(first, 31.9, b"ABCDE"), (second, 19.9, b"F")]
    assert b"10 Tf 0 0 1 rg" in _commands(data)


def test_inherited_multiline_nearest_override_and_length_counts_crlf_twice():
    objects = _objects(existing=False)
    objects[1] = objects[1].replace(b"[20", b"[19")
    objects[19] = (
        b"<< /T (address) /Kids [20 0 R] /FT /Tx /Ff 4096 /MaxLen 4 /DA (/Body 9 Tf) /Q 2 >>"
    )
    objects[20] = objects[20].replace(b"/FT /Tx", b"/Parent 19 0 R")
    source = build(objects, 1)
    data = _write(source, "A\r\nB")
    assert _lines(data) == [b"A", b"B"]
    assert all(x > 130 for x, _, _ in _rows(data))
    with p.open(data) as doc:
        assert p.fields(doc)[0].field_flags == 4096
    with pytest.raises(p.FillFailedError, match="MaxLen"):
        _write(source, "A\r\nBC")
    objects[20] = objects[20].replace(b"/Parent", b"/Ff 0 /Parent")
    with pytest.raises(p.FillFailedError):
        _write(build(objects, 1), "A\nB")


def test_fixed_and_automatic_size_for_two_widget_widths():
    data = _write(_form(35, 40, second=(65, 40)), "1234567890")
    assert _lines(data) == [b"12345", b"67890"]
    assert _lines(data, 1) == [b"1234567890"]
    auto = _write(_form(35, 22.65, size=0, second=(80, 40)), "1234567890")
    # Two Courier rows need (1.055 + 1.2) * size + 0.1 units.
    assert b"10 Tf" in _commands(auto)
    assert _lines(auto) == [b"12345", b"67890"]
    assert b"12 Tf" in _commands(auto, 1)
    assert _lines(auto, 1) == [b"1234567890"]
    with pytest.raises(p.FillFailedError, match="fit"):
        _write(_form(35, 22.64), "1234567890")


@pytest.mark.parametrize("size", [0, 10])
def test_one_small_widget_refuses_the_whole_session_before_writing(size, monkeypatch):
    data = _form(size=size, second=(35, 8))

    def unexpected(*args):
        pytest.fail("the writer ran despite overflow")

    monkeypatch.setattr("pdfacts.backends.qpdf.QpdfDocument.write_fields", unexpected)
    first, last = p.Fill(CHECK, True), p.Fill(TEXT, "A\nB")
    for a, b in ((first, last), (last, first)):
        with pytest.raises(p.FillFailedError, match="fit"):
            p.EditSession(data).add(a).add(b).apply()
    with p.open(data) as doc:
        field, box = p.fields(doc)
        assert field.value is None and box.value.raw == b"Off"


def test_repeated_edits_keep_decoration_and_paint_both_lines():
    data = build(_objects(extra=b"/Ff 4096 /BS << /W 1 >>", da=b"/Body 8 Tf"), 1)
    ref = TEXT
    for value in ("AB\rCD", "AB\n", ""):
        data = _write(data, value, ref)
        with p.open(data) as doc:
            field, _ = p.fields(doc)
            assert field.value == value
            ref = field.ref
        assert _commands(data).startswith(FRAME)
        assert _lines(data) == value.encode().splitlines()
        ink = _ink(data)
        assert bool(ink) == bool(value)
        if value:
            assert min(y for x, y in ink) < 30
            assert (max(y for x, y in ink) > 38) == ("CD" in value)


def test_auto_size_at_an_exact_thousandth_boundary():
    # Courier's two rows measure 2.255 ems. With the .1-unit allowance,
    # exactly 4.001 units fit. Another millionth less forces 4.000.
    for height, size in [(9.122255, b"4.001"), (9.122254, b"4")]:
        data = _write(_form(height=height, size=0), "A\nB")
        assert b"/Body " + size + b" Tf" in _commands(data)


def test_variable_advances_control_wrapping():
    # At size 10 two Helvetica Ws advance 18.88 units. Four narrow
    # lowercase letters advance 8.88 units together.
    source = _form(width=23)
    for value, lines in [("WWW", [b"WW", b"W"]), ("iiiiWW", [b"iiiiW", b"W"])]:
        data = p.EditSession(source).add(p.Fill(TEXT, value, font="Helvetica")).apply().data
        assert _lines(data) == lines


def test_generated_border_reduces_the_available_width_and_height():
    art = b"/MK << /BG [1] /BC [1 0 0] >> /BS << /W 2 /S /S >>"
    data = _write(_form(extra=art), "12345")
    assert b"1 0 0 RG 2 w 1 1 33 58 re S" in _commands(data)
    assert _rows(data) == [(4, 49.9, b"1234"), (4, 37.9, b"5")]
    with pytest.raises(p.FillFailedError, match="fit"):
        _write(_form(height=25, extra=art), "12345")


def test_stroked_frame_without_a_declared_border_still_takes_space():
    objects = _objects(extra=b"/Ff 4096", da=b"/Body 8 Tf")
    frame = b"q 0 G 3 w q 12 w Q 1.5 1.5 147 21 re S Q\n"
    objects[50] = stream(frame + OLD, FORM)
    source = build(objects, 1)
    data = _write(source, "A")
    assert _commands(data).startswith(frame)
    assert _rows(data) == [(4.6, 13.502, b"A")]
    with pytest.raises(p.FillFailedError, match="fit"):
        _write(source, "A\nB")


def test_multiline_edits_leave_a_shared_original_appearance_and_defaults_alone():
    objects = _objects(da=b"/Body 8 Tf")
    objects[1] = objects[1].replace(b"30 0 R]", b"30 0 R 61 0 R]")
    objects[4] = objects[4].replace(b"/Annots []", b"/Annots [61 0 R]")
    objects[61] = objects[20].replace(b"town", b"extra")
    objects[20] = objects[20].replace(b"/FT", b"/Ff 4096 /FT")
    data = build(objects, 1)
    font = _font()
    for value in ("张\n三", "A\r\n张", "\r", ""):
        with p.open(data) as doc:
            ref = p.fields(doc)[0].ref
        data = p.EditSession(data).add(p.Fill(ref, value, font=font, subset=True)).apply().data
        with q.open(io.BytesIO(data)) as doc:
            form = doc.Root.AcroForm
            left, box, other = form.Fields
            assert str(left.V) == value and bytes(box.AS) == b"/Off"
            assert bytes(other.V) == b"Old" and other.AP.N.read_bytes() == FRAME + OLD
            assert other.AP.N.Resources.Font.Body.objgen == form.DR.Font.Body.objgen
            assert bytes(form.DA) == b"/Body 8 Tf"
            assert left.AP.N.read_bytes().startswith(FRAME)
            assert (b"Tj" in left.AP.N.read_bytes()) == bool(value.strip("\r"))
            assert ("/Font" in left.AP.N.Resources) == bool(value.strip("\r"))


@pytest.mark.parametrize("other", [1, 1 << 13, 1 << 20, 1 << 24, 1 << 25, 1 << 30])
def test_multiline_does_not_override_unsupported_flags(other):
    with pytest.raises(p.FillFailedError):
        _write(_form(flags=4096 | other), "a\nb")


def test_supported_flag_combinations_do_not_permit_hidden_overflow():
    data = _form(flags=4096 | 2 | 4 | 1 << 22 | 1 << 23)
    assert _lines(_write(data, "A\nB")) == [b"A", b"B"]
    with pytest.raises(p.FillFailedError, match="fit"):
        _write(data, "\n" * 5)


@pytest.mark.parametrize("value", ["\x00", "\t", "\v", "\f", "\x85", "\u2028", "🙂", "\ud800"])
def test_other_controls_or_unsupported_text_are_not_breaks(value):
    with pytest.raises(p.FillFailedError):
        _write(_form(), "A\n" + value)


def test_length_stream_and_glyph_fit_limits():
    with pytest.raises(p.FillFailedError, match="4096"):
        _write(_form(), "\n" * 4096 + "A")
    with pytest.raises(p.FillFailedError, match="64 KiB"):
        _write(_form(11, 60000), "A" * 4096)
    with pytest.raises(p.FillFailedError, match="fit"):
        _write(_form(4, 100, size=0), "A")
    with pytest.raises(p.FillFailedError, match="fit"):
        _write(_form(size=3), "A")


@pytest.mark.parametrize("subset", [False, True])
def test_han_and_latin_share_an_embedded_font_with_a_single_line_and_checkbox(subset):
    objects = _objects(existing=False, da=b"/Body 10 Tf")
    objects[1] = objects[1].replace(b"30 0 R]", b"30 0 R 61 0 R]")
    objects[4] = objects[4].replace(b"/Annots []", b"/Annots [61 0 R]")
    objects[61] = objects[20].replace(b"town", b"extra")
    objects[3] = objects[3].replace(b"200 40", b"200 100")
    objects[20] = objects[20].replace(b"/FT", b"/Ff 4096 /FT").replace(b"160 32", b"30 80")
    source = build(objects, 1)
    font = _font()
    value = "张AA三AA\r\n张"
    a = p.Fill(TEXT, value, font=font, subset=subset)
    b = p.Fill(OTHER, "1", font=font, subset=subset)
    check = p.Fill(CHECK, True)
    result = p.EditSession(source).add(a).add(b).add(check).add(a).apply()
    assert result == p.EditSession(source).add(check).add(b).add(a).apply()
    # Sorted CIDs are 1, A, 三 and 张. Only 15.9 units fit per row.
    assert _lines(result.data) == [b"\0\4", b"\0\2\0\2", b"\0\3", b"\0\2\0\2", b"\0\4"]
    assert _lines(result.data, 1) == [b"\0\1"]
    with q.open(io.BytesIO(result.data)) as doc:
        left, box, right = doc.Root.AcroForm.Fields
        assert str(left.V) == value and bytes(box.AS) == b"/X"
        body = left.AP.N.Resources.Font.Body
        assert right.AP.N.Resources.Font.Body.objgen == body.objgen
        mapping = body.ToUnicode.read_bytes()
        assert b"<000a>" not in mapping.lower() and b"<000d>" not in mapping.lower()
        program = body.DescendantFonts[0].FontDescriptor.FontFile2.read_bytes()
        assert (program == font) is not subset
        with TTFont(io.BytesIO(program)) as ttf:
            assert set(ttf.getBestCmap()) == set(map(ord, "1A三张" if subset else " 1A三张"))
    with pytest.raises(p.FillFailedError):
        p.EditSession(source).add(a).add(p.Fill(OTHER, "A\n1", font=font, subset=subset)).apply()


@pytest.mark.parametrize("subset", [False, True])
def test_breaks_alone_take_height_but_embed_no_program(subset):
    font = _font()
    value = "\r\n\n"
    request = p.Fill(TEXT, value, font=font, subset=subset)
    data = p.EditSession(_form(height=35)).add(request).apply().data
    with q.open(io.BytesIO(data)) as doc:
        field = doc.Root.AcroForm.Fields[0]
        assert str(field.V) == value
        assert b"Tj" not in field.AP.N.read_bytes() and "/Font" not in field.AP.N.Resources
    with pytest.raises(p.FillFailedError, match="fit"):
        p.EditSession(_form(height=30)).add(request).apply()
    with pytest.raises(p.FillFailedError, match="embedding"):
        denied = p.Fill(TEXT, value, font=_font(rights=2), subset=subset)
        p.EditSession(_form(height=35)).add(denied).apply()


def test_multiline_respects_the_post_save_content_limit():
    with pytest.raises(p.LimitExceededError) as error:
        _write(_form(), "A\nB", limits=p.Limits(max_content_bytes_per_page=50))
    assert error.value.limit == "max_content_bytes_per_page"


def test_deadline_is_checked_between_multiline_widgets(clock, monkeypatch):
    from pdfacts.forms import edit

    original = edit.appearance
    now = [0.0]
    clock(lambda: now[0])

    def once(*args, **kwargs):
        assert now[0] == 0.0
        result = original(*args, **kwargs)
        now[0] = 4.0
        return result

    objects = _objects(existing=False, split=True, extra=b"/Ff 4096", da=b"/Body 8 Tf")
    objects[3] = objects[3].replace(b"21 0 R", b"21 0 R 22 0 R")
    objects[4] = objects[4].replace(b"22 0 R", b"")
    monkeypatch.setattr(edit, "appearance", once)
    with pytest.raises(p.LimitExceededError) as error:
        _write(build(objects, 1), "A\nB", limits=p.Limits(deadline_seconds=3))
    assert error.value.limit == "deadline_seconds"


def test_a_changed_second_line_fails_reopen(monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_fields

    def changed(self, changes):
        result = original(self, changes)
        assert result.count(b"<4344> Tj") == 1
        return result.replace(b"<4344> Tj", b"<4443> Tj")

    monkeypatch.setattr(QpdfDocument, "write_fields", changed)
    with pytest.raises(p.FillFailedError, match="appearance"):
        _write(_form(), "AB\nCD")
