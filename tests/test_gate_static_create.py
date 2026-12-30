"""Publish a verified static copy. All PDF inputs are synthetic."""

import os

import pytest

import pdfacts as p
from synthetic.builder import build
from synthetic.encryption import encrypt
from test_flatten_forms import _pixel
from test_flatten_static import form
from test_flatten_static_blank import objects
from test_gate_static_review import gate, never_render, review
from test_static_review_print import reviewed
from test_static_rgb_text import saved


def create(source, target, capsys, status):
    before = source.read_bytes()
    assert review.main(["--create", str(source), str(target)]) == status
    out, err = capsys.readouterr()
    assert not err
    assert source.read_bytes() == before
    for private in ("sentinel", "private-", "Author", gate.sha(before), str(source.parent)):
        assert private not in out
    assert ("verified static copy" in out) == (status == 0)
    return out


def test_publish_checked_bytes_and_reopen(tmp_path, capsys):
    source, target = tmp_path / "private-source", tmp_path / "private-target"
    source.write_bytes(build(objects(), 1))
    out = create(source, target, capsys, 0)
    assert "created verified static copy" in out
    assert "blank_widgets 1" in out and "widget scripts 3" in out
    assert out.count("outside 0") == 8
    assert set(tmp_path.iterdir()) == {source, target}
    assert not source.samefile(target)
    with p.open(target.read_bytes()) as doc:
        assert len(doc.pages) == 1 and p.fields(doc) == p.widgets(doc, 0) == ()
        pixels = doc.pages[0].render(pixel_format="rgb")
        assert (pixels.width, pixels.height) == (100, 50)
        assert _pixel(pixels, 20, 20) == (0, 0, 255)
        assert _pixel(pixels, 60, 20) == (0, 255, 255)
    assert review.main([str(source), str(target)]) == 0
    assert capsys.readouterr().out == out.replace("created verified", "verified")


def test_create_keeps_disclosures(tmp_path, capsys):
    source = tmp_path / "private-source"
    source.write_bytes(build(reviewed(), 1))
    out = create(source, tmp_path / "private-target", capsys, 0)
    assert "hidden annotation" in out and "colour separations" in out


@pytest.mark.parametrize("kind", ["existing", "original", "hardlink", "symlink", "dangling", "dir"])
def test_never_replace(tmp_path, capsys, kind):
    source, target = tmp_path / "private-source", tmp_path / "private-target"
    source.write_bytes(build(form(), 1))
    if kind == "original":
        target = source
    elif kind == "hardlink":
        target.hardlink_to(source)
    elif kind in ("symlink", "dangling"):
        try:
            target.symlink_to(source if kind == "symlink" else tmp_path / "missing")
        except OSError:
            pytest.skip("symlinks unavailable")
    elif kind == "dir":
        target.mkdir()
    else:
        target.write_bytes(b"private-sentinel")
    before = target.lstat()
    create(source, target, capsys, 2)
    assert before == target.lstat()
    assert set(tmp_path.iterdir()) == {source, target}
    if kind == "existing":
        assert target.read_bytes() == b"private-sentinel"


@pytest.mark.parametrize("failure", ["race", "unsupported", "sync", "missing-directory"])
def test_failed_publication_leaves_no_staging_file(tmp_path, capsys, monkeypatch, failure):
    source, target = tmp_path / "private-source", tmp_path / "private-target"
    source.write_bytes(build(form(), 1))
    link = os.link

    def occupied(staged, destination):
        assert not target.exists()
        target.write_bytes(b"private-sentinel")
        link(staged, destination)

    def denied(*args):
        raise OSError("private-sentinel")

    if failure == "race":
        monkeypatch.setattr(os, "link", occupied)
    elif failure == "missing-directory":
        target = tmp_path / "missing" / "new"
    else:
        monkeypatch.setattr(os, "fsync" if failure == "sync" else "link", denied)
    create(source, target, capsys, 2)
    if failure == "race":
        assert target.read_bytes() == b"private-sentinel"
        target.unlink()
    assert list(tmp_path.iterdir()) == [source]


@pytest.mark.parametrize(
    ("case", "status", "reason"),
    [
        ("glyph", 1, "visual comparison failed"),
        ("incomplete", 1, "incomplete"),
        ("encrypted", 2, "encrypted"),
        ("limit", 2, "size limit"),
        ("writer", 2, "writer refused"),
    ],
)
def test_no_copy_when_review_fails(tmp_path, capsys, monkeypatch, case, status, reason):
    source = tmp_path / "private-source"
    drawing = saved() if case == "glyph" else form()
    if case == "writer":
        drawing[5] = drawing[5].replace(b"/F 4", b"/F 2")
    data = build(drawing, 1)
    if case == "encrypted":
        data = encrypt(data, user="reader", owner="owner")
    if case == "incomplete":
        monkeypatch.setattr(gate, "verify_visuals", lambda *args: None)
    if case == "limit":
        monkeypatch.setattr(review, "MAX_BYTES", len(data))
        run = gate.run_mode

        def oversized(*args):
            result = run(*args)
            result["_data"] = data + b"x"
            return result

        monkeypatch.setattr(gate, "run_mode", oversized)
        monkeypatch.setattr(gate, "render", never_render)
    source.write_bytes(data)
    assert reason in create(source, tmp_path / "private-target", capsys, status)
    assert list(tmp_path.iterdir()) == [source]


def test_writing_requires_explicit_flag(tmp_path, capsys):
    source, target = tmp_path / "private-source", tmp_path / "private-target"
    source.write_bytes(build(form(), 1))
    with pytest.raises(SystemExit) as exc:
        review.main(["--cre", str(source), str(target)])
    assert exc.value.code == 2
    assert "private-" not in capsys.readouterr().err
    assert review.main([str(source), str(target)]) == 2
    assert list(tmp_path.iterdir()) == [source]


def test_staged_bytes_must_match(tmp_path, capsys, monkeypatch):
    source = tmp_path / "private-source"
    source.write_bytes(build(form(), 1))
    sync = os.fsync

    def truncate(fd):
        sync(fd)
        os.ftruncate(fd, 0)

    monkeypatch.setattr(os, "fsync", truncate)
    assert "cannot publish" in create(source, tmp_path / "private-target", capsys, 2)
    assert list(tmp_path.iterdir()) == [source]


def test_argument_error_hides_private_paths(capsys):
    with pytest.raises(SystemExit) as exc:
        review.main(["--create", "original", "copy", "private-sentinel"])
    assert exc.value.code == 2
    assert "private-sentinel" not in capsys.readouterr().err
