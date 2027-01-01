"""Synthetic page with a known number of identical annotation references."""

import pytest

import pdfacts as p
from pdfacts.backends import qpdf
from synthetic.builder import build


def page(n):
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
            3: b"<< /Type /Page /Parent 2 0 R /Resources <<>> /MediaBox [0 0 100 100] "
            b"/Annots [" + b"4 0 R " * n + b"] >>",
            4: b"<< /Type /Annot /Subtype /Square /Rect [0 0 10 10] >>",
        },
        1,
    )


@pytest.mark.parametrize("budget", ["max_forms_per_page", "max_content_bytes_per_page"])
@pytest.mark.parametrize("limit", ["max_items_per_page", "deadline_seconds"])
def test_preload_stops_before_walking_all_annotations(monkeypatch, clock, budget, limit):
    count = 4096
    visits = 0
    original = qpdf._normal_appearances

    def visit(*args):
        nonlocal visits
        visits += 1
        return original(*args)

    monkeypatch.setattr(qpdf, "_normal_appearances", visit)
    clock(lambda: 0.02 if visits else 0.0)
    bound = 0.01 if limit == "deadline_seconds" else count - 1
    with p.open(page(count), limits=p.Limits(**{budget: 100, limit: bound})) as doc:
        with pytest.raises(p.LimitExceededError) as raised:
            doc.pages[0]
    assert raised.value.limit == limit
    if limit == "max_items_per_page":
        assert visits == 0
        assert raised.value.found == count
    else:
        assert 0 < visits <= 256
