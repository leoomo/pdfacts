"""Radio filling with synthetic AcroForms and byte-level state names (#358)."""

import io
from dataclasses import FrozenInstanceError

import pikepdf as q
import pypdfium2 as renderer
import pytest

import pdfacts as p
from pdfacts.core import runtime
from pdfacts.core.strings import decode_name
from synthetic.builder import build, stream
from synthetic.encryption import encrypt
from test_fill_text import CHECK, TEXT, _objects

GROUP = p.FieldRef(object_number=70, generation=0, path=None)
WEST, EAST, OFF = map(decode_name, (b"West", b"East", b"Off"))
BLANK = b"1 g 0 0 20 20 re f"
MARK = BLANK + b" q /Ink gs 0 g 4 4 12 12 re f Q"
FORM = (
    b"/Type /XObject /Subtype /Form /BBox [0 0 20 20] /Resources << /ExtGState << /Ink 85 0 R >> >>"
)


def _radio(*, flags=32768, options=True, inherited=False, same_page=False):
    """Page order is West, East. Kid order and export order are East, West."""
    objects = _objects(existing=False)
    objects[1] = objects[1].replace(b"30 0 R]", b"30 0 R 70 0 R]")
    for n in (3, 4):
        objects[n] = objects[n].replace(b"200 40", b"200 90")
    objects[3] = objects[3].replace(
        b"30 0 R]", b"30 0 R 71 0 R" + (b" 72 0 R" if same_page else b"") + b"]"
    )
    if not same_page:
        objects[4] = objects[4].replace(b"/Annots []", b"/Annots [72 0 R]")
    props = b"/FT /Btn /Ff %d /V /Off /DV /West" % flags
    if options:
        props += b" /Opt [(east-export) (west-export)]"
    if inherited:
        objects[1] = objects[1].replace(b"70 0 R", b"69 0 R")
        objects[69] = b"<< /T (plan) /Kids [70 0 R] " + props + b" >>"
        props = b"/Parent 69 0 R"
    objects[70] = b"<< /T (route) /Kids [72 0 R 71 0 R] " + props + b" >>"
    for number, name, x in [(71, b"West", 10), (72, b"East", 50)]:
        objects[number] = (
            b"<< /Type /Annot /Subtype /Widget /Parent 70 0 R /F 4 /Rect [%d 50 %d 70] "
            b"/AS /Off /AP << /N << /Off 81 0 R /%s 82 0 R >> >> >>" % (x, x + 20, name)
        )
    objects[81] = stream(BLANK, FORM)
    objects[82] = stream(MARK, FORM)
    objects[85] = b"<< /Type /ExtGState /ca 1 >>"
    return objects


def _fill(data, choice, ref=GROUP, **kwargs):
    return p.EditSession(data).add(p.Fill(ref, choice)).apply(**kwargs).data


def _pixels(data):
    runtime.start()
    values = []
    with runtime.engine(), renderer.PdfDocument(data) as doc:
        doc.init_forms()
        for i, x in [(0, 20), (1, 60)]:
            page = doc[i]
            try:
                bitmap = page.render(scale=2, grayscale=True, may_draw_forms=True, draw_annots=True)
                try:
                    values.append(bitmap.buffer[60 * bitmap.stride + 2 * x])
                finally:
                    bitmap.close()
            finally:
                page.close()
    return values


def test_strict_name_and_wrong_types():
    op = p.Fill(GROUP, EAST)
    with pytest.raises(FrozenInstanceError):
        op.value = WEST
    with pytest.raises(TypeError):
        p.Fill(GROUP, EAST, font="Helvetica")
    with pytest.raises(TypeError):
        p.Fill(GROUP, EAST, subset=True)
    for value in (b"East", 1, None):
        with pytest.raises(TypeError):
            p.Fill(GROUP, value)
    data = build(_radio(), 1)
    for ref, choice in [
        (CHECK, EAST),
        (TEXT, EAST),
        (GROUP, True),
        (GROUP, "East"),
        (GROUP, "east-export"),
        (GROUP, decode_name(b"east-export")),
        (GROUP, decode_name(b"east")),
        (GROUP, decode_name(b"")),
    ]:
        with pytest.raises(p.FillFailedError):
            _fill(data, choice, ref)


@pytest.mark.parametrize("options", [True, False])
@pytest.mark.parametrize("same_page", [True, False])
def test_select_repeat_switch_and_off_using_actual_states(options, same_page):
    data = build(_radio(options=options, same_page=same_page), 1)
    if not same_page:
        assert _pixels(data) == [255, 255]
    for choice in (WEST, WEST, EAST, OFF):
        with p.open(data) as doc:
            field = p.fields(doc)[2]
            ws = [w for i in range(2) for w in p.widgets(doc, i) if w.field == field]
            actual = next(n for w in ws for n in w.states if n == choice)
        data = _fill(data, actual, field.ref)
        with p.open(data) as doc:
            group = p.fields(doc)[2]
            assert group.ref != GROUP and group.value == choice and group.default_value == WEST
            assert group.field_flags == 32768
            widgets = [w for i in range(2) for w in p.widgets(doc, i) if w.field == group]
            assert [w.export_value for w in widgets] == (
                ["west-export", "east-export"] if options else [None, None]
            )
            for w, on in zip(widgets, (WEST, EAST), strict=True):
                expected = on if choice == on else OFF
                assert w.state == expected
                rows = {
                    r.state: r
                    for r in p.appearances(doc, w.ref.page_index, 4096)
                    if r.annotation == w.ref
                }
                assert w.appearance.ref == rows[expected].ref
                assert rows[on].data == MARK and rows[OFF].data == BLANK
            assert not doc.warnings
        if not same_page:
            assert _pixels(data) == [0 if choice == WEST else 255, 0 if choice == EAST else 255]


def test_names_with_identical_text_and_different_bytes_are_distinct():
    objects = _radio()
    for n in (70, 71, 72):
        objects[n] = (
            objects[n].replace(b"West", b"#E4#20#23#2F").replace(b"East", b"#C3#A4#20#23#2F")
        )
    objects[70] = objects[70].replace(b"east-export", b"west-export")
    source = build(objects, 1)
    with p.open(source) as doc:
        a, b = [next(n for n in p.widgets(doc, i)[-1].states if n != OFF) for i in (0, 1)]
        assert a.text == b.text == "ä #/" and a.raw != b.raw
    for selection in (a, b):
        data = _fill(source, selection)
        with q.open(io.BytesIO(data)) as doc:
            field = doc.Root.AcroForm.Fields[2]
            assert bytes(field.V) == b"/" + selection.raw
            assert [bytes(w.AS) for w in field.Kids] == [
                b"/" + (state.raw if state == selection else b"Off") for state in (b, a)
            ]
            assert [bytes(s) for s in field.Opt] == [b"west-export"] * 2


def test_no_toggle_to_off_inherited_and_terminal_value():
    objects = _radio(inherited=True, flags=49154)
    source = build(objects, 1)
    ref = GROUP
    for choice in (EAST, EAST, WEST):
        with pytest.raises(p.FillFailedError, match="NoToggleToOff"):
            _fill(source, OFF, ref)
        source = _fill(source, choice, ref)
        with q.open(io.BytesIO(source)) as doc:
            parent = doc.Root.AcroForm.Fields[2]
            assert bytes(parent.V) == b"/Off" and bytes(parent.DV) == b"/West"
            assert bytes(parent.Kids[0].V) == b"/" + choice.raw
            assert "/DV" not in parent.Kids[0] and "/Opt" not in parent.Kids[0]
        with p.open(source) as doc:
            ref = p.fields(doc)[2].ref


def test_no_initial_value_and_required_without_no_toggle():
    objects = _radio(flags=32768 | 2 | 4)
    objects[70] = objects[70].replace(b"/V /Off", b"")
    data = _fill(build(objects, 1), EAST)
    with p.open(data) as doc:
        ref = p.fields(doc)[2].ref
    with p.open(_fill(data, OFF, ref)) as doc:
        assert p.fields(doc)[2].value == OFF


@pytest.mark.parametrize("extra", [1, 1 << 25, 1 << 16, 1 << 20])
def test_unsupported_field_flags(extra):
    with pytest.raises(p.FillFailedError):
        _fill(build(_radio(flags=32768 | extra), 1), EAST)


@pytest.mark.parametrize(
    "n,before,after",
    [
        (70, b"/Off", b"/West"),
        (70, b"/Off", b"/Missing"),
        (70, b"/West", b"/Absent"),
        (70, b"/V /Off", b"/V (West)"),
        (70, b"/V /Off", b"/V /East"),
        (70, b"(west-export)", b""),
        (70, b"(west-export)", b"/Unknown"),
        (70, b"(west-export)", b"(west-export) (extra)"),
        (71, b"/AS /Off", b""),
        (71, b"/AS /Off", b"/AS /West"),
        (71, b"/AS /Off", b"/AS /East"),
        (71, b"/Off 81", b"/Bad 81"),
        (71, b"/West 82", b"/East 82"),
        (71, b"/West 82", b"/West 81"),
        (71, b"/West 82", b"/" + b"A" * 86 + b" 82"),
        (71, b"/West 82", b"/Extra 82 0 R /West 82"),
        (71, b"/F 4", b"/F 64"),
        (71, b"/F 4", b"/F 128"),
        (71, b"/F 4", b"/F 2"),
        (71, b"/F 4", b"/F 4 /Opt [(extra)]"),
        (71, b"/F 4", b"/F 4 /V /Off"),
        (71, b"/Parent 70", b"/Parent 30"),
        (71, b"/AP", b"/Missing"),
        (4, b"72 0 R", b""),
        (4, b"72 0 R", b"72 0 R 72 0 R"),
        (82, b"/Subtype /Form", b"/Subtype /Image"),
        (82, b"/Resources", b"/Matrix [1 0 0 0 0 0] /Resources"),
        (1, b"/Fields", b"/XFA [] /Fields"),
        (1, b"/Fields", b"/SigFlags 1 /Fields"),
    ],
)
def test_inconsistent_unknown_or_incomplete_groups(n, before, after):
    objects = _radio()
    assert before in objects[n]
    objects[n] = objects[n].replace(before, after)
    with pytest.raises(p.FillFailedError):
        _fill(build(objects, 1), EAST)


def test_refuse_two_selected_widgets_and_on_without_value():
    objects = _radio()
    objects[71] = objects[71].replace(b"/AS /Off", b"/AS /West")
    for value in (b"", b"/V /West"):
        bad = objects.copy()
        bad[70] = bad[70].replace(b"/V /Off", value)
        if value:
            bad[72] = bad[72].replace(b"/AS /Off", b"/AS /East")
        with pytest.raises(p.FillFailedError):
            _fill(build(bad, 1), OFF)


def test_mixed_session_stable_and_atomic(monkeypatch):
    objects = _radio()
    data = build(objects, 1)
    a, b, c = p.Fill(TEXT, "Kept"), p.Fill(CHECK, True), p.Fill(GROUP, WEST)
    result = p.EditSession(data).add(a).add(b).add(c).add(c).apply()
    assert result == p.EditSession(data).add(c).add(b).add(a).apply()
    with p.open(result.data) as doc:
        note, box, radio = p.fields(doc)
        assert (note.value, box.value, radio.value) == ("Kept", decode_name(b"X"), WEST)
        right = radio.ref
    switched = _fill(result.data, EAST, right)
    with p.open(switched) as doc:
        assert [f.value for f in p.fields(doc)] == ["Kept", decode_name(b"X"), EAST]
        assert b"<4b657074> Tj" in p.appearances(doc, 0, 4096)[0].data

    def unexpected(*args):
        pytest.fail("wrote part of a refused batch")

    monkeypatch.setattr("pdfacts.backends.qpdf.QpdfDocument.write_fields", unexpected)
    for invalid in (p.Fill(GROUP, EAST), p.Fill(GROUP, decode_name(b"other"))):
        with pytest.raises(p.FillFailedError, match="conflicting"):
            p.EditSession(data).add(a).add(c).add(b).add(invalid).apply()
    for flags in (32769, 32768):
        bad = _radio(flags=flags)
        if flags == 32768:
            bad[71] = bad[71].replace(b"/AS /Off", b"/AS /West")
        with pytest.raises(p.FillFailedError):
            p.EditSession(build(bad, 1)).add(b).add(c).add(a).apply()


@pytest.mark.parametrize(
    "n,before,after",
    [
        (70, b"/V /East", b"/V /Off"),
        (70, b"/DV /West", b"/DV /East"),
        (70, b"(west-export)", b"(lost)"),
        (70, b"72 0 R 71 0 R", b"71 0 R 72 0 R"),
        (71, b"/AS /Off", b"/AS /West"),
        (72, b"/AS /East", b""),
        (81, b"1 g", b"0 g"),
        (82, b"12 12", b"11 11"),
        (85, b"/ca 1", b"/ca 0"),
        (20, b"/DV (Default)", b"/DV (Other)"),
    ],
)
def test_verify_the_actual_saved_objects(n, before, after, monkeypatch):
    objects = _radio()
    source = build(objects, 1)
    objects[70] = objects[70].replace(b"/V /Off", b"/V /East")
    objects[72] = objects[72].replace(b"/AS /Off", b"/AS /East")
    assert before in objects[n]
    objects[n] = objects[n].replace(before, after)
    wrong = build(objects, 1)
    monkeypatch.setattr("pdfacts.backends.qpdf.QpdfDocument.write_fields", lambda *_: wrong)
    with pytest.raises(p.FillFailedError):
        _fill(source, EAST)


def test_existing_limits_and_encryption():
    data = build(_radio(), 1)
    for limit in ("max_pages", "max_items_per_page", "max_bytes", "max_objects"):
        with pytest.raises(p.LimitExceededError) as error:
            _fill(data, EAST, limits=p.Limits(**{limit: 1}))
        assert error.value.limit == limit
    with pytest.raises(p.FillFailedError, match="encrypted"):
        p.EditSession(encrypt(data, user="user", owner="owner"), password="owner").add(
            p.Fill(GROUP, EAST)
        ).apply()


def test_repeated_selection_keeps_a_numeric_name_and_does_not_toggle():
    objects = _radio(flags=49152)
    # The second kid in the PDF uses the name "0". The index is irrelevant.
    for number in (70, 71):
        objects[number] = objects[number].replace(b"/West", b"/0")
    selected = decode_name(b"0")
    data = _fill(build(objects, 1), selected)
    with p.open(data) as doc:
        f = p.fields(doc)[-1]
        assert f.value == selected and p.widgets(doc, 0)[-1].export_value == "west-export"
    assert _fill(data, selected, f.ref) == data


def test_distinct_groups_with_the_same_states_and_shared_resources():
    objects = _radio()
    objects[1] = objects[1].replace(b"70 0 R]", b"70 0 R 90 0 R]")
    objects[90] = (
        objects[70]
        .replace(b"route", b"return")
        .replace(b"71 0 R", b"91 0 R")
        .replace(b"72 0 R", b"92 0 R")
    )
    for page, n in [(3, 71), (4, 72)]:
        objects[n + 20] = objects[n].replace(b"/Parent 70", b"/Parent 90")
        objects[page] = objects[page].replace(b" R]", b" R %d 0 R]" % (n + 20))
    source = build(objects, 1)
    a = p.Fill(GROUP, WEST)
    b = p.Fill(p.FieldRef(object_number=90, generation=0, path=None), EAST)
    result = p.EditSession(source).add(a).add(b).apply()
    assert result == p.EditSession(source).add(b).add(a).apply()
    with p.open(result.data) as doc:
        assert [f.value for f in p.fields(doc)[-2:]] == [WEST, EAST]
        assert [w.state for w in p.widgets(doc, 0)[-2:]] == [WEST, OFF]
        assert [w.state for w in p.widgets(doc, 1)] == [OFF, EAST]


def test_merged_one_option_radio_needs_its_own_pair():
    objects = _radio(options=False)
    objects[70] = objects[71].replace(
        b"/Parent 70 0 R", b"/T (route) /FT /Btn /Ff 32768 /Opt [(solo)]"
    )
    objects[3] = objects[3].replace(b"71 0 R", b"70 0 R")
    objects[4] = objects[4].replace(b"72 0 R", b"")
    del objects[71], objects[72]
    data = _fill(build(objects, 1), WEST)
    with p.open(data) as doc:
        w = p.widgets(doc, 0)[-1]
        assert w.state == w.field.value == WEST and w.export_value == "solo"
    with pytest.raises(p.FillFailedError):
        _fill(data, EAST, w.field.ref)


@pytest.mark.parametrize("bad", [b"3", b"[]", b"/Unknown"])
def test_malformed_normal_resource_dictionary_is_refused(bad):
    objects = _radio()
    objects[82] = stream(MARK, b"/Subtype /Form /BBox [0 0 20 20] /Resources " + bad)
    with pytest.raises(p.FillFailedError):
        _fill(build(objects, 1), EAST)


@pytest.mark.parametrize("fault", ["order", "export", "stream", "terminal", "default"])
def test_verify_details_even_when_widget_facts_would_match(monkeypatch, fault):
    objects = _radio(inherited=True, options=fault != "order")
    objects[69] = objects[69].replace(b"/V /Off", b"/V /West")
    objects[71] = objects[71].replace(b"/AS /Off", b"/AS /West")
    objects[82] = objects[82].replace(b"/ExtGState", b"/XObject << /Tile 86 0 R >> /ExtGState")
    objects[86] = stream(b"0 g 0 0 1 1 re f", FORM)
    source = build(objects, 1)
    if fault != "terminal":
        objects[70] = objects[70].replace(b"/T (", b"/V /West /T (")
    if fault == "order":
        objects[70] = objects[70].replace(b"72 0 R 71 0 R", b"71 0 R 72 0 R")
    elif fault == "export":
        encoded = b"\xfe\xff" + "west-export".encode("utf-16-be")
        objects[69] = objects[69].replace(b"(west-export)", b"<" + encoded.hex().encode() + b">")
    elif fault == "stream":
        objects[86] = stream(b"1 g 0 0 1 1 re f", FORM)
    elif fault == "default":
        objects[70] = objects[70].replace(b"/T (", b"/DV /West /T (")
    wrong = build(objects, 1)
    monkeypatch.setattr("pdfacts.backends.qpdf.QpdfDocument.write_fields", lambda *_: wrong)
    with pytest.raises(p.FillFailedError):
        _fill(source, WEST)


def test_excessive_resource_depth_is_refused():
    objects = _radio()
    objects[85] = b"<< /Type /ExtGState /ca 1 /Extra " + b"[" * 34 + b"0" + b"]" * 34 + b" >>"
    with pytest.raises(p.FillFailedError, match="resource"):
        _fill(build(objects, 1), EAST)


def test_stored_resource_limit_counts_shared_stream_once():
    objects = _radio()
    objects[85] = b"<< /Type /ExtGState /ca 1 /Extra 86 0 R >>"
    # Both widgets and both appearances use the same resource dictionary.
    # Only the program reached through that dictionary consumes this space.
    objects[86] = stream(b" " * (5 * 1024 * 1024))
    with p.open(_fill(build(objects, 1), EAST)) as doc:
        assert p.fields(doc)[-1].value == EAST
    objects[85] = objects[85].replace(b"/Extra", b"/Second 87 0 R /Extra")
    objects[87] = stream(b" " * (4 * 1024 * 1024))
    with pytest.raises(p.FillFailedError, match="radio stream"):
        _fill(build(objects, 1), EAST)


@pytest.mark.parametrize("expire", [1, 2])
def test_radio_checks_share_the_session_deadline(expire, clock, monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    calls = 0
    clock(lambda: 4.0 if calls == expire else 0.0)
    original = QpdfDocument.radio_signature

    def slow(*args):
        nonlocal calls
        result = original(*args)
        calls += 1
        return result

    monkeypatch.setattr(QpdfDocument, "radio_signature", slow)
    with pytest.raises(p.LimitExceededError) as error:
        _fill(build(_radio(), 1), WEST, limits=p.Limits(deadline_seconds=3))
    assert error.value.limit == "deadline_seconds" and calls == expire
