"""One bounded appearance read for a page of constructed checkboxes (#516)."""

from dataclasses import replace

import pytest

import pdfacts as p
from pdfacts.forms.edit import flatten
from synthetic.builder import build, stream
from test_flatten_blank import BOX
from test_flatten_compatible import OUTLINE, REF, missing
from test_static_hairline import EDGE


def pair():
    objects = missing(extra=b"")
    objects[5] = objects[6].replace(b"(mark)", b"(first)").replace(b"80 10 100 30", b"10 10 30 30")
    return objects


def convert(objects, mode):
    return p.EditSession(build(objects, 1)).add(p.FlattenForms(mode=mode)).apply()


@pytest.mark.parametrize("mode", ["compatible", "static"])
def test_charge_shared_on_once_and_each_generated_off_separately(mode):
    objects = pair()
    generated = (
        len(EDGE) + len(b"q 0 w 0.666667 G 10 10 20 20 re S Q\n")
        if mode == "static"
        else 2 * len(OUTLINE)
    )
    remaining = 8 * 1024 * 1024 - generated
    objects[7] = stream(b" " * remaining, BOX)
    assert convert(objects, mode).generated_appearances == (
        replace(REF, annotation_index=0, object_number=5),
        REF,
    )
    objects[7] = stream(b" " * (remaining + 1), BOX)
    with pytest.raises(p.FlattenFailedError, match="excessive page appearance bytes"):
        convert(objects, mode)


@pytest.mark.parametrize("mode", ["compatible", "static"])
@pytest.mark.parametrize("saved", [5, 6])
def test_shared_on_does_not_share_the_selected_off_or_its_receipt(monkeypatch, mode, saved):
    objects = pair()
    objects[saved] = objects[saved].replace(b"/N <<", b"/N << /Off 8 0 R")
    reads = []
    original = flatten.appearances

    def counted(doc, index, limit):
        reads.append((index, limit))
        return original(doc, index, limit)

    monkeypatch.setattr(flatten, "appearances", counted)
    answer = convert(objects, mode)
    missing_ref = REF if saved == 5 else replace(REF, annotation_index=0, object_number=5)
    assert answer.generated_appearances == (missing_ref,)
    assert reads == [(0, 8 * 1024 * 1024)]


@pytest.mark.parametrize("mode", ["compatible", "static"])
def test_unreadable_rollover_charged_only_after_selection(mode):
    objects = pair()
    objects[6] = objects[6].replace(b"/AP <<", b"/AP << /R << /Off 11 0 R >>")
    objects[11] = stream(b"broken", BOX + b" /Filter /Bogus")
    with pytest.raises(p.FlattenFailedError, match="unreadable appearance on a page"):
        convert(objects, mode)
    objects[5] = objects[5].replace(b"/AS /Off", b"/AS /Other")
    with pytest.raises(
        p.FlattenFailedError, match="no verified normal appearance at input page 0, annotation 0"
    ):
        convert(objects, mode)


@pytest.mark.parametrize("mode", ["compatible", "static"])
def test_distinct_streams_with_identical_bytes_are_charged_independently(mode):
    objects = pair()
    objects[5] = objects[5].replace(b"/Done 7 0 R", b"/Done 12 0 R")
    objects[7] = objects[12] = stream(b" " * (4 * 1024 * 1024), BOX)
    with pytest.raises(p.FlattenFailedError, match="excessive page appearance bytes"):
        convert(objects, mode)
