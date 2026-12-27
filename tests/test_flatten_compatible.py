"""Generated Off artwork on synthetic checkboxes (#382)."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from synthetic.builder import build, stream
from synthetic.encryption import encrypt
from test_fill_text import TEXT
from test_flatten_blank import BOX
from test_flatten_explicit_off import RED, buttons
from test_flatten_forms import _flat, _pixel, _shown
from test_flatten_pressed import DOWN, MISSING, NOTE, pressed

OUTLINE = b"q 0.5 G 1 w 0.5 0.5 19 19 re S Q\n"
REF = p.AnnotationRef(
    page_index=0, annotation_index=2, kind="Widget", object_number=6, generation=0
)


def compatible(objects, **kw):
    return p.EditSession(build(objects, 1)).add(p.FlattenForms(mode="compatible")).apply(**kw)


def missing(attributes=b"/MK << /CA (4) >>", extra=DOWN):
    o = pressed(extra)
    o[6] = o[6].replace(b"/V /Off", attributes)
    return o


def group(*, different=True, both=True):
    o = buttons(different=different, repeats=False)
    o[10] = o[10].replace(b"/V /Off", b"")
    o[11] = o[11].replace(b"/Off 40 0 R", b"")
    if both:
        o[12] = o[12].replace(b"/Off 41 0 R", b"")
    return o


def test_keyword_modes_are_explicit_and_never_resolve_conflicts_by_order():
    assert p.FlattenForms() == p.FlattenForms(mode="strict")
    with pytest.raises(TypeError):
        p.FlattenForms("compatible")
    for mode in (None, True, 0, b"strict"):
        with pytest.raises(TypeError):
            p.FlattenForms(mode=mode)
    for mode in ("", "Compatible", "auto"):
        with pytest.raises(ValueError):
            p.FlattenForms(mode=mode)
    op = p.FlattenForms(mode="compatible")
    with pytest.raises(AttributeError):
        op.mode = "strict"
    data = build(pressed(), 1)
    for other in (p.FlattenForms(), p.Rewrite(), p.Decrypt(), p.Fill(TEXT, "a")):
        for a, b in ((op, other), (other, op)):
            with pytest.raises(p.FlattenFailedError):
                p.EditSession(data).add(a).add(b).apply()
    for strict in (p.FlattenForms(), p.FlattenForms(mode="strict")):
        with pytest.raises(p.FlattenFailedError) as err:
            p.EditSession(data).add(strict).apply()
        assert err.value.detail == MISSING + NOTE


def test_checked_result_only_reports_ordered_unique_input_widget_references():
    result = p.Edited(data=b"pdf", page_count=1, warnings=())
    assert result.generated_appearances == ()
    assert p.EditSession(build(pressed(), 1)).add(p.Rewrite()).apply().generated_appearances == ()
    for bad in ([REF], None, ("widget",)):
        with pytest.raises(TypeError):
            replace(result, generated_appearances=bad)
    for bad in (
        (REF, REF),
        (REF, replace(REF, annotation_index=3)),
        (replace(REF, page_index=1),),
        (replace(REF, kind="Link"),),
        (replace(REF, object_number=None, generation=None),),
        (REF, replace(REF, annotation_index=1, object_number=8)),
    ):
        with pytest.raises(ValueError):
            replace(result, generated_appearances=bad)


@pytest.mark.parametrize("extra", [b"", DOWN, b"/R << /Off 11 0 R >>", b"/D 11 0 R"])
@pytest.mark.parametrize("attrs", [b"", b"/MK << /CA (4) >>", b"/V /Off /DV /Off /Ff 1"])
def test_one_missing_off_has_a_transparent_interior_and_inset_outline(extra, attrs):
    o = missing(attrs, extra)
    data = build(o, 1)
    op = p.FlattenForms(mode="compatible")
    session = p.EditSession(data).add(op)
    answer = session.apply()
    assert answer == session.apply() == session.add(op).apply()
    assert answer.generated_appearances == (REF,)
    assert answer.warnings == ()
    assert data == build(o, 1)
    with p.open(data) as d:
        assert p.widgets(d, 0)[-1].appearance is None
    with q.open(io.BytesIO(answer.data)) as saved, p.open(answer.data) as doc:
        page = saved.pages[0]
        art = page.Resources.XObject.PdfactsW0
        assert art.Subtype == q.Name.Form and list(art.BBox) == [0, 0, 20, 20]
        assert not len(art.Resources) and art.read_bytes() == OUTLINE
        assert b"1 0 0 1 80 10 cm /PdfactsW0 Do" in page.Contents[-1].read_bytes()
        assert p.fields(doc) == p.widgets(doc, 0) == ()
        image = doc.pages[0].render(pixel_format="rgb")
        assert _pixel(image, 90, 20) == _pixel(image, 79, 20) == (0, 255, 255)
        assert _pixel(image, 80, 20) in ((127,) * 3, (128,) * 3)
    if extra == DOWN:
        before = _shown(data)
        assert before.getpixel((90, 40)) == (0, 255, 255)
        assert before.getpixel((80, 40)) != (0, 255, 255)


def test_normal_always_wins_and_has_no_receipt():
    o = pressed(normal=True)
    data = build(o, 1)
    first = p.EditSession(data).add(p.FlattenForms()).add(p.FlattenForms(mode="strict")).apply()
    assert first == compatible(o)
    assert first.generated_appearances == ()
    assert first.data == _flat(data)


def test_explicit_decoration_and_fractional_geometry():
    o = missing(b"/BS << /S /S /W 2 >> /MK << /BC [1 0 0] /BG [1] /R 0 >>")
    o[6] = o[6].replace(b"80 10 100 30", b"78.25 10 101.5 30")
    result = compatible(o)
    with p.open(result.data) as doc, q.open(io.BytesIO(result.data)) as saved:
        image = doc.pages[0].render(pixel_format="rgb")
        assert _pixel(image, 79, 20) == (255, 0, 0)
        assert _pixel(image, 90, 20) == (255, 255, 255)
        assert _pixel(image, 103, 20) == (0, 255, 255)
        assert float(saved.pages[0].Resources.XObject.PdfactsW0.BBox[2]) == 23.25


@pytest.mark.parametrize("both", [True, False])
@pytest.mark.parametrize("different", [True, False])
def test_tagged_group_in_input_order_with_reversed_kids_and_mixed_saved_art(both, different):
    o = group(both=both, different=different)
    result = compatible(o)
    refs = (
        replace(REF, annotation_index=1, object_number=11),
        replace(REF, page_index=1, annotation_index=0, object_number=12),
    )
    assert result.generated_appearances == (refs if both else refs[:1])
    with q.open(io.BytesIO(result.data)) as pdf:
        for i in range(2):
            page = pdf.pages[i].obj
            link = (
                pdf.Root.StructTreeRoot.K.K[4].K if i == 0 else pdf.Root.StructTreeRoot.K.K[1].K[0]
            )
            assert link.Type == q.Name.MCR and link.Pg.objgen == page.objgen
            assert link.MCID == 2 + i
            art = page.Resources.XObject.PdfactsW1
            if both or not i:
                assert list(art.BBox) == ([0, 0, 40, 60] if not i else [0, 0, 20, 40])
                assert art.read_bytes().endswith(b" re S Q\n")
            else:
                assert art.read_bytes() == RED


@pytest.mark.parametrize(
    "attrs",
    [
        b"/V /Done",
        b"/DV /Done",
        b"/V (Off)",
        b"/DV null",
        b"/V null",
        b"/V 99 0 R",
        b"/Ff 32768",
        b"/Ff 65536",
        b"/Ff false",
        b"/Opt [(x)]",
        b"/A << /S /ResetForm >>",
        b"/AA null",
        b"/OC 2 0 R",
        b"/CA 0.5",
        b"/BS << /W 0 >>",
        b"/BS << /W 11 >>",
        b"/BS << /S /D >>",
        b"/Border [0 0 0]",
        b"/MK << /R 90 >>",
        b"/MK << /BG null >>",
        b"/MK << /BC [] >>",
        b"/MK << /BG [2] >>",
        b"/MK << /CA /Wrong >>",
        b"/MK << /I 7 0 R >>",
        b"/MK << /BC [0 1] >>",
        b"/MK null",
        b"/BS << /W null >>",
    ],
)
def test_no_generation_on_ambiguous_value_damaged_declaration_or_unsupported_style(attrs):
    with pytest.raises(p.FlattenFailedError):
        compatible(missing(attrs))


@pytest.mark.parametrize(
    "old,new",
    [
        (b"/AS /Off", b""),
        (b"/AS /Off", b"/AS /Other"),
        (b"/AS /Off", b"/AS /Done"),
        (b"/Done 7 0 R", b""),
        (b"/Done 7 0 R", b"/Done null"),
        (b"/Done 7 0 R", b"/Done 7 0 R /Other 8 0 R"),
        (b"/Done 7 0 R", b"/Done 7 0 R /Off null"),
        (b"/Done 7 0 R", b"/Done 7 0 R /O#66f 99 0 R"),
        (b"/Done 7 0 R", b"/Done 7 0 R /Off (broken)"),
        (b"/F 4", b"/F 6"),
        (b"80 10 100 30", b"68 10 100 30"),
        (b"80 10 100 30", b"80 10 81 30"),
    ],
)
def test_state_membership_placement_and_layering(old, new):
    o = missing()
    o[6] = o[6].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        compatible(o)


@pytest.mark.parametrize(
    "obj,old,new",
    [
        (10, b"/FT", b"/DV /Other /FT"),
        (10, b"/Ff 0", b"/Ff 0 /V null"),
        (10, b"12 0 R ", b""),
        (12, b"/Parent 10 0 R", b"/Parent 11 0 R"),
        (12, b"/AS /Off", b"/AS /Light#20red"),
        (12, b"/AS", b"/AA null /AS"),
        (12, b"/AS", b"/V /Off /AS"),
        (12, b"/AS", b"/MK << /I 42 0 R >> /AS"),
        (12, b"/StructParent 7", b""),
        (1, b"/Fields", b"/NeedAppearances true /Fields"),
        (1, b"/Fields", b"/SigFlags 1 /Fields"),
        (1, b"/Fields", b"/XFA [] /Fields"),
    ],
)
def test_group_and_document_refusals_are_atomic(obj, old, new):
    o = group()
    assert old in o[obj]
    o[obj] = o[obj].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        compatible(o)


def test_unreadable_or_excessive_normal_stream_and_budget_for_generated_bytes():
    for payload, settings in [
        (b"q", BOX),
        (b"bad", BOX + b" /Filter /FlateDecode"),
        (b" " * (8 * 1024 * 1024 - 1), BOX),
        (b"", BOX + b" /Matrix [0 0 0 0 0 0]"),
    ]:
        o = missing(extra=b"")
        o[7] = stream(payload, settings)
        with pytest.raises(p.FlattenFailedError):
            compatible(o)
    with pytest.raises(p.LimitExceededError):
        compatible(missing(), limits=p.Limits(max_bytes=32))


@pytest.mark.parametrize(
    "old,new",
    [(OUTLINE, OUTLINE.replace(b"0.5 G", b"0.8 G")), (b"1 0 0 1 80 10 cm", b"1 0 0 1 81 10 cm")],
)
def test_planned_paint_and_placement_are_verified_after_save(monkeypatch, old, new):
    from pdfacts.backends.qpdf import QpdfDocument

    write = QpdfDocument.write_flattened

    def corrupt(self, pages):
        written = write(self, pages)
        assert written.data.count(old) == 1
        return replace(written, data=written.data.replace(old, new))

    monkeypatch.setattr(QpdfDocument, "write_flattened", corrupt)
    with pytest.raises(p.FlattenFailedError):
        compatible(missing())


def test_mixed_group_with_some_duplicate_on_names_is_ambiguous():
    o = missing()
    o[1] = o[1].replace(b"6 0 R]", b"12 0 R]")
    o[3] = o[3].replace(b"6 0 R]", b"6 0 R 13 0 R 14 0 R]")
    o[6] = o[6].replace(b"/FT /Btn", b"/Parent 12 0 R").replace(b"/T (mark)", b"")
    o[12] = b"<< /FT /Btn /T (boxes) /Kids [6 0 R 13 0 R 14 0 R] >>"
    o[13] = o[6].replace(b"80 10 100 30", b"10 42 20 52")
    o[14] = o[6].replace(b"80 10 100 30", b"25 42 35 52")
    assert len(compatible(o).generated_appearances) == 3
    o[14] = o[14].replace(b"/Done", b"/Else")
    with pytest.raises(p.FlattenFailedError, match="incompatible checkbox states"):
        compatible(o)


def test_indirect_normal_state_map_and_explicit_alias_for_off():
    o = missing()
    o[6] = o[6].replace(b"<< /Done 7 0 R  >>", b"12 0 R")
    assert b"12 0 R" in o[6]
    o[12] = b"<< /Done 7 0 R >>"
    assert compatible(o).generated_appearances == (REF,)
    for hidden in (b"/Off null", b"/O#66f null", b"/Other null", b"/O#66f 99 0 R"):
        o[12] = b"<< /Done 7 0 R " + hidden + b" >>"
        with pytest.raises(p.FlattenFailedError):
            compatible(o)


@pytest.mark.parametrize(
    "old,new",
    [
        (b"/Fields", b"/NeedAppearances null /Fields"),
        (b"/Fields", b"/SigFlags null /Fields"),
        (b"/Fields", b"/AA null /Fields"),
    ],
)
def test_hidden_form_controls_are_not_defaulted(old, new):
    o = missing()
    o[1] = o[1].replace(b"5 0 R 6", b"6")
    o[3] = o[3].replace(b"5 0 R 9", b"9")
    o[1] = o[1].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        compatible(o)


@pytest.mark.parametrize("extra", [b"/Matrix null", b"/Ref null", b"/Group null"])
def test_damaged_normal_form_cannot_establish_the_state(extra):
    o = missing()
    o[7] = stream(b"q Q", BOX + b" " + extra)
    with pytest.raises(p.FlattenFailedError):
        compatible(o)


def test_unsupported_name_does_not_expose_its_bytes():
    o = missing()
    o[6] = o[6].replace(b"/Done", b"/" + b"X" * 86)
    with pytest.raises(p.FlattenFailedError, match="unsupported checkbox on name") as err:
        compatible(o)
    assert "XXX" not in err.value.detail


def test_a_page_group_does_not_authorise_a_device_grey_frame():
    from test_flatten_page_group import grouped

    o = missing()
    template = grouped()
    o[3] = o[3].replace(b"/Parent", b"/Group 41 0 R /Parent")
    o.update({n: template[n] for n in (41, 42, 43)})
    with pytest.raises(p.FlattenFailedError, match="transparency group"):
        compatible(o)


def test_wrong_drawing_in_the_writer_is_detected_even_if_the_graph_matches(monkeypatch):
    from pdfacts.backends.qpdf import _FlatContent

    draw = _FlatContent.draw_off

    def changed(self, art):
        return draw(self, replace(art, data=art.data.replace(b"0.5 G", b"0.2 G")))

    monkeypatch.setattr(_FlatContent, "draw_off", changed)
    with pytest.raises(p.FlattenFailedError, match="generated checkbox artwork differs"):
        compatible(missing())


def test_generated_bytes_share_the_distinct_input_budget():
    o = missing(extra=b"/D << /Off 7 0 R >>")
    remaining = 8 * 1024 * 1024 - len(OUTLINE)
    o[7] = stream(b" " * remaining, BOX)
    assert compatible(o).generated_appearances == (REF,)
    o[7] = stream(b" " * (remaining + 1), BOX)
    with pytest.raises(p.FlattenFailedError, match="excessive page appearance bytes"):
        compatible(o)


@pytest.mark.parametrize("extra", [b"/D << /Off null >>", b"/R << /Off 99 0 R >>", b"/R null"])
def test_hidden_damaged_entries_are_not_treated_as_omitted(extra):
    with pytest.raises(p.FlattenFailedError):
        compatible(missing(extra=extra))


def test_repeated_values_require_direct_agreement_and_a_valid_group():
    o = buttons()
    o[11] = o[11].replace(b"/Off 40 0 R", b"")
    assert compatible(o).generated_appearances == (
        replace(REF, annotation_index=1, object_number=11),
    )
    o[12] = o[12].replace(b"/V /Off", b"/V /Other")
    with pytest.raises(p.FlattenFailedError):
        compatible(o)


def test_failed_planning_keeps_the_session_and_source_interactive():
    o = group()
    o[12] = o[12].replace(b"/AS", b"/A << /S /ResetForm >> /AS")
    data = build(o, 1)
    edit = p.EditSession(data).add(p.FlattenForms(mode="compatible"))
    for _ in range(2):
        with pytest.raises(p.FlattenFailedError, match="/A entry"):
            edit.apply()
    assert data == build(o, 1)
    with p.open(data) as doc:
        assert len(p.fields(doc)) == len(p.widgets(doc, 0)) == len(p.widgets(doc, 1)) == 1


def test_compatible_refuses_encryption_even_with_owner_password():
    data = encrypt(build(missing(), 1), user="reader", owner="owner")
    edit = p.EditSession(data, password="owner").add(p.FlattenForms(mode="compatible"))
    with pytest.raises(p.FlattenFailedError, match="encrypted"):
        edit.apply()
