"""Private reset defaults in byte-built synthetic fields. No action execution."""

import io
import sys
from pathlib import Path

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build, build_with_object_stream, stream
from test_flatten_static import BLUE, form
from test_flatten_static_blank import snapshot

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench" / "gates"))
import static_acceptance as gate  # noqa: E402

DEFAULT = b"(reset-sentinel)"
CURRENT = b"(current-sentinel)"


def declarations(kind=b"/Tx", *, split=False):
    o = form(False)
    o[17], o[18] = o.pop(7), o.pop(8)
    o[6] = o[6].replace(b"/N 8", b"/N 18")
    o[5] = o[5].replace(b"/N 7", b"/N 17")
    field = b"/T (one) /V " + CURRENT + b" /DV 20 0 R"
    if kind == b"/Ch":
        field += b" /Opt [" + DEFAULT + b" " + CURRENT + b"] /I [1]"
    if split:
        o[1] = o[1].replace(b"5 0 R", b"16 0 R")
        o[16] = b"<< /T (parent) /FT " + kind + b" /Kids [15 0 R] >>"
        o[15] = b"<< /Parent 16 0 R /Kids [5 0 R] " + field + b" >>"
        field = b"/Parent 15 0 R"
    else:
        field = b"/FT " + kind + b" " + field
    o[5] = o[5].replace(b"/FT /Tx /T (one) /V (value-sentinel)", field)
    o[20] = DEFAULT
    return o


def encode(o, packed):
    if not packed:
        return build(o, 1)
    members = [(n, v) for n, v in o.items() if n not in (2, 3, 17, 18, 30)]
    plain = {n: v for n, v in o.items() if (n, v) not in members}
    return build_with_object_stream(
        plain, members, {n: i for i, (n, _) in enumerate(members)}, 1, deflate=True
    )


@pytest.mark.parametrize("kind", [b"/Tx", b"/Ch"])
@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("packed", [False, True])
def test_reset_default_does_not_supply_the_drawing(kind, split, packed):
    source = declarations(kind, split=split)
    data = encode(source, packed)
    result = snapshot(data)
    assert result == snapshot(data)
    assert data == encode(source, packed)
    assert result.static_loss.fields == result.static_loss.widgets == 2
    assert result.static_loss.blank_widgets == 0
    assert not result.generated_appearances and not result.removed_actions
    assert b"sentinel" not in result.data and "sentinel" not in repr(result)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        assert "/AcroForm" not in copy.Root and "/Annots" not in copy.pages[0].obj
        assert copy.pages[0].Resources.XObject.PdfactsW0.read_bytes() == BLUE
        assert not copy.get_warnings()
    row = gate.run_mode(data, "static")
    assert row["outcome"] == "success" and not row["verifications"]
    assert row["declarations"] == {
        "v direct": 1,
        "v stream": 0,
        "dv direct": 0,
        "dv stream": 0,
        "dv indirect": 1,
    }


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize(
    "change",
    [
        "alias",
        "unlisted",
        "catalog",
        "stale",
        "missing",
        "null",
        "empty",
        "number",
        "array",
        "stream",
        "current",
        "empty current",
        "no current",
        "inherited",
        "child",
        "missing artwork",
        "untyped",
        "duplicate",
    ],
)
def test_private_defaults_require_a_single_verified_owner_and_saved_art(change, packed):
    split = change in ("inherited", "child")
    o = declarations(split=split)
    if change == "alias":
        o[6] = o[6].replace(b"/FT", b"/V (other) /DV 20 0 R /FT")
    elif change == "unlisted":
        o[21] = b"<< /Extra [20 0 R] >>"
    elif change == "catalog":
        o[1] = o[1].replace(b"/Pages", b"/Other 20 0 R /Pages")
    elif change == "stale":
        o[5] = o[5].replace(b"20 0 R", b"20 1 R")
    elif change == "missing":
        del o[20]
    elif change in ("null", "empty", "number", "array"):
        o[20] = {"null": b"null", "empty": b"()", "number": b"5", "array": b"[(one)]"}[change]
    elif change == "stream":
        o[30] = stream(b"reset-sentinel")
        o[5] = o[5].replace(b"20 0 R", b"30 0 R")
    elif change == "current":
        o[5] = o[5].replace(CURRENT, b"21 0 R")
        o[21] = CURRENT
    elif change == "empty current":
        o[5] = o[5].replace(CURRENT, b"()")
    elif change == "no current":
        o[5] = o[5].replace(b"/V " + CURRENT, b"")
    elif split:
        o[15] = o[15].replace(b"/DV 20 0 R", b"")
        target = 16 if change == "inherited" else 5
        o[target] = o[target][:-2] + b" /DV 20 0 R >>"
    elif change == "missing artwork":
        o[5] = o[5].replace(b"/AP << /N 17 0 R >>", b"")
    elif change == "untyped":
        o[17] = o[17].replace(b"/Subtype /Form", b"")
    else:
        assert change == "duplicate"
        o[5] = o[5].replace(b"/DV", b"/D#56 (duplicate) /DV")
    with pytest.raises(p.FlattenFailedError) as exc:
        snapshot(encode(o, packed))
    assert "sentinel" not in str(exc.value)


@pytest.mark.parametrize("packed", [False, True])
def test_one_terminal_default_serves_both_siblings_but_never_supplies_missing_ink(packed):
    o = declarations(split=True)
    o[1] = o[1].replace(b"6 0 R 16", b"16")
    o[6] = o[6].replace(b"/FT /Tx /T (two)", b"/Parent 15 0 R")
    o[15] = o[15].replace(b"/Kids [5 0 R]", b"/Kids [6 0 R 5 0 R]")
    result = snapshot(encode(o, packed))
    assert result.static_loss.fields == 1 and result.static_loss.widgets == 2
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        resources = copy.pages[0].Resources.XObject
        assert resources.PdfactsW0.read_bytes() == BLUE
        assert resources.PdfactsW1.read_bytes() == b"q Q"
    o[6] = o[6].replace(b"/AP << /N 18 0 R >>", b"")
    with pytest.raises(p.FlattenFailedError):
        snapshot(encode(o, packed))


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("value", [b"()", DEFAULT])
def test_even_an_empty_indirect_default_cannot_establish_blankness(packed, value):
    o = declarations()
    o[5] = o[5].replace(CURRENT, b"()").replace(b"/AP << /N 17 0 R >>", b"")
    o[20] = value
    with pytest.raises(p.FlattenFailedError):
        snapshot(encode(o, packed))


@pytest.mark.parametrize("packed", [False, True])
def test_a_direct_default_and_a_private_default_have_the_same_saved_ink(packed):
    o = declarations()
    direct = declarations()
    direct[5] = direct[5].replace(b"20 0 R", direct.pop(20))
    for source in (direct, o):
        data = encode(source, packed)
        result = snapshot(data)
        with p.open(result.data) as copy:
            assert p.fields(copy) == p.widgets(copy, 0) == ()
            rgb = copy.pages[0].render(pixel_format="rgb")
            offset = (rgb.height - 21) * rgb.row_length + 3 * 20
            assert rgb.data[offset : offset + 3] == bytes([0, 0, 255])
