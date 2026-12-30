"""One redacted result per invocation, on synthetic inputs only."""

import json
from dataclasses import fields

import pytest

import pdfacts as p
from synthetic.builder import build
from synthetic.encryption import encrypt
from test_flatten_static import form
from test_gate_static_review import check, gate, never_render, pair, review
from test_static_logical_artifacts import encode
from test_static_marked import linked
from test_static_pipeline import nested
from test_static_reset_interactions import controls
from test_static_rgb_text import saved
from test_static_tagged_colour import combined
from test_static_visibility import click


def invoke(capsys, paths, status, *, create=False):
    args = ["--create"] if create else []
    assert review.main([*args, "--json", *map(str, paths)]) == status
    out, err = capsys.readouterr()
    assert not err and len(out.splitlines()) == 1
    assert not any(token in out for token in ("sentinel", "private-", "Ink one", "sample"))
    for path in paths:
        if path.is_file():
            assert gate.sha(path.read_bytes()) not in out
    result = json.loads(out)
    assert result["version"] == 1 and result["status"] == status
    if status:
        assert set(result) <= {"version", "status", "reason", "hint"}
    return result


def test_create_and_verify_match_except_for_publication(tmp_path, capsys):
    source, copy = tmp_path / "private-original", tmp_path / "private-copy"
    original = encode(combined(), False)
    source.write_bytes(original)
    result = invoke(capsys, (source, copy), 0, create=True)
    assert result.pop("outcome") == "created"
    before = copy.stat().st_mtime_ns
    assert invoke(capsys, (source, copy), 0) == dict(result, outcome="verified")
    assert copy.stat().st_mtime_ns == before and source.read_bytes() == original
    assert set(result) == {
        "version",
        "status",
        "generated",
        "loss",
        "actions",
        "warnings",
        "regions",
    }
    assert result["generated"] == 1
    assert set(result["loss"]) == {field.name for field in fields(p.StaticLoss)}
    assert all(type(count) is int and count >= 0 for count in result["loss"].values())
    assert result["loss"]["widgets"] == 2 and result["loss"]["blank_widgets"] == 1
    assert result["loss"]["logical_artifacts"] == result["loss"]["cmyk_hairlines"] == 1
    assert result["actions"] == dict(scripts=1, focus=1, hide=0, steps=0, reset=0, exclusions=0)
    assert len(result["warnings"]) == 3
    assert sum("Scripts did not run" in w for w in result["warnings"]) == 1
    for term in ("focus script", "Readers may skip", "separations"):
        assert any(term in warning for warning in result["warnings"])
    assert [(row["view"], row["scale"]) for row in result["regions"]] == [
        (view, scale) for view in ("display", "print") for scale in (1, 1.5, 2, 3)
    ]
    for row in result["regions"]:
        assert set(row) == {
            "view",
            "scale",
            "pages",
            "pixels",
            "saved",
            "drawn",
            "blank",
            "shared",
            "outside",
            "peak",
        }
        assert row["pages"] == 2 and row["pixels"] > 0
        assert row["outside"] == row["blank"] == row["shared"] == 0
        assert row["peak"] <= 1


@pytest.mark.parametrize(
    "reason", ["encrypted", "writer_refused", "copy_mismatch", "internal_error"]
)
def test_no_render_or_private_details_on_error(tmp_path, capsys, monkeypatch, reason):
    source, copy = pair(tmp_path, build(form(), 1))
    monkeypatch.setattr(gate, "render", never_render)
    if reason == "encrypted":
        source.write_bytes(encrypt(source.read_bytes(), user="reader", owner="owner"))
    elif reason == "writer_refused":
        drawing = form()
        drawing[5] = drawing[5].replace(b"/F 4", b"/F 2")
        source.write_bytes(build(drawing, 1))
    elif reason == "copy_mismatch":
        copy.write_bytes(b"private-sentinel")
    else:

        def fail(*args):
            raise ValueError("private-sentinel")

        monkeypatch.setattr(gate, "classify", fail)
    result = invoke(capsys, (source, copy), 1 if reason == "copy_mismatch" else 2)
    assert result["reason"] == reason
    if reason == "writer_refused":
        assert "hidden widget" in result["hint"]
    else:
        assert "hint" not in result


@pytest.mark.parametrize("reason", ["visual_failure", "incomplete_evidence", "publish_failed"])
def test_create_never_claims_an_unpublished_copy(tmp_path, capsys, monkeypatch, reason):
    source, target = tmp_path / "private-source", tmp_path / "private-target"
    source.write_bytes(build(saved() if reason == "visual_failure" else form(), 1))
    if reason == "incomplete_evidence":
        compare = gate.compare_visual

        def missing(*args, **kwargs):
            result = compare(*args, **kwargs)
            del result["print scales"]["1.5"]
            return result

        monkeypatch.setattr(gate, "compare_visual", missing)
    if reason == "publish_failed":

        def race(staged, destination):
            target.write_bytes(b"private-sentinel")
            raise FileExistsError("private-sentinel")

        monkeypatch.setattr(review.os, "link", race)
    status = 2 if reason == "publish_failed" else 1
    assert invoke(capsys, (source, target), status, create=True)["reason"] == reason
    if reason == "publish_failed":
        assert target.read_bytes() == b"private-sentinel"
        assert invoke(capsys, (source, target), 2, create=True)["reason"] == "destination_exists"
    else:
        assert not target.exists()


def test_json_usage_error_and_end_of_options(capsys):
    with pytest.raises(SystemExit) as exc:
        review.main(["--json", "private-sentinel"])
    assert exc.value.code == 2
    out, err = capsys.readouterr()
    assert not err and json.loads(out) == {"version": 1, "status": 2, "reason": "usage"}
    with pytest.raises(SystemExit):
        review.main(["--", "--json"])
    assert not capsys.readouterr().out


@pytest.mark.parametrize("outcome", ["refused", "unexpected"])
def test_unrecognized_messages_are_never_returned(tmp_path, capsys, monkeypatch, outcome):
    paths = pair(tmp_path, build(form(), 1))

    def fail(*args):
        return {
            "outcome": outcome,
            "class": "hidden widget private-sentinel",
            "detail": "private-sentinel",
        }

    monkeypatch.setattr(gate, "run_mode", fail)
    monkeypatch.setattr(gate, "render", never_render)
    result = invoke(capsys, paths, 2)
    assert "hint" not in result
    assert result["reason"] == ("writer_refused" if outcome == "refused" else "writer_failed")


def test_unknown_record_fields_are_not_forwarded(tmp_path, capsys, monkeypatch):
    paths = pair(tmp_path, build(form(), 1))
    run = gate.run_mode

    def extra(*args):
        record = run(*args)
        record["loss"]["private-sentinel"] = "private-sentinel"
        return record

    monkeypatch.setattr(gate, "run_mode", extra)
    assert invoke(capsys, paths, 0)["actions"]["scripts"] == 3


def test_invalid_disclosure_prevents_publication(tmp_path, capsys, monkeypatch):
    source, target = tmp_path / "private-source", tmp_path / "private-target"
    source.write_bytes(build(form(), 1))
    run = gate.run_mode

    def invalid(*args):
        record = run(*args)
        record["loss"]["fields"] = "private-sentinel"
        return record

    monkeypatch.setattr(gate, "run_mode", invalid)
    assert invoke(capsys, (source, target), 2, create=True)["reason"] == "internal_error"
    assert not target.exists()


def unlinked_form(scripts):
    o = nested()
    o[5] = o[5].replace(b"/AA << /K 10 0 R >>", b"")
    if not scripts:
        o[12] = o[12].replace(b"/AA << /K 10 0 R /F 11 0 R >>", b"")
        del o[10], o[11]
    return o


def reset_with_optional_script(script):
    o = controls()
    o[6] = o[6].replace(b"/AA << /F 12 0 R >>", b"")
    del o[12]
    if not script:
        o[21] = o[21].replace(b"/JavaScript 50 0 R", b"")
        del o[50], o[51]
    return o


@pytest.mark.parametrize(
    "drawing,widgets,fields,documents,unlinked",
    [
        (form(False), 0, 0, 0, 0),
        (click(form(False)), 0, 0, 0, 0),
        (form(), 3, 0, 0, 0),
        (linked(), 1, 2, 0, 0),
        (nested(), 1, 2, 0, 3),
        (unlinked_form(False), 0, 0, 0, 3),
        (unlinked_form(True), 0, 2, 0, 3),
        (reset_with_optional_script(False), 0, 0, 0, 0),
        (reset_with_optional_script(True), 0, 0, 1, 0),
    ],
)
def test_saved_view_and_reading_order_warnings(
    tmp_path, capsys, drawing, widgets, fields, documents, unlinked
):
    paths = pair(tmp_path, build(drawing, 1))
    result = invoke(capsys, paths, 0)
    assert result["actions"]["scripts"] == widgets
    assert result["loss"]["field_actions"] == fields
    assert result["loss"]["discarded_document_scripts"] == documents
    assert result["loss"]["unlinked_widgets"] == unlinked
    warnings = result["warnings"]
    assert sum("Scripts did not run" in w for w in warnings) == bool(widgets or fields or documents)
    assert sum("widgets outside the reading order" in w for w in warnings) == bool(unlinked)
    assert not any("focus script" in w for w in warnings)
    text = check(paths, capsys, 0)
    assert all(text.splitlines().count(w) == 1 for w in warnings)
    assert text.count("Scripts did not run") == bool(widgets or fields or documents)
    assert text.count("widgets outside the reading order") == bool(unlinked)


@pytest.mark.parametrize(
    ("replacement", "reason", "group"),
    [
        (b"5 1 R", "unknown-encryption", "encrypted"),
        (b"5 0 R 42", "unknown-fields", "no-fields"),
    ],
)
def test_unknown_is_not_a_definite_diagnosis(
    tmp_path, capsys, monkeypatch, replacement, reason, group
):
    drawing = form(False)
    drawing[1] = drawing[1].replace(b"5 0 R", replacement)
    data = build(drawing, 1)
    source, copy = tmp_path / "private-original", tmp_path / "private-copy"
    source.write_bytes(data)
    monkeypatch.setattr(gate, "run_mode", never_render)
    monkeypatch.setattr(gate, "render", never_render)
    assert invoke(capsys, (source, copy), 2, create=True)["reason"] == reason
    assert not copy.exists()
    copy.write_bytes(b"private-sentinel")
    assert check((source, copy), capsys, 2).strip() == f"cannot review original ({reason})"
    assert gate.corpus_group(data) == group
