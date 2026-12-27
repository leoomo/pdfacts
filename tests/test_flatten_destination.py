"""A synthetic two-page form with a local opening view (#369)."""

import io
import re
from dataclasses import replace
from decimal import Decimal

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build, stream
from test_flatten_forms import _flat, _objects, _pixel
from test_flatten_tagged import tagged

XYZ = b"[4 0 R /XYZ null -17.25 1.5]"


def opening(dest=XYZ, *, factory=_objects, indirect=False, extra=b""):
    o = factory()
    o[1] = o[1].replace(b"/Pages", b"/OpenAction 55 0 R /Pages")
    o[55] = b"<< /S /GoTo /D " + (b"56 0 R" if indirect else dest) + b" " + extra + b" >>"
    if indirect:
        o[56] = dest
    return o


@pytest.mark.parametrize("factory", [_objects, tagged])
@pytest.mark.parametrize("indirect", [False, True])
@pytest.mark.parametrize(
    "view,args",
    [
        (b"/Fit", []),
        (b"/FitV null", [None]),
        (b"/FitV -5", [-5]),
        (b"/XYZ null -17.25 1.5", [None, Decimal("-17.25"), Decimal("1.5")]),
        (b"/XYZ 0 15 0", [0, 15, 0]),
        (b"/XYZ null null null", [None, None, None]),
    ],
)
def test_local_view_targets_second_page_after_renumbering(factory, indirect, view, args):
    o = opening(
        b"[4 0 R " + view + b"]", factory=factory, indirect=indirect, extra=b"/Type /Action"
    )
    if not indirect:
        o[1] = o[1].replace(b"55 0 R", o.pop(55))
    data = build(o, 1)
    result = _flat(data)
    assert result == _flat(data)
    with q.open(io.BytesIO(result)) as saved, p.open(result) as doc:
        op = saved.Root.OpenAction
        assert set(op.keys()) == {"/Type", "/S", "/D"}
        assert op.Type == q.Name.Action and op.S == q.Name.GoTo
        assert op.D[0].objgen == saved.pages[1].obj.objgen
        assert op.D[0].objgen != (4, 0)
        assert bytes(op.D[1]) == view.split()[0]
        assert list(op.D)[2:] == args
        assert bool("/StructTreeRoot" in saved.Root) == (factory is tagged)
        assert not p.fields(doc) and not p.widgets(doc, 1)
        assert _pixel(doc.pages[1].render(pixel_format="rgb"), 35, 50) == (0, 0, 255)
        assert not doc.warnings


@pytest.mark.parametrize(
    "dest",
    [
        b"null",
        b"/Named",
        b"(named)",
        b"99 0 R",
        b"[]",
        b"[4 0 R]",
        b"[4 0 R /FitH null]",
        b"[4 0 R /Fit 0]",
        b"[4 0 R /FitV]",
        b"[4 0 R /XYZ 1 1]",
        b"[4 0 R /XYZ null null null 1]",
        b"[1 /Fit]",
        b"[null /Fit]",
        b"[2 0 R /Fit]",
        b"[11 0 R /Fit]",
        b"[88 0 R /Fit]",
        b"[99 0 R /Fit]",
        b"[4 1 R /Fit]",
        b"[4 0 R (/Fit)]",
        b"[4 0 R /FitV true]",
        b"[4 0 R /FitV (0)]",
        b"[4 0 R /FitV []]",
        b"[4 0 R /FitV 99 0 R]",
        b"[4 0 R /XYZ 0 0 -0.5]",
        b"[4 0 R /XYZ 0 0 false]",
        b"[4 0 R /XYZ 0 /A 1]",
        b"[4 0 R /XYZ null 57 0 R 1]",
        b"[4 0 R /XYZ null null 58 0 R]",
        b"[4 0 R /FitV 1000001]",
        b"[4 0 R /FitV 000000000000000000000000003]",
    ],
)
def test_invalid_destination_is_never_used(dest):
    o = opening(dest)
    o[88] = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 10 10] >>"
    o[57] = b"null"
    o[58] = b"1"
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


@pytest.mark.parametrize(
    "extra",
    [
        b"/Next << /S /GoTo /D [3 0 R /Fit] >>",
        b"/Next null",
        b"/N#65xt 99 0 R",
        b"/Next []",
        b"/NewWindow true",
        b"/F (other)",
        b"/Type /Other",
        b"/Type null",
        b"/Foo null",
        b"/A << >>",
        b"/D [3 0 R /Fit]",
        b"/JS ()",
    ],
)
def test_only_the_local_view_action_is_supported(extra):
    with pytest.raises(p.FlattenFailedError):
        _flat(build(opening(extra=extra), 1))


@pytest.mark.parametrize(
    "action",
    [
        b"/GoToR",
        b"/GoToE",
        b"/Named",
        b"/URI",
        b"/Launch",
        b"/JavaScript",
        b"(/GoTo)",
        b"null",
        b"99 0 R",
    ],
)
def test_action_kind_must_be_direct_goto_name(action):
    o = opening()
    o[55] = o[55].replace(b"/GoTo", action)
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


@pytest.mark.parametrize("action", [b"99 0 R", b"null", b"true", b"55 0 R"])
def test_broken_open_action_is_not_absence(action):
    o = opening()
    o[1] = o[1].replace(b"55 0 R", action)
    o[55] = stream(b"", b"/S /GoTo /D [4 0 R /Fit]")
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


@pytest.mark.parametrize("value", [b"[4 0 R /Fit]", b"(view)", b"/view"])
def test_existing_non_dictionary_destinations(value):
    o = opening()
    o[1] = o[1].replace(b"55 0 R", value)
    with q.open(io.BytesIO(_flat(build(o, 1)))) as doc:
        got = doc.Root.OpenAction
        if value.startswith(b"["):
            assert got[0].objgen == doc.pages[1].obj.objgen and got[1] == q.Name.Fit
        else:
            assert bytes(got) in (b"view", b"/view")


@pytest.mark.parametrize(
    "n,key",
    [
        (1, b"/Names << /JavaScript << /Names [] >> >>"),
        (1, b"/AA << >>"),
        (3, b"/AA << >>"),
        (10, b"/AA << >>"),
        (10, b"/A << /S /Hide >>"),
        (11, b"/AA << >>"),
        (11, b"/A << /S /Hide >>"),
        (1, b"/Perms << >>"),
        (13, b"/AA << >>"),
        (13, b"/A << /S /JavaScript /JS () >>"),
    ],
)
def test_local_destination_never_excuses_other_restrictions(n, key):
    o = opening()
    o[n] = o[n][:-2] + key + b" >>"
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


@pytest.mark.parametrize("entry", [b"/CO []", b"/A << /S /Hide >>", b"/SigFlags 1", b"/XFA []"])
def test_form_restrictions_and_unexpected_actions(entry):
    o = opening()
    o[1] = o[1].replace(b"/Fields", entry + b" /Fields")
    with pytest.raises(p.FlattenFailedError):
        _flat(build(o, 1))


@pytest.mark.parametrize(
    "old,new",
    [
        (b"/XYZ null", b"/XYZ 0   "),
        (b"-17.25", b"-17.35"),
        (b"1.5 ]", b"1.6 ]"),
        (b"/GoTo", b"/Hide"),
        (b"/OpenAction", b"/LostAction"),
        (b"/XYZ", b"/Fit"),
        (b"target", b"first"),
    ],
)
def test_reopen_checks_the_actual_destination(monkeypatch, old, new):
    from pdfacts.backends.qpdf import QpdfDocument

    original = QpdfDocument.write_flattened

    def corrupt(*args):
        out = original(*args)
        if old == b"target":
            with q.open(io.BytesIO(out.data)) as doc:
                a, b = (page.obj.objgen[0] for page in doc.pages)
            data = re.sub(rb"/D \[ %d 0 R" % b, b"/D [ %d 0 R" % a, out.data, count=1)
        else:
            data = out.data.replace(old, new, 1)
        assert data != out.data and len(data) == len(out.data)
        return replace(out, data=data)

    monkeypatch.setattr(QpdfDocument, "write_flattened", corrupt)
    with pytest.raises(p.FlattenFailedError, match="differ from plan|opening|destination"):
        _flat(build(opening(), 1))


def test_opening_view_preserves_limits_and_warning_checks():
    data = build(opening(), 1)
    with pytest.raises(p.LimitExceededError):
        _flat(data, limits=p.Limits(max_bytes=len(data) - 1))
    with pytest.raises(p.FlattenFailedError, match="warn"):
        _flat(re.sub(rb"/Size 56\b", b"/Size 96", data))
