"""The annotations of a page other than widgets (pdfacts.annotation).

Files are built with the byte-level builder; the values expected are those
written (AGENTS.md, rule 2).
"""

from __future__ import annotations

import dataclasses

import pytest

import pdfacts
from pdfacts import (
    AnnotationAppearance,
    DeviceColour,
    LimitExceededError,
    Limits,
    Unknown,
    UnknownReason,
)
from pdfacts.annotation.model import Annotation
from pdfacts.core.geometry import Matrix, Rect
from pdfacts.core.refs import AnnotationRef, ObjectRef
from pdfacts.core.strings import decode_name
from synthetic.builder import build, stream

PAGES = b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"


def page(entries: bytes = b"", objects: dict[int, bytes] | None = None) -> bytes:
    body = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >>"
    if entries:
        body += b" /Annots [" + entries + b"]"
    return build(
        {1: b"<< /Type /Catalog /Pages 2 0 R >>", 2: PAGES, 3: body + b" >>", **(objects or {})}, 1
    )


def annot(entries: bytes, subtype: bytes = b"/Link", number: int = 5) -> bytes:
    return b"%d 0 R" % number if entries is None else b"%d 0 R" % number


def listed(*items: bytes) -> bytes:
    return b" ".join(items)


def one(data: bytes, password: str | None = None):
    with pdfacts.open(data, password=password) as document:
        return pdfacts.annotations(document, 0)


def entry(subtype: str, number: int, **values) -> Annotation:
    return Annotation(
        ref=AnnotationRef(
            page_index=0, annotation_index=0, kind=subtype, object_number=number, generation=0
        ),
        **values,
    )


def test_no_annotation():
    assert one(page()) == ()


def test_a_link():
    data = page(
        listed(b"5 0 R"),
        {
            5: b"<< /Type /Annot /Subtype /Link /Rect [10 20 110 40] /F 4"
            b" /Contents (a note) /C [0 1 0] >>"
        },
    )
    found = one(data)
    assert found == (
        Annotation(
            ref=AnnotationRef(
                page_index=0, annotation_index=0, kind="Link", object_number=5, generation=0
            ),
            rect=Rect(10, 20, 110, 40),
            annotation_flags=4,
            contents="a note",
            colour=DeviceColour((0.0, 1.0, 0.0)),
            appearance=None,
        ),
    )


def test_widgets_are_not_listed():
    data = page(
        listed(b"5 0 R 6 0 R"),
        {
            5: b"<< /Type /Annot /Subtype /Widget /Rect [0 0 10 10] >>",
            6: b"<< /Type /Annot /Subtype /Link /Rect [10 20 110 40] >>",
        },
    )
    found = one(data)
    assert [a.ref.kind for a in found] == ["Link"]
    assert [a.ref.annotation_index for a in found] == [1]


@pytest.mark.parametrize(
    "subtype, listed_kind",
    [
        (b"/Popup", "Popup"),
        (b"/Highlight", "Highlight"),
        (b"/FreeText", "FreeText"),
        (b"/Square", "Square"),
    ],
)
def test_each_subtype_is_listed(subtype, listed_kind):
    data = page(
        listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype " + subtype + b" /Rect [0 0 10 10] >>"}
    )
    assert [a.ref.kind for a in one(data)] == [listed_kind]


@pytest.mark.parametrize(
    ("subtype", "kind"),
    [(b"/X#FE", "X\u00fe"), (b"/#FE", "\u00fe"), (b"/#FF", "\u00ff"), (b"/#C3#A9", "\u00e9")],
)
def test_the_kind_is_the_name_as_text_for_every_reader(subtype, kind):
    """So that an annotation has one reference and two do not share one (#204)."""
    data = page(
        listed(b"5 0 R"),
        {
            5: b"<< /Type /Annot /Subtype " + subtype + b" /Rect [0 0 10 10] /F 4"
            b" /AP << /N 6 0 R >> >>",
            6: stream(b"0 0 5 5 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 10 10]"),
        },
    )
    with pdfacts.open(data) as document:
        (annotation,) = pdfacts.annotations(document, 0)
        (path,) = pdfacts.paths(document, 0)
    assert annotation.ref.kind == kind
    assert path.ref.annotation == annotation.ref


def test_a_widget_whose_check_fails_withholds_its_object_number():
    """PDFium cannot hold the /F; paths() does not ask it and has the number."""
    for flags, passes in ((b"4", True), (b"4294967296", False)):
        data = page(
            listed(b"5 0 R"),
            {
                5: b"<< /Type /Annot /Subtype /Widget /Rect [0 0 10 10] /FT /Tx /T (a) /F "
                + flags
                + b" /AP << /N 6 0 R >> >>",
                6: stream(b"0 0 5 5 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 10 10]"),
            },
        )
        with pdfacts.open(data) as document:
            (widget,) = pdfacts.widgets(document, 0)
            (path,) = pdfacts.paths(document, 0)
        assert path.ref.annotation.object_number == 5
        if not passes:
            for part in (widget.ref.object_number, widget.ref.generation):
                assert isinstance(part, Unknown)
                assert part.reason is UnknownReason.ENGINES_DISAGREE
            widget = dataclasses.replace(
                widget, ref=dataclasses.replace(widget.ref, object_number=5, generation=0)
            )
        assert widget.ref == path.ref.annotation


def test_no_subtype_is_not_listed():
    data = page(listed(b"5 0 R"), {5: b"<< /Type /Annot /Rect [0 0 10 10] >>"})
    assert one(data) == ()


def test_a_subtype_that_is_no_name_is_not_listed():
    data = page(listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype (Link) /Rect [0 0 10 10] >>"})
    assert one(data) == ()


@pytest.mark.parametrize(
    "rect, expected",
    [
        (b"[0 0 10 10]", Rect(0, 0, 10, 10)),
        (b"[10 20 0 5]", Rect(0, 5, 10, 20)),
        (b"[-1 -2 3 4]", Rect(-1, -2, 3, 4)),
        (b"[1.5 2 3.25 4]", Rect(1.5, 2, 3.25, 4)),
    ],
)
def test_the_rectangle(rect, expected):
    data = page(listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype /Link /Rect " + rect + b" >>"})
    assert one(data)[0].rect == expected


def test_the_rectangle_absent():
    data = page(listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype /Link >>"})
    assert one(data)[0].rect == Unknown(UnknownReason.INVALID, "/Rect is absent")


@pytest.mark.parametrize(
    "rect",
    [b"[0 0 10]", b"[0 0 10 10 10]", b"5", b"[(a)]"],
    ids=["three numbers", "five numbers", "a number", "a string among them"],
)
def test_the_rectangle_of_another_shape(rect):
    data = page(listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype /Link /Rect " + rect + b" >>"})
    assert one(data)[0].rect == Unknown(
        UnknownReason.INVALID, "/Rect is not an array of four numbers"
    )


def test_the_rectangle_null_is_absent():
    """QPDF reads /Rect null as absent: the key is dropped from the Written."""
    data = page(listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype /Link /Rect null >>"})
    assert one(data)[0].rect == Unknown(UnknownReason.INVALID, "/Rect is absent")


def test_flags_absent():
    """/F absent is 0, the value ISO 32000-1 (12.5.2) gives it, as the paths
    and widgets readers read it (#254)."""
    data = page(listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] >>"})
    assert one(data)[0].annotation_flags == 0


def test_flags_as_written():
    data = page(listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /F 32 >>"})
    assert one(data)[0].annotation_flags == 32


@pytest.mark.parametrize(
    ("written", "expected"),
    [(b"", 0), (b"/F 4", 4), (b"/F 4294967295", 4294967295)],
    ids=["absent", "4", "2^32 - 1"],
)
def test_flags_of_the_annotation_and_its_paths_agree(written, expected):
    """One name, one meaning: the annotation_flags of annotations() and of the
    paths of its appearance come from the same /F, 0 where it is absent (#254)."""
    data = page(
        listed(b"5 0 R"),
        {
            5: b"<< /Type /Annot /Subtype /Square /Rect [0 0 10 10] "
            + written
            + b" /AP << /N 6 0 R >> >>",
            6: stream(b"0 0 10 10 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 10 10]"),
        },
    )
    with pdfacts.open(data) as document:
        (annotation,) = pdfacts.annotations(document, 0)
        drawn = [p for p in pdfacts.paths(document, 0) if p.ref.annotation == annotation.ref]
    assert annotation.annotation_flags == expected
    assert drawn
    for path in drawn:
        assert path.annotation_flags == expected


def test_flags_of_another_type():
    data = page(
        listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /F (4) >>"}
    )
    assert one(data)[0].annotation_flags == Unknown(
        UnknownReason.INVALID, "the /F of the annotation is not a 32-bit integer"
    )


def test_a_flag_field_that_is_no_integer_is_invalid():
    """/F 1.5 is a real: invalid-in-file, as before (#254 changed only the
    absent /F)."""
    data = page(
        listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /F 1.5 >>"}
    )
    assert one(data)[0].annotation_flags == Unknown(
        UnknownReason.INVALID, "the /F of the annotation is not a 32-bit integer"
    )


@pytest.mark.parametrize(
    "written, text",
    [
        (b"(a note)", "a note"),
        (b"(\xfe\xff\x00a\x00b)", "ab"),
        (b"(\xef\xbb\xbfab)", "ab"),
        (b"()", ""),
        (b"(caf\xe9)", "caf\xe9"),
    ],
    ids=["PDFDocEncoding", "UTF-16 with a BOM", "UTF-8 with a BOM", "empty", "a byte above 127"],
)
def test_contents(written, text):
    data = page(
        listed(b"5 0 R"),
        {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /Contents " + written + b" >>"},
    )
    assert one(data)[0].contents == text


def test_contents_absent():
    data = page(listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] >>"})
    assert one(data)[0].contents is None


def test_contents_of_another_type():
    data = page(
        listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /Contents 5 >>"}
    )
    assert one(data)[0].contents == Unknown(UnknownReason.INVALID, "/Contents is not a string")


@pytest.mark.parametrize(
    "colour",
    [
        b"[0.5]",
        b"[0 1 0]",
        b"[0 0.1 0.2 1]",
        b"[]",
        b"[1.5 0 0]",
        b"null",
    ],
    ids=["grey", "rgb", "cmyk", "none", "beyond 1", "null"],
)
def test_colour(colour):
    data = page(
        listed(b"5 0 R"),
        {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /C " + colour + b" >>"},
    )
    assert one(data)[0].colour == _colour_of(colour)


def _colour_of(colour: bytes):
    if colour == b"[0.5]":
        return DeviceColour((0.5,))
    if colour == b"[0 1 0]":
        return DeviceColour((0.0, 1.0, 0.0))
    if colour == b"[0 0.1 0.2 1]":
        return DeviceColour((0.0, 0.1, 0.2, 1.0))
    if colour == b"[]":
        return DeviceColour(())
    if colour == b"[1.5 0 0]":
        return Unknown(UnknownReason.INVALID, "a component of /C is not between 0 and 1")
    return None


def test_colour_of_another_shape():
    data = page(
        listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /C (b) >>"}
    )
    assert one(data)[0].colour == Unknown(UnknownReason.INVALID, "/C is not an array")


def test_colour_two_components():
    data = page(
        listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /C [0 1] >>"}
    )
    assert one(data)[0].colour == Unknown(
        UnknownReason.INVALID, "/C has not 0, 1, 3 or 4 components"
    )


def test_the_appearance_of_a_stream():
    data = page(
        listed(b"5 0 R"),
        {
            5: b"<< /Type /Annot /Subtype /Highlight /Rect [0 0 10 10] /AP << /N 6 0 R >> >>",
            6: b"<< /BBox [0 0 10 10] /Matrix [2 0 0 2 0 0] /Length 0 >>\nstream\n\nendstream",
        },
    )
    assert one(data)[0].appearance == AnnotationAppearance(
        ref=ObjectRef(object_number=6, generation=0),
        bbox=Rect(0.0, 0.0, 10.0, 10.0),
        matrix=Matrix(2.0, 0.0, 0.0, 2.0, 0.0, 0.0),
    )


def test_the_appearance_absent():
    data = page(listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] >>"})
    assert one(data)[0].appearance is None


def test_the_appearance_selected_by_a_state():
    data = page(
        listed(b"5 0 R"),
        {
            5: b"<< /Type /Annot /Subtype /Highlight /Rect [0 0 10 10] /AS /Yes"
            b" /AP << /N << /Yes 6 0 R /No 7 0 R >> >> >>",
            6: b"<< /BBox [0 0 10 10] /Length 0 >>\nstream\n\nendstream",
            7: b"<< /BBox [0 0 5 5] /Length 0 >>\nstream\n\nendstream",
        },
    )
    assert one(data)[0].appearance == AnnotationAppearance(
        ref=ObjectRef(object_number=6, generation=0), bbox=Rect(0.0, 0.0, 10.0, 10.0), matrix=None
    )


def test_two_annotations_in_order():
    data = page(
        listed(b"5 0 R 6 0 R"),
        {
            5: b"<< /Type /Annot /Subtype /Popup /Rect [0 0 10 10] >>",
            6: b"<< /Type /Annot /Subtype /Link /Rect [10 20 110 40] >>",
        },
    )
    assert [a.ref.kind for a in one(data)] == ["Popup", "Link"]
    assert [a.ref.annotation_index for a in one(data)] == [0, 1]


def test_an_entry_that_is_no_dictionary():
    data = page(listed(b"5 0 R 7"), {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] >>"})
    assert [a.ref.annotation_index for a in one(data)] == [0]


def test_a_direct_annotation():
    data = page(listed(b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] >>"))
    found = one(data)
    assert found[0].ref.object_number is None and found[0].ref.generation is None


def test_an_annots_that_is_no_array():
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: PAGES,
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >>"
            b" /Annots 5 >>",
        },
        1,
    )
    assert one(data) == Unknown(UnknownReason.INVALID, "/Annots is not an array")


def test_the_item_limit_over_annots():
    data = page(
        listed(b"5 0 R 6 0 R"),
        {
            5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] >>",
            6: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] >>",
        },
    )
    with pdfacts.open(data, limits=Limits(max_items_per_page=1)) as document:
        with pytest.raises(LimitExceededError) as raised:
            pdfacts.annotations(document, 0)
    assert raised.value.limit == "max_items_per_page"


def test_the_type_is_frozen():
    found = one(page(listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] >>"}))
    with pytest.raises(dataclasses.FrozenInstanceError):
        found[0].contents = "x"


def test_it_takes_no_other_document():
    with pytest.raises(TypeError):
        pdfacts.annotations(object(), 0)


def test_a_stray_key_in_ap_n_leaves_the_other_values_known():
    """/AP /N a dictionary of states with a key whose name has no bytes: QPDF
    warns of the name and keeps it, so nothing is lost. The appearance alone
    is undecided."""
    data = page(
        listed(b"5 0 R"),
        {
            5: b"<< /Type /Annot /Subtype /Highlight /Rect [0 0 10 10]"
            b" /AP << /N << /W#zz 6 0 R >> >> >>",
            6: b"<< /BBox [0 0 10 10] /Length 0 >>\nstream\n\nendstream",
        },
    )
    (found,) = one(data)
    assert found.rect == Rect(0, 0, 10, 10)
    assert found.contents is None
    assert isinstance(found.appearance, Unknown)
    assert found.appearance.reason is UnknownReason.UNREADABLE


def test_an_appearance_qpdf_cannot_decide_is_unknown():
    """`/V` a real number: PDFium writes a real out in its own way to name
    a state and QPDF cannot tell it (without a mis-read warning): the
    selection is undecided, so `appearance` is unknown, `unreadable`."""
    data = page(
        listed(b"5 0 R"),
        {
            5: b"<< /Type /Annot /Subtype /Highlight /Rect [0 0 10 10]"
            b" /V 5.5 /AP << /N << /5 6 0 R >> >> >>",
            6: b"<< /BBox [0 0 10 10] /Length 0 >>\nstream\n\nendstream",
        },
    )
    found = one(data)
    assert not isinstance(found, Unknown)
    found = found[0].appearance
    assert found is not None and found.reason is UnknownReason.UNREADABLE


def test_engines_that_count_annotations_differently(monkeypatch):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.annotation_count

    def one_more(self, index):
        return original(self, index) + 1

    monkeypatch.setattr(QpdfDocument, "annotation_count", one_more)
    data = page(listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] >>"})
    found = one(data)
    assert found.reason is UnknownReason.ENGINES_DISAGREE
    assert "QPDF finds 2 annotations on the page, PDFium 1" in found.detail


# --- malformed values (#201) --------------------------------------------------------------


def appearance_of(entries: bytes, stream_entries: bytes = b"/BBox [0 0 10 10]") -> bytes:
    return page(
        listed(b"5 0 R"),
        {
            5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /AP << /N 6 0 R >> >>",
            6: stream(b"", b"/Type /XObject /Subtype /Form " + stream_entries),
        },
    )


def test_an_appearance_bbox_of_another_shape_is_invalid():
    """`/BBox (x)` was None, as if absent; `/BBox [1 2]` was its numbers; a
    name among them raised. One bad entry leaves the object and the
    /Matrix known."""
    for written, ids in (
        (b"/BBox (x)", "a string"),
        (b"/BBox [1 2]", "two numbers"),
        (b"/BBox [0 1 /bad 3]", "a name among them"),
        (b"/BBox [0 0 10]", "three numbers"),
        (b"/BBox [true 0 10 10]", "a boolean among them"),
        (b"/BBox []", "empty"),
        (b"/BBox [[0 0] [10 10]]", "nested"),
    ):
        found = one(appearance_of(b"/BBox [0 0 10 10]", written))[0].appearance
        assert found == AnnotationAppearance(
            ref=ObjectRef(object_number=6, generation=0),
            bbox=Unknown(UnknownReason.INVALID, "the /BBox of the appearance is not four numbers"),
            matrix=None,
        ), ids


def test_an_appearance_bbox_of_four_numbers_is_a_rect():
    found = one(appearance_of(b"/BBox [0 0 10 10]", b"/BBox [3 1 0 10] /Matrix [1 0 0 1 0 0]"))[
        0
    ].appearance
    assert found == AnnotationAppearance(
        ref=ObjectRef(object_number=6, generation=0),
        bbox=Rect(0.0, 1.0, 3.0, 10.0),
        matrix=Matrix(1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
    )


def test_an_appearance_bbox_absent_is_none():
    found = one(appearance_of(b"/BBox [0 0 10 10]", b"/Matrix [1 0 0 1 0 0]"))[0].appearance
    assert found == AnnotationAppearance(
        ref=ObjectRef(object_number=6, generation=0),
        bbox=None,
        matrix=Matrix(1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
    )


@pytest.mark.parametrize(
    "written",
    [
        b"/Matrix [true 0 0 1 0 0]",
        b"/Matrix [1 0 0 1 0]",
        b"/Matrix [1 0 0 1 0 0 0]",
        b"/Matrix (x)",
        b"/Matrix [1 0 0 1 /bad 0]",
    ],
    ids=["a boolean", "five numbers", "seven numbers", "a string", "a name among them"],
)
def test_an_appearance_matrix_of_another_shape_is_invalid(written):
    """`/Matrix [true 0 0 1 0 0]` was the identity, as if known."""
    found = one(appearance_of(b"", b"/BBox [0 0 10 10] " + written))[0].appearance
    assert found == AnnotationAppearance(
        ref=ObjectRef(object_number=6, generation=0),
        bbox=Rect(0.0, 0.0, 10.0, 10.0),
        matrix=Unknown(UnknownReason.INVALID, "the /Matrix of the appearance is not six numbers"),
    )


def test_an_appearance_matrix_absent_is_none():
    found = one(appearance_of(b"", b"/BBox [0 0 10 10] /Matrix [1 0 0 1 0 0]"))[0].appearance
    assert found == AnnotationAppearance(
        ref=ObjectRef(object_number=6, generation=0),
        bbox=Rect(0.0, 0.0, 10.0, 10.0),
        matrix=Matrix(1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
    )


def test_an_appearance_of_a_state_that_holds_no_stream_is_none():
    """/AP /N a dictionary of states whose values name no stream: QPDF
    selects none. A stream is always an indirect object, so a selected
    appearance always names its object in `ref`."""
    data = page(
        listed(b"5 0 R"),
        {
            5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /AP << /N << /Yes 6 0 R >> >> >>",
            6: b"<< /BBox [0 0 10 10] /Length 0 >>\nstream\n\nendstream",
        },
    )
    assert one(data)[0].appearance is None


@pytest.mark.parametrize("written", [b"/F -1", b"/F 4294967296"])
def test_a_flag_field_outside_32_bits_is_invalid(written):
    data = page(
        listed(b"5 0 R"),
        {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] " + written + b" >>"},
    )
    assert one(data)[0].annotation_flags == Unknown(
        UnknownReason.INVALID, "the /F of the annotation is not a 32-bit integer"
    )


def test_a_subtype_of_no_bytes_is_not_listed():
    """`/Subtype /` names a name of no bytes; it was a ValueError."""
    data = page(listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype / /Rect [0 0 10 10] >>"})
    assert one(data) == ()


def test_the_appearance_model_is_kw_only_with_an_object_ref():
    ref = ObjectRef(object_number=6, generation=0)
    assert AnnotationAppearance(ref=ref).bbox is None
    assert AnnotationAppearance(ref=ref).matrix is None
    assert AnnotationAppearance(ref=ref, bbox=Rect(0, 0, 10, 10)).bbox == Rect(0, 0, 10, 10)
    assert AnnotationAppearance(ref=ref, matrix=Matrix(1, 0, 0, 1, 0, 0)).matrix == Matrix(
        1, 0, 0, 1, 0, 0
    )
    why = Unknown(UnknownReason.INVALID, "why")
    assert AnnotationAppearance(ref=ref, bbox=why).bbox is why
    assert AnnotationAppearance(ref=ref, matrix=why).matrix is why
    with pytest.raises(TypeError):
        AnnotationAppearance(
            ref=ref, bbox=Rect(0, 0, 10, 10), matrix=Matrix(1, 0, 0, 1, 0, 0), extra=1
        )
    # Positional arguments are refused: kw_only (#206).
    with pytest.raises(TypeError):
        AnnotationAppearance(ref, None, None)
    with pytest.raises(TypeError):
        AnnotationAppearance(ref=None)
    with pytest.raises(TypeError):
        AnnotationAppearance(ref=6)
    with pytest.raises(TypeError):
        AnnotationAppearance(ref=ref, bbox=(0.0, 0.0, 10.0, 10.0))
    with pytest.raises(TypeError):
        AnnotationAppearance(ref=ref, matrix=(1.0, 0.0, 0.0, 1.0, 0.0, 0.0))


# --- a page QPDF misread (the last comment of #201) -----------------------


def two_readers_page(annots: bytes, objects: dict[int, bytes] | None = None) -> bytes:
    whole = {
        1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [] >> >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R"
        b" /Resources << /Font << /F1 10 0 R >> >> /Annots [" + annots + b"] >>",
        4: b"<< /Length 0 >>\nstream\n\nendstream",
        10: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        **(objects or {}),
    }
    return build(whole, 1)


def appearance_with(entry: bytes) -> dict[int, bytes]:
    return {
        5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /AS /On"
        b" /AP << /N << /On 7 0 R >> >> >>",
        7: b"<< /Length 0 /BBox [0 0 10 10] >>\nstream\n\nendstream"
        if not entry
        else b"<< /Length 0 /BBox [0 0 10 10] " + entry + b" >>\nstream\n\nendstream",
    }


@pytest.mark.parametrize(
    ("case", "objects_fn"),
    [
        (
            "F ref",
            lambda o8: {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /F 8 0 R >>", **o8},
        ),
        (
            "Contents ref",
            lambda o8: {
                5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /Contents 8 0 R >>",
                **o8,
            },
        ),
        (
            "C ref",
            lambda o8: {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /C 8 0 R >>", **o8},
        ),
        (
            "AP/N ref",
            lambda o8: {
                5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /AP << /N 8 0 R >> >>",
                **o8,
            },
        ),
    ],
)
def test_a_misread_object_leaves_the_page_unknown(case, objects_fn):
    big = b"18446744073709551617"
    data = two_readers_page(b"5 0 R", objects_fn({8: big}))
    with pdfacts.open(data) as document:
        annotations = pdfacts.annotations(document, 0)
        widgets = pdfacts.widgets(document, 0)
        assert isinstance(annotations, Unknown) and annotations.reason is UnknownReason.UNREADABLE
        assert isinstance(widgets, Unknown) and widgets.reason is UnknownReason.UNREADABLE
        assert document.warnings  # QPDF's warning is among the document's warnings


@pytest.mark.parametrize("entry_key", [b"BBox", b"Matrix"])
def test_a_misread_bbox_or_matrix_in_the_stream_leaves_the_page_unknown(entry_key):
    big = b"18446744073709551617"
    objects = appearance_with(b"/" + entry_key + b" 8 0 R")
    objects[8] = big
    data = two_readers_page(b"5 0 R", objects)
    with pdfacts.open(data) as document:
        annotations = pdfacts.annotations(document, 0)
        assert isinstance(annotations, Unknown) and annotations.reason is UnknownReason.UNREADABLE


def test_a_misread_bs_width_on_a_widget_leaves_the_page_unknown():
    data = two_readers_page(
        b"6 0 R",
        {
            6: b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (a) /Rect [0 0 10 10]"
            b" /BS << /W 8 0 R >> >>",
            8: b"18446744073709551617",
        },
    )
    with pdfacts.open(data) as document:
        widgets = pdfacts.widgets(document, 0)
        assert isinstance(widgets, Unknown) and widgets.reason is UnknownReason.UNREADABLE


@pytest.mark.parametrize("where", ["F", "BBox"])
def test_the_overflow_integer_written_directly_also_gives_unknown(where):
    big = b"18446744073709551617"
    if where == "F":
        objects = {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /F " + big + b" >>"}
    else:
        objects = appearance_with(b"/BBox " + big)
    data = two_readers_page(b"5 0 R", objects)
    with pdfacts.open(data) as document:
        annotations = pdfacts.annotations(document, 0)
        assert isinstance(annotations, Unknown) and annotations.reason is UnknownReason.UNREADABLE
        assert isinstance(pdfacts.widgets(document, 0), Unknown)


@pytest.mark.parametrize(
    "objects",
    [
        {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /F 8 0 R >>"},
        {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /Contents 8 0 R >>"},
        {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /AP << /N 8 0 R >> >>"},
        {
            5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /AP << /N 7 0 R >> >>",
            7: b"<< /Length 0 /BBox 8 0 R >>\nstream\n\nendstream",
        },
        {
            6: b"<< /Type /Annot /Subtype /Widget /FT /Tx /Rect [0 0 10 10] /BS << /W 8 0 R >> >>",
        },
    ],
    ids=["F", "Contents", "AP/N", "BBox", "BS/W widget"],
)
def test_the_misread_is_seen_after_another_reader_already_read_it(objects):
    """paths() and images() read /Annots and the appearances first: QPDF's
    warning is already in the queue; annotations() and widgets() still
    report it."""
    objects = {**objects, 8: b"18446744073709551617"}
    annots = b"6 0 R" if 6 in objects else b"5 0 R"
    data = two_readers_page(annots, objects)
    with pdfacts.open(data) as document:
        pdfacts.paths(document, 0)
        pdfacts.images(document, 0)
        annotations = pdfacts.annotations(document, 0)
        widgets = pdfacts.widgets(document, 0)
        assert isinstance(widgets, Unknown) and widgets.reason is UnknownReason.UNREADABLE
        if 6 in objects:
            # A page with only a widget: annotations() lists none of it.
            assert annotations == ()
        else:
            assert (
                isinstance(annotations, Unknown) and annotations.reason is UnknownReason.UNREADABLE
            )


def test_a_reference_to_a_missing_object_stays_absent():
    data = two_readers_page(
        b"5 0 R",
        {
            5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10]"
            b" /Contents 99 0 R /C 99 0 R /AP << /N 99 0 R >> >>",
        },
    )
    with pdfacts.open(data) as document:
        (found,) = pdfacts.annotations(document, 0)
        assert not isinstance(found.appearance, Unknown)
        assert found.contents is None and found.colour is None
        assert found.appearance is None


def test_colour_precision_is_the_nearest_float():
    """`/C [1.00000000000000001]` is the nearest float, and the range is
    checked on that float (#201's last comment)."""
    data = two_readers_page(
        b"5 0 R",
        {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /C [1.00000000000000001] >>"},
    )
    (found,) = one(data)
    assert found.colour == DeviceColour((1.0,))


# --- integers outside 32 bits as state names ------------------------------


@pytest.mark.parametrize("number", [b"2147483648", b"+2147483648"])
@pytest.mark.parametrize("place", ["AS", "V", "Parent V"])
def test_an_integer_outside_32_bits_leaves_the_state_undecided(number, place):
    """Two distinct streams: PDFium wraps 2147483648 to -2147483648 and
    reads +2147483648 otherwise; QPDF cannot tell what it names."""
    streams = {
        7: b"<< /BBox [0 0 10 10] /Length 3 >>\nstream\nAAA\nendstream",
        8: b"<< /BBox [0 0 10 10] /Length 3 >>\nstream\nBBB\nendstream",
    }
    body = b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] "
    extra = {}
    ap = b"/AP << /N << /-2147483648 7 0 R /Off 8 0 R >> >> "
    if place == "AS":
        body += ap + b"/AS " + number + b" >>"
    elif place == "V":
        body += ap + b"/V " + number + b" >>"
    else:
        body += b"/Parent 9 0 R " + ap + b">>"
        extra[9] = b"<< /V " + number + b" >>"
    data = two_readers_page(b"5 0 R", {5: body, **streams, **extra})
    with pdfacts.open(data) as document:
        (found,) = pdfacts.annotations(document, 0)
        appearance = found.appearance
        assert isinstance(appearance, Unknown) and appearance.reason is UnknownReason.UNREADABLE


def test_a_normal_state_name_selects_its_stream():
    data = two_readers_page(
        b"5 0 R",
        {
            5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /AS /On"
            b" /AP << /N << /On 7 0 R /Off 8 0 R >> >> >>",
            7: b"<< /BBox [0 0 10 10] /Matrix [1 0 0 1 2 3] /Length 3 >>\nstream\nAAA\nendstream",
            8: b"<< /BBox [0 0 10 10] /Length 3 >>\nstream\nBBB\nendstream",
        },
    )
    (found,) = one(data)
    assert found.appearance == AnnotationAppearance(
        ref=ObjectRef(object_number=7, generation=0),
        bbox=Rect(0, 0, 10, 10),
        matrix=Matrix(1, 0, 0, 1, 2, 3),
    )


LOST = Unknown(UnknownReason.UNREADABLE, "QPDF warns that it mis-read an object of the file")


def two_pages(annots: bytes, second: bytes, fourteen: bytes) -> bytes:
    """Page 0 lists `annots`, page 1 has the entry `second`; object 14 is `fourteen`."""
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [6 0 R] >> >>",
            2: b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Annots " + annots + b" >>",
            4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] " + second + b" >>",
            5: b"<< /Type /Annot /Subtype /Square /Rect [0 0 10 10] >>",
            6: b"<< /Type /Annot /Subtype /Widget /Rect [20 20 60 40] /FT /Tx /T (a) >>",
            14: fourteen,
        },
        1,
    )


@pytest.mark.parametrize(("read", "number"), [(pdfacts.annotations, 5), (pdfacts.widgets, 6)])
def test_reopen_isolates_a_question_from_an_earlier_misread(read, number):
    """Synthetic two-page file. Only page 1 uses the stream with a wrong length."""
    data = two_pages(
        b"[5 0 R 6 0 R]", b"/Contents 14 0 R", b"<< /Length 99 >>\nstream\n \nendstream"
    )
    with pdfacts.open(data) as document:
        (first,) = read(document, 0)
        assert first.ref.object_number == number
        pdfacts.glyphs(document, 1, rules="v2")
        assert read(document, 0) == LOST
        assert any("object 14 0" in warning for warning in document.warnings)
        assert first.ref.object_number == number
    with pdfacts.open(data) as fresh:
        (independent,) = read(fresh, 0)
        assert independent.ref.object_number == number


@pytest.mark.parametrize("read", [pdfacts.annotations, pdfacts.widgets])
@pytest.mark.parametrize("asked", [False, True], ids=["warnings not asked for", "asked for"])
def test_asking_for_the_warnings_changes_no_fact(read, asked):
    """open() walks the pages, and QPDF then warns of the integer page 1 names
    as its /Annots. The answer for page 0 is the same before and after the
    caller has seen that warning."""
    data = two_pages(b"[5 0 R 6 0 R]", b"/Annots 14 0 R", b"18446744073709551617")
    with pdfacts.open(data) as document:
        if asked:
            assert any("object 14 0" in warning for warning in document.warnings)
        assert read(document, 0) == LOST
        assert document.warnings
        assert read(document, 0) == LOST


@pytest.mark.parametrize("read", [pdfacts.annotations, pdfacts.widgets])
def test_annots_that_are_no_array_in_an_object_qpdf_mis_read(read):
    """/Annots is a dictionary, not an array. Where object 14 only writes a key
    twice (#195 relaxed duplicate key), the answer is INVALID as for a sound
    dictionary; where QPDF mis-reads object 14 (broken hex string <zz>), it is LOST
    on both pages (#201)."""
    relaxed_dup = two_pages(b"14 0 R", b"/Annots [5 0 R]", b"<< /Foo 3 /Foo 4 >>")
    invalid_not_array = Unknown(UnknownReason.INVALID, "/Annots is not an array")
    with pdfacts.open(relaxed_dup) as document:
        assert read(document, 0) == invalid_not_array
        # Page 1 has its own valid /Annots [5 0 R] (one non-widget Square, no Widget).
        if read is pdfacts.annotations:
            assert len(read(document, 1)) == 1
        else:
            assert read(document, 1) == ()
    misread = two_pages(b"14 0 R", b"/Annots [5 0 R]", b"<< /Foo 3 /Bad <zz> >>")
    with pdfacts.open(misread) as document:
        assert read(document, 0) == LOST
        assert read(document, 1) == LOST
    sound = two_pages(b"14 0 R", b"/Annots [5 0 R]", b"<< /Foo 3 >>")
    with pdfacts.open(sound) as document:
        assert read(document, 0) == invalid_not_array
        assert not isinstance(read(document, 1), Unknown)


@pytest.mark.parametrize("read", [pdfacts.annotations, pdfacts.widgets])
@pytest.mark.parametrize("rules", ["v1", "v2", "v3"])
def test_a_warning_about_another_page_counts_from_then_on(read, rules):
    """The content stream of page 1 has a wrong /Length (one key, length 9 for a
    1-byte stream, so QPDF warns expected endstream even under #195). V2 and V3
    read it with QPDF, which then warns; V1 does not."""
    wrong_length = b"<< /Length 9 >>\nstream\n \nendstream"
    data = two_pages(b"[5 0 R 6 0 R]", b"/Contents 14 0 R", wrong_length)
    with pdfacts.open(data) as document:
        assert len(read(document, 0)) == 1
        pdfacts.glyphs(document, 1, rules=rules)
        after = read(document, 0)
        assert (len(after) == 1) if rules == "v1" else (after == LOST)


# --- the sweep over malformed values, each key once in its dictionary -----


SWEEP_VALUES = [
    (b"null", "null"),
    (b"true", "a boolean"),
    (b"7", "a small integer"),
    (b"4294967296", "an integer beyond 32 bits"),
    (b"18446744073709551617", "an integer beyond 64 bits"),
    (b"1.5", "a real"),
    (b"(a string)", "a string"),
    (b"/AName", "a name"),
    (b"/#zz", "a name without bytes"),
    (b"[]", "an empty array"),
    (b"[[1 2] [3 4]]", "a nested array"),
    (b"<< /A 1 >>", "a dictionary"),
    (b"99 0 R", "a reference to a missing object"),
    (b"5 0 R", "a reference to itself"),
]

# Each row: a key and how the malformed object and its streams are written
# for that value, the key standing once in the dictionary it belongs to.

ANNOT_SWEEP_KEYS = [
    "Rect",
    "F",
    "Contents",
    "C",
    "AP",
    "N",
    "AP-state",
    "BBox",
    "Matrix",
    "AS",
    "V",
    "Parent-V",
]


def annot_case(value: bytes, key: str) -> tuple[bytes, dict[int, bytes]]:
    """Object 5: the annotation with `value` at `key` and nowhere else;
    /AS /Yes on the base selects stream 7. Stream 7 writes /BBox [0 0 40 40]
    and the identity matrix, except in the BBox row (no Matrix) and the
    Matrix row (its /Matrix)."""
    ap = b" /AP << /N << /Yes 7 0 R /No 8 0 R >> >>"
    as_entry = b" /AS /Yes"
    v_entry = b""
    parent_entry = b""
    own_rect = b"[0 0 10 10]"
    own_f = b"4"
    own_contents = b"(note)"
    own_c = b"[1 0 0]"
    stream7_entries = b"/Type /XObject /Subtype /Form /BBox [0 0 40 40] /Matrix [1 0 0 1 0 0]"
    stream_extra: dict[int, bytes] = {}

    if key == "Rect":
        own_rect = value
    elif key == "F":
        own_f = value
    elif key == "Contents":
        own_contents = value
    elif key == "C":
        own_c = value
    elif key == "AP":
        ap = b" /AP " + value
    elif key == "N":
        ap = b" /AP << /N " + value + b" >>"
    elif key == "AP-state":
        # The value is a state stream's entry in /AP /N, selected by /AS.
        ap = b" /AP << /N << /Yes " + value + b" /No 8 0 R >> >>"
    elif key == "BBox":
        stream7_entries = b"/Type /XObject /Subtype /Form /BBox " + value  # no /Matrix here
    elif key == "Matrix":
        stream7_entries = b"/Type /XObject /Subtype /Form /BBox [0 0 40 40] /Matrix " + value
    elif key == "AS":
        as_entry = b" /AS " + value
    elif key == "V":
        as_entry = b""
        v_entry = b" /V " + value
    elif key == "Parent-V":
        as_entry = b""
        parent_entry = b" /Parent 20 0 R"
        stream_extra[20] = b"<< /V " + value + b" >>"

    annot = (
        b"<< /Type /Annot /Subtype /Link /Rect "
        + own_rect
        + b" /F "
        + own_f
        + b" /Contents "
        + own_contents
        + b" /C "
        + own_c
        + v_entry
        + as_entry
        + ap
        + parent_entry
        + b" >>"
    )
    objects = {
        5: annot,
        7: b"<< /Length 3 " + stream7_entries + b" >>\nstream\nAAA\nendstream",
        8: (
            b"<< /Length 3 /Type /XObject /Subtype /Form /BBox [0 0 10 10] >>"
            b"\nstream\nBBB\nendstream"
        ),
        **stream_extra,
    }
    return annot, objects


CLEAN_ANNOT_EXPECTED = Annotation(
    ref=AnnotationRef(page_index=0, annotation_index=1, kind="Link", object_number=6, generation=0),
    rect=Rect(20, 20, 60, 40),
    annotation_flags=4,
    contents="clean",
    colour=DeviceColour((0.0, 0.0, 1.0)),
    appearance=AnnotationAppearance(
        ref=ObjectRef(object_number=16, generation=0),
        bbox=Rect(0, 0, 30, 30),
        matrix=Matrix(2, 0, 0, 2, 0, 0),
    ),
)


@pytest.mark.parametrize("key", ANNOT_SWEEP_KEYS)
@pytest.mark.parametrize(("value", "label"), SWEEP_VALUES, ids=[label for _, label in SWEEP_VALUES])
def test_annotations_over_malformed_values(key, value, label):
    _, objects = annot_case(value, key)
    objects[6] = (
        b"<< /Type /Annot /Subtype /Link /Rect [20 20 60 40] /F 4 /Contents (clean)"
        b" /C [0 0 1] /AP << /N 16 0 R >> >>"
    )
    objects[16] = (
        b"<< /Type /XObject /Subtype /Form /BBox [0 0 30 30] /Matrix [2 0 0 2 0 0]"
        b" /Length 3 >>\nstream\nCCC\nendstream"
    )
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >>"
            b" /Annots [5 0 R 6 0 R] >>",
            **objects,
        },
        1,
    )
    with pdfacts.open(data) as document:
        found = pdfacts.annotations(document, 0)
    if isinstance(found, Unknown):
        # Only the mis-read page is unknown, and with its reason.
        assert found.reason is UnknownReason.UNREADABLE
    else:
        assert type(found) is tuple
        assert found[-1] == CLEAN_ANNOT_EXPECTED, found


WIDGET_SWEEP_KEYS = [
    "Rect",
    "F",
    "AS",
    "MK",
    "MK/BC",
    "MK/BG",
    "BS",
    "BS/W",
    "BS/S",
    "AP",
    "N",
    "T",
    "TU",
    "FT",
    "Ff",
    "V",
    "DV",
    "Opt",
    "Parent",
    "Parent-Kids",
    "V-parent",
]


def widget_case(value: bytes, key: str) -> dict[int, bytes]:
    """Object 5: the widget-field with `value` at `key` and nowhere else."""
    entries = {
        b"Rect": b"[10 10 110 30]",
        b"F": b"4",
        b"T": b"(w)",
        b"FT": b"/Tx",
        b"AS": b"/Yes",
    }
    extra: dict[int, bytes] = {}
    mk = b""
    bs = b""
    ap = b" /AP << /N << /Yes 11 0 R /No 12 0 R >> >>"
    parent = b""

    if key in ("Rect", "F", "T", "FT", "AS"):
        entries[key.encode("ascii")] = value
    elif key == "MK":
        mk = b" /MK " + value
    elif key == "MK/BC":
        mk = b" /MK << /BC " + value + b" >>"
    elif key == "MK/BG":
        mk = b" /MK << /BG " + value + b" >>"
    elif key == "BS":
        bs = b" /BS " + value
    elif key == "BS/W":
        bs = b" /BS << /W " + value + b" >>"
    elif key == "BS/S":
        bs = b" /BS << /S " + value + b" >>"
    elif key == "AP":
        ap = b" /AP " + value
    elif key == "N":
        ap = b" /AP << /N " + value + b" >>"
    elif key in ("TU", "Ff", "V", "DV", "Opt"):
        entries[key.encode("ascii")] = value
    elif key == "Parent":
        parent = b" /Parent " + value
    elif key == "Parent-Kids":
        parent = b" /Parent 30 0 R"
        extra[30] = b"<< /T (parent) /FT /Tx /Kids " + value + b" >>"
    elif key == "V-parent":
        parent = b" /Parent 30 0 R"
        extra[30] = b"<< /T (parent) /FT /Tx /V " + value + b" >>"

    body = b""
    for k, v in entries.items():
        body += b" /" + k + b" " + v
    annot = b"<< /Type /Annot /Subtype /Widget" + body + mk + bs + ap + parent + b" >>"
    extra[5] = annot
    extra.setdefault(11, b"<< /Length 3 /BBox [0 0 10 10] >>\nstream\nAAA\nendstream")
    extra.setdefault(12, b"<< /Length 3 /BBox [0 0 10 10] >>\nstream\nBBB\nendstream")
    return extra


def clean_widget_objects() -> dict[int, bytes]:
    return {
        6: b"<< /Type /Annot /Subtype /Widget /T (clean) /FT /Tx /Rect [20 20 60 40]"
        b" /F 4 /AS /Yes /V /Yes /MK << /BC [1 0 0] /BG [0 1 0] >>"
        b" /BS << /W 2 /S /S >> /AP << /N << /Yes 15 0 R >> >> >>",
        15: b"<< /Length 3 /BBox [0 0 10 10] >>\nstream\nDDD\nendstream",
    }


@pytest.mark.parametrize("key", WIDGET_SWEEP_KEYS)
@pytest.mark.parametrize(("value", "label"), SWEEP_VALUES, ids=[label for _, label in SWEEP_VALUES])
def test_widgets_over_malformed_values(key, value, label):
    objects = widget_case(value, key)
    objects.update(clean_widget_objects())
    fields = b"[5 0 R 6 0 R]"
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields " + fields + b" >> >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >>"
            b" /Annots [5 0 R 6 0 R] >>",
            **objects,
        },
        1,
    )
    with pdfacts.open(data) as document:
        widgets = pdfacts.widgets(document, 0)
    if isinstance(widgets, Unknown):
        assert widgets.reason in (UnknownReason.UNREADABLE, UnknownReason.ENGINES_DISAGREE)
        return
    assert type(widgets) is tuple
    clean = [
        w
        for w in widgets
        if not isinstance(w.ref.object_number, Unknown) and w.ref.object_number == 6
    ]
    assert len(clean) == 1, widgets
    w = clean[0]
    # The clean neighbour's own facts are those its construction writes.
    assert w.rect == Rect(20, 20, 60, 40)
    assert w.annotation_flags == 4
    assert w.state == decode_name(b"Yes")
    assert w.border_colour == DeviceColour((1.0, 0.0, 0.0))
    assert w.background_colour == DeviceColour((0.0, 1.0, 0.0))
    from pdfacts.forms.model import BorderStyle

    assert w.border == BorderStyle(2, decode_name(b"S"))
    assert w.states == tuple(sorted([decode_name(b"Yes")], key=lambda n: n.raw))
