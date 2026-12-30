"""Page-local resource checks on reopened synthetic forms (#635)."""

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends import qpdf
from synthetic.builder import build
from test_flatten_tagged import both_on_first_page, tagged
from test_static_detached_layout import layout, packed


def _flatten(data, mode):
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    return p.EditSession(data).add(op).apply()


@pytest.fixture
def visits(monkeypatch):
    """Observe the reopened view only. Keep native objects inside the call."""
    verify = qpdf.QpdfDocument.verify_flattened
    resolve = qpdf._resources_of
    check = qpdf._FlatContent.page
    digest = qpdf._FlatGraph.page
    events = []

    def observe(doc, pages, written):
        def lookup(page):
            resources, owner = resolve(page)
            events.append((pages.index(page.objgen), "local" if owner is page else "inherited"))
            return resources, owner

        def content(self, page, resources, **kwargs):
            events.append((pages.index(page.objgen), "content"))
            return check(self, page, resources, **kwargs)

        def graph(self, page, entries):
            events.append((pages.index(page.objgen), "graph"))
            return digest(self, page, entries)

        with monkeypatch.context() as patch:
            patch.setattr(qpdf, "_resources_of", lookup)
            patch.setattr(qpdf._FlatContent, "page", content)
            patch.setattr(qpdf._FlatGraph, "page", graph)
            return verify(doc, pages, written)

    monkeypatch.setattr(qpdf.QpdfDocument, "verify_flattened", observe)
    return events


@pytest.mark.parametrize("mode", [None, "strict", "compatible", "static"])
@pytest.mark.parametrize("marked", [False, True])
def test_local_then_inherited_on_a_page_without_widgets(visits, mode, marked):
    o = both_on_first_page(marked=marked)
    result = _flatten(build(o, 1), mode)
    assert result.warnings == ()
    assert visits == [
        (i, event)
        for i, origin in enumerate(("local", "inherited"))
        for event in ((origin, "content", "graph") if marked else (origin, "graph"))
    ]


def test_packed_tagged_input_still_checks_both_local_dictionaries(visits):
    assert _flatten(packed(layout()), "static").warnings == ()
    assert visits == [(i, event) for i in range(2) for event in ("local", "content", "graph")]


@pytest.mark.parametrize("mode", [None, "strict", "compatible", "static"])
@pytest.mark.parametrize("resources", [b"", b"/Resources []", b"/Resources null"])
def test_missing_or_malformed_inheritance_still_stops_before_verification(visits, mode, resources):
    o = tagged()
    o[2] = o[2].replace(b"/Resources 5 0 R", resources)
    with pytest.raises(p.FlattenFailedError, match="document warnings"):
        _flatten(build(o, 1), mode)
    assert visits == []


def test_graph_only_reads_contents_before_resources_and_reports_warnings(monkeypatch):
    # A duplicate key on the parent resources must fail before comparing the digest.
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 /MediaBox [0 0 100 50] /Resources 4 0 R >>",
            3: b"<< /Type /Page /Parent 2 0 R >>",
            4: b"<< /Font << >> /Font << >> >>",
        },
        1,
    )
    get = q.Object.get
    keys = []

    def record(obj, key, *args):
        if obj.objgen == (3, 0) and key in ("/Contents", "/Resources", "/Annots"):
            keys.append(key)
        return get(obj, key, *args)

    doc = qpdf.QpdfDocument.open(data, None)
    try:
        monkeypatch.setattr(q.Object, "get", record)
        written = qpdf.Flattened(data=data, expected=b"", grouped=())
        with pytest.raises(qpdf.EngineFailure, match="QPDF warned reading the flattened pages"):
            doc.verify_flattened(((3, 0),), written)
        assert keys == ["/Contents", "/Resources", "/Annots"]
    finally:
        doc.close()
