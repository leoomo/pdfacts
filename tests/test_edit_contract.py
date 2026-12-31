"""Public session and service contracts on synthetic byte-built inputs."""

from itertools import permutations
from pathlib import Path

import pytest

import pdfacts as p
from synthetic.builder import build, stream
from test_content_bytes_limit import flate_part, page_pdf
from test_flatten_forms import TEXT, _objects
from test_forms import forms_file, widget


def test_binding_session_rows():
    text = (Path(__file__).parents[1] / "docs/conventions.md").read_text()
    rows = [line for line in text.splitlines() if line.startswith("| `EditSession")]
    add = next(row for row in rows if "add(" in row)
    apply = next(row for row in rows if "apply(" in row)
    for name in ("Rewrite", "Decrypt", "Fill", "FlattenForms", "TypeError"):
        assert f"`{name}`" in add
    for name in (
        "FlattenFailedError",
        "FillFailedError",
        "EmptyInputError",
        "NotPdfError",
        "LimitExceededError",
        "TypeError",
        "ValueError",
    ):
        assert f"`{name}`" in apply
    for shape in ("EditSession(data, *, password=None)", "add(operation)", "apply(*, limits=None)"):
        assert f"`{shape}`" in text


def test_dispatch_and_call_shape():
    data = build(_objects(), 1)
    with pytest.raises(TypeError):
        p.EditSession(data, None)
    with pytest.raises(TypeError):
        p.EditSession("bad")
    session = p.EditSession(data, password=3)
    with pytest.raises(TypeError):
        session.apply()
    session = p.EditSession(data)
    with pytest.raises(TypeError):
        session.add(object())
    with pytest.raises(TypeError):
        session.apply(p.Limits())
    with pytest.raises(TypeError):
        session.apply(limits=1)
    flat = p.FlattenForms()
    fill = p.Fill(TEXT, "test")
    assert session.add(flat) is session
    first = session.apply()
    assert session.add(flat).apply() == first
    with pytest.raises(p.FlattenFailedError):
        session.add(p.FlattenForms(mode="compatible")).apply()
    for ops in permutations((fill, p.Rewrite(), flat)):
        edit = p.EditSession(data)
        for op in ops:
            edit.add(op)
        with pytest.raises(p.FlattenFailedError):
            edit.apply()
    for one, two in permutations((fill, p.Decrypt())):
        with pytest.raises(p.FillFailedError):
            p.EditSession(data).add(one).add(two).apply()
    for raw, limits, error in [
        (b"", None, p.EmptyInputError),
        (b"bad", p.Limits(max_bytes=1), p.LimitExceededError),
        (b"bad", None, p.NotPdfError),
        (b"%PDF-", None, p.FlattenFailedError),
    ]:
        edit = p.EditSession(raw).add(flat).add(fill)
        with pytest.raises(error):
            edit.apply(limits=limits)


def test_service_limits():
    body = b"0 0 20 20 re f"
    data = page_pdf([flate_part(body)])
    pixels = 400 * 300 * 2**2
    with p.open(
        data, limits=p.Limits(max_content_bytes_per_page=len(body), max_render_pixels=pixels)
    ) as doc:
        doc.pages[0].render(2)
    with p.open(data, limits=p.Limits(max_render_pixels=pixels - 1)) as doc:
        with pytest.raises(p.LimitExceededError):
            doc.pages[0].render(2)
    for pdf, limit, error in [
        (data, len(body) - 1, p.LimitExceededError),
        (page_pdf([stream(b"broken", b"/Filter /FlateDecode")]), 100, p.LimitUncheckedError),
    ]:
        with p.open(pdf, limits=p.Limits(max_content_bytes_per_page=limit)) as doc:
            with pytest.raises(error):
                doc.pages[0]


@pytest.mark.parametrize(("n", "pairs"), [(1, 0), (4, 6), (8, 28)])
def test_item_limit_counts_annotations(n, pairs):
    annots = {i: widget(b"/FT /Tx /T (f%d) /F 4 /AP << /N 30 0 R >>" % i) for i in range(6, 6 + n)}
    fields = b"[" + b" ".join(b"%d 0 R" % i for i in annots) + b"]"
    data = forms_file(
        annots,
        fields,
        {30: stream(b"0 g 0 0 100 20 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 100 20]")},
    )
    with p.open(data, limits=p.Limits(max_items_per_page=n)) as doc:
        assert sum(len(w.covered_by) for w in p.widgets(doc, 0)) == pairs
    if n > 1:
        with p.open(data, limits=p.Limits(max_items_per_page=n - 1)) as doc:
            with pytest.raises(p.LimitExceededError):
                p.widgets(doc, 0)
