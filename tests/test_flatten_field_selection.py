"""Cross-page field evidence from byte-built synthetic forms (#446)."""

import io

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build
from test_flatten_compatible import group
from test_flatten_explicit_off import BLUE, RED, buttons
from test_flatten_forms import _objects

MODES = ("strict", "compatible", "static")


def flatten(o, mode):
    return p.EditSession(build(o, 1)).add(p.FlattenForms(mode=mode)).apply()


def pages(o, reverse):
    if reverse:
        o[2] = o[2].replace(b"[3 0 R 4 0 R]", b"[4 0 R 3 0 R]")
    return o


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("reverse", [False, True])
def test_mixed_text_precedes_name_checks_across_pages(mode, reverse):
    o = pages(_objects(), reverse)
    o[10] = o[10].replace(b"(colour)", b"()")
    o[11] = o[11].replace(b"/AP << /N 15 0 R >>", b"")
    with pytest.raises(p.FlattenFailedError, match="mixed present and absent text appearances"):
        flatten(o, mode)
    o[12] = o[12].replace(b"/AP << /N 15 0 R >>", b"")
    with pytest.raises(p.FlattenFailedError, match="ambiguous names"):
        flatten(o, mode)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("reverse", [False, True])
def test_an_unplaced_text_field_never_inherits_a_neighbours_membership(mode, reverse):
    o = pages(_objects(), reverse)
    o[1] = o[1].replace(b"[10 0 R]", b"[10 0 R 17 0 R]")
    o[17] = b"<< /FT /Tx /T (unplaced) >>"
    with pytest.raises(p.FlattenFailedError, match="field without a page widget"):
        flatten(o, mode)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("reverse", [False, True])
def test_radio_names_belong_to_the_whole_field_even_when_all_are_off(mode, reverse):
    o = pages(buttons(repeats=False, section=b""), reverse)
    o[10] = o[10].replace(b"/Ff 0", b"/Ff 49152")
    result = flatten(o, mode)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        ink = [page.Resources.XObject.PdfactsW1.read_bytes() for page in doc.pages]
        assert ink == ([RED, BLUE] if reverse else [BLUE, RED])
    o[12] = o[12].replace(b"Light#20red", b"Light#20blue")
    with pytest.raises(p.FlattenFailedError, match="ambiguous button state"):
        flatten(o, mode)


@pytest.mark.parametrize("reverse", [False, True])
def test_generated_checkbox_does_not_replace_a_siblings_saved_ink(reverse):
    o = pages(group(both=False), reverse)
    result = flatten(o, "compatible")
    assert result.generated_appearances == (
        p.AnnotationRef(
            page_index=int(reverse),
            annotation_index=1,
            kind="Widget",
            object_number=11,
            generation=0,
        ),
    )
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        assert doc.pages[int(not reverse)].Resources.XObject.PdfactsW1.read_bytes() == RED


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("reverse", [False, True])
def test_sibling_radio_fields_may_reuse_the_same_on_name(mode, reverse):
    o = pages(buttons(different=False, repeats=False, section=b""), reverse)
    o[10] = b"<< /T (colour) /Kids [46 0 R 45 0 R] >>"
    for field, widget in [(45, 11), (46, 12)]:
        o[field] = b"<< /FT /Btn /Ff 49152 /T (item%d) /Parent 10 0 R /V /Off /Kids [%d 0 R] >>" % (
            field,
            widget,
        )
        o[widget] = o[widget].replace(b"/Parent 10 0 R", b"/Parent %d 0 R" % field)
    result = flatten(o, mode)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        ink = [page.Resources.XObject.PdfactsW1.read_bytes() for page in doc.pages]
        assert ink == ([RED, BLUE] if reverse else [BLUE, RED])
    o[45] = o[45].replace(b"/V /Off", b"/V /Other")
    with pytest.raises(p.FlattenFailedError, match="unmatched button value"):
        flatten(o, mode)
