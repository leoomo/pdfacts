"""Refusals in constructed forms, before any appearance is written."""

import pytest

import pdfacts as p
from synthetic.builder import build
from test_flatten_forms import _objects
from test_flatten_static import form
from test_static_hairline import mixed


def check(objects, static, ordinary):
    data = build(objects, 1)
    for operation in (
        p.FlattenForms(),
        *(p.FlattenForms(mode=m) for m in ("strict", "compatible", "static")),
    ):
        with pytest.raises(p.FlattenFailedError) as failure:
            p.EditSession(data).add(operation).apply()
        assert failure.value.detail == (static if operation.mode == "static" else ordinary)


@pytest.mark.parametrize(
    "entry,reason",
    [
        (b"/FT /Btn /Ff 65536", "unsupported pushbutton field"),
        (b"/FT /Sig", "unsupported signature field"),
        (b"/FT /Btn /Ff 98304", "unverifiable field type"),
        (b"/FT /PrivateSentinel", "unverifiable field type"),
    ],
)
def test_type_uses_terminal_order_without_names_or_signature_inference(entry, reason):
    # The first annotation is the second field. Its label must stay private.
    o = form(False)
    o[5] = o[5].replace(b"/FT /Tx /T (one) /V (value-sentinel)", entry + b" /T (sentinel)")
    check(o, reason + " (input field 1)", "unsupported field type or signature")


def test_unknown_value_still_fails_first():
    o = form(False)
    o[5] = o[5].replace(b"/FT /Tx", b"/FT /Sig")
    reason = "unverifiable field tree or value"
    check(o, reason, reason)


@pytest.mark.parametrize(
    "flags,reason",
    [
        (b"6", "hidden widget"),
        (b"132", "locked widget"),
        (b"516", "content-locked widget"),
        (b"134", "hidden widget"),
        (b"32", "unsupported widget flags"),
        (b"true", "unverifiable widget flags"),
    ],
)
def test_flags_locate_the_input_including_links(flags, reason):
    o = _objects()
    o[11] = o[11].replace(b"/F 4", b"/F " + flags)
    check(
        o,
        reason + " at input page 0, annotation 1",
        "hidden, non-printing or unsupported widget flags",
    )


OVERLAP = "overlapping annotations have ambiguous layering"


def test_first_conflict_uses_annotation_positions_even_if_link_follows_widget():
    o = _objects()
    o[14] = o[14].replace(b"80 40 110 55", b"30 40 50 55")
    check(o, OVERLAP + " at input page 0, annotation 1 (conflict with annotation 2)", OVERLAP)


def test_overlapping_widgets_keep_page_order_instead_of_field_order():
    o = form(False)
    o[6] = o[6].replace(b"50 10 70 30", b"25 10 45 30")
    check(o, OVERLAP + " at input page 0, annotation 1 (conflict with annotation 0)", OVERLAP)


@pytest.mark.parametrize("reverse", [False, True])
def test_reserved_clearance_is_identified_even_when_the_box_does_not_touch(reverse):
    o = mixed()
    o[6] = o[6].replace(b"50 10 70 30", b"30.5 10 50.5 30")
    if reverse:
        o[3] = o[3].replace(b"[5 0 R 6 0 R]", b"[6 0 R 5 0 R]")
    with pytest.raises(p.FlattenFailedError) as failure:
        p.EditSession(build(o, 1)).add(p.FlattenForms(mode="static")).apply()
    assert (
        failure.value.detail
        == OVERLAP
        + " at input page 0, annotation 1 (conflict with annotation 0 including outline clearance)"
    )
