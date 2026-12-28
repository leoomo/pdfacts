"""Constructed screen-only text and shared printable artwork. No actions run."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build
from test_flatten_static import FIRST, SECOND, form
from test_flatten_static_blank import snapshot
from test_static_parent_metadata import encode, grouped


def screen(flags=b""):
    o = form(False)
    o[5] = o[5].replace(b"/F 4", flags)
    o[6] = o[6].replace(b"/N 8", b"/N 7")
    return o


@pytest.mark.parametrize("flags", [b"", b"/F 0"])
def test_layer_controls_one_use_of_shared_artwork(flags):
    data = build(screen(flags), 1)
    result = snapshot(data)
    assert snapshot(data) == result and data == build(screen(flags), 1)
    assert result.static_loss.screen_only_widgets == (FIRST,)
    assert result.generated_appearances == result.static_loss.normalized_markers == ()
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        page = doc.pages[0].obj
        assert "/Annots" not in page and "/AcroForm" not in doc.Root
        oc = doc.Root.OCProperties
        (layer,) = oc.OCGs
        assert layer.Usage.Print.PrintState == q.Name.OFF
        assert layer.Usage.View.ViewState == q.Name.ON
        assert layer.objgen == page.Resources.Properties.PdfactsScreen.objgen
        assert oc.D.BaseState == q.Name.ON
        assert [x.Event for x in oc.D.AS] == [q.Name.View, q.Name.Print]
        assert all(
            x.OCGs[0].objgen == layer.objgen and list(x.Category) == [x.Event] for x in oc.D.AS
        )
        resources = page.Resources.XObject
        assert resources.PdfactsW0.objgen == resources.PdfactsW1.objgen
        assert (
            b"/OC /PdfactsScreen BDC\nq 1 0 0 1 10 10 cm /PdfactsW0 Do Q\nEMC\n"
            b"q 1 0 0 1 50 10 cm /PdfactsW1 Do Q\n" in page.Contents[-1].read_bytes()
        )
        assert not doc.get_warnings()


@pytest.mark.parametrize("packed", [False, True])
def test_declaration_order_does_not_determine_visibility(packed):
    o = grouped()
    o[12] = o[12].replace(b"/F 4", b"")
    for n in (5, 6):
        o[n] = o[n].replace(b"/F 4", b"/F 0")
    result = snapshot(encode(o, packed))
    assert result.static_loss.screen_only_widgets == (FIRST, SECOND)


@pytest.mark.parametrize("flags", [b"/F 2", b"/F 64", b"/F 128", b"/F 0.0", b"/F null", b"/F true"])
def test_never_infer_screen_only_from_other_flags(flags):
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(screen(flags), 1))


@pytest.mark.parametrize("mode", [None, "strict", "compatible"])
def test_ordinary_modes_still_reject_screen_only(mode):
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    with pytest.raises(p.FlattenFailedError):
        p.EditSession(build(screen(), 1)).add(op).apply()


@pytest.mark.parametrize("target", ["catalog", "layer", "resource", "usage", "scope", "alias"])
def test_changed_optional_content_fails_on_reopen(monkeypatch, target):
    write = QpdfDocument.write_flattened
    calls = []

    def change(*args):
        written = write(*args)
        with q.open(io.BytesIO(written.data), attempt_recovery=False) as doc:
            layer = doc.Root.OCProperties.OCGs[0]
            page = doc.pages[0].obj
            if target == "catalog":
                del doc.Root["/OCProperties"]
            elif target == "layer":
                layer.Usage.Print.PrintState = q.Name.ON
            elif target == "resource":
                page.Resources.Properties.PdfactsScreen = doc.make_indirect(q.Dictionary(layer))
            elif target == "usage":
                doc.Root.OCProperties.D.AS = q.Array()
            elif target == "scope":
                s = page.Contents[-1]
                s.write(
                    s.read_bytes().replace(b"/OC /PdfactsScreen BDC\n", b"").replace(b"EMC\n", b"")
                )
            else:
                doc.Root.Extra = layer
            out = io.BytesIO()
            doc.save(out, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none)
            calls.append(True)
            return replace(written, data=out.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", change)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(screen(), 1))
    assert calls == [True]


def test_tagged_shared_appearance_keeps_both_reading_positions():
    from test_flatten_tagged import tagged

    o = tagged()
    o[11] = o[11].replace(b"/F 4", b"")
    out = snapshot(build(o, 1))
    (target,) = out.static_loss.screen_only_widgets
    assert (target.page_index, target.annotation_index, target.object_number) == (0, 1, 11)
    with q.open(io.BytesIO(out.data), attempt_recovery=False) as doc:
        first, second = doc.pages
        assert b"/Form << /MCID 2 >> BDC\n/OC /PdfactsScreen BDC" in first.Contents[-1].read_bytes()
        assert b"/OC " not in second.Contents[-1].read_bytes()
        kids = doc.Root.StructTreeRoot.K.K
        assert kids[1].K[0].MCID == 3 and kids[-1].K.MCID == 2


@pytest.mark.parametrize(
    "extra", [b"/OCProperties << >>", b"/Other << /Type /OCG >>", b"/Other << /Type /OCMD >>"]
)
def test_screen_only_never_combines_with_existing_layers(extra):
    o = screen()
    o[1] = o[1].replace(b"/Pages", extra + b" /Pages")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_screen_does_not_replace_a_property_or_upgrade_the_file():
    o = screen()
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1).replace(b"%PDF-1.7", b"%PDF-1.4"))
    o[3] = o[3].replace(
        b"/Resources << >>", b"/Resources << /Properties << /PdfactsScreen << >> >> >>"
    )
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_screen_receipt_excludes_markers_and_duplicates():
    loss = snapshot(build(screen(), 1)).static_loss
    with pytest.raises(TypeError):
        replace(loss, screen_only_widgets=[FIRST])
    with pytest.raises(ValueError):
        replace(loss, screen_only_widgets=(FIRST, FIRST))
    with pytest.raises(ValueError):
        replace(loss, normalized_markers=(FIRST,))
