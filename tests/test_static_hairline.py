"""Static checkbox hairlines on synthetic forms. No document actions run."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream
from test_flatten_compatible import REF, compatible, group, missing
from test_flatten_pressed import pressed
from test_flatten_static import BOX, FIRST, SECOND, form, static
from test_flatten_static_blank import objects, packed, snapshot

EDGE = b"q 0 w 0.666667 G 80 10 20 20 re S Q\n"
PAIR = b"/D << /Off 11 0 R /Done 8 0 R >>"


def mixed(*, screen=False):
    o = form(False)
    o[3] = o[3].replace(b"/Annots", b"/Contents 4 0 R /Annots")
    o[4] = stream(b"0 1 1 rg 0 0 100 50 re f 2 0 0 2 80 70 cm 0 0 3 3 re W n")
    if screen:
        o[5] = o[5].replace(b"/F 4", b"/F 0")
    o[6] = missing()[6].replace(b"80 10 100 30", b"50 10 70 30").replace(b"7 0 R", b"8 0 R")
    o[11] = missing()[11]
    return o


@pytest.mark.parametrize("attrs", [b"", b"/V /Off", b"/DV /Off /V /Off", b"/MK << /CA (4) /R 0 >>"])
@pytest.mark.parametrize("extra", [b"", PAIR, b"/R << /Off 11 0 R >>"])
def test_explicit_off_is_a_page_hairline_in_its_own_slot(attrs, extra):
    o = missing(attrs, extra)
    data = build(o, 1)
    result = snapshot(data)
    assert result == snapshot(data) and not result.warnings
    assert result.generated_appearances == (REF,)
    assert result.static_loss.blank_widgets == 1
    assert result.static_loss.normalized_markers == result.static_loss.screen_only_widgets == ()
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        page = doc.pages[0]
        assert page.Contents[-1].read_bytes() == b"\nn Q\n" + EDGE
        assert not len(page.Resources.XObject)
        assert "/AcroForm" not in doc.Root and len(page.Annots) == 1
    for op in (p.FlattenForms(), p.FlattenForms(mode="strict")):
        with pytest.raises(p.FlattenFailedError, match="normal appearance"):
            p.EditSession(data).add(op).apply()
    assert EDGE not in compatible(o).data


def test_saved_off_wins_even_with_a_pressed_drawing():
    result = static(pressed(normal=True))
    assert not result.generated_appearances and EDGE not in result.data
    with q.open(io.BytesIO(result.data)) as doc:
        assert doc.pages[0].Resources.XObject.PdfactsW0.read_bytes() == b"0 0 1 rg 0 0 20 20 re f"


@pytest.mark.parametrize("name", [b"Selected", b"Light#20blue", b"#E4#FF"])
def test_same_unused_name_in_direct_maps_is_matched_as_bytes(name):
    o = missing(extra=PAIR)
    o[6] = o[6].replace(b"Done", name)
    assert static(o).generated_appearances == (REF,)


@pytest.mark.parametrize("different", [False, True])
@pytest.mark.parametrize("both", [False, True])
def test_tagged_siblings_with_reversed_kids_preserve_actual_mark_positions(different, both):
    o = group(both=both, different=different)
    o[4] = o[4].replace(b"/Rotate 90", b"")
    o[12] = o[12].replace(b"/F 68", b"/F 4")
    result = static(o)
    refs = (
        replace(REF, annotation_index=1, object_number=11),
        replace(REF, page_index=1, annotation_index=0, object_number=12),
    )
    assert result.generated_appearances == (refs if both else refs[:1])
    with q.open(io.BytesIO(result.data)) as doc:
        for i, rect in enumerate((b"20 10 40 60", b"50 20 20 40")):
            before = b"\nn Q\n/Form << /MCID %d >> BDC\n" % (2 + i)
            body = b"q 0 w 0.666667 G " + rect + b" re S Q\n"
            if i and not both:
                body = b"q 1 0 0 2 50 20 cm /PdfactsW1 Do Q\n"
            assert doc.pages[i].Contents[-1].read_bytes() == before + body + b"EMC\n"
    o[10] = o[10].replace(b"/Kids", b"/DV /Other /Kids")
    with pytest.raises(p.FlattenFailedError):
        static(o)


@pytest.mark.parametrize("compress", [True, False])
def test_actions_stay_in_their_own_order_and_never_own_a_drawing(compress):
    o = objects()
    o[6] = (
        missing(extra=b"")[6].replace(b"80 10 100 30", b"50 10 70 30").replace(b"7 0 R", b"17 0 R")
    )
    del o[12]
    if compress:
        o[12] = b"<< >>"
    data = packed(o) if compress else build(o, 1)
    result = snapshot(data)
    assert result.generated_appearances == (SECOND,)
    assert [(a.widget, a.event) for a in result.removed_actions] == [(FIRST, "K"), (FIRST, "F")]
    assert result.static_loss.widgets == 2 and result.static_loss.blank_widgets == 0
    for ref in (FIRST, replace(SECOND, object_number=5), replace(SECOND, annotation_index=0)):
        with pytest.raises(ValueError):
            replace(result, generated_appearances=(ref,))
    with pytest.raises(ValueError):
        replace(result, removed_actions=result.removed_actions[::-1])
    with pytest.raises(ValueError):
        replace(result, static_loss=replace(result.static_loss, blank_widgets=2))
    for key in ("normalized_markers", "screen_only_widgets"):
        with pytest.raises(ValueError):
            replace(result, static_loss=replace(result.static_loss, **{key: (SECOND,)}))


@pytest.mark.parametrize(
    "attrs",
    [
        b"/V /Done",
        b"/DV /Done",
        b"/V null",
        b"/DV (Off)",
        b"/V 99 0 R",
        b"/V /Off /V /Off",
        b"/Ff 1",
        b"/Ff 32768",
        b"/Ff 65536",
        b"/Opt [(one)]",
        b"/Border [0 0 0]",
        b"/BS << >>",
        b"/BS << /W 1 >>",
        b"/MK << /BC [] >>",
        b"/MK << /BG [1] >>",
        b"/MK << /R 90 >>",
        b"/MK << /I 7 0 R >>",
        b"/AA null",
        b"/A << /S /ResetForm >>",
        b"/P 2 0 R",
    ],
)
def test_conflicting_or_unproved_declarations_refuse(attrs):
    with pytest.raises(p.FlattenFailedError):
        static(missing(attrs))


@pytest.mark.parametrize(
    "old,new",
    [
        (b"/AS /Off", b""),
        (b"/AS /Off", b"/AS /Other"),
        (b"/F 4", b"/F 68"),
        (b"/F 4", b"/F 0"),
        (b"/Done 7 0 R", b""),
        (b"/Done 7 0 R", b"/Done 7 0 R /Off null"),
        (b"/Done 7 0 R", b"/Done 7 0 R /Other 8 0 R"),
        (b"/Done", b"/" + b"x" * 86),
        (b"/Done 7 0 R", b"/Done null"),
        (b"/Off 11 0 R", b"/Off null"),
        (b"80 10 100 30", b"70.5 10 100 30"),
        (b"80 10 100 30", b"80 10 109.9 30"),
        (b"80 10 100 30", b"80 0.8 100 30"),
        (b"80 10 100 30", b"80.0000001 10 100 30"),
        (b"80 10 100 30", b"80.0000000000000001 10 100 30"),
    ],
)
def test_state_rectangle_and_clearance_are_required(old, new):
    o = missing()
    assert old in o[6]
    o[6] = o[6].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        static(o)


@pytest.mark.parametrize(
    "extra",
    [
        b"/Rotate 90",
        b"/UserUnit 2",
        b"/CropBox [0 0 100 30]",
        b"/Group << /S /Transparency /CS /DeviceRGB >>",
    ],
)
def test_unsupported_page_conditions(extra):
    o = missing()
    o[3] = o[3][:-2] + extra + b" >>"
    with pytest.raises(p.FlattenFailedError):
        static(o)


def test_no_colour_override_or_excessive_generated_work():
    o = missing(extra=b"")
    for value in (b"/DeviceGray", b"null"):
        o[3] = missing()[3].replace(
            b"/Resources << >>", b"/Resources << /ColorSpace << /DefaultGray " + value + b" >> >>"
        )
        with pytest.raises(p.FlattenFailedError):
            static(o)
    o = missing(extra=b"")
    o[7] = stream(b" " * (8 * 1024 * 1024 - len(EDGE) + 1), BOX)
    with pytest.raises(p.FlattenFailedError, match="excessive page appearance bytes"):
        static(o)


@pytest.mark.parametrize("fault", ["shift", "remove", "width", "owner", "start", "end", "receipt"])
def test_saved_interval_and_binding_are_required_even_with_a_second_copy(monkeypatch, fault):
    original = QpdfDocument.write_flattened
    o = missing()
    o[4] = stream(EDGE)

    def change(*args):
        result = original(*args)
        ((binding, art),) = result.generated
        if fault in ("shift", "remove", "width"):
            prefix, rest = result.data.rsplit(EDGE, 1)
            assert EDGE in prefix
            changed = {
                "shift": EDGE.replace(b"80", b"81"),
                "remove": b" " * len(EDGE),
                "width": EDGE.replace(b"0 w", b"1 w"),
            }[fault]
            return replace(result, data=prefix + changed + rest)
        if fault == "receipt":
            return replace(result, generated=())
        if fault == "owner":
            binding = binding._replace(widget=(5, 0))
        else:
            binding = binding._replace(**{fault: getattr(binding, fault) + 1})
        return replace(result, generated=((binding, art),))

    monkeypatch.setattr(QpdfDocument, "write_flattened", change)
    with pytest.raises(p.FlattenFailedError):
        static(o)


def repeated():
    """Two hairlines with a saved placement between them, all on one page."""
    o = mixed()
    o[1] = o[1].replace(b"/Fields [", b"/Fields [12 0 R ")
    o[3] = o[3].replace(b"[5 0 R 6 0 R]", b"[12 0 R 5 0 R 6 0 R]")
    o[12] = o[6].replace(b"(mark)", b"(other)").replace(b"50 10 70 30", b"75 10 95 30")
    return o


def test_separate_intervals_interleaved_with_actual_ink():
    o = repeated()
    answer = static(o)
    assert answer.generated_appearances == (replace(FIRST, object_number=12), REF)
    first = EDGE.replace(b"80", b"75")
    last = EDGE.replace(b"80", b"50")
    with q.open(io.BytesIO(answer.data)) as doc:
        page = doc.pages[0]
        assert (
            page.Contents[-1].read_bytes()
            == b"\nn Q\n" + first + b"q 1 0 0 1 10 10 cm /PdfactsW0 Do Q\n" + last
        )
        assert list(page.Resources.XObject.keys()) == ["/PdfactsW0"]
    with pytest.raises(ValueError):
        replace(answer, generated_appearances=answer.generated_appearances[::-1])
    o[12] = o[12].replace(b"75 10 95 30", b"71.5 10 91.5 30")
    with pytest.raises(p.FlattenFailedError, match="overlap"):
        static(o)


@pytest.mark.parametrize("view", [b"/D", b"/R"])
@pytest.mark.parametrize(
    "states",
    [
        b"<< /Other 7 0 R >>",
        b"<< /Off 11 0 R /Done 11 0 R >>",
        b"<< /Off 11 1 R >>",
        b"<< /Done 8 0 R /Done 8 0 R >>",
        b"11 0 R",
        b"null",
    ],
)
def test_unverified_alternatives_never_support_inference(view, states):
    with pytest.raises(p.FlattenFailedError):
        static(missing(extra=view + b" " + states))


def test_generation_cannot_take_a_value_from_an_extra_parent():
    o = missing()
    o[1] = o[1].replace(b"6 0 R", b"20 0 R")
    o[20] = b"<< /T (ancestor) /V /Off /Kids [6 0 R] >>"
    o[6] = o[6].replace(b"/T (mark)", b"/Parent 20 0 R /T (mark)")
    with pytest.raises(p.FlattenFailedError):
        static(o)
