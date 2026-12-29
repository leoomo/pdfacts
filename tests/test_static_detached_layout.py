"""Paragraphs with layout outside the reading order, constructed from bytes (#613)."""

import io
import json
from dataclasses import replace
from decimal import Decimal

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, build_with_object_stream, stream
from test_flatten_static_blank import snapshot
from test_flatten_tagged import MARKED, tagged
from test_gate_static_acceptance import end_to_end, gate, sha

TEXT = b"/Span << /MCID 2 >> BDC BT /F1 8 Tf 62 76 Td (sample) Tj ET EMC"
ATTR = b"<< /O /Layout /LineHeight 12.5 /TextAlign /Center >>"


def layout():
    o = tagged(branching=True)
    o[4] = o[4].replace(b"/Contents 6", b"/Contents 40")
    o[40] = stream(MARKED)
    o[5] = o[5].replace(b"/XObject", b"/Font << /F1 41 0 R >> /XObject")
    o[41] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    o[6] = stream(MARKED + b" " + TEXT)
    o[20] = o[20].replace(b"/RoleMap", b"/ClassMap << /Body << /O /Layout >> >> /RoleMap")
    o[31] = b"[null 22 0 R 50 0 R]"
    o[50] = b"<< /S /Span /P 51 0 R /Pg 3 0 R /K 2 /C /Body >>"
    o[51] = b"<< /S /P /P 52 0 R /A 53 0 R /K 50 0 R >>"
    o[52] = b"<< /S /Sect /K 51 0 R >>"
    o[53] = ATTR
    return o


def packed(objects, *, extra=()):
    o = objects.copy()
    o[42], o[43] = o.pop(7), o.pop(8)
    o[3] = o[3].replace(b"7 0 R", b"42 0 R")
    o[5] = o[5].replace(b"8 0 R", b"43 0 R")
    members = [(n, o.pop(n)) for n in (*extra, 20, 30, 31, 33, 34, 50, 51, 52, 53)]
    return build_with_object_stream(
        o, members, {n: i for i, (n, _) in enumerate(members)}, 1, deflate=True
    )


@pytest.mark.parametrize("pack", [False, True])
def test_keep_page_slot_and_layout_outside_the_reading_order(pack):
    data = packed(layout()) if pack else build(layout(), 1)
    result = snapshot(data)
    assert result == snapshot(data)
    assert result.static_loss.detached_layout_paragraphs == 1
    assert result.static_loss.logical_artifacts == result.static_loss.isolated_text_slots == 0
    gate.verify_placements(data, result)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        page = doc.pages[0].obj
        tree = doc.Root.StructTreeRoot
        assert [node.S for node in tree.K.K] == [
            q.Name.P,
            q.Name.Form,
            q.Name.Intro,
            q.Name.Link,
            q.Name.Form,
        ]
        assert tree.ParentTree.Nums[0] == page.StructParents == 2
        row = tree.ParentTree.Nums[1]
        assert len(row) == 4 and row[3].K.MCID == 3 and row[3].objgen == tree.K.K[4].objgen
        span = row[2]
        assert span.K == 2 and span.Pg.objgen == page.objgen and span.S == q.Name.Span
        assert span.C == q.Name.Body and tree.ClassMap.Body.O == q.Name.Layout
        parent = span.P
        assert parent.S == q.Name.P and parent.K.objgen == span.objgen
        assert parent.P.K.objgen == parent.objgen and "/P" not in parent.P
        attr = parent.A
        assert attr.is_indirect and set(attr.keys()) == {"/O", "/LineHeight", "/TextAlign"}
        assert attr.O == q.Name.Layout and attr.TextAlign == q.Name.Center
        assert attr.LineHeight == Decimal("12.5")
        assert page.Contents[1].read_raw_bytes() == MARKED + b" " + TEXT
        assert not doc.get_warnings()


@pytest.mark.parametrize("align", [b"/Start", b"/End", b"/Center", b"/Justify"])
def test_layout_height_is_not_rounded_during_verification(align):
    o = layout()
    o[53] = ATTR.replace(b"/Center", align).replace(b"12.5", b"12.50000000000001")
    data = packed(o)
    result = snapshot(data)
    gate.verify_placements(data, result)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        attr = doc.Root.StructTreeRoot.ParentTree.Nums[1][2].P.A
        assert bytes(attr.TextAlign) == align and attr.LineHeight == Decimal("12.50000000000001")


def test_count_paragraphs_not_classes_or_unique_values():
    o = layout()
    o[6] = stream(MARKED + b" " + TEXT + b" " + TEXT.replace(b"/Span << /MCID 2", b"/P << /MCID 3"))
    o[31] = b"[null 22 0 R 50 0 R 54 0 R]"
    o[52] = b"<< /S /Sect /K [55 0 R 51 0 R] >>"
    o[54] = b"<< /S /Span /P 55 0 R /Pg 3 0 R /K 3 >>"
    o[55] = b"<< /S /P /P 52 0 R /A 56 0 R /K 54 0 R >>"
    o[56] = ATTR
    for expected in [2, 1, 0]:
        data = build(o, 1)
        result = snapshot(data)
        assert result.static_loss.detached_layout_paragraphs == expected
        gate.verify_placements(data, result)
        if expected == 2:
            o[51] = o[51].replace(b"/A 53 0 R", b"/C /Body")
        elif expected == 1:
            o[55] = o[55].replace(b"/A 56 0 R", b"/C /Body")


@pytest.mark.parametrize("mode", [None, "strict", "compatible"])
def test_only_static(mode):
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    with pytest.raises(p.FlattenFailedError):
        p.EditSession(build(layout(), 1)).add(op).apply()


@pytest.mark.parametrize(
    "index,old,new",
    [
        (51, b"/S /P", b"/S /Intro"),
        (51, b"/S /P", b"/S /Sect"),
        (51, b"/P 52", b"/P 21"),
        (51, b"/K 50 0 R", b"/K [50 0 R 50 0 R]"),
        (51, b"/A", b"/C /Body /A"),
        (51, b"/A", b"/AA << >> /A"),
        (51, b"/A", b"/Pg 3 0 R /A"),
        (51, b"/A", b"/NS null /A"),
        (51, b"53 0 R", ATTR),
        (51, b"53 0 R", b"[53 0 R]"),
        (50, b"/Span", b"/P"),
        (50, b"/P 51", b"/P 52"),
        (50, b"/Pg 3", b"/Pg 4"),
        (50, b"/K 2", b"/K 2.0"),
        (50, b"/K 2", b"/K 54 0 R"),
        (50, b"/Body", b"/Absent"),
        (52, b"/K", b"/A 53 0 R /K"),
        (20, b"/Intro /P", b"/P /Span /Intro /P"),
        (20, b"/Intro /P", b"/Span null /Intro /P"),
        (20, b"/RoleMap", b"/Namespaces [] /RoleMap"),
        (21, b"22 0 R", b"22 0 R 51 0 R"),
        (31, b"50 0 R", b"22 0 R"),
        (53, b"/Layout", b"/Table"),
        (53, b"/O", b"/S /GoTo /O"),
        (53, b"/O", b"/Next null /O"),
        (53, b"/O", b"/Placement /Block /O"),
        (53, b"/TextAlign /Center", b""),
        (53, b"/Center", b"(Center)"),
        (53, b"/Center", b"/Unknown"),
        (53, b"12.5", b"0"),
        (53, b"12.5", b"-1"),
        (53, b"12.5", b"true"),
        (53, b"12.5", b"54 0 R"),
    ],
)
def test_refuse_ambiguous_routes_and_attributes(index, old, new):
    o = layout()
    assert old in o[index]
    o[index] = o[index].replace(old, new, 1)
    if b"54 0 R" in new:
        o[54] = b"2" if index == 50 else b"12.5"
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed(o))


@pytest.mark.parametrize(
    "index,old,new,indirect",
    [
        (50, b"/K 2", b"/K 54 0 R", b"2"),
        (53, b"12.5", b"54 0 R", b"12.5"),
        (53, b"/Center", b"54 0 R", b"/Center"),
        (51, b"/S /P", b"/S 54 0 R", b"/P"),
        (51, b"/S /P", b"/S /Intro", None),
        (51, b"/S", b"/Type null /S", None),
        (50, b"/S", b"/Type null /S", None),
        (51, b"/A", b"/C /Body /A", None),
        (50, b"/Body", b"/Absent", None),
        (50, b"/Pg 3", b"/Pg 4", None),
        (53, b"/O", b"/AA null /O", None),
    ],
)
def test_independent_gate_rejects_source_substitution(index, old, new, indirect):
    o = layout()
    result = snapshot(build(o, 1))
    o[index] = o[index].replace(old, new, 1)
    if indirect:
        o[54] = indirect
    data = packed(o)
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)
    with pytest.raises(gate.VerificationError, match="layout"):
        gate.verify_placements(data, result)


@pytest.mark.parametrize("number", [20, 30, 31, 33, 50, 51, 52, 53])
def test_dormant_alias_in_source_fails_independently(number):
    clean = snapshot(build(layout(), 1))
    o = layout()
    o[54] = b"<< /Other [%d 0 R] >>" % number
    data = packed(o)
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)
    with pytest.raises(gate.VerificationError, match="layout"):
        gate.verify_placements(data, clean)


@pytest.mark.parametrize(
    "text",
    [
        b"",
        TEXT + b" " + TEXT,
        TEXT.replace(b"/Span", b"/Figure"),
        TEXT.replace(b"MCID 2", b"MCID 1"),
    ],
)
def test_require_physical_mark(text):
    o = layout()
    o[6] = stream(MARKED + b" " + text)
    data = build(o, 1)
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)
    with pytest.raises(gate.VerificationError):
        gate.verify_placements(data, snapshot(build(layout(), 1)))


@pytest.mark.parametrize(
    "old,new",
    [
        (b"/LineHeight 12.5", b"/LineHeight 13.5"),
        (b"/Center", b"/Start "),
        (b"/S /Sect", b"/S /Part"),
        (b"/Span << /MCID 2", b"/P    << /MCID 2"),
        (b"(sample)", b"(change)"),
    ],
)
def test_changed_saved_layout_or_content(monkeypatch, old, new):
    data = build(layout(), 1)
    answer = snapshot(data)
    assert answer.data.count(old) == 1 and len(old) == len(new)
    altered = answer.data.replace(old, new)
    with pytest.raises(gate.VerificationError):
        gate.verify_placements(data, replace(answer, data=altered))
    write = QpdfDocument.write_flattened
    monkeypatch.setattr(
        QpdfDocument, "write_flattened", lambda *args: replace(write(*args), data=altered)
    )
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)


@pytest.mark.parametrize("wrong", [0, 2, True, -1])
def test_receipt_must_match_both_walks(monkeypatch, wrong):
    data = build(layout(), 1)
    result = snapshot(data)
    if type(wrong) is bool or wrong < 0:
        with pytest.raises(TypeError if type(wrong) is bool else ValueError):
            replace(result.static_loss, detached_layout_paragraphs=wrong)
    else:
        with pytest.raises(gate.VerificationError, match="layout"):
            gate.verify_placements(
                data,
                replace(
                    result,
                    static_loss=replace(result.static_loss, detached_layout_paragraphs=wrong),
                ),
            )
    write = QpdfDocument.write_flattened

    def change(*args):
        written = write(*args)
        return replace(written, static=replace(written.static, detached_layout_paragraphs=wrong))

    monkeypatch.setattr(QpdfDocument, "write_flattened", change)
    with pytest.raises(p.FlattenFailedError):
        snapshot(data)


def test_distribution_warning_in_both_formats_and_totals(tmp_path, monkeypatch, capsys):
    import static_review

    data = build(layout(), 1)
    status, report = end_to_end(tmp_path, monkeypatch, {"layout": data})
    assert status == 0, (report["failures"], report["gaps"])
    mode = report["inputs"][sha(data)]["modes"]["static"]
    assert mode["outcome"] == "success" and mode["loss"]["detached_layout_paragraphs"] == 1
    capsys.readouterr()
    output = snapshot(data).data
    assert static_review.review(data, output) == 0
    text = capsys.readouterr().out
    assert "detached_layout_paragraphs 1" in text and "may skip" in text
    assert static_review.review(data, output, as_json=True) == 0
    encoded = capsys.readouterr().out
    summary = json.loads(encoded)
    assert summary["loss"]["detached_layout_paragraphs"] == 1
    assert any(
        "may skip" in warning and "reading order" in warning for warning in summary["warnings"]
    )
    assert "sample" not in text + encoded
