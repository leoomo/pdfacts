"""Static loss evidence from synthetic inputs. Leave all PDF bytes intact."""

from dataclasses import replace

import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build
from test_flatten_static import form
from test_flatten_static_blank import snapshot
from test_static_pipeline import nested, packed_form


def tagged(packed):
    # Three unlinked widgets, one label, one discarded copy of the page list.
    o = nested()
    o[25] = b"[5 0 R 6 0 R 15 0 R]"
    return packed_form(o) if packed else build(o, 1)


@pytest.mark.parametrize("packed", [False, True])
def test_input_only_counts_survive_reopening(packed):
    data = tagged(packed)
    answer = snapshot(data)
    assert answer == snapshot(data)
    loss = answer.static_loss
    assert (loss.fields, loss.widgets, loss.blank_widgets) == (2, 3, 2)
    assert (loss.alternate_names, loss.unlinked_widgets, loss.discarded_widget_lists) == (1, 3, 1)
    with p.open(answer.data) as copy:
        assert p.fields(copy) == p.widgets(copy, 0) == ()
        assert copy.page_count == 1


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize(
    "change",
    [
        {"unlinked": False},
        {"alternate_names": 0},
        {"alternate_names": 2},
        {"discarded_widget_lists": 0},
        {"discarded_widget_lists": 2},
        {"alternate_names": 0, "discarded_widget_lists": 2},
        {"alternate_names": 2, "discarded_widget_lists": 0},
    ],
)
def test_a_plausible_count_cannot_replace_the_verified_plan(monkeypatch, packed, change):
    check_changed_evidence(monkeypatch, tagged(packed), change)


@pytest.mark.parametrize(
    "change", [{"unlinked": True}, {"alternate_names": 1}, {"discarded_widget_lists": 1}]
)
def test_zero_counts_are_bound_too(monkeypatch, change):
    check_changed_evidence(monkeypatch, build(form(False), 1), change)


def check_changed_evidence(monkeypatch, data, change):
    write = QpdfDocument.write_flattened
    changed = False

    def alter(*args):
        nonlocal changed
        result = write(*args)
        evidence = replace(result.static, **change)
        assert evidence != result.static
        changed = True
        return replace(result, static=evidence)

    monkeypatch.setattr(QpdfDocument, "write_flattened", alter)
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)
    assert changed


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize(
    "change",
    [
        {"alternate_names": False},
        {"alternate_names": -1},
        {"alternate_names": 6},
        {"discarded_widget_lists": 1.5},
        {"discarded_widget_lists": -1},
        {"discarded_widget_lists": 4},
    ],
)
def test_invalid_writer_counts_fail_as_flattening_errors(monkeypatch, packed, change):
    check_changed_evidence(monkeypatch, tagged(packed), change)
