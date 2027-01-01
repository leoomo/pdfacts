"""Synthetic literal searches. Metrics from Adobe Helvetica.afm, in 1000ths."""

import pytest

import pdfacts as p
from synthetic.builder import stream
from test_text_lines_v2 import HELVETICA
from test_text_reader import page_file


def _page(show, rotation=0, font=HELVETICA, objects=None):
    return page_file(
        b"BT /F1 10 Tf 20 100 Td " + show + b" ET",
        page=b"/Rotate %d" % rotation,
        objects={5: font, **(objects or {})},
    )


def _check(q, x, y, width):
    low, high = y - 10 * 207 / 925, y + 10 * 718 / 925
    for point, pair in zip(
        (q.p1, q.p2, q.p3, q.p4),
        ((x, low), (x + width, low), (x + width, high), (x, high)),
        strict=True,
    ):
        assert (point.x, point.y) == pytest.approx(pair)


@pytest.mark.parametrize("rotation,rules", [(0, p.TextRules.V2), (90, p.TextRules.V3)])
def test_hello(rotation, rules):
    with p.open(_page(b"(Hello world) Tj", rotation)) as doc:
        (match,) = p.find_text(doc, 0, "  Hello  \u2003world ", rules=rules)
        assert isinstance(match, p.TextMatch)
        assert match.page_index == 0 and match.rules is rules
        assert match.glyphs == (0, 1, 2, 3, 4, 6, 7, 8, 9, 10)
        (quad,) = match.quads
        _check(quad, 20, 100, sum([722, 556, 222, 222, 556, 278, 722, 556, 333, 222, 556]) / 100)
        assert p.find_text(doc, 0, "hello", rules=rules) == ()


def test_across():
    with p.open(_page(b"(AB) Tj 0 -20 Td (CD) Tj")) as doc:
        (match,) = p.find_text(doc, 0, "B C")
        assert match.glyphs == (1, 2)
        first, last = match.quads
        _check(first, 26.67, 100, 6.67)
        _check(last, 20, 80, 7.22)


def test_leftmost():
    with p.open(_page(b"(aaa aa) Tj")) as doc:
        assert [m.glyphs for m in p.find_text(doc, 0, "aa")] == [(0, 1), (4, 5)]


@pytest.mark.parametrize("rules", list(p.TextRules))
def test_join(rules):
    with p.open(_page(b"(exam-) Tj 0 -20 Td (ple) Tj")) as doc:
        assert not p.find_text(doc, 0, "example", rules=rules)
        (whole,) = p.find_text(doc, 0, "exam- ple", rules=rules)
        assert whole.glyphs == tuple(range(8))
        (hit,) = p.find_text(doc, 0, "example", rules=rules, join_hyphens=True)
        assert hit.glyphs == (0, 1, 2, 3, 5, 6, 7)
        assert len(hit.quads) == 2
        gs = p.glyphs(doc, 0, rules=rules)
        assert "".join(gs[i].text for i in hit.glyphs) == "example"


def test_turned():
    with p.open(_page(b"0 1 -1 0 20 100 Tm (AB) Tj")) as doc:
        assert p.find_text(doc, 0, "AB", rules="v1") == ()
        (hit,) = p.find_text(doc, 0, "AB", rules="v3")
        assert hit.glyphs == (0, 1)
        assert hit.quads[0].p2.y == pytest.approx(113.34)


def test_unknown_line():
    font = HELVETICA.replace(
        b"/WinAnsiEncoding",
        b"<< /BaseEncoding /WinAnsiEncoding /Differences [66 /Unmapped] >> "
        b"/FirstChar 65 /LastChar 66 /Widths [667 667]",
    )
    with p.open(_page(b"(A) Tj 0 -20 Td (B) Tj", font=font)) as doc:
        found = p.find_text(doc, 0, "A")
        assert isinstance(found, p.Unknown)
        assert found.reason is p.UnknownReason.UNREADABLE and "line 1" in found.detail


@pytest.mark.parametrize(
    "needle",
    ["", "  ", "A" * 4097, "a\x00b", "\x00", "\x85", "A\x85B", "A\x0bB", "A\x0cB", "A\x1cB"],
)
def test_errors(needle):
    with p.open(_page(b"(A) Tj")) as doc, pytest.raises(ValueError):
        p.find_text(doc, 0, needle)


def test_multi_character_code():
    font = HELVETICA.replace(b">>", b"/ToUnicode 7 0 R >>")
    cmap = stream(b"1 beginbfchar <41> <00660069> endbfchar")
    with p.open(_page(b"(AB) Tj", font=font, objects={7: cmap})) as doc:
        assert p.find_text(doc, 0, "fi")[0].glyphs == (0,)
        assert p.find_text(doc, 0, "iB")[0].glyphs == (0, 1)


def test_actual_text_indices():
    show = b"(A ) Tj /Span << /ActualText (x) >> BDC (shown) Tj EMC ( B) Tj"
    with p.open(_page(show)) as doc:
        for rules, index in [(p.TextRules.V1, 4), (p.TextRules.V2, 8)]:
            (hit,) = p.find_text(doc, 0, "B", rules=rules)
            assert hit.glyphs == (index,)
            assert p.glyphs(doc, 0, rules=rules)[index].text == "B"


@pytest.mark.parametrize("rules", [p.TextRules.V2, p.TextRules.V3])
def test_soft_hyphen(rules):
    font = HELVETICA.replace(b">>", b"/ToUnicode 7 0 R >>")
    cmap = stream(b"1 beginbfchar <2D> <00AD> endbfchar")
    with p.open(_page(b"(A-) Tj 0 -20 Td (B-) Tj", font=font, objects={7: cmap})) as doc:
        (hit,) = p.find_text(doc, 0, "AB\xad", rules=rules, join_hyphens=True)
        assert hit.glyphs == (0, 2, 3)


def test_unknown_quad(monkeypatch):
    from dataclasses import replace

    from pdfacts.text import search

    with p.open(_page(b"(AB) Tj")) as doc:
        read = search.glyphs

        def uncertain(*args, **kwargs):
            a, b = read(*args, **kwargs)
            return a, replace(b, quad=p.Unknown("unreadable", "missing corners"))

        monkeypatch.setattr(search, "glyphs", uncertain)
        result = p.find_text(doc, 0, "AB")
        assert isinstance(result, p.Unknown)
        assert "line 0" in result.detail and "glyph 1" in result.detail
        assert p.find_text(doc, 0, "A")[0].glyphs == (0,)


def test_limit():
    with (
        p.open(_page(b"(ABC) Tj"), limits=p.Limits(max_items_per_page=2)) as doc,
        pytest.raises(p.LimitExceededError),
    ):
        p.find_text(doc, 0, "B")


def test_unknown_layout():
    from synthetic.builder import build_with_object_stream

    # Two conflicting definitions for compressed object 9 invalidate the QPDF read.
    data = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] /UserUnit 9 0 R >>",
        },
        [(9, b"2"), (9, b"3")],
        {9: 0},
        1,
    )
    with p.open(data) as doc:
        result = p.find_text(doc, 0, "absent")
        assert isinstance(result, p.Unknown)
        assert result.reason is p.UnknownReason.INVALID


@pytest.mark.parametrize("separator", ["\t", "\n", "\r", "\r\n", " \t\r\n "])
def test_pasted_whitespace(separator):
    with p.open(_page(b"(Hello world) Tj")) as doc:
        (hit,) = p.find_text(doc, 0, "Hello" + separator + "world")
        assert hit.glyphs == (0, 1, 2, 3, 4, 6, 7, 8, 9, 10)


def test_pasted_break_keeps_the_hyphen():
    with p.open(_page(b"(exam-) Tj 0 -20 Td (ple) Tj")) as doc:
        assert p.find_text(doc, 0, "exam\nple", join_hyphens=False) == ()
        (hit,) = p.find_text(doc, 0, "exam-\nple", join_hyphens=False)
        assert hit.glyphs == tuple(range(8))


@pytest.mark.parametrize("rules", ["v2", "v3"])
@pytest.mark.parametrize("surround", [False, True])
def test_uncovered_glyph(rules, surround):
    from test_text_heights_v2 import SIMPLE, descriptor, page

    font = SIMPLE
    show = b"BT /F2 10 Tf 20 100 Td (A) Tj ET"
    if surround:
        font = SIMPLE.replace(
            b">>", b"/Encoding << /BaseEncoding /WinAnsiEncoding /Differences [65 /Unmapped] >> >>"
        )
        show = b"BT /F1 10 Tf 20 100 Td (B) Tj /F2 10 Tf (A) Tj /F1 10 Tf (C) Tj ET"
    with p.open(page({10: font, 11: descriptor(b"/Ascent 0 /Descent -200")}, show)) as doc:
        for needle in ("B C", "B", "A"):
            found = p.find_text(doc, 0, needle, rules=rules)
            assert isinstance(found, p.Unknown)
            assert found.reason is p.UnknownReason.UNREADABLE
            assert f"glyph {int(surround)}" in found.detail
            assert "quad" in found.detail and "line " not in found.detail


@pytest.mark.parametrize("rules", list(p.TextRules))
def test_degenerate_middle(rules):
    with p.open(_page(b"(X) Tj 1 0 0 0 26.67 100 Tm (A) Tj 1 0 0 1 26.67 100 Tm (Y) Tj")) as doc:
        for needle in ("A", "XY"):
            answer = p.find_text(doc, 0, needle, rules=rules)
            assert isinstance(answer, p.Unknown)
            assert answer.reason is p.UnknownReason.UNREADABLE and "glyph 1" in answer.detail


@pytest.mark.parametrize("rules", ["v1", "v2"])
def test_known_turned_exemption(rules):
    with p.open(_page(b"(X) Tj 0 1 -1 0 50 50 Tm (A) Tj")) as doc:
        assert p.find_text(doc, 0, "A", rules=rules) == ()
        assert p.find_text(doc, 0, "X", rules=rules)[0].glyphs == (0,)


@pytest.mark.parametrize("rules", ["v2", "v3"])
@pytest.mark.parametrize("left,right", [(1, -1), (-1, 1), (-1, -1)])
def test_span_handedness(rules, left, right):
    show = b"1 0 0 %d 20 100 Tm (A) Tj 1 0 0 %d 26.67 100 Tm (B) Tj" % (left, right)
    with p.open(_page(show)) as doc:
        q = p.find_text(doc, 0, "AB", rules=rules)[0].quads[0]
        low, high = -2070 / 925, 7180 / 925
        near, far = (low, high) if left == right else (high, low)
        assert [q.p1.y, q.p2.y, q.p3.y, q.p4.y] == pytest.approx(
            [100 + left * low, 100 + right * near, 100 + right * far, 100 + left * high]
        )
        assert [q.p1.x, q.p2.x, q.p3.x, q.p4.x] == pytest.approx([20, 33.34, 33.34, 20])


def test_crossing_transverse_edges():
    # Two i advances of 2.22. The second ends on the first start edge
    # at a slight angle, so the two transverse edges cross at the baseline.
    with p.open(_page(b"(i) Tj 1 0.01 -0.01 1 17.78 99.9778 Tm (i) Tj")) as doc:
        found = p.find_text(doc, 0, "ii")
        assert isinstance(found, p.Unknown)
        assert "line 0" in found.detail and "glyphs 0 and 1" in found.detail


def test_zero_advance():
    font = HELVETICA.replace(b">>", b"/FirstChar 65 /LastChar 65 /Widths [0] /ToUnicode 7 0 R >>")
    cmap = stream(b"1 beginbfchar <41> <200B> endbfchar")
    with p.open(_page(b"(A) Tj", font=font, objects={7: cmap})) as doc:
        (hit,) = p.find_text(doc, 0, "\u200b")
        assert hit.glyphs == (0,)
        _check(hit.quads[0], 20, 100, 0)


@pytest.mark.parametrize("rules", ["v1", "v2", "v3"])
@pytest.mark.parametrize("needle", ["X", "Q"])
def test_turned_unknown_text(rules, needle):
    font = HELVETICA.replace(b">>", b"/ToUnicode 7 0 R >>")
    cmap = stream(b"1 beginbfchar <42> <D800> endbfchar")
    show = b"(X) Tj 0 1 -1 0 50 50 Tm (B) Tj"
    with p.open(_page(show, font=font, objects={7: cmap})) as doc:
        result = p.find_text(doc, 0, needle, rules=rules)
        assert isinstance(result, p.Unknown)
        assert result.reason is p.UnknownReason.UNREADABLE
        if rules == "v3":
            assert "line 1" in result.detail
        else:
            assert "glyph 1: text:" in result.detail


@pytest.mark.parametrize("needle", ["X", "A"])
def test_turned_unknown_quad(needle):
    from test_text_heights_v2 import SIMPLE, descriptor, page

    objects = {10: SIMPLE, 11: descriptor(b"/Ascent 0 /Descent -200")}
    show = b"BT /F1 10 Tf 20 100 Td (X) Tj 0 1 -1 0 50 50 Tm /F2 10 Tf (A) Tj ET"
    with p.open(page(objects, show)) as doc:
        result = p.find_text(doc, 0, needle)
        assert isinstance(result, p.Unknown)
        assert result.reason is p.UnknownReason.UNREADABLE
        assert "glyph 1: quad:" in result.detail


@pytest.mark.parametrize("rules", ["v2", "v3"])
def test_space_without_quad_is_exempt(rules):
    from test_text_heights_v2 import SIMPLE, descriptor, page

    font = SIMPLE.replace(b"65", b"32")
    objects = {10: font, 11: descriptor(b"/Ascent 0 /Descent -200")}
    show = b"BT /F1 10 Tf 20 100 Td (X) Tj /F2 10 Tf ( ) Tj /F1 10 Tf (Y) Tj ET"
    with p.open(page(objects, show)) as doc:
        space = p.glyphs(doc, 0, rules=rules)[1]
        assert space.text == " " and isinstance(space.quad, p.Unknown)
        (hit,) = p.find_text(doc, 0, "X Y", rules=rules)
        assert hit.glyphs == (0, 2)
