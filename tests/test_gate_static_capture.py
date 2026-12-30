"""Public-call proof capture and independent replay on byte-built inputs."""

import json
from dataclasses import replace

import pytest

from synthetic import cases
from synthetic.builder import build
from synthetic.encryption import encrypt
from test_flatten_forms import _objects
from test_flatten_static import form
from test_gate_static_acceptance import end_to_end, gate, pinned, sha
from test_static_hairline import mixed
from test_static_reset_interactions import controls

import static_capture as capture  # isort: skip

HEAD = "a" * 40


def arguments(folder, out):
    return ["--commit", HEAD, "--corpus", str(folder), "--out", str(out)]


def test_replay_public_proofs(tmp_path, monkeypatch, capsys):
    files = {
        "private-reset": build(controls(), 1),
        "private-outline": build(mixed(screen=True), 1),
        "private-ordinary": build(_objects(), 1),
        "private-pages": cases.three_pages().data,
        "private-encrypted": encrypt(build(_objects(), 1), user="reader", owner="owner"),
    }
    for name, replacement in (("unknown-encryption", b"5 1 R"), ("unknown-fields", b"5 0 R 42")):
        drawing = form(False)
        drawing[1] = drawing[1].replace(b"5 0 R", replacement)
        files[name] = build(drawing, 1)
    folder = pinned(monkeypatch, tmp_path, files)
    out = tmp_path / "capture"
    monkeypatch.setattr(gate, "git_state", lambda: (HEAD, False))
    assert capture.main(arguments(folder, out)) == 0
    assert {p.name for p in out.iterdir()} == {"matrix.json", "losses.json", "receipts.json"}
    for path in out.iterdir():
        assert b"private-" not in path.read_bytes()
    text = capsys.readouterr().out
    assert HEAD in text and "private-" not in text and "accepted" not in text
    matrix = json.loads((out / "matrix.json").read_text())
    losses = json.loads((out / "losses.json").read_text())
    receipts = json.loads((out / "receipts.json").read_text())
    assert set(matrix) == set(map(sha, files.values()))
    assert all(set(modes) == set(gate.MODES) for modes in matrix.values())
    encrypted = sha(files["private-encrypted"])
    assert encrypted not in receipts and encrypted not in losses
    assert all(row[1] is None for row in matrix[encrypted].values())
    reset = losses[sha(files["private-reset"])]
    assert reset["loss"]["discarded_document_scripts"] == 1
    assert [(a["kind"], a["reset_exclusions"]) for a in reset["removed"]] == [
        ("ResetForm", 2),
        ("JavaScript", 0),
    ]
    outline = receipts[sha(files["private-outline"])]["static"]
    assert [r["object_number"] for r in outline["generated"]] == [6]
    assert [r["object_number"] for r in outline["loss"]["screen_only_widgets"]] == [5]
    ordinary = receipts[sha(files["private-ordinary"])]
    assert ordinary["default"] == ordinary["strict"]
    assert ordinary["default"]["loss"] is None
    extra = [
        arg for k in ("matrix", "losses", "receipts") for arg in ("--" + k, str(out / f"{k}.json"))
    ]
    status, receipt = end_to_end(tmp_path, monkeypatch, files, extra=extra)
    assert status == 0 and receipt["full acceptance"]
    reset["removed"][0]["reset_exclusions"] = 1
    assert gate.compare_losses(receipt, losses)


@pytest.mark.parametrize("dirty,head", [(True, HEAD), (False, "b" * 40)])
@pytest.mark.parametrize("after", [False, True])
def test_refuse_unpinned_checkout_even_after_last_call(monkeypatch, tmp_path, dirty, head, after):
    folder = pinned(monkeypatch, tmp_path, {"pages": cases.three_pages().data})
    out = tmp_path / "capture"
    states = iter(([(HEAD, False)] if after else []) + [(head, dirty)])
    monkeypatch.setattr(gate, "git_state", lambda: next(states))
    assert capture.main(arguments(folder, out)) == 2
    assert not out.exists()


def test_never_replace_existing_evidence(tmp_path, monkeypatch):
    folder = pinned(monkeypatch, tmp_path, {"pages": cases.three_pages().data})
    monkeypatch.setattr(gate, "git_state", lambda: (HEAD, False))
    out = tmp_path / "capture"
    out.mkdir()
    original = out / "matrix.json"
    original.write_bytes(b"old")
    assert capture.main(arguments(folder, out)) == 2
    assert list(out.iterdir()) == [original] and original.read_bytes() == b"old"


@pytest.mark.parametrize("problem", ["missing", "changed", "population"])
def test_input_errors_leave_no_capture_or_private_path(tmp_path, monkeypatch, capsys, problem):
    folder = pinned(monkeypatch, tmp_path, {"private-name": cases.three_pages().data})
    monkeypatch.setattr(gate, "git_state", lambda: (HEAD, False))
    out = tmp_path / "capture"
    if problem == "missing":
        (folder / "private-name.pdf").unlink()
    elif problem == "changed":
        (folder / "private-name.pdf").write_bytes(build(_objects(), 1))
    else:
        monkeypatch.setitem(gate.PINNED, "eligible", 1)
    assert capture.main(arguments(folder, out)) == 2
    assert not out.exists()
    assert "private-name" not in capsys.readouterr().err


def test_reopen_rejects_a_form_that_still_has_widgets():
    original = build(_objects(), 1)
    result = capture._apply(original, "default")
    with pytest.raises(gate.VerificationError, match="inventory"):
        capture._check_copy(original, replace(result, data=original))


def test_capture_rechecks_the_input_hash():
    with pytest.raises(gate.VerificationError, match="input changed"):
        capture.collect({"0" * 64: cases.three_pages().data})
