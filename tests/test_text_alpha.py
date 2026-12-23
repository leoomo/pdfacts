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

sys.path.insert(0, str(Path(__file__).parent))
from synthetic.builder import build, stream  # noqa: E402

HELVETICA = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
PLAIN_FORM = b"/Type /XObject /Subtype /Form"
GROUP_FORM = b"/Type /XObject /Subtype /Form /Group << /S /Transparency >>"
GSM = b"/Type /ExtGState /SMask << /S /Luminosity /G 9 0 R >>"
SMASK_GROUP = stream(b"", b"/Type /XObject /Subtype /Form /Group << /S /Transparency >>")
SOFT_MASK = Unknown(UnknownReason.NOT_READ, "a soft mask is set")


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
