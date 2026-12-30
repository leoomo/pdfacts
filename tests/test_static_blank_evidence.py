"""Synthetic separate text widgets with blank proof across pages (#518)."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build, stream
from test_flatten_static import BOX
from test_flatten_static_blank import snapshot
from test_gate_static_acceptance import end_to_end, gate, sha
from test_static_widget_inheritance import encode

DATE = b"/M (D:20250101123015)"


def blanks(*, centered=False, reverse=False):
    kids = b"5 0 R" if centered else b"6 0 R 5 0 R" if reverse else b"5 0 R 6 0 R"
    second = b"" if centered else b"6 0 R"
    o = {
        1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [12 0 R] >> >>",
        2: b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 /MediaBox [0 0 100 50] >>",
        3: b"<< /Type /Page /Parent 2 0 R /Resources << >> /Annots [5 0 R] >>",
        4: b"<< /Type /Page /Parent 2 0 R /Resources << >> /Annots [" + second + b"] >>",
        5: b"<< /Subtype /Widget /Parent 12 0 R /P 3 0 R /F 4 /Rect [5 5 25 25] /MK << >> >>",
        12: b"<< /FT /Tx /T (one) /Kids [" + kids + b"] >>",
    }
    if centered:
        o[5] = o[5][:-2] + b" /Q 1 >>"
    else:
        o[6] = (
            b"<< /Subtype /Widget /Parent 12 0 R /P 4 0 R /F 4 /Rect [5 5 25 25]"
            b" /AP << /N 15 0 R >> /V () " + DATE + b" >>"
        )
        o[15] = stream(b"", BOX)
        o[13] = b"<< >>"
    return o


@pytest.mark.parametrize("reverse", [True, False])
@pytest.mark.parametrize("packed", [True, False])
@pytest.mark.parametrize("stamp", [True, False])
def test_pair_keeps_saved_empty_placement_and_reports_date(packed, reverse, stamp):
    o = blanks(reverse=reverse)
    if not stamp:
        o[6] = o[6].replace(DATE, b"")
    data = encode(o, packed)
    result = snapshot(data)
    assert result.static_loss == p.StaticLoss(
        fields=1,
        widgets=2,
        blank_widgets=1,
        alternate_names=0,
        unlinked_widgets=0,
        field_actions=(),
        discarded_widget_dates=int(stamp),
    )
    assert not result.generated_appearances and not result.removed_actions
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        first, second = copy.pages
        assert (
            "/AcroForm" not in copy.Root
            and "/Annots" not in first.obj
            and "/Annots" not in second.obj
        )
        assert [s.read_bytes() for s in first.Contents] == [b"q\n", b"\nn Q\n"]
        assert not len(first.Resources.XObject)
        assert second.Resources.XObject.PdfactsW0.read_bytes() == b""
        assert b"/PdfactsW0 Do" in second.Contents[-1].read_bytes()
        assert not copy.get_warnings()
    assert data == encode(o, packed)


def test_centered_single_blank():
    result = snapshot(build(blanks(centered=True), 1))
    assert result.static_loss.blank_widgets == 1
    assert result.static_loss.discarded_widget_dates == 0
    assert result.page_count == 2


@pytest.mark.parametrize("centered", [True, False])
@pytest.mark.parametrize("mode", [None, "strict", "compatible"])
def test_other_modes_still_refuse(mode, centered):
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    with pytest.raises(p.FlattenFailedError):
        p.EditSession(build(blanks(centered=centered), 1)).add(op).apply()


@pytest.mark.parametrize("centered", [True, False])
@pytest.mark.parametrize("entry", [b"/V (x)", b"/DV (x)", b"/Q 1", b"/V ( )"])
def test_owner_conflicts_fail(centered, entry):
    o = blanks(centered=centered)
    o[12] = o[12][:-2] + entry + b" >>"
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "entry", [b"/Q 2", b"/Q 1.0", b"/Q 14 0 R", b"/Q 1 /BS << /W 1 >>", b"/Q 1 /AP << /N 15 0 R >>"]
)
def test_centering_requires_a_plain_blank_and_literal_alignment(entry):
    o = blanks(centered=True)
    o[5] = o[5].replace(b"/Q 1", entry)
    o[14] = b"1"
    o[15] = stream(b"", BOX)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "n,old,new",
    [
        (6, DATE, b"/M (private)"),
        (6, DATE, b"/M 14 0 R"),
        (6, b"/V ()", b"/V ( )"),
        (6, b"/V ()", b"/V null"),
        (6, b"/F 4", b"/F 0"),
        (6, b"/F 4", b"/F 4 /BS << /W 1 >>"),
        (5, b"/F 4", b"/F 4 " + DATE),
        (6, b"/N 15 0 R", b"/N << /On 15 0 R >>"),
        (6, b"/N 15 0 R", b"/N 15 0 R /D 15 0 R"),
        (3, b"/Resources << >>", b"/Resources << /XObject << /Other 15 0 R >> >>"),
        (5, b"/MK << >>", b"/MK << /BG [1] >>"),
        (6, b"/V ()", b"/V () /DA (different)"),
    ],
)
def test_pair_conflicts_fail(n, old, new):
    o = blanks()
    assert old in o[n]
    o[n] = o[n].replace(old, new)
    o[14] = b"(D:20250101123015)"
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("body", [b" ", b"q Q", b"/Tx BMC EMC", b"0 g 0 0 10 10 re f"])
def test_mixed_never_infers_blank_from_nonempty_stream(body):
    o = blanks()
    o[15] = stream(body, BOX)
    with pytest.raises(p.FlattenFailedError, match="mixed present"):
        snapshot(build(o, 1))


def test_date_count_bounds():
    loss = snapshot(build(blanks(), 1)).static_loss
    for bad in (-1, 2, True, 0.5):
        with pytest.raises((ValueError, TypeError)):
            replace(loss, discarded_widget_dates=bad)


@pytest.mark.parametrize(
    "box",
    [
        BOX.replace(b"/Subtype /Form", b""),
        BOX.replace(b"/Resources << >>", b""),
        BOX.replace(b"<< >>", b"<< /Font << /F 14 0 R >> >>"),
    ],
)
def test_pair_requires_typed_form_and_its_own_resources(box):
    o = blanks()
    o[14] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    o[15] = stream(b"", box)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_pair_retains_matching_local_resources():
    o = blanks()
    o[14] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    resources = b"<< /Font << /F 14 0 R >> >>"
    o[15] = stream(b"", BOX.replace(b"<< >>", resources))
    o[6] = o[6][:-2] + b" /DR " + resources + b" >>"
    result = snapshot(build(o, 1))
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        saved = copy.pages[1].Resources.XObject.PdfactsW0
        assert saved.Resources.Font.F.BaseFont == q.Name.Helvetica


@pytest.mark.parametrize("change", ["same-page", "extra-blank", "centered-sibling", "other-owner"])
def test_pair_has_exactly_two_widgets_on_different_pages(change):
    o = blanks()
    if change == "same-page":
        o[3] = o[3].replace(b"[5 0 R]", b"[5 0 R 6 0 R]")
        o[4] = o[4].replace(b"[6 0 R]", b"[]")
        o[6] = o[6].replace(b"/P 4", b"/P 3").replace(b"[5 5 25 25]", b"[35 5 55 25]")
    elif change == "extra-blank":
        o[7] = o[5].replace(b"[5 5 25 25]", b"[35 5 55 25]")
        for n in (3, 12):
            o[n] = o[n].replace(b"[5 0 R", b"[7 0 R 5 0 R")
    elif change == "centered-sibling":
        o[5] = o[5][:-2] + b"/Q 1 >>"
    else:
        o[6] = o[6].replace(b"/Parent 12", b"/Parent 5")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("centered", [True, False])
def test_independent_omission_and_date_checks(tmp_path, monkeypatch, centered):
    data = build(blanks(centered=centered), 1)
    status, record = end_to_end(tmp_path, monkeypatch, {"blank": data})
    assert status == 0, (record["failures"], record["gaps"])
    mode = record["inputs"][sha(data)]["modes"]["static"]
    assert mode["outcome"] == "success"
    assert mode["loss"]["discarded_widget_dates"] == int(not centered)
    assert mode["loss"]["blank_widgets"] == 1
    assert "20250101123015" not in repr(record)


def test_gate_detects_missing_date(monkeypatch):
    apply = p.EditSession.apply

    def changed(*args):
        result = apply(*args)
        return replace(result, static_loss=replace(result.static_loss, discarded_widget_dates=0))

    monkeypatch.setattr(p.EditSession, "apply", changed)
    row = gate.run_mode(build(blanks(), 1), "static")
    assert any("discarded_widget_dates" in detail for detail in row["verifications"])
