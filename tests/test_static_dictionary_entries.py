"""One set of resolved dictionary values per static visit on synthetic forms."""

from collections import Counter

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends import qpdf
from test_static_xref_reuse import flatten, source


@pytest.mark.parametrize("packed", [False, True])
def test_dictionary_checks_do_not_fetch_the_same_values_again(monkeypatch, packed):
    visit = qpdf._StaticCopy._dictionary
    get = q.Object.get
    visits = Counter()
    repeated = Counter()
    current = None

    def trace(walk, written, obj, *args):
        nonlocal current
        visits[walk.saved] += 1
        current = obj
        try:
            return visit(walk, written, obj, *args)
        finally:
            current = None

    def count(obj, key, *args):
        if obj is current and key in ("/Type", "/Subtype", "/S", "/Annots"):
            repeated[key] += 1
        return get(obj, key, *args)

    monkeypatch.setattr(qpdf._StaticCopy, "_dictionary", trace)
    monkeypatch.setattr(q.Object, "get", count)
    result = flatten(source(packed, extra={11: b"<< /Type null /Subtype null /S null >>"}))
    assert result.static_loss.fields == 2
    assert visits[False] and visits[True]
    assert not repeated


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize(
    ("key", "value", "reason"),
    [
        (b"/Ty#70e", b"/Action", "unsupported static action definition"),
        (b"/Type", b"(Action)", "unsupported static action definition"),
        (b"/S", b"/GoTo", "unsupported static action definition"),
        (b"/S", b"(URI)", "unsupported static action definition"),
        (b"/Subtype", b"/Widget", "unaccounted field or action"),
        (b"/Subtype", b"(Widget)", "unaccounted field or action"),
    ],
)
@pytest.mark.parametrize("indirect", [False, True])
def test_unowned_direct_children_keep_resolved_types(packed, key, value, reason, indirect):
    extra = {12: value} if indirect else {}
    extra[11] = b"[<< " + key + b" " + (b"12 0 R" if indirect else value) + b" >>]"
    with pytest.raises(p.FlattenFailedError, match=reason):
        flatten(source(packed, extra=extra))
