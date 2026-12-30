"""One local copy, separate from the pinned corpus. All inputs are synthetic."""

import pytest

from synthetic.builder import build
from synthetic.encryption import encrypt
from test_flatten_static import form
from test_flatten_static_blank import objects, snapshot
from test_gate_static_acceptance import gate
from test_static_hairline import mixed
from test_static_review_print import reviewed
from test_static_rgb_text import saved

import static_review as review  # isort: skip


def pair(tmp_path, original):
    source = tmp_path / "private-original.pdf"
    copy = tmp_path / "private-copy.pdf"
    source.write_bytes(original)
    copy.write_bytes(snapshot(original).data)
    return source, copy


def check(paths, capsys, status):
    before = {p: p.read_bytes() for p in paths if p.exists()}
    assert review.main(list(map(str, paths))) == status
    out, err = capsys.readouterr()
    assert not err
    assert {p: p.read_bytes() for p in paths[0].parent.iterdir()} == before
    for private in ("sentinel", "private-", "Coverage", "full acceptance", "104 originals"):
        assert private not in out
    for data in before.values():
        assert gate.sha(data) not in out
    assert ("verified static copy" in out) == (status == 0)
    return out


@pytest.mark.parametrize(
    ("drawing", "expected"),
    [(objects(), "blank_widgets 1"), (mixed(screen=True), "screen_only_widgets 1")],
)
def test_review_one_saved_copy(tmp_path, capsys, drawing, expected):
    paths = pair(tmp_path, build(drawing, 1))
    out = check(paths, capsys, 0)
    assert expected in out and "StaticLoss" in out
    for view in ("display", "print"):
        for scale in ("1", "1.5", "2", "3"):
            assert out.count(f"static {view} {scale}x |") == 1
    assert out.count("outside 0") == 8
    if "blank" in expected:
        assert "widget scripts 3" in out
    else:
        assert "generated 1" in out and "screen-only layers" in out


def test_glyph_edges_exceed_the_limit_without_altering_pixels(tmp_path, capsys):
    out = check(pair(tmp_path, build(saved(), 1)), capsys, 1)
    assert "visual comparison failed" in out
    assert "static display 1.5x" in out and "static print 3x" in out
    assert "StaticLoss" not in out


def never_render(*args, **kwargs):
    pytest.fail("unverified inputs must not render")


def test_wrong_copy_including_trailing_data(tmp_path, monkeypatch, capsys):
    source, copy = pair(tmp_path, build(form(), 1))
    monkeypatch.setattr(gate, "render", never_render)
    copy.write_bytes(copy.read_bytes() + b"\n")
    assert "does not match" in check((source, copy), capsys, 1)
    copy.write_bytes(b"private-sentinel")
    assert "does not match" in check((source, copy), capsys, 1)
    copy.unlink()
    assert "read" in check((source, copy), capsys, 2)


def test_refuse_encrypted_original(tmp_path, monkeypatch, capsys):
    source, copy = pair(tmp_path, build(form(), 1))
    source.write_bytes(encrypt(build(form(), 1), user="reader", owner="owner"))
    monkeypatch.setattr(gate, "render", never_render)
    assert "encrypted" in check((source, copy), capsys, 2)


def test_missing_print_evidence(tmp_path, monkeypatch, capsys):
    paths = pair(tmp_path, build(form(), 1))
    compare = gate.compare_visual

    def incomplete(*args, **kwargs):
        visual = compare(*args, **kwargs)
        del visual["print scales"]["1.5"]
        return visual

    monkeypatch.setattr(gate, "compare_visual", incomplete)
    assert "incomplete" in check(paths, capsys, 1)


def test_oversized_page_before_render(tmp_path, monkeypatch, capsys):
    drawing = form()
    drawing[2] = drawing[2].replace(b"100 50", b"2000 2000")
    paths = pair(tmp_path, build(drawing, 1))
    monkeypatch.setattr(gate, "render", never_render)
    assert "limit" in check(paths, capsys, 2)


def test_privacy_and_print_warnings(tmp_path, capsys):
    out = check(pair(tmp_path, build(reviewed(), 1)), capsys, 0)
    assert "hidden annotation" in out and "colour separations" in out
    assert "retained_strikeouts 1" in out and "overprint_widgets 2" in out
    assert "Author" not in out


def test_click_loss_warning_names_no_address(tmp_path, capsys):
    from test_flatten_static_link_clicks import link_form

    paths = pair(tmp_path, build(link_form(), 1))
    out = check(paths, capsys, 0)
    assert "lost its click action" in out and "discarded_link_actions 1" in out
    # The redacted output never carries the address itself.
    assert b"../local" not in out.encode() and b"notes page" not in out.encode()


def test_reject_original_above_limit_before_parsing(tmp_path, capsys, monkeypatch):
    paths = pair(tmp_path, build(form(), 1))
    monkeypatch.setattr(review, "MAX_BYTES", paths[0].stat().st_size - 1)
    monkeypatch.setattr(gate, "classify", never_render)
    assert "size limit" in check(paths, capsys, 2)


def test_refuse_hidden_original(tmp_path, monkeypatch, capsys):
    source, copy = pair(tmp_path, build(form(), 1))
    changed = form()
    changed[5] = changed[5].replace(b"/F 4", b"/F 2")
    source.write_bytes(build(changed, 1))
    monkeypatch.setattr(gate, "render", never_render)
    assert "writer refused" in check((source, copy), capsys, 2)


@pytest.mark.parametrize("unexpected", [True, False])
def test_pre_render_failure_never_shows_document_data(tmp_path, monkeypatch, capsys, unexpected):
    paths = pair(tmp_path, build(form(), 1))

    def fail(*args):
        if unexpected:
            raise RuntimeError("private-sentinel")
        raise gate.VerificationError("private-sentinel")

    monkeypatch.setattr(gate, "render", never_render)
    monkeypatch.setattr(gate, "classify" if unexpected else "verify_success", fail)
    out = check(paths, capsys, 2 if unexpected else 1)
    assert "StaticLoss" not in out


@pytest.mark.parametrize("create", [False, True])
@pytest.mark.parametrize(
    ("old", "new", "hint"),
    [
        (b"/F 4", b"/F 2", "hidden widget"),
        (b"/F 4", b"/F 132", "locked widget"),
        (b"/F 4", b"/F 516", "locked widget"),
        (
            b"/FT /Tx /T (one) /V (value-sentinel)",
            b"/FT /Btn /Ff 65536 /T (private-sentinel)",
            "pushbutton",
        ),
        (
            b"/FT /Tx /T (one) /V (value-sentinel)",
            b"/FT /Sig /T (private-sentinel)",
            "signature field",
        ),
        (b"/FT /Tx", b"/FT /Sig", "field tree or value"),
        (b"10 10 30 30", b"43 10 62 30", "stacking order"),
    ],
)
def test_first_refusal_never_retries_or_reveals_input(
    tmp_path, monkeypatch, capsys, old, new, hint, create
):
    drawing = form(False)
    assert old in drawing[5]
    drawing[5] = drawing[5].replace(old, new)
    original = build(drawing, 1)
    source = tmp_path / "private-sentinel"
    source.write_bytes(original)
    target = tmp_path / "private-result"
    if not create:
        target.write_bytes(b"untouched")
    run = gate.run_mode
    modes = []

    def record(data, mode):
        modes.append(mode)
        return run(data, mode)

    monkeypatch.setattr(gate, "run_mode", record)
    monkeypatch.setattr(gate, "render", never_render)
    monkeypatch.setattr(review, "_publish", never_render)
    assert review.main((["--create"] if create else []) + [str(source), str(target)]) == 2
    assert modes == ["static"]
    out, err = capsys.readouterr()
    assert not err and "writer refused" in out and hint in out
    assert not any(
        token in out
        for token in (
            "private",
            "sentinel",
            "input field",
            "annotation",
            "verified static copy",
            "StaticLoss",
        )
    )
    assert source.read_bytes() == original
    assert not target.exists() if create else target.read_bytes() == b"untouched"


@pytest.mark.parametrize(
    ("reason", "hint"),
    [
        ("no verified normal appearance", "saved appearance"),
        ("unverified static navigation", "navigation"),
        ("unclaimed structure parent entry at parent key 123456", "reading order"),
        ("unsupported static field events", "interactive"),
        ("a full rewrite cannot preserve a signature", "signature"),
        ("more than 4096 xref entries in static copy", "resource limit"),
        ("unsupported pushbutton field private-sentinel", None),
        ("unclaimed structure parent entry at parent key 123456 private-sentinel", None),
        ("private-sentinel\nverified static copy", None),
    ],
)
def test_only_fixed_refusal_guidance_is_printed(reason, hint, capsys, monkeypatch):
    def refusal(*args):
        return {
            "outcome": "refused",
            "class": reason,
            "detail": "https://private-sentinel.invalid/",
        }

    monkeypatch.setattr(gate, "run_mode", refusal)
    assert review.review(build(form(), 1), b"private-sentinel") == 2
    out, err = capsys.readouterr()
    assert not err and "private" not in out and "123456" not in out
    if hint:
        assert hint in out
    else:
        assert out == "static writer refused the original or could not make a copy\n"


def test_unexpected_error_is_not_a_known_refusal(capsys, monkeypatch):
    def unexpected(*args):
        return {"outcome": "unexpected", "class": "hidden widget", "detail": "private-sentinel"}

    monkeypatch.setattr(gate, "run_mode", unexpected)
    assert review.review(build(form(), 1), b"private-sentinel") == 2
    out, err = capsys.readouterr()
    assert not err and out == "static writer refused the original or could not make a copy\n"
