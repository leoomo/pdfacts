"""Existing combo and list options on byte-built AcroForms (#359)."""

import io
import re

import pikepdf as q
import pypdfium2 as renderer
import pytest

import pdfacts as p
from pdfacts.core import runtime
from synthetic.builder import build, stream
from synthetic.encryption import encrypt
from test_fill_fonts import _font
from test_fill_radio import EAST, GROUP, _radio
from test_fill_text import CHECK, FORM, FRAME, OLD, TEXT

COMBO = 1 << 17
MULTI = 1 << 21
REF = p.FieldRef(object_number=100, generation=0, path=None)
A, B, C = ITEMS = (
    p.ChoiceOption("r", "Red"),
    p.ChoiceOption("g", "Green"),
    p.ChoiceOption("b", "Blue"),
)
OPTIONS = b"[[(r)(Red)] [(g)(Green)] [(b)(Blue)]]"


def _form(
    flags=COMBO,
    *,
    options=OPTIONS,
    initial=b"/V (g) /I [1] /DV (r)",
    split=False,
    height=None,
    da=b"/Body 12 Tf",
    existing=False,
    inherited=b"",
):
    """Choice widget at x=10..160 above the other fields, second page optional."""
    objects = _radio()
    height = height if height is not None else (24 if flags & COMBO else 60)
    objects[1] = objects[1].replace(b"70 0 R]", b"70 0 R 100 0 R]")
    objects[3] = objects[3].replace(b"71 0 R]", b"71 0 R 100 0 R]")
    for n in (3, 4):
        objects[n] = objects[n].replace(b"200 90", b"200 180")
    widget = b"/Subtype /Widget /F 4 /Rect [10 100 160 %d]" % (100 + height)
    field = b"/T (colour) /Opt " + options + b" " + initial
    decl = b"/FT /Ch /Ff %d /DA (%s)" % (flags, da)
    if inherited:
        objects[1] = objects[1].replace(b"100 0 R", b"99 0 R")
        objects[99] = b"<< /T (order) /Kids [100 0 R] " + decl + b" " + inherited + b" >>"
        decl = b"/Parent 99 0 R"
    field += b" " + decl
    if existing:
        objects[103] = stream(FRAME + OLD, FORM)
        widget += b" /AP << /N 103 0 R >>"
    if split:
        objects[3] = objects[3].replace(b"100 0 R", b"101 0 R")
        objects[4] = objects[4].replace(b"72 0 R]", b"72 0 R 102 0 R]")
        objects[100] = b"<< " + field + b" /Kids [102 0 R 101 0 R] >>"
        objects[101] = objects[102] = b"<< /Parent 100 0 R " + widget + b" >>"
    else:
        objects[100] = b"<< " + field + b" " + widget + b" >>"
    return objects


def _write(data, choice, ref=REF, **kwargs):
    return p.EditSession(data).add(p.Fill(ref, choice, **kwargs)).apply().data


def _render(data, index=0):
    runtime.start()
    with runtime.engine(), renderer.PdfDocument(data) as doc:
        doc.init_forms()
        page = doc[index]
        try:
            bmp = page.render(scale=2, may_draw_forms=True, draw_annots=True)
            try:
                return bmp.to_pil().convert("RGB")
            finally:
                bmp.close()
        finally:
            page.close()


def _read(data, expected, indices, *, top=None, split=False, options=ITEMS):
    with p.open(data) as doc:
        field = p.fields(doc)[-1]
        assert field.options == options and field.value == expected
        assert field.default_value == ("r",)
        for page in range(2 if split else 1):
            w = p.widgets(doc, page)[-1]
            assert w.field == field
            (row,) = [a for a in p.appearances(doc, page, 65536) if a.annotation == w.ref]
            assert w.appearance.ref == row.ref
        assert not doc.warnings
    with q.open(io.BytesIO(data)) as doc:
        obj = doc.get_object((field.ref.object_number, field.ref.generation))
        if expected is None:
            assert "/V" not in obj and "/I" not in obj
        else:
            assert list(obj.I) == indices
            if len(expected) == 1:
                assert isinstance(obj.V, q.String) and bytes(obj.V) == expected[0].encode()
            else:
                assert [bytes(x) for x in obj.V] == [x.encode() for x in expected]
        assert obj.get("/TI") == top
    return field.ref, row.data


@pytest.mark.parametrize("split", [True, False])
def test_combo_select_switch_clear_preserves_art(split):
    data = build(_form(existing=True, split=split), 1)
    ref = REF
    for target, expected, indices, shown in [
        (C, ("b",), [2], b"Blue"),
        (A, ("r",), [0], b"Red"),
        ((), None, [], b""),
    ]:
        data = _write(data, target, ref)
        ref, body = _read(data, expected, indices, split=split)
        assert ref != REF and body.startswith(FRAME) and b"Old" not in body
        assert b"<" + shown.hex().encode() + b"> Tj" in body if shown else b"Tj" not in body
        for i in range(2 if split else 1):
            display = _render(data, i).crop((26, 118, 300, 154))
            assert (display.getextrema()[0][0] < 128) == bool(shown)


@pytest.mark.parametrize("flags", [0, MULTI, MULTI | 2 | 4 | (1 << 26)])
def test_list_labels_and_highlights_in_option_order(flags):
    data = build(_form(flags, split=True), 1)
    ref = REF
    multi = bool(flags & MULTI)
    first = ((C, A), ("r", "b"), [0, 2]) if multi else (C, ("b",), [2])
    if multi:
        assert _write(data, (A, C)) == _write(data, (C, A))
    for target, expected, selected in [first, (B, ("g",), [1]), ((), None, [])]:
        data = _write(data, target, ref)
        ref, body = _read(data, expected, selected, top=0, split=True)
        assert body.count(b"Tj") == 3
        assert [bytes.fromhex(t.decode()) for t in re.findall(rb"<([0-9a-f]+)> Tj", body)] == [
            b"Red",
            b"Green",
            b"Blue",
        ]
        for page in (0, 1):
            image = _render(data, page)
            for i in range(3):
                # Full rows from the top of the box. Sample beyond all label ink.
                r, g, b = image.getpixel((245, 55 + i * 30))
                assert (b - r > 60) == (i in selected)
                low, high = image.crop((23, 44 + i * 30, 135, 67 + i * 30)).getextrema()[0]
                # White label on a selected row, dark label on white otherwise.
                assert high > 220 if i in selected else low < 150


def test_scroll_and_reset_top_even_on_a_single_select_list():
    source = build(_form(0, height=18, initial=b"/DV (r) /TI 1 /V (g) /I [1]"), 1)
    data = _write(source, C)
    ref, body = _read(data, ("b",), [2], top=2)
    assert body.count(b"Tj") == 1 and b"<426c7565>" in body
    data = _write(data, (), ref)
    _, body = _read(data, None, [], top=0)
    assert body.count(b"Tj") == 1 and b"<526564>" in body


def test_inherited_flags_default_and_value_do_not_reappear_on_clear():
    objects = _form(MULTI, inherited=b"/DV (r) /V (g)", initial=b"", split=True)
    data = _write(build(objects, 1), (C, B))
    ref, _ = _read(data, ("g", "b"), [1, 2], top=0, split=True)
    with pytest.raises(p.FillFailedError, match="inherit"):
        _write(data, (), ref)
    with q.open(io.BytesIO(data)) as doc:
        assert bytes(doc.Root.AcroForm.Fields[-1].V) == b"g"


def test_single_string_options_and_no_initial_value():
    source = build(_form(initial=b"", options=b"[(Yes) (No)]"), 1)
    with p.open(source) as doc:
        field = p.fields(doc)[-1]
        assert field.value is None
        option = field.options[1]
    with p.open(_write(source, option)) as doc:
        assert p.fields(doc)[-1].value == ("No",)


def test_mixed_batch_and_conflicting_requests(monkeypatch):
    data = build(_form(MULTI), 1)
    ops = [p.Fill(TEXT, "Keep"), p.Fill(CHECK, True), p.Fill(GROUP, EAST), p.Fill(REF, (C, A))]

    def apply(source, ops):
        session = p.EditSession(source)
        for op in ops:
            session.add(op)
        return session.apply().data

    result = apply(data, ops)
    assert result == apply(data, reversed(ops))
    with p.open(result) as doc:
        fields = p.fields(doc)
        assert [f.value for f in fields] == ["Keep", p.widgets(doc, 0)[1].state, EAST, ("r", "b")]
        assert fields[1].value.raw == b"X"

    def unexpected(*args):
        pytest.fail("partial write")

    monkeypatch.setattr("pdfacts.backends.qpdf.QpdfDocument.write_fields", unexpected)
    for flags in (0, COMBO, MULTI | 1):
        with pytest.raises(p.FillFailedError):
            apply(build(_form(flags), 1), ops)
    with pytest.raises(p.FillFailedError):
        apply(data, [*ops, p.Fill(REF, B)])


@pytest.mark.parametrize(
    "flags", [COMBO | MULTI, COMBO | (1 << 18), COMBO | 1, 1 << 18, 1 << 19, 1 << 25]
)
def test_unsupported_flags(flags):
    with pytest.raises(p.FillFailedError):
        _write(build(_form(flags), 1), B)


@pytest.mark.parametrize(
    "bad",
    [
        True,
        "g",
        b"g",
        None,
        ["g"],
        (B, "g"),
        (A, A),
        p.ChoiceOption("g", "Blue"),
        p.ChoiceOption("gone", "Green"),
    ],
)
def test_no_free_text_guessing_or_duplicate_picks(bad):
    if type(bad) in (list, bytes, type(None)) or bad == (B, "g"):
        with pytest.raises(TypeError):
            p.Fill(REF, bad)
    else:
        with pytest.raises(p.FillFailedError):
            _write(build(_form(MULTI), 1), bad)
    with pytest.raises(p.FillFailedError):
        _write(build(_form(), 1), A, TEXT)


@pytest.mark.parametrize(
    "flags,initial",
    [
        (COMBO, b"/V (Red)"),
        (COMBO, b"/V (x)"),
        (COMBO, b"/V [(r)(b)]"),
        (COMBO, b"/DV (x)"),
        (0, b"/DV [(r)(b)]"),
        (0, b"/V /r"),
        (COMBO, b"/TI 0"),
        (0, b"/TI 3"),
        (0, b"/TI -1"),
        (0, b"/TI true"),
        (0, b"/I [0]"),
        (0, b"/I [0] /V (b)"),
        (0, b"/I 1 /V (g)"),
        (0, b"/I [false] /V (r)"),
        (MULTI, b"/V [(r) (g)] /I [1 0]"),
        (MULTI, b"/V [(r)(r)]"),
        (MULTI, b"/V [(r) (b)] /I [0 1]"),
        (MULTI, b"/V [(r)(g)] /I [0 0]"),
        (MULTI, b"/I [0 1] /V [(g)(r)]"),
    ],
)
def test_inconsistent_declarations(flags, initial):
    with pytest.raises(p.FillFailedError):
        _write(build(_form(flags, initial=initial), 1), A)


@pytest.mark.parametrize(
    "options",
    [
        b"[]",
        b"[(r) (r)]",
        b"[[(r)(Red)] [(r)(Other)]]",
        b"[[(r)(Red)] [(b)(Red)]]",
        b"[(r) [(g)]]",
        b"/Bad",
        b"[(r) (x\\000)]",
    ],
)
def test_missing_or_ambiguous_options(options):
    with pytest.raises(p.FillFailedError):
        _write(build(_form(0, options=options, initial=b""), 1), ())


@pytest.mark.parametrize(
    "extra", [b"/V (g)", b"/DV (r)", b"/I [1]", b"/TI 0", b"/Opt [(x)]", b"/DA (/Body 10 Tf)"]
)
def test_separate_widget_cannot_override(extra):
    objects = _form(0, split=True)
    objects[102] = objects[102].replace(b"/F 4", b"/F 4 " + extra)
    with pytest.raises(p.FillFailedError):
        _write(build(objects, 1), B)


def test_unsafe_art_and_unfit_widget_fail_closed():
    for flags, kw, target in [
        (MULTI, dict(height=16), (C, A)),
        (0, dict(height=3), C),
        (COMBO, dict(da=b"/Body 60 Tf"), B),
    ]:
        with pytest.raises(p.FillFailedError):
            _write(build(_form(flags, **kw), 1), target)
    objects = _form(existing=True)
    objects[103] = stream(FRAME + b"/Tx BMC 0 g 1 1 2 2 re f EMC", FORM)
    with pytest.raises(p.FillFailedError):
        _write(build(objects, 1), A)


@pytest.mark.parametrize("subset", [False, True])
def test_display_only_glyphs_shared_across_list_combo_text(subset):
    font = _font()
    options = b"[[(r)<FEFF5F20>] [(g)<FEFF4E09>]]"
    objects = _form(MULTI, options=options)
    objects[1] = objects[1].replace(b"100 0 R]", b"100 0 R 110 0 R]")
    objects[4] = objects[4].replace(b"72 0 R]", b"72 0 R 110 0 R]")
    objects[110] = (
        objects[100].replace(b"/Ff 2097152", b"/Ff 131072").replace(b"(colour)", b"(tone)")
    )
    source = build(objects, 1)
    with p.open(source) as doc:
        fields = p.fields(doc)
        one, two = fields[-1].options
    session = p.EditSession(source)
    for target, value in [(fields[-1], one), (fields[-2], (two, one)), (fields[0], "A")]:
        session.add(p.Fill(target.ref, value, font=font, subset=subset))
    data = session.apply().data
    with q.open(io.BytesIO(data)) as doc:
        combo, listing, text = [doc.Root.AcroForm.Fields[i].AP.N for i in (-1, -2, 0)]
        assert len({ap.Resources.Font.Body.objgen for ap in (text, listing, combo)}) == 1
        cmap = combo.Resources.Font.Body.ToUnicode.read_bytes()
        assert b"<5F20>" in cmap and b"<4E09>" in cmap and b"<0041>" in cmap
        assert b"<0072>" not in cmap and b"<0067>" not in cmap
        assert bytes(doc.Root.AcroForm.Fields[-1].V) == b"r"
    with p.open(data) as doc:
        ref = p.fields(doc)[-2].ref
    cleared = _write(data, (), ref, font=font, subset=subset)
    with q.open(io.BytesIO(cleared)) as doc:
        assert doc.Root.AcroForm.Fields[-2].AP.N.read_bytes().count(b"Tj") == 2
    with pytest.raises(p.FillFailedError):
        _write(source, two, font=_font(missing=True), subset=subset)


def test_document_limits_and_encryption():
    data = build(_form(), 1)
    with pytest.raises(p.FillFailedError, match="encrypted"):
        p.EditSession(encrypt(data, user="x", owner="y"), password="y").add(p.Fill(REF, C)).apply()
    for name in ("max_pages", "max_bytes", "max_objects", "max_items_per_page"):
        with pytest.raises(p.LimitExceededError) as err:
            p.EditSession(data).add(p.Fill(REF, C)).apply(limits=p.Limits(**{name: 1}))
        assert err.value.limit == name


@pytest.mark.parametrize(
    "before,after",
    [
        (b"/I [ 0 2 ]", b"/I [ 1 2 ]"),
        (b"/I [ 0 2 ]", b"          "),
        (b"/TI 0", b"/TI 1"),
        (b"/V [ (r) (b) ]", b"/V [ (r) (g) ]"),
        (b"/DV (r)", b"/DV (b)"),
        (b"/DV (r)", b"/DV [r]"),
        (b"(Green)", b"(Other)"),
        (b"<426c7565> Tj", b"<426c7566> Tj"),
        (b"0.08 0.32 0.64 rg", b"0.08 0.32 0.54 rg"),
        (b"/BaseFont /Helvetica", b"/BaseFont /Courier  "),
        (b"/DV /West", b"/DV /East"),
    ],
)
def test_wrong_written_selection_or_appearance_fails(monkeypatch, before, after):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_fields

    def changed(*args):
        data = original(*args)
        assert before in data and len(before) == len(after)
        return data.replace(before, after)

    monkeypatch.setattr(QpdfDocument, "write_fields", changed)
    with pytest.raises(p.FillFailedError):
        _write(build(_form(MULTI), 1), (C, A))


@pytest.mark.parametrize("entry", [b"/V ", b"/DV ", b"/Opt [ [ "])
def test_export_bytes_survive_even_if_reencoding_would_decode_to_the_same_value(monkeypatch, entry):
    from pdfacts.backends.qpdf import QpdfDocument

    options = b"[[<feff0072>(Red)] [(g)(Green)] [(b)(Blue)]]"
    source = build(_form(options=options, initial=b"/DV <feff0072>"), 1)
    original = QpdfDocument.write_fields

    def changed(*args):
        data = original(*args)
        old = entry + b"<feff0072>"
        assert old in data
        return data.replace(old, entry + b"(r)       ")

    monkeypatch.setattr(QpdfDocument, "write_fields", changed)
    with pytest.raises(p.FillFailedError):
        _write(source, A)


@pytest.mark.parametrize("extra", [b"/I [1]", b"/TI 0", b"/Opt [(x)]"])
def test_ancestor_does_not_supply_choice_settings(extra):
    with pytest.raises(p.FillFailedError):
        _write(build(_form(0, inherited=extra), 1), B)


def test_too_many_rows_and_stream_limits():
    for n in (1700, 4097):
        options = b"[" + b" ".join(b"(%d)" % i for i in range(n)) + b"]"
        with pytest.raises(p.FillFailedError):
            _write(build(_form(0, options=options, initial=b"", height=30000), 1), ())
    objects = _form(existing=True)
    objects[103] = stream(b" " * 65537, FORM)
    with pytest.raises(p.FillFailedError):
        _write(build(objects, 1), B)


def test_different_list_widget_heights_have_a_shared_top_row():
    objects = _form(0, split=True)
    objects[102] = objects[102].replace(b"160 160]", b"160 118]")
    data = _write(build(objects, 1), C)
    _read(data, ("b",), [2], top=2, split=True)
    with p.open(data) as doc:
        for i in (0, 1):
            widget = p.widgets(doc, i)[-1]
            (ap,) = [a for a in p.appearances(doc, i, 65536) if a.annotation == widget.ref]
            assert ap.data.count(b"Tj") == 1 and b"<426c7565> Tj" in ap.data


def test_repeated_selection_is_stable_and_automatic_size_fits():
    objects = _form(MULTI, da=b"/Body 0 Tf", height=26, initial=b"")
    data = _write(build(objects, 1), (C, B, A))
    with p.open(data) as doc:
        field = p.fields(doc)[-1]
        assert field.value == ("r", "g", "b")
    assert _write(data, (A, B, C), field.ref) == data


@pytest.mark.parametrize("extra", [b"/XFA []", b"/SigFlags 1", b"/NeedAppearances true"])
def test_rewrite_refusals(extra):
    objects = _form()
    objects[1] = objects[1].replace(b"/Fields", extra + b" /Fields")
    with pytest.raises(p.FillFailedError):
        _write(build(objects, 1), A)


def test_order_of_equivalent_requests_does_not_create_a_conflict():
    source = build(_form(MULTI), 1)
    sess = p.EditSession(source).add(p.Fill(REF, (A, B))).add(p.Fill(REF, (B, A)))
    with p.open(sess.apply().data) as doc:
        assert p.fields(doc)[-1].value == ("r", "g")


@pytest.mark.parametrize("expire", [1, 2])
def test_choice_declaration_checks_observe_the_same_deadline(clock, monkeypatch, expire):
    from pdfacts.backends.qpdf import QpdfDocument

    called = 0
    original = QpdfDocument.choice_signature
    clock(lambda: 4.0 if called == expire else 0.0)

    def advance(*args, **kwargs):
        nonlocal called
        signature = original(*args, **kwargs)
        called += 1
        return signature

    monkeypatch.setattr(QpdfDocument, "choice_signature", advance)
    data = build(_form(MULTI), 1)
    with pytest.raises(p.LimitExceededError) as err:
        p.EditSession(data).add(p.Fill(REF, (C, A))).apply(limits=p.Limits(deadline_seconds=2))
    assert err.value.limit == "deadline_seconds" and called == expire
