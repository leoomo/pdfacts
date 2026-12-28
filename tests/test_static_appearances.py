"""Static appearance decisions from synthetic byte-built forms."""

import io
import zlib
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream
from test_flatten_compatible import REF, compatible, group, missing
from test_flatten_forms import _pixel, _shown
from test_flatten_static import FIRST, SECOND, form, static
from test_flatten_static_blank import PAPER, objects, packed, snapshot
from test_static_revisions import update

MARK = b" /Tx BMC\r\nEMC\n"
RES = b"/Resources << /ProcSet [/PDF] /Font << /F 16 0 R >> >>"
FONT = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
BBOX = b"/BBox [0 0 20 20]"


def marker(body=MARK, extra=b"", resources=RES):
    return stream(zlib.compress(body), BBOX + b" /Filter /FlateDecode " + resources + b" " + extra)


def marked():
    o = objects()
    o[5] = o[5].replace(b"/V (value-sentinel)", b"/V () /DV <> /MK << >>")
    o[16] = FONT
    o[17] = marker()
    return o


@pytest.mark.parametrize("kind", ["conventional", "packed", "incremental"])
def test_empty_marker_preserves_stored_bytes_resources_and_input_identity(kind):
    o = marked()
    data = build(o, 1) if kind == "conventional" else packed(o)
    if kind == "incremental":
        data = update(packed({**o, 5: o[5].replace(b"/V ()", b"/V (prior)")}), o[5])
    result = snapshot(data)
    assert result == snapshot(data)
    assert result.static_loss.normalized_markers == (FIRST,)
    assert result.static_loss.blank_widgets == 1
    assert result.warnings == result.generated_appearances == ()
    assert [(x.widget, x.event) for x in result.removed_actions] == [
        (FIRST, "K"),
        (FIRST, "F"),
        (SECOND, "F"),
    ]
    with q.open(io.BytesIO(data)) as original:
        assert "/Subtype" not in original.pages[0].Annots[0].AP.N
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        pg = copy.pages[0]
        saved = pg.Resources.XObject.PdfactsW0
        assert saved.Subtype == q.Name.Form
        assert saved.read_raw_bytes() == zlib.compress(MARK) and saved.read_bytes() == MARK
        assert list(saved.BBox) == [0, 0, 20, 20]
        assert saved.Resources.Font.F.BaseFont == q.Name.Helvetica
        assert b"1 0 0 1 10 10 cm /PdfactsW0 Do" in pg.Contents[-1].read_bytes()
        assert "/Annots" not in pg.obj and not copy.get_warnings()


def test_only_static_may_normalize_and_typed_forms_are_unchanged():
    o = form(False)
    o[8] = marker(resources=b"/Resources << >>")
    for mode in ("strict", "compatible"):
        with pytest.raises(p.FlattenFailedError, match="unsupported Form XObject"):
            p.EditSession(build(o, 1)).add(p.FlattenForms(mode=mode)).apply()
    assert static(o).static_loss.normalized_markers == (SECOND,)
    o[8] = marker(extra=b"/Subtype /Form", resources=b"/Resources << >>")
    assert static(o).static_loss.normalized_markers == ()


def test_empty_marker_preserves_background_and_neighbouring_paint():
    # No actions or navigation on this synthetic input.
    o = form(False)
    o[3] = o[3].replace(b"/Annots", b"/Contents 4 0 R /Annots")
    o[4] = stream(PAPER)
    o[8] = marker(resources=b"/Resources << >>")
    before = _shown(build(o, 1))
    with p.open(static(o).data) as copy:
        after = copy.pages[0].render(pixel_format="rgb", scale=1)
    for x in range(100):
        for y in range(50):
            expected = (0, 0, 255) if 10 <= x < 30 and 10 <= y < 30 else (0, 255, 255)
            assert before.getpixel((x, 49 - y)) == expected
            assert _pixel(after, x, y) == expected


def test_marker_does_not_skip_limits_or_permit_unbounded_resources():
    for data in (build(marked(), 1), packed(marked())):
        for name in (
            "max_items_per_page",
            "max_content_bytes_per_page",
            "max_objects",
            "max_bytes",
        ):
            with pytest.raises(p.LimitExceededError):
                p.EditSession(data).add(p.FlattenForms(mode="static")).apply(
                    limits=p.Limits(**{name: 1})
                )
    names = b" ".join(b"/F%d 16 0 R" % n for n in range(17))
    with pytest.raises(p.FlattenFailedError):
        static({**marked(), 17: marker(resources=RES.replace(b"/F 16 0 R", names))})


def test_untyped_marker_requires_exclusive_ownership_even_between_siblings():
    o = linked_pair()
    o[6] = o[6].replace(b"/N 8 0 R", b"/N 7 0 R")
    with pytest.raises(p.FlattenFailedError):
        static(o)


def linked_pair():
    o = form(False)
    o[1] = (
        o[1]
        .replace(b"/Fields [6 0 R 5 0 R]", b"/Fields [13 0 R]")
        .replace(
            b"/Pages",
            b"/StructTreeRoot 20 0 R /MarkInfo << /Marked true >> /OpenAction 23 0 R /Pages",
        )
    )
    o[3] = o[3].replace(b"/Parent", b"/StructParents 0 /Parent")
    o.update(
        {
            5: b"<< /Subtype /Widget /F 4 /Parent 13 0 R /StructParent 1 "
            b"/Rect [10 10 30 30] /AP << /N 7 0 R >> >>",
            6: b"<< /Subtype /Widget /F 4 /Parent 13 0 R /StructParent 2 "
            b"/Rect [50 10 70 30] /AP << /N 8 0 R >> >>",
            7: marker(resources=b"/Resources << >>").replace(b"/FlateDecode", b"[/FlateDecode]"),
            8: stream(MARK, BBOX + b" /Resources << >>"),
            13: b"<< /FT /Tx /T (pair) /V () /Kids [6 0 R 5 0 R] >>",
            20: b"<< /Type /StructTreeRoot /K [22 0 R 21 0 R] "
            b"/ParentTree << /Nums [0 [] 1 21 0 R 2 22 0 R] >> >>",
            21: b"<< /S /Form /P 20 0 R /K << /Type /OBJR /Pg 3 0 R /Obj 5 0 R >> >>",
            22: b"<< /S /Form /P 20 0 R /K << /Type /OBJR /Pg 3 0 R /Obj 6 0 R >> >>",
            23: b"<< /S /GoTo /D [3 0 R /Fit] >>",
        }
    )
    return o


def test_siblings_keep_logical_positions_page_order_and_opening_view():
    result = static(linked_pair())
    loss = result.static_loss
    assert (loss.fields, loss.widgets, loss.blank_widgets) == (1, 2, 0)
    assert loss.normalized_markers == (FIRST, SECOND)
    with q.open(io.BytesIO(result.data)) as copy:
        page = copy.pages[0]
        tree = copy.Root.StructTreeRoot
        assert [x.K.MCID for x in tree.K] == [1, 0]
        assert all(x.K.Type == q.Name.MCR and x.K.Pg.objgen == page.obj.objgen for x in tree.K)
        assert [x.objgen for x in tree.ParentTree.Nums[1]] == [tree.K[1].objgen, tree.K[0].objgen]
        assert copy.Root.OpenAction.D[0].objgen == page.obj.objgen
        assert copy.Root.OpenAction.D[1] == q.Name.Fit
        assert page.Resources.XObject.PdfactsW0.read_raw_bytes() == zlib.compress(MARK)
        assert page.Resources.XObject.PdfactsW1.read_raw_bytes() == MARK
        assert not copy.get_warnings()


@pytest.mark.parametrize("value", [b"/V (x)", b"/DV (x)", b"/V null", b"/Ff 8192"])
def test_marker_depends_on_actual_parent(value):
    o = linked_pair()
    o[13] = o[13].replace(b"/V ()", value)
    with pytest.raises(p.FlattenFailedError):
        static(o)


def test_normalized_marker_receipt_has_unique_ordered_input_widgets():
    result = static(form(False))
    loss = result.static_loss
    assert loss.normalized_markers == ()
    with pytest.raises(TypeError):
        replace(loss, normalized_markers=[FIRST])
    with pytest.raises(TypeError):
        replace(loss, normalized_markers=(1,))
    for refs in ((SECOND, FIRST), (FIRST, FIRST), (FIRST, replace(SECOND, object_number=5))):
        with pytest.raises(ValueError):
            replace(loss, normalized_markers=refs)
    with pytest.raises(ValueError):
        replace(loss, blank_widgets=2, normalized_markers=(FIRST,))
    with pytest.raises(ValueError):
        replace(
            result, static_loss=replace(loss, normalized_markers=(replace(FIRST, page_index=1),))
        )


@pytest.mark.parametrize("change", ["absent", "wrong", "duplicate"])
def test_marker_receipt_must_match_the_plan(monkeypatch, change):
    save = QpdfDocument.write_flattened

    def changed(*args):
        result = save(*args)
        (item,) = result.normalized
        entries = {
            "absent": (),
            "wrong": (item._replace(widget=(6, 0)),),
            "duplicate": (item, item),
        }
        return replace(result, normalized=entries[change])

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        static(marked())


def test_missing_off_has_a_viewer_edge_beyond_the_box_and_no_pressed_fill():
    # Inert synthetic form. The page is cyan, On is red and pressed Off is yellow.
    o = missing()
    shown = _shown(build(o, 1))
    cyan = (0, 255, 255)
    assert shown.getpixel((90, 40)) == shown.getpixel((81, 40)) == cyan
    assert shown.getpixel((79, 40)) != cyan
    assert shown.getpixel((80, 40)) != cyan
    assert compatible(o).generated_appearances == (REF,)
    decorated = missing(b"/BS << /W 2 >> /MK << /BC [1 0 0] /BG [1] >>")
    for case in (o, missing(b"", b""), group(both=False)):
        assert len(static(case).generated_appearances) == 1
    for case in (decorated, group()):
        with pytest.raises(p.FlattenFailedError, match="normal appearance"):
            static(case)


def test_marker_is_not_a_container_for_more_flate_data():
    m = stream(zlib.compress(MARK) + zlib.compress(b"q Q"), BBOX + b" /Filter /FlateDecode " + RES)
    with pytest.raises(p.FlattenFailedError):
        static({**marked(), 17: m})


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"/Tx BMC",
        b"/Tx BMC EMC q Q",
        b"/Tx BMC (x) Tj EMC",
        b"/Tx BMC EMC % ignored",
        b"/Tx BMC 0 g 0 0 4 4 re f EMC",
        b"/Tx BMC\x0bEMC",
        b"/Other BMC EMC",
        b" " * 244 + MARK,
    ],
)
def test_untyped_content_is_never_assumed_blank(body):
    with pytest.raises(p.FlattenFailedError):
        static({**marked(), 17: marker(body)})


@pytest.mark.parametrize(
    "extra",
    [
        b"/Subtype null",
        b"/Subtype 99 0 R",
        b"/Subtype /Image",
        b"/Type /Other",
        b"/Group << >>",
        b"/Matrix [1 0 0 0 0 0]",
        b"/BBox [0 0 0 0]",
        b"/DecodeParms << >>",
        b"/OC 16 0 R",
    ],
)
def test_marker_stream_requires_unambiguous_declarations(extra):
    with pytest.raises(p.FlattenFailedError):
        static({**marked(), 17: marker(extra=extra)})


@pytest.mark.parametrize(
    "resources",
    [
        b"",
        b"/Resources null",
        b"/Resources << /XObject << >> >>",
        b"/Resources << /Font << /F 17 0 R >> >>",
        b"/Resources << /Font << /F null >> >>",
        b"/Resources << /ProcSet [/ImageB] >>",
        b"/Resources << /Font << /F 16 0 R /#46 16 0 R >> >>",
    ],
)
def test_unproven_marker_resources(resources):
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed({**marked(), 17: marker(resources=resources)}))


@pytest.mark.parametrize(
    "old,new",
    [
        (b"/V ()", b"/V (x)"),
        (b"/DV <>", b"/DV (x)"),
        (b"/V ()", b"/V <feff>"),
        (b"/FT /Tx", b"/FT /Ch"),
        (b"/MK << >>", b"/MK << /BG [1] >>"),
        (b"/MK << >>", b"/BS << /W 1 >>"),
        (b"/MK << >>", b"/Border [0 0 0]"),
        (b"/MK << >>", b"/Ff 8192"),
        (b"/MK << >>", b"/Ff 16777216"),
        (b"/N 17 0 R", b"/N 17 0 R /D 17 0 R"),
        (b"/N 17 0 R", b"/N 17 0 R /R null"),
        (b"/AA", b"/AS null /AA"),
        (b"/K 10 0 R", b"/U 10 0 R"),
    ],
)
def test_widget_ownership_and_visible_information_still_matter(old, new):
    o = marked()
    assert old in o[5]
    o[5] = o[5].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed(o))


def test_unlisted_and_retained_aliases_cannot_gain_a_subtype():
    o = marked()
    for alias in (b"<< /Other 17 0 R >>", b"[17 0 R]"):
        with pytest.raises(p.FlattenFailedError):
            static({**o, 20: alias})
    o[3] = o[3].replace(b"/Annots", b"/Other 17 0 R /Annots")
    with pytest.raises(p.FlattenFailedError):
        static(o)


@pytest.mark.parametrize("change", ["type", "content", "font", "placement"])
def test_actual_static_marker_must_survive_save(monkeypatch, change):
    save = QpdfDocument.write_flattened

    def changed(*args):
        result = save(*args)
        with q.open(io.BytesIO(result.data)) as doc:
            pg = doc.pages[0]
            m = pg.Resources.XObject.PdfactsW0
            if change == "type":
                del m["/Subtype"]
            elif change == "content":
                m.write(b"0 0 10 10 re f")
            elif change == "font":
                m.Resources.Font.F.BaseFont = q.Name.Courier
            else:
                pg.Contents[-1].write(b"\nn Q\n")
            out = io.BytesIO()
            doc.save(out, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none)
        return replace(result, data=out.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        static(marked())
