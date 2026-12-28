"""Appearance bindings on byte-built synthetic forms (#436)."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from test_flatten_compatible import OUTLINE, REF, compatible, group, missing


def pair():
    """Equal local ink, two locations, one pre-existing resource and a blank field."""
    o = missing()
    o[1] = o[1].replace(b"6 0 R]", b"13 0 R 6 0 R]")
    o[3] = (
        o[3]
        .replace(b"6 0 R]", b"6 0 R 13 0 R]")
        .replace(b"/Resources << >>", b"/Resources << /XObject << /PdfactsW0 8 0 R >> >>")
    )
    o[13] = o[6].replace(b"80 10 100 30", b"80 35 100 55").replace(b"(mark)", b"(other)")
    return o


def test_receipt_uses_page_order_and_preserves_existing_resource():
    result = compatible(pair())
    assert result.generated_appearances == (REF, replace(REF, annotation_index=3, object_number=13))
    with q.open(io.BytesIO(result.data)) as pdf:
        page = pdf.pages[0]
        bindings = page.Resources.XObject
        assert bindings.PdfactsW0.read_bytes() == b"0 0 1 rg 0 0 20 20 re f"
        assert bindings.PdfactsW1.read_bytes() == bindings.PdfactsW2.read_bytes() == OUTLINE
        commands = page.Contents[-1].read_bytes()
        assert b"1 0 0 1 80 10 cm /PdfactsW1 Do" in commands
        assert b"1 0 0 1 80 35 cm /PdfactsW2 Do" in commands


def test_resource_names_can_repeat_on_separate_pages():
    result = compatible(group())
    with q.open(io.BytesIO(result.data)) as pdf:
        for page in pdf.pages:
            assert b"/PdfactsW1 Do" in page.Contents[-1].read_bytes()
    assert result.generated_appearances == (
        replace(REF, annotation_index=1, object_number=11),
        replace(REF, page_index=1, annotation_index=0, object_number=12),
    )


@pytest.mark.parametrize(
    "change", ["alias", "swap", "omit", "reverse", "page", "annotation", "widget", "generation"]
)
def test_identical_ink_cannot_substitute_for_a_distinct_binding(monkeypatch, change):
    write = QpdfDocument.write_flattened
    changed = False

    def alter(*args):
        nonlocal changed
        result = write(*args)
        first, second = result.generated
        a, ink_a = first
        b, ink_b = second
        assert ink_a.data == ink_b.data and ink_a.rect != ink_b.rect
        assert a.key != b.key
        alias = (b._replace(key=a.key), ink_b)
        entries = {
            "alias": (first, alias),
            "swap": ((a._replace(key=b.key), ink_a), alias),
            "page": (first, (b._replace(page=1), ink_b)),
            "annotation": (first, (b._replace(annotation=1), ink_b)),
            "widget": (first, (b._replace(widget=a.widget), ink_b)),
            "generation": (first, (b._replace(widget=(13, 1)), ink_b)),
            "omit": (first,),
            "reverse": (second, first),
        }
        changed = True
        return replace(result, generated=entries[change])

    monkeypatch.setattr(QpdfDocument, "write_flattened", alter)
    with pytest.raises(p.FlattenFailedError):
        compatible(pair())
    assert changed
