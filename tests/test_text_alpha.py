"""The alphas of a glyph: `fill_alpha` and `stroke_alpha`, from the `gs` of
the content (issue #165, docs/conventions.md, "Glyphs, words and lines").

Each file is built byte by byte; the expected alphas are the numbers the
content sets, multiplied where a transparency group is drawn in, None where
the render mode paints nothing with that side.
"""

from __future__ import annotations

import sys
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

real_alpha_values = qpdf_backend._alpha_values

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
        assert found[1].fill_alpha == 0.5  # the sound state: nothing warns of its read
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


def test_more_broken_states_than_one_view():
    """Ten states, each naming its own broken object: the text is there,
    every alpha is unread, and they were read in one view — the queue is
    drained before each read, so no warning of one falls on the next."""
    entries = b" ".join(b"/G%d %d 0 R" % (i, 10 + i) for i in range(10))
    content = b" ".join(
        b"/G%d gs BT /F1 11 Tf 72 %d Td (%c) Tj ET" % (i, 770 - 20 * i, ord("A") + i)
        for i in range(10)
    )
    objects = {10 + i: b"<< /ca %d 0 R >>" % (20 + i) for i in range(10)}
    objects.update({20 + i: b"<< /LW 1 /LW 1 >>" for i in range(10)})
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
        glyphs = pdfacts.glyphs(document, 0, rules=TextRules.V2)
        assert not isinstance(glyphs, Unknown)
        assert [g.text for g in glyphs] == [chr(ord("A") + i) for i in range(10)]
        assert all(g.fill_alpha == STATE_UNREAD for g in glyphs)
        with document._access() as access:
            assert access._qpdf._quiet_view.openings == 1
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


def test_a_memory_error_from_a_read_lets_the_next_read_begin_fresh(monkeypatch):
    """A callback that raises MemoryError after the object it reads has
    made QPDF warn: the MemoryError goes up unchanged, and the clean state
    of the next page is known — the view is dropped first, so nothing of
    the warning falls on it."""
    data = two_page(b"/G 7 0 R", b"/H << /ca 0.5 >>", {7: b"<< /LW 1 /LW 1 >>"})
    raised = []

    def memory_error(state):
        raised.append(True)
        raise MemoryError

    monkeypatch.setattr(qpdf_backend, "_alpha_values", memory_error)
    with pdfacts.open(data) as document:
        with pytest.raises(MemoryError):
            pdfacts.glyphs(document, 0, rules=TextRules.V2)
        assert raised == [True]
        monkeypatch.setattr(qpdf_backend, "_alpha_values", real_alpha_values)
        glyphs = pdfacts.glyphs(document, 1, rules=TextRules.V2)
        assert not isinstance(glyphs, Unknown), glyphs
        assert alphas(glyphs[0]) == (0.5, None)


def test_a_memory_error_while_a_view_opens_releases_the_source(monkeypatch):
    """An encrypted file whose beside-the-text view fails to open with a
    MemoryError: the error goes up, and the source the opening had acquired
    is closed."""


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
    assert view.openings == 2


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
    assert all(a == (STATE_UNREAD, None) for a in v2[1:])


def test_eight_names_of_one_broken_dictionary_then_a_good_one():
    """Eight states of one /ExtGState dictionary that has a key twice: they
    are read by the object they resolve to, so they cost one opening, and
    the good state after them is known."""
    names = b" ".join(b"/G%d 7 0 R" % i for i in range(8))
    content = (
        b" ".join(
            b"/G%d gs BT /F1 11 Tf 72 %d Td (%c) Tj ET" % (i, 770 - 20 * i, ord("A") + i)
            for i in range(8)
        )
        + b" /G9 gs BT /F1 11 Tf 72 610 Td (I) Tj ET"
    )
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Contents 4 0 R"
            b" /Resources << /Font << /F1 5 0 R >>"
            b" /ExtGState << " + names + b" /G9 6 0 R >> >> >>",
            4: stream(content),
            5: HELVETICA,
            6: b"<< /Type /ExtGState /ca 0.5 >>",
            7: b"<< /LW 1 /LW 1 >>",
        },
        1,
    )
    with pdfacts.open(data) as document:
        glyphs = pdfacts.glyphs(document, 0, rules=TextRules.V2)
        assert not isinstance(glyphs, Unknown)
        assert [g.text for g in glyphs] == [chr(ord("A") + i) for i in range(9)]
        assert all(g.fill_alpha == STATE_UNREAD for g in glyphs[:8])
        assert glyphs[8].fill_alpha == 0.5
        with document._access() as access:
            assert access._qpdf._quiet_view.openings == 1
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
        Unknown(UnknownReason.UNREADABLE, "the alpha is a positive number that a float holds as 0"),
        None,
    )


def test_a_real_zero_in_the_nesting_stays_zero():
    """Thirty-three groups of /ca 0: the fill is 0, known."""
    found = v2(nested_groups(33, b"0", b".3"))
    (glyph,) = found
    assert glyph.fill_alpha == 0.0
