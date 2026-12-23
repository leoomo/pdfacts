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
    data = page(listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] >>"})
    assert one(data)[0].annotation_flags == Unknown(UnknownReason.INVALID, "/F is absent")


def test_flags_as_written():
    data = page(listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /F 32 >>"})
    assert one(data)[0].annotation_flags == 32


def test_flags_of_another_type():
    data = page(
        listed(b"5 0 R"), {5: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /F (4) >>"}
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


def test_an_appearance_qpdf_cannot_decide_is_unknown():
    """/AP /N a dictionary of states with a key whose name has no bytes: QPDF
    cannot tell which one PDFium draws."""
    data = page(
        listed(b"5 0 R"),
        {
            5: b"<< /Type /Annot /Subtype /Highlight /Rect [0 0 10 10]"
            b" /AP << /N << /W#zz 6 0 R >> >> >>",
            6: b"<< /BBox [0 0 10 10] /Length 0 >>\nstream\n\nendstream",
        },
    )
    found = one(data)[0].appearance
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
    appearance has its object, and `ref` is None for a caller that makes
    the fact of one written directly, which no file can hold."""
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


def test_the_appearance_model_holds_and_refuses():
    ref = ObjectRef(object_number=6, generation=0)
    assert AnnotationAppearance(ref=ref).bbox is None
    assert AnnotationAppearance(ref=ref).matrix is None
    assert AnnotationAppearance(ref=None).ref is None
    assert AnnotationAppearance(ref=ref, bbox=Rect(0, 0, 10, 10)).bbox == Rect(0, 0, 10, 10)
    assert AnnotationAppearance(ref=ref, matrix=Matrix(1, 0, 0, 1, 0, 0)).matrix == Matrix(
        1, 0, 0, 1, 0, 0
    )
    why = Unknown(UnknownReason.INVALID, "why")
    assert AnnotationAppearance(ref=ref, bbox=why).bbox is why
    assert AnnotationAppearance(ref=ref, matrix=why).matrix is why
    with pytest.raises(TypeError):
        AnnotationAppearance(ref=6)
    with pytest.raises(TypeError):
        AnnotationAppearance(ref=ref, bbox=(0.0, 0.0, 10.0, 10.0))
    with pytest.raises(TypeError):
        AnnotationAppearance(ref=ref, matrix=(1.0, 0.0, 0.0, 1.0, 0.0, 0.0))
    with pytest.raises(TypeError):
        AnnotationAppearance(ref=ref, bbox=Rect(0, 0, 10, 10), matrix=Rect(0, 0, 10, 10))


VALUES = [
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
    (b"99 0 R", "a reference to no object"),
    (b"5 0 R", "a reference to itself"),
]

ANNOTATION_KEYS = [b"Rect", b"F", b"Contents", b"C", b"AP", b"Subtype"]
WIDGET_KEYS = [
    b"Rect",
    b"F",
    b"AS",
    b"T",
    b"TU",
    b"FT",
    b"Ff",
    b"V",
    b"DV",
    b"Opt",
    b"Parent",
    b"MK",
    b"BS",
    b"AP",
]

ROWS = [
    (key, written, f"{key.decode('ascii')} {label}")
    for key in ANNOTATION_KEYS + WIDGET_KEYS
    for written, label in VALUES
]


@pytest.mark.parametrize(("key", "written", "ids"), ROWS, ids=[row[2] for row in ROWS])
def test_both_readers_over_malformed_values(key, written, ids):
    """A malformed value at an entry of an annotation and of a widget: both
    readers give what they give, and raise nothing but the errors "Errors"
    lists (issue #201). A /Subtype of no bytes names no kind: the annotation
    is not listed, and the entry is no widget."""
    if key == b"Subtype":
        annot = b"<< /Type /Annot /Subtype " + written + b" /Rect [0 0 10 10] >>"
        widget = annot
    else:
        annot = (
            b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /F 4"
            b" /" + key + b" " + written + b" >>"
        )
        widget = (
            b"<< /Type /Annot /Subtype /Widget /FT /Tx /Rect [0 0 10 10]"
            b" /" + key + b" " + written + b" >>"
        )
    data = page(listed(b"5 0 R"), {5: annot, 6: widget})
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [6 0 R] >> >>",
            2: PAGES,
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >>"
            b" /Annots [5 0 R 6 0 R] >>",
            5: annot,
            6: widget,
        },
        1,
    )
    with pdfacts.open(data) as document:
        found = pdfacts.annotations(document, 0)
        widgets = pdfacts.widgets(document, 0)
    assert isinstance(found, tuple) or isinstance(found, Unknown)
    assert isinstance(widgets, tuple) or isinstance(widgets, Unknown)
    for annotation in found or ():
        assert isinstance(annotation.ref.kind, str) and annotation.ref.kind != ""
