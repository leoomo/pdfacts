"""Constructed widget lists with the same targets but different owners (#405)."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, build_with_object_stream
from test_flatten_static import BLUE, FIRST, static
from test_flatten_static_blank import objects, snapshot
from test_static_appearances import MARK, marked
from test_static_navigation import navigation
from test_static_pipeline import nested
from test_static_revisions import update

ORDER = b"[5 0 R 6 0 R]"


def source(o, storage):
    if storage == "plain":
        return build(o, 1)
    o = o.copy()
    members = [(n, o.pop(n)) for n in (1, 5, 6, 10, 11, 12, 14)]
    data = build_with_object_stream(
        o, members, {n: i for i, (n, _) in enumerate(members)}, 1, deflate=True
    )
    return update(data, objects()[5]) if storage == "revision" else data


@pytest.mark.parametrize("storage", ["plain", "packed", "revision"])
@pytest.mark.parametrize("indirect", [True, False])
def test_unreferenced_copy_of_all_page_widgets(storage, indirect):
    o = objects()
    if indirect:
        o[3] = o[3].replace(ORDER, b"13 0 R")
        o[13] = ORDER
    o[14] = ORDER
    data = source(o, storage)
    result = snapshot(data)
    assert snapshot(data) == result and data == source(o, storage)
    assert result.static_loss == p.StaticLoss(
        fields=2,
        widgets=2,
        alternate_names=1,
        blank_widgets=1,
        unlinked_widgets=0,
        field_actions=(),
        discarded_widget_lists=1,
    )
    assert len(result.removed_actions) == 3
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        page = copy.pages[0].obj
        assert "/Annots" not in page and "/AcroForm" not in copy.Root
        assert page.Resources.XObject.PdfactsW0.read_bytes() == BLUE
        # The writer may move the inherited media box to an indirect array.
        for value in copy.objects:
            if isinstance(value, q.Array):
                assert value.objgen == page.MediaBox.objgen
                assert list(value) == [0, 0, 100, 50]
        assert not copy.get_warnings()


def test_preserve_tagged_tree_and_separate_field_owners():
    o = nested()
    o[25] = b"[5 0 R 6 0 R 15 0 R]"
    result = static(o)
    assert result.static_loss.discarded_widget_lists == 1
    assert result.static_loss.fields == 2 and result.static_loss.widgets == 3
    assert len(result.static_loss.field_actions) == 2
    with q.open(io.BytesIO(result.data)) as copy:
        assert copy.Root.StructTreeRoot.K.Pg.objgen == copy.pages[0].obj.objgen
        assert copy.Root.StructTreeRoot.K.K == 0


@pytest.mark.parametrize("storage", ["plain", "packed", "revision"])
@pytest.mark.parametrize("pointer", [b"[14 0 R]", b"<< /Other 14 0 R >>", b"[[14 0 R]]"])
def test_even_an_unused_object_referencing_the_list_is_an_owner(storage, pointer):
    o = {**objects(), 14: ORDER, 15: pointer}
    with pytest.raises(p.FlattenFailedError, match="ownership"):
        snapshot(source(o, storage))


@pytest.mark.parametrize(
    "other",
    [
        b"[5 0 R]",
        b"[6 0 R 5 0 R]",
        b"[5 0 R 5 0 R]",
        b"[5 0 R 6 0 R 5 0 R]",
        b"[5 0 R null]",
        b"[5 0 R 17 0 R]",
        b"[5 0 R 10 0 R]",
        b"[[5 0 R 6 0 R]]",
        b"<< /Annots [5 0 R 6 0 R] >>",
        b"[5 0 R 00000000006 0 R]",
    ],
)
def test_other_edges_remain_unaccounted_for(other):
    with pytest.raises(p.FlattenFailedError):
        static({**objects(), 14: other})


@pytest.mark.parametrize(
    "extra",
    [
        ORDER,
        b"[5 0 R]",
        b"<< /Type /Sig >>",
        b"<< /S /Launch /F (unopened) >>",
    ],
)
def test_extra_lists_do_not_excuse_another_reference_or_action(extra):
    with pytest.raises(p.FlattenFailedError):
        static({**objects(), 14: ORDER, 15: extra})


def test_one_complete_list_per_page_but_no_mixed_or_cross_page_list():
    o = objects()
    o[2] = o[2].replace(b"3 0 R]", b"3 0 R 13 0 R]").replace(b"/Count 1", b"/Count 2")
    o[13] = o[3].replace(ORDER, b"[6 0 R]").replace(b"/Contents 4 0 R", b"")
    o[3] = o[3].replace(ORDER, b"[5 0 R]")
    assert static(o).static_loss.discarded_widget_lists == 0
    with pytest.raises(p.FlattenFailedError, match="ownership"):
        static({**o, 14: ORDER})
    assert static({**o, 14: b"[5 0 R]", 15: b"[6 0 R]"}).static_loss.discarded_widget_lists == 2


def test_a_live_indirect_page_or_field_array_is_not_a_discarded_list():
    o = objects()
    o[3] = o[3].replace(ORDER, b"13 0 R")
    o[13] = o[14] = ORDER
    o[1] = o[1].replace(b"[6 0 R 5 0 R]", b"14 0 R")
    loss = static(o).static_loss
    assert loss.discarded_widget_lists == 0
    with pytest.raises(TypeError):
        replace(loss, discarded_widget_lists=True)
    for count in (-1, 3):
        with pytest.raises(ValueError):
            replace(loss, discarded_widget_lists=count)


@pytest.mark.parametrize("target", [b"14 0 R", b"[14 0 R]", b"<< /Entries 14 0 R >>"])
def test_reference_from_the_catalog_is_live(target):
    o = {**objects(), 14: ORDER}
    o[1] = o[1][:-2] + b" /Other " + target + b" >>"
    with pytest.raises(p.FlattenFailedError, match="ownership"):
        static(o)


def test_separate_list_does_not_allow_a_shared_live_container():
    o = {**objects(), 13: ORDER, 14: ORDER, 15: b"[13 0 R]"}
    o[3] = o[3].replace(ORDER, b"13 0 R")
    with pytest.raises(p.FlattenFailedError, match="ownership"):
        static(o)


@pytest.mark.parametrize("old", [ORDER, b"[5 0 R 18 0 R 6 0 R]"])
def test_mixed_page_does_not_supply_a_widget_only_list(old):
    with pytest.raises(p.FlattenFailedError, match="ownership"):
        static({**navigation(), 30: old})


def test_verify_the_saved_copy_has_no_other_widget_list(monkeypatch):
    write = QpdfDocument.write_flattened

    def changed(*args):
        written = write(*args)
        with q.open(io.BytesIO(written.data)) as doc:
            widget = doc.make_indirect(q.Dictionary(Subtype=q.Name.Widget))
            doc.Root.Other = doc.make_indirect(q.Array([widget]))
            out = io.BytesIO()
            doc.save(out, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none)
            return replace(written, data=out.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        static({**objects(), 14: ORDER})


@pytest.mark.parametrize("storage", ["plain", "packed"])
def test_discarded_list_preserves_the_original_marker_identity_and_trigger_count(storage):
    o = {**marked(), 14: ORDER}
    result = snapshot(source(o, storage))
    loss = result.static_loss
    assert loss.normalized_markers == (FIRST,)
    assert loss.discarded_widget_lists == loss.blank_widgets == 1
    assert len(result.removed_actions) == 3
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        normal = copy.pages[0].Resources.XObject.PdfactsW0
        assert normal.Subtype == q.Name.Form and normal.read_bytes() == MARK
    with pytest.raises(p.FlattenFailedError, match="ownership"):
        snapshot(source({**o, 15: b"[14 0 R]"}, storage))


def ownership_fixture(*, reverse, extra=None):
    """Three identical lists. Field and annotation order coincide by construction."""
    from test_static_private_defaults import declarations

    o = declarations()
    o[1] = o[1].replace(b"[6 0 R 5 0 R]", b"21 0 R")
    o[3] = o[3].replace(ORDER, b"22 0 R")
    o[21] = o[22] = o[23] = ORDER
    if extra is not None:
        o[24] = extra
    return dict(reversed(o.items())) if reverse else o


@pytest.mark.parametrize("storage", ["plain", "packed", "reverse"])
def test_only_the_unused_list_is_charged_whatever_the_object_order(storage):
    from test_static_private_defaults import encode

    o = ownership_fixture(reverse=storage == "reverse")
    data = encode(o, storage != "plain")
    result = snapshot(data)
    assert (result.static_loss.fields, result.static_loss.widgets) == (2, 2)
    assert result.static_loss.discarded_widget_lists == 1
    assert b"sentinel" not in result.data and data == encode(o, storage != "plain")
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        assert "/AcroForm" not in copy.Root and "/Annots" not in copy.pages[0].obj
        assert copy.pages[0].Resources.XObject.PdfactsW0.read_bytes() == BLUE


@pytest.mark.parametrize("storage", ["plain", "packed", "reverse"])
@pytest.mark.parametrize(
    "extra",
    [
        b"[5 0 R]",  # partial page
        b"[20 0 R]",  # private reset value
        b"[21 0 R]",  # live field list
        b"[22 0 R]",  # live annotation list
        b"[23 0 R]",  # otherwise detached list
        ORDER,  # second unused complete list
    ],
)
def test_a_detached_list_cannot_explain_ownership_of_another_object(storage, extra):
    from test_static_private_defaults import encode

    o = ownership_fixture(reverse=storage == "reverse", extra=extra)
    detail = (
        "duplicate static widget list" if extra == ORDER else "unverified static field ownership"
    )
    with pytest.raises(p.FlattenFailedError, match=detail):
        snapshot(encode(o, storage != "plain"))
