"""Aggregate disclosures on byte-built synthetic forms only (#576)."""

from dataclasses import fields

import pytest

import pdfacts as p
from synthetic.builder import build
from test_flatten_compatible import missing
from test_flatten_static import form
from test_gate_static_acceptance import end_to_end, sha
from test_static_marker_integration import slots
from test_static_reset_interactions import controls
from test_static_review_print import reviewed
from test_static_visibility import click


def test_totals_count_originals_even_when_their_controls_coincide(tmp_path, monkeypatch, capsys):
    files = {
        "no-actions": build(form(False), 1),
        "three-events": build(form(), 1),
        "single-click": build(click(form(False)), 1),
        "private-reset": build(controls(), 1),
    }
    status, receipt = end_to_end(tmp_path, monkeypatch, files)
    assert status == 0, receipt["failures"]
    out = capsys.readouterr().out
    assert receipt["stats"]["static"] == 4
    assert "Static receipts | 4 originals" in out
    assert "fields 8 | widgets 8 | blank_widgets 0" in out
    assert "discarded_document_scripts 1" in out
    assert (
        "widget scripts 4 | Hide clicks 1 | Hide steps 3 | ResetForm clicks 1 | exclusions 2" in out
    )
    assert "private-" not in out and "sentinel" not in out
    assert all(sha(data) not in out for data in files.values())


def test_each_disclosure_reports_a_total_without_widget_positions(tmp_path, monkeypatch, capsys):
    outline = missing()
    # Use the static-only hairline construction from test_gate_hairline.
    outline[1] = outline[1].replace(b"/Fields", b"/TEST_Empty << >> /Fields")
    files = {"review": build(reviewed(), 1), "outline": build(outline, 1)}
    status, receipt = end_to_end(tmp_path, monkeypatch, files)
    assert status == 0, receipt["failures"]
    out = capsys.readouterr().out
    assert "Static receipts | 2 originals | generated 1" in out
    assert "retained_strikeouts 1" in out and "overprint_widgets 2" in out
    assert "Author" not in out and "[0, 1, 11, 0]" not in out
    for field in fields(p.StaticLoss):
        assert out.count(" | " + field.name + " ") == 1


@pytest.mark.parametrize("partial", [False, True])
def test_no_totals_without_accepted_static_outputs(tmp_path, monkeypatch, capsys, partial):
    objects = form()
    if not partial:
        objects[5] = objects[5].replace(b"/F 4", b"/F 2")
    status, receipt = end_to_end(
        tmp_path,
        monkeypatch,
        {"form": build(objects, 1)},
        extra=["--scales", "1"] if partial else [],
    )
    assert status == int(partial) and receipt["stats"]["static"] == int(partial)
    out = capsys.readouterr().out
    assert "Static receipts" not in out and "widget scripts" not in out


def test_no_totals_if_another_modes_frame_escapes_the_widget(tmp_path, monkeypatch, capsys):
    status, receipt = end_to_end(tmp_path, monkeypatch, {"outline": build(missing(), 1)})
    assert status == 1 and receipt["stats"]["static"] == 1
    assert any("compatible" in f and "outside" in f for f in receipt["failures"])
    assert "Static receipts" not in capsys.readouterr().out


def test_field_triggers_are_separate_from_widget_scripts(tmp_path, monkeypatch, capsys):
    status, receipt = end_to_end(tmp_path, monkeypatch, {"markers": build(slots(), 1)})
    assert status == 0, receipt["failures"]
    out = capsys.readouterr().out
    assert "fields 3 | widgets 3 | blank_widgets 1" in out
    assert "field_actions 2" in out and "widget scripts 1" in out
    assert "normalized_markers 1" in out
