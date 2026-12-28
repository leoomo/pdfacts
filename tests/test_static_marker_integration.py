"""Synthetic, independently ordered blank, marker and painted slots."""

import io
import zlib
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream
from test_flatten_page_group import GROUP, rgb
from test_flatten_static import FIRST, SECOND
from test_flatten_static_blank import snapshot
from test_static_appearances import MARK, marker
from test_static_device_group import ART
from test_static_marked import linked
from test_static_pipeline import packed_form
from test_static_text_resources import DEFAULTS, FORM, resources


def slots(*, siblings=False):
    o = linked()
    if not siblings:
        o[1] = o[1].replace(b"/Fields [13", b"/Fields [6 0 R 13")
        o[16] = b"[5 0 R]"
        o[6] = o[6].replace(b"/Parent 12 0 R", b"/FT /Tx /T (marker) /V ()")
    defaults = resources(absent=True)
    for key in (30, 31):
        o[key] = defaults[key]
    for key in (5, 6):
        o[key] = o[key].replace(b"/Rect", DEFAULTS + b" /Rect")
    o[6] = o[6].replace(b"/Rect", b"/AP << /N 32 0 R >> /Rect")
    # The editing and appearance scopes deliberately reuse the name F1.
    o[32] = marker(resources=b"/Resources << /Font << /F1 33 0 R >> >>")
    o[33] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>"
    return o


@pytest.mark.parametrize("packed", [True, False])
def test_empty_slots_keep_distinct_bindings_actions_and_positions(packed):
    o = slots()
    data = packed_form(o) if packed else build(o, 1)
    result = snapshot(data)
    assert result == snapshot(data)
    assert result.warnings == result.generated_appearances == ()
    loss = result.static_loss
    assert (loss.fields, loss.widgets, loss.blank_widgets, loss.unlinked_widgets) == (3, 3, 1, 0)
    assert loss.normalized_markers == (SECOND,)
    assert [(a.widget, a.event) for a in result.removed_actions] == [(FIRST, "K")]
    assert [(a.field.object_number, a.event) for a in loss.field_actions] == [(12, "K"), (12, "F")]
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        page = copy.pages[0].obj
        assert "/Annots" not in page and "/AcroForm" not in copy.Root
        assert copy.Root.OpenAction.D[0].objgen == page.objgen
        first, second = copy.Root.StructTreeRoot.K
        assert (first.K[0].MCID, first.K[1], first.K[2].MCID, second.K.MCID) == (3, 0, 2, 1)
        assert [x.objgen for x in copy.Root.StructTreeRoot.ParentTree.Nums[1]] == [
            first.objgen,
            second.objgen,
            first.objgen,
            first.objgen,
        ]
        assert (
            b"/Form << /MCID 1 >> BDC\nEMC\n"
            b"/Form << /MCID 2 >> BDC\nq 1 0 0 1 40 10 cm /PdfactsW0 Do Q\nEMC\n"
            b"/Form << /MCID 3 >> BDC\nq 1 0 0 1 70 10 cm /PdfactsW1 Do Q\nEMC\n"
            in page.Contents[-1].read_bytes()
        )
        saved = page.Resources.XObject.PdfactsW0
        assert saved.Subtype == q.Name.Form and saved.read_raw_bytes() == zlib.compress(MARK)
        assert saved.Resources.Font.F1.BaseFont == q.Name.Courier
        assert "/Font" not in page.Resources
        assert all(
            obj.get("/BaseFont") != q.Name.Helvetica and obj.get("/Type") != q.Name.Encoding
            for obj in copy.objects
            if isinstance(obj, q.Dictionary)
        )
        assert not copy.get_warnings()


def test_siblings_still_require_consistent_normal_appearance_presence():
    with pytest.raises(p.FlattenFailedError, match="mixed present and absent"):
        snapshot(packed_form(slots(siblings=True)))


@pytest.mark.parametrize("change", ["scope", "slot"])
def test_reopen_checks_the_actual_marker_scope_and_logical_slot(monkeypatch, change):
    write = QpdfDocument.write_flattened

    def altered(*args):
        result = write(*args)
        with q.open(io.BytesIO(result.data)) as doc:
            page = doc.pages[0].obj
            if change == "scope":
                page.Resources.XObject.PdfactsW0.Resources.Font.F1.BaseFont = q.Name.Helvetica
            else:
                # Both positions still belong to the same parent.
                children = doc.Root.StructTreeRoot.K[0].K
                children[0].MCID, children[2].MCID = 2, 3
            out = io.BytesIO()
            doc.save(out, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none)
        return replace(result, data=out.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", altered)
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed_form(slots()))


@pytest.mark.parametrize(
    "key,old,new",
    [
        (5, b"/Rect", b"/MK << /BG [1] >> /Rect"),
        (6, b"/Rect", b"/BS << /W 1 >> /Rect"),
        (6, b"/E1 31 0 R", b"/Other 30 0 R"),
        (6, b"/F1 30 0 R", b"/F1 32 0 R"),
        (6, b"/N 32 0 R", b"/N 32 0 R /D 32 0 R"),
        (13, b"/V ()", b"/DV (x)"),
        (21, b"/Obj 6 0 R", b"/Obj 5 0 R"),
        (31, b"90 /Z", b"255 /Z /Y"),
    ],
)
def test_either_empty_slot_can_stop_the_copy(key, old, new):
    o = slots()
    assert old in o[key]
    o[key] = o[key].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed_form(o))


@pytest.mark.parametrize("device", [False, True])
def test_only_typed_markers_may_use_a_verified_page_group(device):
    o = slots()
    o[3] = o[3].replace(b"/Parent", b"/Group 41 0 R /Parent")
    if device:
        o[41] = b"<< /S /Transparency /CS /DeviceRGB >>"
        o[17] = stream(ART, FORM)
    else:
        o[41] = GROUP
        o[42] = b"[/ICCBased 43 0 R]"
        o[43] = stream(rgb(), b"/N 3")
        # A plain typed marker on the last slot also requires an empty text owner.
        o[14] = b"<< /FT /Tx /T (last) /Kids [15 0 R] >>"
        o[17] = stream(MARK, FORM.replace(b"/ProcSet [/PDF]", b""))
    form = FORM.replace(b"/ProcSet [/PDF]", b"")
    o[32] = stream(MARK, form)
    result = snapshot(build(o, 1))
    assert result.static_loss.normalized_markers == ()
    assert result.static_loss.blank_widgets == 1
    o[32] = stream(MARK, form.replace(b"/Subtype /Form", b""))
    with pytest.raises(p.FlattenFailedError, match="ambiguous static marker binding"):
        snapshot(build(o, 1))
