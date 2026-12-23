"""The alphas of a glyph: `fill_alpha` and `stroke_alpha`, from the `gs` of
the content (issue #165, docs/conventions.md, "Glyphs, words and lines").

Each file is built byte by byte; the expected alphas are the numbers the
content sets, multiplied where a transparency group is drawn in, None where
the render mode paints nothing with that side.
"""

from __future__ import annotations

import sys
from decimal import Decimal
from pathlib import Path

import pytest

import pdfacts
from pdfacts import Glyph, GlyphRef, Point, Quad, TextRules, Unknown, UnknownReason
from pdfacts.backends import qpdf as qpdf_backend
from pdfacts.backends.qpdf import _UNREAD, _QuietView

# The views a document opens for the reads beside the text, at most.
_QUIET_BOUND = _QuietView.BOUND

sys.path.insert(0, str(Path(__file__).parent))

from synthetic.builder import (  # noqa: E402 build, build_with_object_stream, stream
    build,
    build_with_object_stream,
    stream,
)

HELVETICA = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
PLAIN_FORM = b"/Type /XObject /Subtype /Form"
GROUP_FORM = b"/Type /XObject /Subtype /Form /Group << /S /Transparency >>"
GSM = b"/Type /ExtGState /SMask << /S /Luminosity /G 9 0 R >>"
SMASK_GROUP = stream(b"", b"/Type /XObject /Subtype /Form /Group << /S /Transparency >>")
SOFT_MASK = Unknown(UnknownReason.NOT_READ, "a soft mask is set")
_STATE_UNREAD_DETAIL = "QPDF warns while a state of graphics state is read"
_GROUP_UNREAD_DETAIL = "QPDF warns while the /Group of the form is read"
STATE_UNREAD = Unknown(UnknownReason.UNREADABLE, _STATE_UNREAD_DETAIL)
GROUP_UNREAD = Unknown(UnknownReason.UNREADABLE, _GROUP_UNREAD_DETAIL)


def page(
    content: bytes,
    *,
    extgstate: bytes = b"",
    xobjects: bytes = b"",
    objects: dict[int, bytes] | None = None,
) -> bytes:
    resources = b"/Font << /F1 5 0 R >>"
    if extgstate:
        resources += b" /ExtGState << " + extgstate + b" >>"
    if xobjects:
        resources += b" /XObject << " + xobjects + b" >>"
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
            b" /Resources << " + resources + b" >> >>",
            4: stream(content),
            5: HELVETICA,
            9: SMASK_GROUP,
            **(objects or {}),
        },
        1,
    )


def v2(data: bytes):
    with pdfacts.open(data) as document:
        return pdfacts.glyphs(document, 0, rules=TextRules.V2)


def v1(data: bytes):
    with pdfacts.open(data) as document:
        return pdfacts.glyphs(document, 0)


def alphas(glyph: Glyph):
    return (glyph.fill_alpha, glyph.stroke_alpha)


# --- the alphas of the content ---------------------------------------------------------


def test_the_issue_example_a_fill_alpha_of_0_through_gs():
    data = page(
        b"q /GS0 gs BT /F1 11 Tf 72 770 Td (H) Tj ET Q",
        extgstate=b"/GS0 6 0 R",
        objects={6: b"<< /Type /ExtGState /ca 0 >>"},
    )
    (glyph,) = v2(data)
    assert glyph.text == "H"
    assert glyph.render_mode == 0
    assert alphas(glyph) == (0.0, None)


@pytest.mark.parametrize(
    ("mode", "wanted"),
    [
        (0, (0.5, None)),
        (1, (None, 0.25)),
        (2, (0.5, 0.25)),
        (3, (None, None)),
        (4, (0.5, None)),
        (5, (None, 0.25)),
        (6, (0.5, 0.25)),
        (7, (None, None)),
    ],
)
def test_the_alphas_with_the_render_modes(mode, wanted):
    data = page(
        b"BT /F1 11 Tf 72 770 Td /GS0 gs %d Tr (A) Tj ET" % mode,
        extgstate=b"/GS0 6 0 R",
        objects={6: b"<< /Type /ExtGState /ca 0.5 /CA 0.25 >>"},
    )
    (glyph,) = v2(data)
    assert alphas(glyph) == wanted


def test_q_restores_the_alphas():
    data = page(
        b"q /GS0 gs BT /F1 11 Tf 2 Tr 72 770 Td (A) Tj ET Q BT /F1 11 Tf 2 Tr 72 700 Td (B) Tj ET",
        extgstate=b"/GS0 6 0 R",
        objects={6: b"<< /Type /ExtGState /ca 0 /CA 0 >>"},
    )
    a, b = v2(data)
    assert alphas(a) == (0.0, 0.0)
    assert alphas(b) == (1.0, 1.0)


def test_a_gs_without_ca_leaves_the_alpha():
    data = page(
        b"BT /F1 11 Tf 2 Tr 72 770 Td /GS0 gs (A) Tj ET",
        extgstate=b"/GS0 6 0 R",
        objects={6: b"<< /Type /ExtGState /CA 0.25 >>"},
    )
    (glyph,) = v2(data)
    assert alphas(glyph) == (1.0, 0.25)


def test_two_gs_in_a_row():
    data = page(
        b"BT /F1 11 Tf 72 770 Td /GS0 gs /GS1 gs (A) Tj ET",
        extgstate=b"/GS0 6 0 R /GS1 7 0 R",
        objects={6: b"<< /Type /ExtGState /ca 0.5 >>", 7: b"<< /Type /ExtGState /ca 0.25 >>"},
    )
    (glyph,) = v2(data)
    assert glyph.fill_alpha == 0.25


# --- forms and groups -------------------------------------------------------------------


def test_a_plain_form_inherits_the_alphas():
    data = page(
        b"q /GS0 gs /F1 Do Q BT /F1 11 Tf 72 700 Td (A) Tj ET",
        extgstate=b"/GS0 6 0 R",
        xobjects=b"/F1 8 0 R",
        objects={
            6: b"<< /Type /ExtGState /ca 0 >>",
            8: stream(b"BT /F1 11 Tf 2 Tr 10 10 Td (F) Tj ET", PLAIN_FORM),
        },
    )
    f, a = v2(data)
    assert (f.text, f.fill_alpha, f.stroke_alpha) == ("F", 0.0, 1.0)
    assert alphas(a) == (1.0, None)


def test_a_group_under_an_alpha_of_0():
    data = page(
        b"q /GS0 gs /G1 Do Q",
        extgstate=b"/GS0 6 0 R",
        xobjects=b"/G1 8 0 R",
        objects={
            6: b"<< /Type /ExtGState /ca 0 >>",
            8: stream(b"BT /F1 11 Tf 2 Tr 10 10 Td (G) Tj ET", GROUP_FORM),
        },
    )
    (glyph,) = v2(data)
    assert (glyph.text, alphas(glyph)) == ("G", (0.0, 0.0))


def test_a_group_under_0_5_with_an_inner_gs_of_0_5():
    data = page(
        b"q /GS0 gs /G1 Do Q",
        extgstate=b"/GS0 6 0 R",
        xobjects=b"/G1 8 0 R",
        objects={
            6: b"<< /Type /ExtGState /ca 0.5 >>",
            10: b"<< /Type /ExtGState /ca 0.5 >>",
            8: stream(
                b"BT /F1 11 Tf /GS2 gs 10 10 Td (G) Tj ET",
                GROUP_FORM
                + b" /Resources << /Font << /F1 5 0 R >> /ExtGState << /GS2 10 0 R >> >>",
            ),
        },
    )
    (glyph,) = v2(data)
    assert glyph.fill_alpha == 0.25


def test_nested_groups():
    data = page(
        b"q /GS0 gs /G1 Do Q",
        extgstate=b"/GS0 6 0 R",
        xobjects=b"/G1 8 0 R /G2 9 0 R",
        objects={
            6: b"<< /Type /ExtGState /ca 0.4 >>",
            8: stream(b"/G2 Do", GROUP_FORM),
            9: stream(b"BT /F1 11 Tf 10 10 Td (N) Tj ET", GROUP_FORM),
        },
    )
    (glyph,) = v2(data)
    assert glyph.fill_alpha == 0.4


def test_a_group_takes_the_nonstroking_alpha_for_its_strokes():
    data = page(
        b"q /GS0 gs /G1 Do Q",
        extgstate=b"/GS0 6 0 R",
        xobjects=b"/G1 8 0 R",
        objects={
            6: b"<< /Type /ExtGState /ca 0.5 /CA 0.1 >>",
            8: stream(b"BT /F1 11 Tf 5 Tr 10 10 Td (S) Tj ET", GROUP_FORM),
        },
    )
    (glyph,) = v2(data)
    assert alphas(glyph) == (None, 0.5)


def test_after_the_group_the_outer_alpha_holds():
    data = page(
        b"q /GS0 gs /G1 Do Q BT /F1 11 Tf 72 700 Td (A) Tj ET",
        extgstate=b"/GS0 6 0 R",
        xobjects=b"/G1 8 0 R",
        objects={
            6: b"<< /Type /ExtGState /ca 0.5 >>",
            8: stream(b"BT /F1 11 Tf 10 10 Td (G) Tj ET", GROUP_FORM),
        },
    )
    g, a = v2(data)
    assert g.fill_alpha == 0.5
    assert alphas(a) == (1.0, None)


# --- soft masks -------------------------------------------------------------------------


def test_a_soft_mask_makes_the_alphas_not_read_and_q_restores_it():
    data = page(
        b"q /GSM gs BT /F1 11 Tf 72 770 Td (A) Tj ET Q BT /F1 11 Tf 72 700 Td (C) Tj ET",
        extgstate=b"/GSM 6 0 R",
        objects={6: b"<< " + GSM + b" >>"},
    )
    a, c = v2(data)
    assert a.fill_alpha == SOFT_MASK
    assert a.stroke_alpha is None  # Tr 0 strokes nothing: None before the state's value
    assert alphas(c) == (1.0, None)


def test_smask_none_unsets_it():
    data = page(
        b"q /GSM gs /GSU gs BT /F1 11 Tf 72 770 Td (B) Tj ET Q BT /F1 11 Tf 72 700 Td (D) Tj ET",
        extgstate=b"/GSM 6 0 R /GSU 7 0 R",
        objects={6: b"<< " + GSM + b" >>", 7: b"<< /Type /ExtGState /SMask /None >>"},
    )
    b, d = v2(data)
    assert alphas(b) == (1.0, None)
    assert alphas(d) == (1.0, None)


def test_a_mask_set_where_a_group_is_drawn():
    data = page(
        b"q /GSM gs /G1 Do Q BT /F1 11 Tf 72 700 Td (E) Tj ET",
        extgstate=b"/GSM 6 0 R",
        xobjects=b"/G1 8 0 R",
        objects={
            6: b"<< " + GSM + b" >>",
            8: stream(b"BT /F1 11 Tf 10 10 Td (H) Tj ET", GROUP_FORM),
        },
    )
    h, e = v2(data)
    assert h.fill_alpha == SOFT_MASK
    assert h.stroke_alpha is None  # Tr 0 strokes nothing
    assert alphas(e) == (1.0, None)


@pytest.mark.parametrize(
    ("mode", "wanted"),
    [
        (0, (SOFT_MASK, None)),
        (3, (None, None)),
    ],
)
def test_a_side_the_render_mode_paints_nothing_with_is_none_under_a_soft_mask(mode, wanted):
    data = page(
        b"q /GSM gs BT /F1 11 Tf %d Tr 72 770 Td (A) Tj ET Q" % mode,
        extgstate=b"/GSM 6 0 R",
        objects={6: b"<< " + GSM + b" >>"},
    )
    (glyph,) = v2(data)
    assert alphas(glyph) == wanted


def test_a_side_the_render_mode_paints_nothing_with_is_none_after_a_broken_gs():
    data = page(b"/NOPE gs BT /F1 11 Tf 3 Tr 72 770 Td (A) Tj ET")
    (glyph,) = v2(data)
    assert glyph.text == "A"
    assert alphas(glyph) == (None, None)


# --- a graphics state the file does not allow -------------------------------------------


@pytest.mark.parametrize(
    ("content", "extgstate", "objects", "detail", "stroke"),
    [
        (
            b"/NOPE gs BT /F1 11 Tf 72 770 Td (A) Tj ET",
            b"",
            {},
            "the gs names no dictionary of graphics state the resources hold",
            None,
        ),
        (
            b"/BAD gs BT /F1 11 Tf 72 770 Td (A) Tj ET",
            b"/BAD 6 0 R",
            {6: b"(not a dictionary)"},
            "the gs names no dictionary of graphics state the resources hold",
            None,
        ),
        (
            b"BT /F1 11 Tf 72 770 Td /GS2 gs (A) Tj ET",
            b"/GS2 6 0 R",
            {6: b"<< /Type /ExtGState /ca 2 >>"},
            "the /ca of the graphics state is not a number from 0 to 1",
            None,
        ),
        (
            b"BT /F1 11 Tf 72 770 Td /GS3 gs (A) Tj ET",
            b"/GS3 6 0 R",
            {6: b"<< /Type /ExtGState /ca (x) >>"},
            "the /ca of the graphics state is not a number from 0 to 1",
            None,
        ),
    ],
)
def test_a_broken_gs_leaves_the_text_known(content, extgstate, objects, detail, stroke):
    found = v2(page(content, extgstate=extgstate, objects=objects))
    assert isinstance(found, tuple)
    assert [g.text for g in found] == ["A"]
    assert found[0].fill_alpha == Unknown(UnknownReason.INVALID, detail)
    if isinstance(stroke, float):
        assert found[0].stroke_alpha == stroke
    elif stroke is None:
        assert found[0].stroke_alpha is None
    else:
        assert found[0].stroke_alpha == Unknown(
            UnknownReason.INVALID,
            "the gs names no dictionary of graphics state the resources hold",
        )


@pytest.mark.parametrize("operands", [b"0", b"/GS0 /GS0", b"(GS0)"])
def test_a_gs_with_other_operands(operands):
    data = page(
        operands + b" gs BT /F1 11 Tf 72 770 Td (A) Tj ET",
        extgstate=b"/GS0 6 0 R",
        objects={6: b"<< /Type /ExtGState /ca 0.5 >>"},
    )
    (glyph,) = v2(data)
    assert glyph.text == "A"
    why = Unknown(UnknownReason.INVALID, "the gs of the content does not take one name")
    assert glyph.fill_alpha == why
    assert glyph.stroke_alpha is None  # Tr 0 strokes nothing


# --- the rule sets, and the rest of the page --------------------------------------------


def test_v1_gives_not_read():
    data = page(
        b"q /GS0 gs BT /F1 11 Tf 72 770 Td (H) Tj ET Q",
        extgstate=b"/GS0 6 0 R",
        objects={6: b"<< /Type /ExtGState /ca 0 >>"},
    )
    (glyph,) = v1(data)
    assert glyph.fill_alpha is glyph.stroke_alpha
    assert glyph.fill_alpha == Unknown(
        UnknownReason.NOT_READ, "the glyph's rule set does not read the alphas"
    )


def test_words_and_lines_are_unchanged_by_the_alphas():
    text = b"q /GS0 gs BT /F1 11 Tf 72 770 Td (AB CD) Tj ET Q BT /F1 11 Tf 72 700 Td (EF GH) Tj ET"
    plain = text.replace(b"q /GS0 gs ", b"")
    masked = page(text, extgstate=b"/GS0 6 0 R", objects={6: b"<< /Type /ExtGState /ca 0 >>"})
    with pdfacts.open(masked) as document:
        with_gs = tuple(
            pdfacts.words(document, 0, rules=rules) for rules in (TextRules.V2, TextRules.V3)
        ) + tuple(pdfacts.lines(document, 0, rules=rules) for rules in (TextRules.V2, TextRules.V3))
    with pdfacts.open(page(plain)) as document:
        without = tuple(
            pdfacts.words(document, 0, rules=rules) for rules in (TextRules.V2, TextRules.V3)
        ) + tuple(pdfacts.lines(document, 0, rules=rules) for rules in (TextRules.V2, TextRules.V3))
    assert [w.text for w in with_gs[0]] == ["AB", "CD", "EF", "GH"]
    assert with_gs == without


# --- the model: what a Glyph refuses ----------------------------------------------------

BOX = Quad(Point(100, 98), Point(110, 98), Point(110, 108), Point(100, 108))
WHY = Unknown(UnknownReason.UNREADABLE, "PDFium gives none")


def glyph(**changes) -> Glyph:
    values = dict(
        ref=GlyphRef(page_index=0, glyph_index=0),
        text="A",
        origin=Point(100, 100),
        direction=0.0,
        size=10.0,
        box=BOX,
        upright=True,
        render_mode=0,
        hyphen=False,
    )
    values.update(changes)
    return Glyph(**values)


def test_a_glyph_built_today_gains_the_defaults():
    built = glyph()
    assert built.fill_alpha is built.stroke_alpha
    assert built.fill_alpha == Unknown(
        UnknownReason.NOT_READ, "the glyph's rule set does not read the alphas"
    )


def test_a_glyph_accepts_the_alphas():
    assert glyph(fill_alpha=0.0).fill_alpha == 0.0
    assert glyph(fill_alpha=1).fill_alpha == 1.0
    assert glyph(render_mode=3, fill_alpha=None, stroke_alpha=None).render_mode == 3
    assert glyph(fill_alpha=WHY, stroke_alpha=WHY, render_mode=2).fill_alpha is WHY


def test_the_alphas_are_free_where_the_render_mode_is_unknown():
    assert glyph(render_mode=WHY, fill_alpha=None).fill_alpha is None
    assert glyph(render_mode=WHY, fill_alpha=0.5).fill_alpha == 0.5


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"fill_alpha": None}, ValueError),  # mode 0 fills: None refused
        ({"stroke_alpha": None, "render_mode": 1}, ValueError),  # mode 1 strokes
        ({"fill_alpha": 0.5, "render_mode": 3}, ValueError),  # mode 3 fills nothing
        ({"stroke_alpha": 0.25, "render_mode": 4}, ValueError),  # mode 4 strokes nothing
        ({"fill_alpha": 2.0}, ValueError),
        ({"fill_alpha": -0.1}, ValueError),
        ({"stroke_alpha": 1.5, "render_mode": 1}, ValueError),
        ({"fill_alpha": float("nan")}, ValueError),
        ({"fill_alpha": "x"}, TypeError),
    ],
)
def test_a_glyph_refuses(changes, error):
    with pytest.raises(error):
        glyph(**changes)


# --- the reads for the alphas never cost a page its text (the review) ----


def two_page(
    first: bytes,
    second: bytes,
    objects: dict[int, bytes] | None = None,
    *,
    annots: bool = False,
    content: bytes = b"q /G gs BT /F1 11 Tf 72 770 Td (A) Tj ET Q",
    swap: bool = False,
) -> bytes:
    """A file of two pages, each showing one letter after its /G gs: (A) on
    the first page, (B) on the second; `first` and `second` are the entries
    of their /ExtGState. With `swap`, the second page is the document's
    first."""
    annots_first = b" /Annots [9 0 R]" if annots else b""
    kids = b"[6 0 R 3 0 R]" if swap else b"[3 0 R 6 0 R]"
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids " + kids + b" /Count 2 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
            b" /Resources << /Font << /F1 5 0 R >> /ExtGState << "
            + first
            + b" >> >>"
            + annots_first
            + b" >>",
            4: stream(content),
            5: HELVETICA,
            6: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 8 0 R"
            b" /Resources << /Font << /F1 5 0 R >> /ExtGState << " + second + b" >> >> >>",
            8: stream(b"q /H gs BT /F1 11 Tf 72 770 Td (B) Tj ET Q"),
            **(objects or {}),
        },
        1,
    )


def glyphs_at(data: bytes, index: int, rules=TextRules.V2):
    """The glyphs, the words and the lines of one page."""
    with pdfacts.open(data) as document:
        return (
            pdfacts.glyphs(document, index, rules=rules),
            pdfacts.words(document, index, rules=rules),
            pdfacts.lines(document, index, rules=rules),
        )


def test_a_state_the_view_warns_of_does_not_cost_a_page_its_text():
    """A duplicated key in an indirect state, and a direct state on the
    other page, in both orders: the glyphs, words and lines of both pages
    stay known, the alphas the state would set are unreadable, and the
    document warns of nothing."""
    broken = two_page(b"/G 7 0 R", b"/H << /ca 0.8 >>", {7: b"<< /LW 1 /LW 1 >>"})
    with pdfacts.open(broken) as document:
        for index, letter, known in ((0, "A", None), (1, "B", 0.8)):
            glyphs = pdfacts.glyphs(document, index, rules=TextRules.V2)
            words = pdfacts.words(document, index, rules=TextRules.V2)
            lines = pdfacts.lines(document, index, rules=TextRules.V2)
            assert not isinstance(glyphs, Unknown), index
            assert [g.text for g in glyphs] == [letter]
            if known is None:
                assert alphas(glyphs[0]) == (STATE_UNREAD, None)
            else:
                assert alphas(glyphs[0]) == (known, None)
            assert [w.text for w in words] == [letter]
            assert [line.text for line in lines] == [letter]
        assert document.warnings == ()
    swapped = two_page(b"/G << /ca 0.8 >>", b"/H 7 0 R", {7: b"<< /LW 1 /LW 1 >>"})
    with pdfacts.open(swapped) as document:
        glyphs = pdfacts.glyphs(document, 0, rules=TextRules.V2)
        assert [g.text for g in glyphs] == ["A"]
        assert alphas(glyphs[0]) == (0.8, None)
        glyphs = pdfacts.glyphs(document, 1, rules=TextRules.V2)
        assert [g.text for g in glyphs] == ["B"]
        assert alphas(glyphs[0]) == (STATE_UNREAD, None)
        assert document.warnings == ()
    # The control without the fault: the state is read, and gives what it
    # writes.
    sound = two_page(b"/G 7 0 R", b"/H << /ca 0.8 >>", {7: b"<< /LW 1 >>"})
    with pdfacts.open(sound) as document:
        glyphs = pdfacts.glyphs(document, 0, rules=TextRules.V2)
        assert [g.text for g in glyphs] == ["A"]
        assert alphas(glyphs[0]) == (1.0, None)
        glyphs = pdfacts.glyphs(document, 1, rules=TextRules.V2)
        assert [g.text for g in glyphs] == ["B"]
        assert alphas(glyphs[0]) == (0.8, None)
        assert document.warnings == ()


def test_a_group_the_view_warns_of_does_not_cost_a_page_its_text():
    """A duplicated key in an indirect /Group: the text of the form has
    alphas unknown, unreadable, the page's own text stays known, and the
    document warns of nothing."""
    data = page(
        b"q /GS0 gs /F1 Do Q BT /F1 11 Tf 72 700 Td (P) Tj ET",
        extgstate=b"/GS0 6 0 R",
        xobjects=b"/F1 8 0 R",
        objects={
            6: b"<< /Type /ExtGState /ca 0.5 >>",
            8: stream(
                b"BT /F1 11 Tf 10 10 Td (F) Tj ET",
                b"/Type /XObject /Subtype /Form /Group 7 0 R",
            ),
            7: b"<< /S /Transparency /S /Transparency >>",
        },
    )
    with pdfacts.open(data) as document:
        found = pdfacts.glyphs(document, 0, rules=TextRules.V2)
        assert [g.text for g in found] == ["F", "P"]
        assert found[0].fill_alpha == GROUP_UNREAD
        assert found[0].stroke_alpha is None  # Tr 0 strokes nothing
        assert found[1].fill_alpha == 1.0  # P follows the Q
        words = pdfacts.words(document, 0, rules=TextRules.V2)
        lines = pdfacts.lines(document, 0, rules=TextRules.V2)
        assert [w.text for w in words] == ["F", "P"]
        assert [line.text for line in lines] == ["F", "P"]
        assert document.warnings == ()
    # The control without the fault: the group is read, and takes the
    # nonstroking alpha of where it is drawn.
    sound = page(
        b"q /GS0 gs /F1 Do Q BT /F1 11 Tf 72 700 Td (P) Tj ET",
        extgstate=b"/GS0 6 0 R",
        xobjects=b"/F1 8 0 R",
        objects={
            6: b"<< /Type /ExtGState /ca 0.5 >>",
            8: stream(
                b"BT /F1 11 Tf 10 10 Td (F) Tj ET",
                b"/Type /XObject /Subtype /Form /Group 7 0 R",
            ),
            7: b"<< /S /Transparency >>",
        },
    )
    with pdfacts.open(sound) as document:
        found = pdfacts.glyphs(document, 0, rules=TextRules.V2)
        assert [g.text for g in found] == ["F", "P"]
        assert found[0].fill_alpha == 0.5
        assert found[1].fill_alpha == 1.0
        assert document.warnings == ()


def test_a_state_in_an_object_stream_beside_a_sound_one():
    """A faulty state in an object stream: the sound state beside it gives
    what it writes, the faulty one is unread, the text stays known, and the
    document warns of nothing."""
    data = build_with_object_stream(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
            b" /Resources << /Font << /F1 9 0 R >>"
            b" /ExtGState << /H 5 0 R /G 6 0 R >> >> >>",
            4: stream(
                b"q /G gs BT /F1 11 Tf 72 770 Td (B) Tj ET Q /H gs BT /F1 11 Tf 72 700 Td (A) Tj ET"
            ),
            9: HELVETICA,
        },
        [(5, b"<< /ca 0.5 >>"), (6, b"<< /LW 1 /LW 1 >>")],
        {5: 0, 6: 1},
        1,
    )
    with pdfacts.open(data) as document:
        found = pdfacts.glyphs(document, 0, rules=TextRules.V2)
        assert [g.text for g in found] == ["B", "A"]
        assert alphas(found[0]) == (STATE_UNREAD, None)
        assert document.warnings == ()


def test_the_other_readers_are_unchanged_by_reading_the_text():
    """paths(), images() and annotations() of a document whose state the
    view warns of are what they are without the text read."""
    data = two_page(
        b"/G 7 0 R",
        b"/G << /ca 0.8 >>",
        {
            7: b"<< /LW 1 /LW 1 >>",
            9: b"<< /Type /Annot /Subtype /Link /Rect [0 0 10 10] /P 3 0 R >>",
        },
        annots=True,
        content=b"0.5 g 20 20 60 30 re f q /G gs BT /F1 11 Tf 72 770 Td (A) Tj ET Q",
    )
    with pdfacts.open(data) as document:
        before = readers_of(document)
        glyphs = pdfacts.glyphs(document, 0, rules=TextRules.V2)
        after = readers_of(document)
    assert not isinstance(glyphs, Unknown)
    assert [g.text for g in glyphs] == ["A"]
    assert before == after
    with pdfacts.open(data) as document:
        assert before == readers_of(document)


def readers_of(document):
    """The paths, the images and the annotations of both pages."""
    return tuple(
        reader(document, index)
        for reader in (pdfacts.paths, pdfacts.images, pdfacts.annotations)
        for index in (0, 1)
    )


# --- the faults the review found, each with its test ---------------------


def test_a_state_that_is_a_stream_is_invalid():
    data = page(
        b"/G gs BT /F1 11 Tf 72 770 Td (A) Tj ET",
        extgstate=b"/G 7 0 R",
        objects={7: b"<< /Length 0 >>\nstream\n\nendstream"},
    )
    (glyph,) = v2(data)
    assert glyph.text == "A"
    why = Unknown(
        UnknownReason.INVALID, "the gs names no dictionary of graphics state the resources hold"
    )
    assert alphas(glyph) == (why, None)


@pytest.mark.parametrize(
    ("entry", "detail", "wanted"),
    [
        (
            b"/ca 1.0000000000000001",
            "the /ca of the graphics state is not a number from 0 to 1",
            (
                Unknown(
                    UnknownReason.INVALID,
                    "the /ca of the graphics state is not a number from 0 to 1",
                ),
                None,
            ),
        ),
        (
            b"/CA 1.0000000000000001",
            "the /CA of the graphics state is not a number from 0 to 1",
            None,
        ),
    ],
)
def test_the_bounds_are_checked_as_written(entry, detail, wanted):
    mode = 0 if entry.startswith(b"/ca") else 2
    data = page(
        b"/G gs BT /F1 11 Tf %d Tr 72 770 Td (A) Tj ET" % mode,
        extgstate=b"/G 6 0 R",
        objects={6: b"<< /Type /ExtGState " + entry + b" >>"},
    )
    (glyph,) = v2(data)
    why = Unknown(UnknownReason.INVALID, detail)
    if wanted is None:
        wanted = (1.0, why)  # 2 Tr fills and strokes
    assert alphas(glyph) == wanted


def test_an_smask_of_another_kind_is_a_soft_mask():
    data = page(
        b"q /GS gs BT /F1 11 Tf 2 Tr 72 770 Td (A) Tj ET Q",
        extgstate=b"/GS 6 0 R",
        objects={6: b"<< /Type /ExtGState /SMask /Bogus >>"},
    )
    (glyph,) = v2(data)
    assert glyph.text == "A"
    assert alphas(glyph) == (SOFT_MASK, SOFT_MASK)


# --- more of what the review asks for ---------------------------------------------------


def test_a_non_unit_factor_in_the_inner_of_two_groups():
    """A group drawn in a group: the inner factor is the outer's."""
    data = page(
        b"q /GS0 gs /G1 Do Q",
        extgstate=b"/GS0 6 0 R",
        xobjects=b"/G1 8 0 R /G2 9 0 R",
        objects={
            6: b"<< /Type /ExtGState /ca 0.5 >>",
            8: stream(b"/G2 Do", GROUP_FORM),
            9: stream(b"BT /F1 11 Tf 10 10 Td (N) Tj ET", GROUP_FORM),
        },
    )
    (glyph,) = v2(data)
    assert glyph.fill_alpha == 0.5
    assert glyph.stroke_alpha is None  # Tr 0 strokes nothing


def test_plain_and_group_forms_mixed():
    """A plain form drawn under an alpha, a group drawn in it, and a plain
    form drawn in the group: the factor is inherited over both kinds."""
    data = page(
        b"q /GS0 gs /F Do Q",
        extgstate=b"/GS0 6 0 R",
        xobjects=b"/F 8 0 R /G 9 0 R /P 10 0 R",
        objects={
            6: b"<< /Type /ExtGState /ca 0.5 >>",
            8: stream(b"/G Do BT /F1 11 Tf 10 50 Td (F) Tj ET", PLAIN_FORM),
            9: stream(b"/P Do BT /F1 11 Tf 10 20 Td (G) Tj ET", GROUP_FORM),
            10: stream(b"BT /F1 11 Tf 10 10 Td (P) Tj ET", PLAIN_FORM),
        },
    )
    found = v2(data)
    # The content order: F draws G before its own text, and G draws P.
    assert [(g.text, g.fill_alpha) for g in found] == [("P", 0.5), ("G", 0.5), ("F", 0.5)]


def test_states_of_the_same_name_in_two_resources():
    """A page and a form that both name /GSa: each takes its own."""
    data = page(
        b"q /GSa gs BT /F1 11 Tf 72 770 Td (A) Tj ET /F Do Q BT /F1 11 Tf 72 700 Td (D) Tj ET",
        extgstate=b"/GSa 6 0 R",
        xobjects=b"/F 8 0 R",
        objects={
            6: b"<< /Type /ExtGState /ca 0 >>",
            8: stream(
                b"/GSa gs BT /F1 11 Tf 10 10 Td (F) Tj ET",
                PLAIN_FORM + b" /Resources << /Font << /F1 5 0 R >> /ExtGState << /GSa 7 0 R >> >>",
            ),
            7: b"<< /Type /ExtGState /ca 0.5 >>",
        },
    )
    found = v2(data)
    assert [(g.text, g.fill_alpha) for g in found] == [("A", 0.0), ("F", 0.5), ("D", 1.0)]


def test_a_bad_stroke_alpha_alone_under_tr_2():
    data = page(
        b"/G gs BT /F1 11 Tf 2 Tr 72 770 Td (A) Tj ET",
        extgstate=b"/G 6 0 R",
        objects={6: b"<< /Type /ExtGState /CA 2 >>"},
    )
    (glyph,) = v2(data)
    assert alphas(glyph) == (
        1.0,
        Unknown(UnknownReason.INVALID, "the /CA of the graphics state is not a number from 0 to 1"),
    )


def test_an_invalid_render_mode_makes_the_alphas_unknown_with_its_reason():
    data = page(b"BT /F1 11 Tf 9 Tr 72 770 Td (A) Tj ET")
    (glyph,) = v2(data)
    why = Unknown(UnknownReason.INVALID, "Tr sets a render mode ISO 32000-1 does not allow")
    assert glyph.render_mode == why
    assert alphas(glyph) == (why, why)


def test_v3_gives_the_alphas_of_v2():
    data = page(
        b"q /GS0 gs /G1 Do Q BT /F1 11 Tf 72 700 Td (P) Tj ET",
        extgstate=b"/GS0 6 0 R",
        xobjects=b"/G1 8 0 R",
        objects={
            6: b"<< /Type /ExtGState /ca 0.5 >>",
            8: stream(b"BT /F1 11 Tf 10 10 Td (G) Tj ET", GROUP_FORM),
        },
    )
    with pdfacts.open(data) as document:
        v2_glyphs = pdfacts.glyphs(document, 0, rules=TextRules.V2)
        v3_glyphs = pdfacts.glyphs(document, 0, rules=TextRules.V3)
    assert [(g.text, g.fill_alpha, g.stroke_alpha) for g in v2_glyphs] == [
        ("G", 0.5, None),
        ("P", 1.0, None),
    ]
    assert [(g.text, g.fill_alpha, g.stroke_alpha) for g in v3_glyphs] == [
        ("G", 0.5, None),
        ("P", 1.0, None),
    ]


def test_the_words_and_lines_of_the_layout_test_literally():
    """The words and lines a gs'd page gives, by the numbers the content
    writes; the control is a balanced stream that draws the same."""
    text = b"q /GS0 gs BT /F1 11 Tf 72 770 Td (AB CD) Tj ET Q BT /F1 11 Tf 72 700 Td (EF GH) Tj ET"
    control = b"q BT /F1 11 Tf 72 770 Td (AB CD) Tj ET Q BT /F1 11 Tf 72 700 Td (EF GH) Tj ET"
    masked = page(text, extgstate=b"/GS0 6 0 R", objects={6: b"<< /Type /ExtGState /ca 0 >>"})
    # Helvetica.afm, in thousandths of the size of 11: A 667, B 667,
    # C 722, D 722, E 667, F 611, G 722, H 778, the space 278. Across,
    # 718 and -207 scaled to span one em.
    low = round(-207 / 925 * 11, 6)
    high = round(718 / 925 * 11, 6)
    boxes = {
        "AB": (72.0, round(72 + 1334 * 11 / 1000, 6)),
        "CD": (round(72 + 1612 * 11 / 1000, 6), round(72 + 3056 * 11 / 1000, 6)),
        "EF": (72.0, round(72 + 1278 * 11 / 1000, 6)),
        "GH": (round(72 + 1556 * 11 / 1000, 6), round(72 + 3056 * 11 / 1000, 6)),
    }

    def check(document):
        words = pdfacts.words(document, 0, rules=TextRules.V2)
        lines = pdfacts.lines(document, 0, rules=TextRules.V2)
        assert [w.text for w in words] == ["AB", "CD", "EF", "GH"]
        assert [line.text for line in lines] == ["AB CD", "EF GH"]
        for word in words:
            x0, x1 = boxes[word.text]
            assert (round(word.box.x0, 6), round(word.box.x1, 6)) == (x0, x1), word.text
            base = 770 if word.text in ("AB", "CD") else 700
            assert (round(word.box.y0, 6), round(word.box.y1, 6)) == (
                round(base + low, 6),
                round(base + high, 6),
            ), word.text
        assert [(round(line.box.x0, 6), round(line.box.x1, 6)) for line in lines] == [
            (72.0, boxes["CD"][1]),
            (72.0, boxes["GH"][1]),
        ]
        return words, lines

    with pdfacts.open(masked) as document:
        with_gs = check(document)
    with pdfacts.open(page(control)) as document:
        without = check(document)
    assert with_gs == without


# --- the view that is not the text reader's (the correction) --------------


def test_two_states_that_share_one_broken_object():
    """The /ca of two states on two pages is one indirect reference to an
    object with a key twice: both are unread, in both orders of the pages,
    and the text and the warnings are what a document without the fault
    gives."""
    first = b"/G << /ca 7 0 R >>"
    second = b"/H << /ca 7 0 R >>"
    broken = b"<< /LW 1 /LW 1 >>"
    for swap, letters in ((False, ("A", "B")), (True, ("B", "A"))):
        data = two_page(first, second, {7: broken}, swap=swap)
        with pdfacts.open(data) as document:
            for index, letter in enumerate(letters):
                glyphs = pdfacts.glyphs(document, index, rules=TextRules.V2)
                words = pdfacts.words(document, index, rules=TextRules.V2)
                lines = pdfacts.lines(document, index, rules=TextRules.V2)
                assert not isinstance(glyphs, Unknown), (swap, index)
                assert [g.text for g in glyphs] == [letter]
                assert alphas(glyphs[0]) == (STATE_UNREAD, None)
                assert [w.text for w in words] == [letter]
                assert [line.text for line in lines] == [letter]
            assert document.warnings == ()


def test_a_broken_object_costs_one_opening_and_another_another():
    """Ten names of one broken state dictionary, then another name of a
    second broken one: one broken object costs one opening for its
    failure, however many names lead to it, and another broken object
    costs another."""
    import pikepdf as pk

    from pdfacts.backends.qpdf import _Alphas

    entries = b" ".join(b"/G%d 7 0 R" % i for i in range(10)) + b" /H 8 0 R"
    data = page(
        b"",
        extgstate=entries,
        objects={7: b"<< /ca .2 /ca .3 >>", 8: b"<< /CA .1 /CA .2 >>"},
    )
    with pdfacts.open(data) as document:
        with document._access() as access:
            backend = access._qpdf
            quiet = backend._quiet_view
            alphas = _Alphas(backend, backend._pages[0])
            alphas.state([pk.Name("/G0")], ())
            after_first = quiet.openings
            for i in range(1, 10):
                got = alphas.state([pk.Name(f"/G{i}")], ())
                assert got[0] == (
                    "unreadable",
                    "QPDF warns while a state of graphics state is read",
                )
            assert quiet.openings == after_first  # one broken object, one opening
            other = alphas.state([pk.Name("/H")], ())
            assert other[0][0] == "unreadable"
            assert quiet.openings == after_first + 1  # another broken object, one more
            assert document.warnings == ()


def test_the_document_closes_with_the_view_open_and_without_it():
    open_data = page(
        b"/G gs BT /F1 11 Tf 72 770 Td (A) Tj ET",
        extgstate=b"/G 6 0 R",
        objects={6: b"<< /Type /ExtGState /ca 0.5 >>"},
    )
    with pdfacts.open(open_data) as document:
        (glyph,) = pdfacts.glyphs(document, 0, rules=TextRules.V2)
        assert glyph.fill_alpha == 0.5  # the view is open here
    # Leaving the with closes the document with the view open.
    with pdfacts.open(page(b"BT /F1 11 Tf 72 770 Td (A) Tj ET")) as document:
        pdfacts.glyphs(document, 0, rules=TextRules.V2)  # the view never opens


# --- the two faults of the view after the review of the review ------------


def test_a_file_that_opens_with_a_warning_keeps_its_alphas():
    """QPDF warns of the /Size while it opens and of nothing else: the
    warning is not this read's, the state gives what it writes, and one
    view was opened."""
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
            b" /Resources << /Font << /F1 5 0 R >> /ExtGState << /G 6 0 R >> >> >>",
            4: stream(b"/G gs BT /F1 11 Tf 72 770 Td (A) Tj ET"),
            5: HELVETICA,
            6: b"<< /Type /ExtGState /ca 0.5 >>",
        },
        1,
    ).replace(b"/Size 7", b"/Size 99")
    with pdfacts.open(data) as document:
        glyphs = pdfacts.glyphs(document, 0, rules=TextRules.V2)
        assert not isinstance(glyphs, Unknown)
        assert [g.text for g in glyphs] == ["A"]
        assert alphas(glyphs[0]) == (0.5, None)
        with document._access() as access:
            assert access._qpdf._quiet_view.openings == 1


def test_the_page_belongs_in_the_key():
    """Two pages without forms, both entries named /G: page 0's names an
    object with a key twice, page 1's is a direct state of /ca 0.8. The
    alphas are the constructed ones on both pages, in both orders of the
    pages."""
    entries = {
        6: b"<< /Type /ExtGState /ca 0.8 >>",
        7: b"<< /LW 1 /LW 1 >>",
    }

    def file_of(kids: bytes) -> bytes:
        return build(
            {
                1: b"<< /Type /Catalog /Pages 2 0 R >>",
                2: b"<< /Type /Pages /Kids " + kids + b" /Count 2 >>",
                3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
                b" /Resources << /Font << /F1 5 0 R >> /ExtGState << /G 7 0 R >> >> >>",
                4: stream(b"q /G gs BT /F1 11 Tf 72 770 Td (A) Tj ET Q"),
                5: HELVETICA,
                8: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 9 0 R"
                b" /Resources << /Font << /F1 5 0 R >> /ExtGState << /G 6 0 R >> >> >>",
                9: stream(b"q /G gs BT /F1 11 Tf 72 770 Td (B) Tj ET Q"),
                **entries,
            },
            1,
        )

    for kids, letters in ((b"[3 0 R 8 0 R]", ("A", "B")), (b"[8 0 R 3 0 R]", ("B", "A"))):
        data = file_of(kids)
        # Both pages of one document, in the order of the pages: the key of
        # a read says which page it is on.
        with pdfacts.open(data) as document:
            for index, letter in enumerate(letters):
                # A is the letter of the page whose /G is broken; B the
                # letter of the page whose /G is the direct state.
                fill = STATE_UNREAD if letter == "A" else 0.8
                glyphs = pdfacts.glyphs(document, index, rules=TextRules.V2)
                words = pdfacts.words(document, index, rules=TextRules.V2)
                lines = pdfacts.lines(document, index, rules=TextRules.V2)
                assert not isinstance(glyphs, Unknown), (kids, index)
                assert [g.text for g in glyphs] == [letter]
                assert alphas(glyphs[0]) == (fill, None)
                assert [w.text for w in words] == [letter]
                assert [line.text for line in lines] == [letter]
        with pdfacts.open(data) as document:
            assert document.warnings == ()


# --- the view: one boundary, kept for the document, dropped on faults -----


def test_a_memory_error_from_a_read_lets_the_next_read_begin_fresh():
    """A callback that warns and then raises MemoryError: the MemoryError
    goes up unchanged, the key is not marked unread, and the next read of
    another key opens a fresh view with clean results."""
    data = two_page(b"/G 7 0 R", b"/H << /ca 0.5 >>", {7: b"<< /ca .2 /ca .3 >>"})
    quiet = qpdf_backend._QuietView(data, None)

    def memory_error(view):
        view.get_object((7, 0)).keys()  # a real warning on object 7
        raise MemoryError

    try:
        quiet.read(("first",), memory_error)
        raise AssertionError("MemoryError was not raised")
    except MemoryError:
        pass
    assert ("first",) not in quiet._unread
    assert quiet._view is None  # dropped
    assert quiet.read(("second",), lambda view: 42) == 42
    assert quiet.openings == 2
    quiet.close()


def test_an_engine_error_from_the_queue_makes_this_read_unread(monkeypatch):
    """pikepdf's PdfError from get_warnings, at the opening's drain or after
    the callback: this one fact is unread, it never surfaces, and the next
    key is read in a fresh view."""
    import pikepdf

    data = page(
        b"/G gs BT /F1 11 Tf 72 770 Td (A) Tj ET",
        extgstate=b"/G 6 0 R",
        objects={6: b"<< /Type /ExtGState /ca 0.5 >>"},
    )

    def pdf_error(self):
        raise pikepdf.PdfError("the queue is broken")

    view = _QuietView(data, None)
    monkeypatch.setattr(pikepdf.Pdf, "get_warnings", pdf_error)
    assert view.read(("first",), lambda pdf: 42) is _UNREAD
    monkeypatch.setattr(pikepdf.Pdf, "get_warnings", lambda self: [])
    assert view.read(("second",), lambda pdf: 42) == 42
    assert view.openings == 1


def test_an_engine_error_while_the_view_closes_changes_no_answer(monkeypatch):
    """A read that warns, and whose view raises PdfError while it is
    dropped: the fact is unread, and the error of the close never
    surfaces."""
    import pikepdf

    data = page(
        b"/G gs BT /F1 11 Tf 72 770 Td (A) Tj ET",
        extgstate=b"/G 7 0 R",
        objects={7: b"<< /LW 1 /LW 1 >>"},
    )
    view = _QuietView(data, None)
    result = view.read(("first",), lambda pdf: pdf.get_object((7, 0)).get("/LW"))
    assert result is _UNREAD
    monkeypatch.setattr(
        pikepdf.Pdf, "close", lambda self: (_ for _ in ()).throw(pikepdf.PdfError("close broken"))
    )
    view._view = qpdf_backend._opened(
        view._data, None, [], attempt_recovery=False, inherit_page_attributes=False
    )
    view.openings += 1
    result = view.read(("second",), lambda pdf: pdf.get_object((7, 0)).get("/LW"))
    assert result is _UNREAD


def test_v2_v3_and_v2_again_give_the_same_alphas():
    """One page with a good state and eight broken ones: V2, V3 and V2
    again — the alphas are kept for the document, so all three give the
    same."""
    entries = b" ".join([b"/G0 6 0 R"] + [b"/G%d %d 0 R" % (i, 10 + i) for i in range(1, 9)])
    content = b" ".join(
        b"/G%d gs BT /F1 11 Tf 72 %d Td (%c) Tj ET" % (i, 770 - 20 * i, ord("A") + i)
        for i in range(9)
    )
    objects = {6: b"<< /Type /ExtGState /ca 0.5 >>"}
    objects.update({10 + i: b"<< /LW 1 /LW 1 >>" for i in range(1, 9)})
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
            b" /Resources << /Font << /F1 5 0 R >> /ExtGState << " + entries + b" >> >> >>",
            4: stream(content),
            5: HELVETICA,
            **objects,
        },
        1,
    )
    with pdfacts.open(data) as document:
        v2 = [alphas(g) for g in pdfacts.glyphs(document, 0, rules=TextRules.V2)]
        v3 = [alphas(g) for g in pdfacts.glyphs(document, 0, rules=TextRules.V3)]
        v2_again = [alphas(g) for g in pdfacts.glyphs(document, 0, rules=TextRules.V2)]
    assert v2 == v3 == v2_again
    assert v2[0] == (0.5, None)
    assert all(isinstance(a, Unknown) and a.reason is UnknownReason.UNREADABLE for a, _ in v2[1:])


def test_eight_names_of_one_broken_dictionary_then_a_good_one():
    """Eight names of one broken dictionary cost one state opening after
    the first; a good state after them is read in a fresh view and is
    known."""
    import pikepdf as pk

    from pdfacts.backends.qpdf import _Alphas

    names = b" ".join(b"/G%d 7 0 R" % i for i in range(8))
    data = page(
        b"/G0 gs BT /F1 11 Tf 72 770 Td (A) Tj ET",
        extgstate=names + b" /G9 6 0 R",
        objects={6: b"<< /Type /ExtGState /ca 0.5 /SMask /None >>", 7: b"<< /LW 1 /LW 1 >>"},
    )
    with pdfacts.open(data) as document:
        with document._access() as access:
            backend = access._qpdf
            quiet = backend._quiet_view
            alphas = _Alphas(backend, backend._pages[0])
            alphas.state([pk.Name("/G0")], ())
            after_first = quiet.openings
            for i in range(1, 8):
                alphas.state([pk.Name(f"/G{i}")], ())
            assert quiet.openings == after_first
            good = alphas.state([pk.Name("/G9")], ())
            assert good[0] == Decimal("0.5")
            assert quiet.openings == after_first + 1
        assert document.warnings == ()


def test_after_the_bound_a_key_not_read_says_so(monkeypatch):
    """A document whose views are spent: a key not read before gives
    unreadable with a detail that says so, not the warning's."""
    monkeypatch.setattr(_QuietView, "BOUND", 0)
    data = page(
        b"/G gs BT /F1 11 Tf 72 770 Td (A) Tj ET",
        extgstate=b"/G 6 0 R",
        objects={6: b"<< /Type /ExtGState /ca 0.5 >>"},
    )
    (glyph,) = v2(data)
    assert glyph.text == "A"
    assert glyph.fill_alpha == Unknown(
        UnknownReason.UNREADABLE,
        "the state was not read: the document has opened the views it allows"
        " for the reads beside the text",
    )


# --- the range of the alphas (the review of the review) -------------------


def nested_groups(levels: int, ca: bytes, ca_stroke: bytes) -> bytes:
    """`levels` transparency groups drawn one in another, each entered
    under a state of /ca `ca` and /CA `ca_stroke` of its own: the text in
    the innermost is painted with `levels` factors of `ca` and its stroke
    with them and the /CA."""
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> /ExtGState << /GS 1000 0 R >>"
        b" /XObject << /G 7 0 R >> >> >>",
        4: stream(b"/GS gs /G Do"),
        5: HELVETICA,
    }
    for level in range(levels):
        objects[1000 + level] = b"<< /Type /ExtGState /ca " + ca + b" /CA " + ca_stroke + b" >>"
        if level + 1 < levels:
            content = b"/GS gs /G Do"
            xobject = b" /XObject << /G %d 0 R >>" % (7 + level + 1)
        else:
            content = b"/GS gs BT /F1 11 Tf 2 Tr 10 10 Td (N) Tj ET"
            xobject = b""
        objects[7 + level] = stream(
            content,
            b"/Type /XObject /Subtype /Form /Group << /S /Transparency >>"
            b" /Resources << /Font << /F1 5 0 R >> /ExtGState << /GS %d 0 R >>"
            % (1000 + level)
            + xobject
            + b" >>",
        )
    return build(objects, 1)


def test_thirty_three_small_factors_make_the_side_unreadable_on_the_range():
    """Thirty-three groups of /ca .0000000001: the fill is their product, a
    positive number the float holds as 0 — unreadable, on the range; the
    stroke is its own product, through the groups' factor and the /CA of
    .3, and is unreadable the same way."""
    found = v2(nested_groups(33, b".0000000001", b".3"))
    (glyph,) = found
    assert glyph.text == "N"
    assert glyph.fill_alpha == Unknown(
        UnknownReason.UNREADABLE,
        "the alphas multiply to a positive number that a float holds as 0",
    )
    assert glyph.stroke_alpha == Unknown(
        UnknownReason.UNREADABLE,
        "the alphas multiply to a positive number that a float holds as 0",
    )


def test_a_real_below_the_float_range_is_unreadable_on_the_range():
    """/ca 1e-400: a positive number the float holds as 0."""
    data = page(
        b"/G gs BT /F1 11 Tf 72 770 Td (A) Tj ET",
        extgstate=b"/G 6 0 R",
        objects={6: b"<< /Type /ExtGState /ca 0." + b"0" * 399 + b"1 >>"},
    )
    (glyph,) = v2(data)
    assert alphas(glyph) == (
        Unknown(
            UnknownReason.UNREADABLE,
            "the alphas multiply to a positive number that a float holds as 0",
        ),
        None,
    )


def test_a_real_zero_in_the_nesting_stays_zero():
    """Thirty-three groups of /ca 0: the fill is 0, known."""
    found = v2(nested_groups(33, b"0", b".3"))
    (glyph,) = found
    assert glyph.fill_alpha == 0.0


# --- F1 to F5 of the second review ----------------------------------------


def test_f1_pdf_error_or_password_error_in_the_callback():
    """pikepdf's PdfError and PasswordError raised in a state callback:
    the alphas are unreadable, and nothing raises."""
    import pikepdf

    data = page(
        b"/G gs BT /F1 11 Tf 72 770 Td (A) Tj ET",
        extgstate=b"/G 6 0 R",
        objects={6: b"<< /Type /ExtGState /ca 0.5 >>"},
    )
    for exc in (pikepdf.PdfError("pdf"), pikepdf.PasswordError("password")):

        def broken(state, slot, exc=exc):
            raise exc

        with monkeypatch_context("_child_value", broken):
            (glyph,) = v2(data)
        assert glyph.text == "A"
        assert glyph.fill_alpha == STATE_UNREAD


def test_f1_pdf_error_at_each_drain_never_reaches_the_page(monkeypatch):
    """pikepdf's PdfError from get_warnings at the pre-callback drain and
    after the callback, on the beside-the-text view: never an error of
    the page's text."""
    import pikepdf

    data = page(
        b"/G gs BT /F1 11 Tf 72 770 Td (A) Tj ET",
        extgstate=b"/G 6 0 R",
        objects={6: b"<< /Type /ExtGState /ca 0.5 >>"},
    )
    view_ids: set[int] = set()
    real_opened = qpdf_backend._opened

    def tracked_opened(d, pw, sources, **kwargs):
        pdf = real_opened(d, pw, sources, **kwargs)
        view_ids.add(id(pdf))
        return pdf

    monkeypatch.setattr(qpdf_backend, "_opened", tracked_opened)
    real_drain = pikepdf.Pdf.get_warnings
    for fail_on in (2, 3):
        seen: dict[int, int] = {}

        def draining(pdf, fail_on=fail_on, seen=seen):
            if id(pdf) not in view_ids:
                return real_drain(pdf)
            ident = id(pdf)
            seen[ident] = seen.get(ident, 0) + 1
            if seen[ident] == fail_on:
                raise pikepdf.PdfError("drain failed")
            return real_drain(pdf)

        with monkeypatch_context("get_warnings", draining, cls=pikepdf.Pdf):
            with pdfacts.open(data) as document:
                view_ids.clear()
                seen.clear()
                glyphs = pdfacts.glyphs(document, 0, rules=TextRules.V2)
                assert not isinstance(glyphs, Unknown)
                assert [g.text for g in glyphs] == ["A"]
                assert glyphs[0].fill_alpha == STATE_UNREAD
                assert document.warnings == ()


class monkeypatch_context:
    def __init__(self, name, value, cls=None):
        self.name = name
        self.value = value
        self.cls = cls if cls is not None else qpdf_backend

    def __enter__(self):
        self.old = getattr(self.cls, self.name)
        setattr(self.cls, self.name, self.value)
        return self

    def __exit__(self, *exc):
        setattr(self.cls, self.name, self.old)


def lifetime_case(data, password, site, exc_kind, monkeypatch, make_exc):
    """Run _QuietView.read under an injected failure at `site` with an
    exception of `exc_kind`, counting real Pdf.close and source.close
    calls; returns what the test asserts on."""
    import pikepdf

    real_opened = qpdf_backend._opened
    pdfs: list = []
    source_lists: list = []
    close_calls: dict[int, int] = {}

    real_close = pikepdf.Pdf.close

    closed_once: set[int] = set()

    def counted_close(pdf):
        if id(pdf) in closed_once:
            return
        closed_once.add(id(pdf))
        close_calls[id(pdf)] = close_calls.get(id(pdf), 0) + 1
        if site == "close":
            try:
                real_close(pdf)
            finally:
                raise make_exc()
        return real_close(pdf)

    monkeypatch.setattr(pikepdf.Pdf, "close", counted_close)

    def wrapped_opened(data, pw, sources, **kwargs):
        if site == "opening":
            # Sources acquired so far, no document returned yet.
            source_lists.append(sources)
            sources.append(qpdf_backend._Input(data))
            raise make_exc()
        pdf = real_opened(data, pw, sources, **kwargs)
        source_lists.append(sources)
        pdfs.append(pdf)
        return pdf

    monkeypatch.setattr(qpdf_backend, "_opened", wrapped_opened)

    original_drain = pikepdf.Pdf.get_warnings
    counts: dict[int, int] = {}

    def draining(pdf):
        ident = id(pdf)
        counts[ident] = counts.get(ident, 0) + 1
        nth = counts[ident]
        if (
            (site == "first_drain" and nth == 1)
            or (site == "pre_drain" and nth == 2)
            or (site == "post_drain" and nth == 3)
        ):
            raise make_exc()
        if site == "close" and nth == 3:
            original_drain(pdf)
            return ["synthetic warning of this step"]
        return original_drain(pdf)

    monkeypatch.setattr(pikepdf.Pdf, "get_warnings", draining)

    quiet = qpdf_backend._QuietView(data, password)
    key = ("case-key",)

    def callback(view):
        if site == "close":
            return 7
        if site == "callback":
            raise make_exc()
        return 7

    result = None
    raised = None
    try:
        result = quiet.read(key, callback)
    except BaseException as error:
        raised = error

    openings_after_failure = quiet.openings
    monkeypatch.setattr(qpdf_backend, "_opened", real_opened)
    monkeypatch.setattr(pikepdf.Pdf, "get_warnings", original_drain)

    # The next read of another key: a new view is opened and gives its answer.
    openings_before_next = quiet.openings

    def tracking_opened(data, pw, sources, **kwargs):
        source_lists.append(sources)
        pdf = real_opened(data, pw, sources, **kwargs)
        pdfs.append(pdf)
        return pdf

    monkeypatch.setattr(qpdf_backend, "_opened", tracking_opened)
    next_value = quiet.read(("next-key",), lambda view: 42)
    openings_after_next = quiet.openings
    quiet.close()
    monkeypatch.setattr(qpdf_backend, "_opened", real_opened)
    monkeypatch.setattr(pikepdf.Pdf, "close", real_close)
    closed_pdfs_ok = all(close_calls.get(id(p), 0) == 1 for p in pdfs)
    sources_closed_ok = all(source.closed for lst in source_lists for source in lst)
    return {
        "result": result,
        "raised": raised,
        "openings_after_failure": openings_after_failure,
        "openings_before_next": openings_before_next,
        "next_value": next_value,
        "openings_after_next": openings_after_next,
        "closed_pdfs_ok": closed_pdfs_ok,
        "sources_closed_ok": sources_closed_ok,
        "key_unread": key in quiet._unread,
        "num_pdfs": len(pdfs),
    }


@pytest.mark.parametrize("encrypted", [False, True], ids=["plain", "encrypted"])
@pytest.mark.parametrize(
    "site", ["opening", "first_drain", "pre_drain", "callback", "post_drain", "close"]
)
@pytest.mark.parametrize("exc_kind", ["PdfError", "RuntimeError"])
def test_f2_the_view_releases_what_it_acquired_and_drops_on_fault(
    monkeypatch, site, exc_kind, encrypted
):
    import pikepdf

    import synthetic.encryption as encryption

    plain = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
            b" /Resources << >> >>",
            4: stream(b""),
            5: b"<< /LW 1 /LW 1 >>",
        },
        1,
    )
    data = encryption.encrypt(plain, user="", owner="owner") if encrypted else plain
    password = "" if encrypted else None

    def make_exc():
        return (
            pikepdf.PdfError("engine fault")
            if exc_kind == "PdfError"
            else RuntimeError("our fault")
        )

    out = lifetime_case(data, password, site, exc_kind, monkeypatch, make_exc)
    assert out["closed_pdfs_ok"], out
    assert out["sources_closed_ok"], out
    assert out["next_value"] == 42
    assert out["openings_after_next"] == out["openings_before_next"] + 1

    if site == "close":
        # The read itself saw a warning (on object 7): unread, and a
        # failure while closing changes nothing.
        assert out["raised"] is None
        assert out["result"] is qpdf_backend._UNREAD
        return

    if exc_kind == "PdfError":
        assert out["raised"] is None, out["raised"]
        assert out["result"] is qpdf_backend._UNREAD
        assert out["key_unread"]
    else:
        assert isinstance(out["raised"], RuntimeError), out["raised"]
        assert out["raised"].args == ("our fault",)
        assert not out["key_unread"]


@pytest.mark.parametrize("site", ["first_drain", "callback", "pre_drain", "post_drain"])
@pytest.mark.parametrize("kind", ["RuntimeError", "MemoryError", "ValueError"])
def test_f2_the_very_same_exception_goes_up_and_the_view_is_dropped(monkeypatch, site, kind):
    """A RuntimeError, MemoryError or ValueError from a step is re-raised
    as the very same object — never wrapped — after the view is dropped,
    and the key is not marked unread."""
    import pikepdf

    data = two_page(b"/G 7 0 R", b"/H << /ca 0.5 >>", {7: b"<< /LW 1 /LW 1 >>"})
    real_drain = pikepdf.Pdf.get_warnings
    exc = {
        "RuntimeError": RuntimeError("mine"),
        "MemoryError": MemoryError(),
        "ValueError": ValueError("v"),
    }[kind]
    view_ids: set[int] = set()
    real_opened = qpdf_backend._opened

    def opened(d, pw, sources, **kwargs):
        pdf = real_opened(d, pw, sources, **kwargs)
        view_ids.add(id(pdf))
        return pdf

    monkeypatch.setattr(qpdf_backend, "_opened", opened)
    seen: dict[int, int] = {}

    def draining(pdf):
        if id(pdf) not in view_ids:
            return real_drain(pdf)
        ident = id(pdf)
        seen[ident] = seen.get(ident, 0) + 1
        nth = seen[ident]
        if (
            (site == "first_drain" and nth == 1)
            or (site == "pre_drain" and nth == 2)
            or (site == "post_drain" and nth == 3)
        ):
            raise exc
        return real_drain(pdf)

    monkeypatch.setattr(pikepdf.Pdf, "get_warnings", draining)

    def callback(view):
        if site == "callback":
            raise exc
        return 5

    quiet = qpdf_backend._QuietView(data, None)
    try:
        quiet.read(("k",), callback)
        raise AssertionError(f"{kind} did not go up")
    except BaseException as caught:
        assert caught is exc, (type(caught), type(exc))
    assert quiet._view is None  # the view was dropped
    assert ("k",) not in quiet._unread  # and the key is not marked unread
    monkeypatch.setattr(pikepdf.Pdf, "get_warnings", real_drain)
    assert quiet.read(("other",), lambda view: 11) == 11  # a new view reads cleanly
    quiet.close()


def assert_pages_alphas(data, expectations: dict[int, object], rule_seq=("v2", "v3", "v2")):
    """Open one document, read pages in both orders with rule_seq, and
    check the expected fill alphas of every page each time, plus known
    text and no document warnings."""
    with pdfacts.open(data) as document:
        for rules in rule_seq:
            for index in sorted(expectations, reverse=(rules == "v3")):
                glyphs = pdfacts.glyphs(document, index, rules=rules)
                words = pdfacts.words(document, index, rules=rules)
                lines = pdfacts.lines(document, index, rules=rules)
                assert not isinstance(glyphs, Unknown), (rules, index, glyphs)
                expected = expectations[index]
                got = glyphs[0].fill_alpha
                if isinstance(expected, Unknown):
                    assert isinstance(got, Unknown) and got.reason is expected.reason, (
                        rules,
                        index,
                        got,
                    )
                else:
                    assert got == expected, (rules, index, got, expected)
                assert [w.text for w in words] != []
                assert [line.text for line in lines] != []
        assert document.warnings == ()


def pages_both_orders(p0_entries, p1_entries, objects):
    """Two files: page order (0, 1) and (1, 0), each with page 0 showing
    (A) under /G gs and page 1 showing (B) under /H gs, with the given
    /ExtGState entries for each page's named state."""
    files = []
    for swap in (False, True):
        first, second = (p0_entries, p1_entries) if not swap else (p1_entries, p0_entries)
        data = build(
            {
                1: b"<< /Type /Catalog /Pages 2 0 R >>",
                2: b"<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>",
                3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
                b" /Resources << /Font << /F1 10 0 R >> /ExtGState << " + first + b" >> >> >>",
                4: stream(
                    b"q /G gs BT /F1 11 Tf 72 770 Td (A) Tj ET Q"
                    if not swap
                    else b"q /H gs BT /F1 11 Tf 72 770 Td (B) Tj ET Q"
                ),
                5: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 6 0 R"
                b" /Resources << /Font << /F1 10 0 R >> /ExtGState << " + second + b" >> >> >>",
                6: stream(
                    b"q /H gs BT /F1 11 Tf 72 770 Td (B) Tj ET Q"
                    if not swap
                    else b"q /G gs BT /F1 11 Tf 72 770 Td (A) Tj ET Q"
                ),
                10: HELVETICA,
                **objects,
            },
            1,
        )
        files.append(data)
    return files


def test_f3a_two_states_share_one_broken_ca_integer():
    files = pages_both_orders(
        b"/G << /ca 7 0 R >>",
        b"/H << /ca 7 0 R >>",
        {7: b"18446744073709551617"},
    )
    for data in files:
        assert_pages_alphas(data, {0: STATE_UNREAD, 1: STATE_UNREAD})


def test_f3b_two_states_share_one_malformed_smask():
    files = pages_both_orders(
        b"/G << /SMask 7 0 R >>",
        b"/H << /SMask 7 0 R >>",
        {7: b"<< /S /Luminosity /S /Alpha >>"},
    )
    for data in files:
        assert_pages_alphas(data, {0: STATE_UNREAD, 1: STATE_UNREAD})


def test_f3c_two_forms_share_one_malformed_group():
    objects = {
        11: stream(
            b"BT /F1 11 Tf 10 10 Td (X) Tj ET",
            b"/Type /XObject /Subtype /Form /Group 12 0 R /Resources << /Font << /F1 10 0 R >> >>",
        ),
        12: b"<< /S /Transparency /S /Transparency >>",
        13: stream(
            b"BT /F1 11 Tf 10 10 Td (Y) Tj ET",
            b"/Type /XObject /Subtype /Form /Group 12 0 R /Resources << /Font << /F1 10 0 R >> >>",
        ),
    }
    for swap in (False, True):
        data = build(
            {
                1: b"<< /Type /Catalog /Pages 2 0 R >>",
                2: b"<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>",
                3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
                b" /Resources << /Font << /F1 10 0 R >> /ExtGState << /GS 14 0 R >>"
                b" /XObject << /F 11 0 R >> >> >>",
                4: stream(b"q /GS gs /F Do Q"),
                5: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 6 0 R"
                b" /Resources << /Font << /F1 10 0 R >> /ExtGState << /GS 14 0 R >>"
                b" /XObject << /F 13 0 R >> >> >>",
                6: stream(b"q /GS gs /F Do Q"),
                10: HELVETICA,
                14: b"<< /ca 0.5 >>",
                **objects,
            },
            1,
        )
        if swap:
            # Reverse the page tree's /Kids order.
            data = build(
                {
                    1: b"<< /Type /Catalog /Pages 2 0 R >>",
                    2: b"<< /Type /Pages /Kids [5 0 R 3 0 R] /Count 2 >>",
                    3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
                    b" /Resources << /Font << /F1 10 0 R >> /ExtGState << /GS 14 0 R >>"
                    b" /XObject << /F 11 0 R >> >> >>",
                    4: stream(b"q /GS gs /F Do Q"),
                    5: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 6 0 R"
                    b" /Resources << /Font << /F1 10 0 R >> /ExtGState << /GS 14 0 R >>"
                    b" /XObject << /F 13 0 R >> >> >>",
                    6: stream(b"q /GS gs /F Do Q"),
                    10: HELVETICA,
                    14: b"<< /ca 0.5 >>",
                    **objects,
                },
                1,
            )
        assert_pages_alphas(data, {0: STATE_UNREAD, 1: STATE_UNREAD})


def test_f3d_a_malformed_holder_on_page_one_leaves_a_clean_state_on_page_two_known():
    # page 1 (index 0): /G from /ExtGState 10 0 R with /X twice; page 2 (index 1):
    # a clean /ExtGState with /H 7 0 R; 7 is /ca .75.
    for swap in (False, True):
        data = build(
            {
                1: b"<< /Type /Catalog /Pages 2 0 R >>",
                2: b"<< /Type /Pages /Kids "
                + (b"[3 0 R 5 0 R]" if not swap else b"[5 0 R 3 0 R]")
                + b" /Count 2 >>",
                3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
                b" /Resources << /Font << /F1 10 0 R >> /ExtGState 15 0 R >> >>",
                4: stream(b"q /G gs BT /F1 11 Tf 72 770 Td (A) Tj ET Q"),
                5: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 6 0 R"
                b" /Resources << /Font << /F1 10 0 R >> /ExtGState 16 0 R >> >>",
                6: stream(b"q /H gs BT /F1 11 Tf 72 770 Td (B) Tj ET Q"),
                10: HELVETICA,
                7: b"<< /ca .75 >>",
                15: b"<< /G 7 0 R /X 1 /X 1 >>",
                16: b"<< /H 7 0 R >>",
            },
            1,
        )
        # page objects 3 and 5 in both cases: page holding the broken holder is object 3,
        # the clean one object 5.
        with pdfacts.open(data) as document:
            broken_index = 0 if not swap else 1
            for rules in ("v2", "v3", "v2"):
                for index in (0, 1):
                    glyphs = pdfacts.glyphs(document, index, rules=rules)
                    assert not isinstance(glyphs, Unknown)
                    assert [g.text for g in glyphs] == [("A" if index == broken_index else "B")]
                    if index == broken_index:
                        assert glyphs[0].fill_alpha == STATE_UNREAD
                    else:
                        assert glyphs[0].fill_alpha == 0.75
            assert document.warnings == ()


def test_f4_aliases_give_one_answer():
    data = page(
        b"/G gs BT /F1 11 Tf 2 Tr 72 770 Td (A) Tj ET /H gs BT /F1 11 Tf 2 Tr 72 700 Td (B) Tj ET"
        b" /C gs BT /F1 11 Tf 2 Tr 72 630 Td (C) Tj ET",
        extgstate=b"/G 6 0 R /H 6 0 R /C 8 0 R",
        objects={
            6: b"<< /ca .2 /ca .3 /SMask /None >>",
            8: b"<< /ca 0.4 /CA 0.75 /SMask /None >>",
        },
    )
    a, b, c = v2(data)
    assert a.fill_alpha == b.fill_alpha and a.stroke_alpha == b.stroke_alpha
    assert isinstance(a.fill_alpha, Unknown) and a.fill_alpha.reason is UnknownReason.UNREADABLE
    assert isinstance(a.stroke_alpha, Unknown) and a.stroke_alpha.reason is UnknownReason.UNREADABLE
    # A mask read cleanly as /None leaves stroke alpha its number.
    assert c.fill_alpha == 0.4 and c.stroke_alpha == 0.75


def test_f4_after_the_bound_an_alias_in_a_read_holder_still_gives_its_alpha():
    entries = b"/G 6 0 R /H 6 0 R" + b" ".join(b"/B%d %d 0 R" % (i, 20 + i) for i in range(8))
    content = (
        b"/G gs BT /F1 11 Tf 72 770 Td (A) Tj ET "
        + b" ".join(
            b"/B%d gs BT /F1 11 Tf 72 %d Td (%c) Tj ET" % (i, 740 - 20 * i, ord("B") + i)
            for i in range(8)
        )
        + b" /H gs BT /F1 11 Tf 72 500 Td (Z) Tj ET"
    )
    objects = {6: b"<< /ca .5 >>"}
    objects.update({20 + i: b"<< /LW 1 /LW 1 >>" for i in range(8)})
    data = page(content, extgstate=entries, objects=objects)
    with pdfacts.open(data) as document:
        glyphs = pdfacts.glyphs(document, 0, rules="v2")
        assert not isinstance(glyphs, Unknown)
        assert [g.text for g in glyphs] == ["A"] + [chr(ord("B") + i) for i in range(8)] + ["Z"]
        assert glyphs[0].fill_alpha == 0.5
        assert glyphs[-1].text == "Z"
        assert glyphs[-1].fill_alpha == 0.5  # /H still gives .5 after the bound
        with document._access() as access:
            assert access._qpdf._quiet_view.openings == _QUIET_BOUND
        assert document.warnings == ()


def test_f4_a_holder_never_read_before_the_bound_gives_spent():
    # Read two pages in one document, page 0 spends the views with 8
    # broken states from page 0's own holder, page 1 has a holder never read.
    entries0 = b" ".join(b"/B%d %d 0 R" % (i, 20 + i) for i in range(8))
    content0 = b" ".join(
        b"/B%d gs BT /F1 11 Tf 72 %d Td (%c) Tj ET" % (i, 770 - 20 * i, bytes([ord("A") + i]))
        for i in range(8)
    )
    objects = {20 + i: b"<< /LW 1 /LW 1 >>" for i in range(8)}
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
            b" /Resources << /Font << /F1 10 0 R >> /ExtGState << " + entries0 + b" >> >> >>",
            4: stream(content0),
            5: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 6 0 R"
            b" /Resources << /Font << /F1 10 0 R >> /ExtGState << /G 7 0 R >> >> >>",
            6: stream(b"q /G gs BT /F1 11 Tf 72 770 Td (Z) Tj ET Q"),
            7: b"<< /ca 0.5 >>",
            10: HELVETICA,
            **objects,
        },
        1,
    )
    with pdfacts.open(data) as document:
        first = pdfacts.glyphs(document, 0, rules="v2")
        assert not isinstance(first, Unknown)
        second = pdfacts.glyphs(document, 1, rules="v2")
        assert [g.text for g in second] == ["Z"]
        assert second[0].fill_alpha == Unknown(
            UnknownReason.UNREADABLE,
            "the state was not read: the document has opened the views it allows"
            " for the reads beside the text",
        )


def test_f5_exact_zero_survives_an_underflowing_factor_in_both_orders():
    tiny = b"0." + b"0" * 399 + b"1"  # 10^-400, written as a PDF real
    # Outer /ca 0 with inner 10^-400, and the reverse:
    for outer, inner in ((b"0", tiny), (tiny, b"0")):
        objects = {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
            b" /Resources << /Font << /F1 5 0 R >> /ExtGState << /GO 10 0 R >>"
            b" /XObject << /A 7 0 R >> >> >>",
            4: stream(b"/GO gs /A Do"),
            5: HELVETICA,
            10: b"<< /Type /ExtGState /ca " + outer + b" >>",
            7: stream(
                b"/GI gs BT /F1 11 Tf 10 10 Td (N) Tj ET",
                b"/Type /XObject /Subtype /Form /Group << /S /Transparency >>"
                b" /Resources << /Font << /F1 5 0 R >> /ExtGState << /GI 8 0 R >>"
                b" /XObject << >> >>",
            ),
            8: b"<< /Type /ExtGState /ca " + inner + b" >>",
        }
        (glyph,) = v2(build(objects, 1))
        assert glyph.fill_alpha == 0.0


def test_f5_nested_33_with_zero_stroke():
    found = v2(nested_groups(33, b".0000000001", b"0"))
    (glyph,) = found
    assert glyph.stroke_alpha == 0.0
    assert glyph.fill_alpha == Unknown(
        UnknownReason.UNREADABLE,
        "the alphas multiply to a positive number that a float holds as 0",
    )


def test_f5_positive_product_that_rounds_to_zero_is_unreadable_on_the_range():
    tiny = b"0." + b"0" * 323 + b"3"  # 3e-324 as a plain PDF decimal
    # Inner group with /ca .51, drawn under outer /ca tiny:
    data = page(
        b"/GS gs /G Do",
        extgstate=b"/GS 6 0 R",
        xobjects=b"/G 8 0 R",
        objects={
            6: b"<< /Type /ExtGState /ca " + tiny + b" >>",
            8: stream(
                b"/G2 gs BT /F1 11 Tf 2 Tr 10 10 Td (N) Tj ET",
                GROUP_FORM + b" /Resources << /Font << /F1 5 0 R >> /ExtGState << /G2 9 0 R >> >>",
            ),
            9: b"<< /Type /ExtGState /ca .51 >>",
        },
    )
    (glyph,) = v2(data)
    assert glyph.fill_alpha == Unknown(
        UnknownReason.UNREADABLE,
        "the alphas multiply to a positive number that a float holds as 0",
    )


def test_f5_zero_does_not_override_an_unknown_for_another_reason():
    # Outer /ca 0, inner /ca 2 (invalid-in-file): fill is invalid-in-file,
    # never 0.0.
    data = page(
        b"q /GS gs /G Do Q",
        extgstate=b"/GS 6 0 R",
        xobjects=b"/G 8 0 R",
        objects={
            6: b"<< /Type /ExtGState /ca 0 >>",
            8: stream(
                b"/G2 gs BT /F1 11 Tf 10 10 Td (N) Tj ET",
                PLAIN_FORM + b" /Resources << /Font << /F1 5 0 R >> /ExtGState << /G2 9 0 R >> >>",
            ),
            9: b"<< /Type /ExtGState /ca 2 >>",
        },
    )
    (glyph,) = v2(data)
    assert glyph.fill_alpha == Unknown(
        UnknownReason.INVALID, "the /ca of the graphics state is not a number from 0 to 1"
    )
