"""Synthetic empty text appearances with a process set on an RGB ICC page."""

import io
import zlib
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream
from test_flatten_page_group import GROUP, rgb
from test_flatten_static import form
from test_flatten_static_blank import snapshot
from test_gate_static_acceptance import end_to_end, gate, sha
from test_static_text_resources import FORM, MARKER


def markers():
    objects = form(False)
    objects[3] = objects[3].replace(b"/Annots", b"/Group 41 0 R /Annots")
    objects[41] = GROUP
    objects[42] = b"[/ICCBased 43 0 R]"
    objects[43] = stream(rgb(), b"/N 3")
    objects[1] = objects[1].replace(b"5 0 R", b"9 0 R")
    objects[9] = b"<< /FT /Tx /T (parent) /V () /Kids [5 0 R] >>"
    objects[5] = objects[5].replace(b"/FT /Tx /T (one) /V (value-sentinel)", b"/Parent 9 0 R")
    objects[7] = stream(MARKER, FORM)
    objects[8] = stream(MARKER, FORM.replace(b"/ProcSet [/PDF]", b""))
    return objects


@pytest.mark.parametrize("compressed", [False, True])
@pytest.mark.parametrize("screen", [False, True])
def test_keep_marker_and_process_set(compressed, screen):
    objects = markers()
    if compressed:
        objects[7] = stream(zlib.compress(MARKER), FORM + b" /Filter /FlateDecode")
    if screen:
        objects[5] = objects[5].replace(b"/F 4", b"/F 0")
    data = build(objects, 1)
    result = snapshot(data)
    gate.verify_placements(data, result)
    assert not result.static_loss.blank_widgets and not result.generated_appearances
    assert len(result.static_loss.screen_only_widgets) == int(screen)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        page = doc.pages[0].obj
        first = page.Resources.XObject.PdfactsW0
        assert first.read_bytes() == MARKER
        assert not first.Resources.is_indirect and set(first.Resources.keys()) == {"/ProcSet"}
        assert not first.Resources.ProcSet.is_indirect
        assert list(first.Resources.ProcSet) == [q.Name.PDF]
        assert page.Group.CS[1].read_bytes() == rgb()
        assert page.Contents[-1].read_bytes().count(b"/PdfactsW0 Do") == 1
        assert not doc.get_warnings()


@pytest.mark.parametrize("mode", [None, "strict", "compatible"])
def test_ordinary_calls_still_refuse(mode):
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    with pytest.raises(p.FlattenFailedError):
        p.EditSession(build(markers(), 1)).add(op).apply()


@pytest.mark.parametrize("extra", [b" q Q", b" 1 1 1 1 re f", b" /Tx BMC EMC", b" " * 256])
def test_no_extra_drawing_or_overlong_stream(extra):
    objects = markers()
    objects[7] = stream(MARKER + extra, FORM)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(objects, 1))


@pytest.mark.parametrize(
    "key,old,new",
    [
        (7, b"[/PDF]", b"[/PDF /Text]"),
        (7, b"[/PDF]", b"[/PDF /PDF]"),
        (7, b"[/PDF]", b"[/Text]"),
        (7, b"[/PDF]", b"[/PDF] /Font << >>"),
        (7, b"[/PDF]", b"[/PDF] /Extra null"),
        (7, b"[/PDF]", b"10 0 R"),
        (7, b"<< /ProcSet [/PDF] >>", b"11 0 R"),
        (7, b"/Subtype /Form", b""),
        (5, b"/N 7 0 R", b"/N 7 0 R /D 7 0 R"),
        (5, b"/Rect", b"/MK << /BG [1] >> /Rect"),
        (9, b"/V ()", b"/DV (x)"),
        (9, b"/V ()", b"/V (x)"),
        (43, b"/N 3", b"/N 4"),
    ],
)
def test_reject_ambiguous_marker(key, old, new):
    objects = markers()
    assert old in objects[key]
    objects[key] = objects[key].replace(old, new)
    if new == b"10 0 R":
        objects[10] = b"[/PDF]"
    if new == b"11 0 R":
        objects[11] = b"<< /ProcSet [/PDF] >>"
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(objects, 1))


def test_changed_process_set_fails_both_checks(monkeypatch):
    data = build(markers(), 1)
    result = snapshot(data)

    def alter(answer):
        assert answer.data.count(b"/PDF") == 1
        return replace(answer, data=answer.data.replace(b"/PDF", b"/Bad"))

    with pytest.raises(gate.VerificationError):
        gate.verify_placements(data, alter(result))
    write = QpdfDocument.write_flattened
    monkeypatch.setattr(QpdfDocument, "write_flattened", lambda *args: alter(write(*args)))
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)


def test_print_and_display_at_every_scale(tmp_path, monkeypatch):
    data = build(markers(), 1)
    status, receipt = end_to_end(tmp_path, monkeypatch, {"icc": data})
    assert status == 0 and receipt["full acceptance"]
    row = receipt["inputs"][sha(data)]["modes"]["static"]
    assert row["outcome"] == "success"
    visual = receipt["visuals"][row["visual"]]
    for view in ("scales", "print scales"):
        assert all(visual[view][str(s)]["changed"] == 0 for s in gate.SCALES)


def test_shared_stream_does_not_prove_exclusive_marker_ownership():
    objects = markers()
    objects[6] = objects[6].replace(b"/N 8 0 R", b"/N 7 0 R")
    del objects[8]
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(objects, 1))


@pytest.mark.parametrize("data", [zlib.compress(MARKER) + b"x", zlib.compress(MARKER.ljust(257))])
def test_decode_must_finish_within_the_marker_budget(data):
    objects = markers()
    objects[7] = stream(data, FORM + b" /Filter /FlateDecode")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(objects, 1))


def test_explicit_form_type_and_full_marker_budget():
    objects = markers()
    objects[7] = stream(MARKER.ljust(256), FORM + b" /FormType 1")
    data = build(objects, 1)
    gate.verify_placements(data, snapshot(data))
    objects[7] = objects[7].replace(b"/FormType 1", b"/FormType 2")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(objects, 1))
