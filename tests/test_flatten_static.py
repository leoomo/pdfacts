"""Static copies of synthetic, byte-built forms. Never run their actions."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, build_with_object_stream, stream
from synthetic.encryption import encrypt
from test_fill_text import TEXT
from test_flatten_forms import _pixel

BOX = b"/Subtype /Form /BBox [0 0 20 20] /Resources << >>"
BLUE = b"0 0 1 rg 0 0 20 20 re f"
ACTION = b"<< /S /JavaScript /JS (opaque-sentinel) >>"
EVENTS = b"/AA << /F 11 0 R /K 10 0 R >>"
FIRST = p.AnnotationRef(
    page_index=0, annotation_index=0, kind="Widget", object_number=5, generation=0
)
SECOND = replace(FIRST, annotation_index=1, object_number=6)


def form(actions=True):
    # Reverse field order. The saved artwork deliberately says nothing
    # about either the string in the first field or the formatting logic.
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [6 0 R 5 0 R] >> >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 /MediaBox [0 0 100 50] >>",
        3: b"<< /Type /Page /Parent 2 0 R /Resources << >> /Annots [5 0 R 6 0 R] >>",
        5: b"<< /FT /Tx /T (one) /V (value-sentinel) /Subtype /Widget /F 4 "
        b"/Rect [10 10 30 30] /AP << /N 7 0 R >> >>",
        6: b"<< /FT /Tx /T (two) /Subtype /Widget /F 4 /Rect [50 10 70 30] /AP << /N 8 0 R >> >>",
        7: stream(BLUE, BOX),
        8: stream(b"q Q", BOX),
    }
    if actions:
        objects[5] = objects[5][:-2] + EVENTS + b" >>"
        objects[6] = objects[6][:-2] + b"/AA << /F 12 0 R >> >>"
        objects.update(
            {10: ACTION, 11: b"<< /Type /Action /S /JavaScript /JS <ff00> >>", 12: ACTION}
        )
    return objects


def static(objects, **kwargs):
    return p.EditSession(build(objects, 1)).add(p.FlattenForms(mode="static")).apply(**kwargs)


def test_snapshot_of_saved_artwork_and_original_triggers():
    objects = form()
    data = build(objects, 1)
    op = p.FlattenForms(mode="static")
    session = p.EditSession(data).add(op)
    result = session.apply()
    assert session.add(op).apply() == result == static(objects)
    assert data == build(form(), 1)
    assert result.warnings == result.generated_appearances == ()
    assert result.removed_actions == (
        p.RemovedAction(widget=FIRST, event="K", kind="JavaScript"),
        p.RemovedAction(widget=FIRST, event="F", kind="JavaScript"),
        p.RemovedAction(widget=SECOND, event="F", kind="JavaScript"),
    )
    assert "sentinel" not in repr(result)
    with p.open(result.data) as doc:
        assert p.fields(doc) == p.widgets(doc, 0) == ()
        pixels = doc.pages[0].render(pixel_format="rgb")
        assert _pixel(pixels, 20, 20) == (0, 0, 255)
        assert _pixel(pixels, 60, 20) == (255, 255, 255)
    with q.open(io.BytesIO(result.data)) as pdf:
        assert "/AcroForm" not in pdf.Root and "/Annots" not in pdf.pages[0].obj
        assert {obj.read_bytes() for obj in pdf.pages[0].Resources.XObject.values()} == {
            BLUE,
            b"q Q",
        }
        assert all(
            not set(o.keys()) & {"/AA", "/JS", "/FT"}
            for o in pdf.objects
            if isinstance(o, q.Dictionary)
        )
    for flatten in (
        p.FlattenForms(),
        p.FlattenForms(mode="strict"),
        p.FlattenForms(mode="compatible"),
    ):
        with pytest.raises(p.FlattenFailedError, match="field /AA entry"):
            p.EditSession(data).add(flatten).apply()


def test_no_triggers_and_detached_definitions_do_not_create_receipts():
    plain = form(False)
    result = static(plain)
    assert result.removed_actions == ()
    assert result.static_loss.fields == 2
    assert (
        replace(result, static_loss=None)
        == p.EditSession(build(plain, 1)).add(p.FlattenForms()).apply()
    )
    assert static({**plain, 13: ACTION}).removed_actions == ()
    assert p.Edited(data=b"pdf", page_count=1, warnings=()).removed_actions == ()


def test_checked_immutable_receipt():
    result = static(form())
    k, f, other = result.removed_actions
    with pytest.raises(AttributeError):
        k.event = "F"
    for kw in (dict(widget=None), dict(kind=b"JavaScript"), dict(event=1)):
        with pytest.raises(TypeError):
            replace(k, **kw)
    for kw in (
        dict(widget=replace(FIRST, kind="Link")),
        dict(widget=replace(FIRST, object_number=None, generation=None)),
        dict(event="C"),
        dict(kind="URI"),
    ):
        with pytest.raises(ValueError):
            replace(k, **kw)
    for bad in ([k], (FIRST,), None):
        with pytest.raises(TypeError):
            replace(result, removed_actions=bad)
    for bad in (
        (k, k),
        (other, k),
        (f, k),
        (k, replace(other, widget=replace(FIRST, object_number=6))),
        (k, replace(other, widget=replace(SECOND, object_number=5))),
        (replace(k, widget=replace(FIRST, page_index=1)),),
    ):
        with pytest.raises(ValueError):
            replace(result, removed_actions=bad)
    with pytest.raises(ValueError):
        replace(result, generated_appearances=(FIRST,))


def test_static_is_a_separate_operation():
    op = p.FlattenForms(mode="static")
    with pytest.raises(TypeError):
        p.FlattenForms("static")
    data = build(form(), 1)
    for other in (
        p.FlattenForms(),
        p.FlattenForms(mode="compatible"),
        p.Fill(TEXT, "text"),
        p.Rewrite(),
        p.Decrypt(),
    ):
        for a, b in ((op, other), (other, op)):
            with pytest.raises(p.FlattenFailedError):
                p.EditSession(data).add(a).add(b).apply()


@pytest.mark.parametrize(
    "binding",
    [
        b"/AA null",
        b"/AA << >>",
        b"/AA 13 0 R",
        b"/AA << /K null >>",
        b"/AA << /K 10 1 R >>",
        b"/AA << /K 10 0 R /F 10 0 R >>",
        b"/AA << /K 12 0 R >>",
        b"/AA << /K 10 0 R /#4B 11 0 R >>",
        b"/AA << /K 10 0 R /V null >>",
        b"/AA << /C 10 0 R >>",
        b"/AA << /U 10 0 R >>",
        b"/AA << /K [" + ACTION + b"] >>",
        b"/AA << /K " + ACTION + b" >>",
        EVENTS + b" /A 10 0 R",
        EVENTS + b" /AA null",
        EVENTS + b" /Kids null",
        EVENTS + b" /Parent null",
        EVENTS + b" /StructParent 1",
    ],
)
def test_unprovable_bindings(binding):
    o = form()
    o[5] = o[5].replace(EVENTS, binding)
    if binding == b"/AA 13 0 R":
        o[13] = b"<< /K 10 0 R >>"
    with pytest.raises(p.FlattenFailedError) as failed:
        static(o)
    assert "sentinel" not in str(failed.value)


@pytest.mark.parametrize(
    "action",
    [
        b"null",
        b"<< /S /JavaScript >>",
        b"<< /S /JavaScript /JS null >>",
        b"<< /S /JavaScript /JS 7 0 R >>",
        b"<< /S /JavaScript /JS /Name >>",
        b"<< /S (JavaScript) /JS (opaque) >>",
        b"<< /S /URI /URI (opaque-sentinel) >>",
        ACTION[:-2] + b"/Next null >>",
        ACTION[:-2] + b"/Next [11 0 R] >>",
        ACTION[:-2] + b"/JS (again) >>",
        ACTION[:-2] + b"/Type /Other >>",
        stream(b"", b"/S /JavaScript /JS (opaque)"),
    ],
)
def test_malformed_or_unsupported_action(action):
    with pytest.raises(p.FlattenFailedError) as failed:
        static({**form(), 10: action})
    assert "sentinel" not in str(failed.value)


@pytest.mark.parametrize(
    "extra",
    [
        b"<< /Other [10 0 R] >>",
        b"<< /Hidden 5 0 R >>",
        b"<< /A 10 0 R >>",
        b"<< /Fields [] >>",
        b"<< /Annots [] >>",
        b"<< /AcroForm << >> >>",
        b"<< /AA null >>",
        b"<< /X [<< /JS (opaque) >>] >>",
        b"<< /S /GoTo >>",
        b"<< /Type /Sig >>",
        b"<< /Subtype /Widget >>",
        b"<< /FT /Tx >>",
        b"<< /S /JavaScript /JS (x) /Next 10 0 R >>",
    ],
)
def test_even_unlisted_objects_must_be_accounted_for(extra):
    with pytest.raises(p.FlattenFailedError):
        static({**form(), 13: extra})


@pytest.mark.parametrize(
    ("key", "old", "new"),
    [
        (1, b"/Pages", b"/OpenAction [3 0 R /Fit] /Pages"),
        (1, b"/Pages", b"/Names << /JavaScript << /Names [] >> >> /Pages"),
        (1, b"/Fields", b"/CO [] /Fields"),
        (1, b"/Fields", b"/XFA [] /Fields"),
        (1, b"/Fields", b"/NeedAppearances true /Fields"),
        (1, b"/Fields", b"/SigFlags 1 /Fields"),
        (1, b"/Fields", b"/AA << /K 10 0 R >> /Fields"),
        (3, b"/Parent", b"/AA << /O 10 0 R >> /Parent"),
        (5, b"/F 4", b"/F 6"),
        (6, b"/AP << /N 8 0 R >>", b"/AP null"),
        (5, b"/FT /Tx", b"/FT /Btn"),
        (5, b"/Rect", b"/P 2 0 R /Rect"),
        (5, b"/FT", b"/A null /FT"),
    ],
)
def test_other_checks_still_apply(key, old, new):
    o = form()
    o[key] = o[key].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        static(o)


def test_limits_and_encryption():
    data = build(form(), 1)
    with pytest.raises(p.FlattenFailedError, match="encrypted"):
        p.EditSession(encrypt(data, user="reader", owner="owner"), password="owner").add(
            p.FlattenForms(mode="static")
        ).apply()
    for name in (
        "max_objects",
        "max_bytes",
        "max_items_per_page",
        "max_content_bytes_per_page",
        "max_forms_per_page",
    ):
        with pytest.raises(p.LimitExceededError):
            static(form(), limits=p.Limits(**{name: 1}))


def test_compressed_action_on_a_fully_painted_form():
    o = form()
    o[17], o[18] = o.pop(7), o.pop(8)
    o[5] = o[5].replace(b"/N 7 0 R", b"/N 17 0 R")
    o[6] = o[6].replace(b"/N 8 0 R", b"/N 18 0 R")
    data = build_with_object_stream(o, [(10, o.pop(10))], {10: 0}, 1, deflate=True)
    result = p.EditSession(data).add(p.FlattenForms(mode="static")).apply()
    assert result.static_loss.blank_widgets == 0
    assert [(a.widget, a.event) for a in result.removed_actions] == [
        (FIRST, "K"),
        (FIRST, "F"),
        (SECOND, "F"),
    ]


def test_referenced_body_and_orphan_alias_are_not_opaque_direct_strings():
    for action, extra in (
        (b"<< /S /JavaScript /JS 13 0 R >>", b"(opaque-sentinel)"),
        (ACTION, b"[14 0 R]"),
    ):
        with pytest.raises(p.FlattenFailedError):
            static({**form(), 10: action, 13: extra, 14: ACTION})


@pytest.mark.parametrize("damage", ["action", "binding", "widget", "catalog", "art", "receipt"])
def test_verify_the_actual_reopened_file_and_receipt(monkeypatch, damage):
    original = QpdfDocument.write_flattened

    def changed(*args):
        written = original(*args)
        if damage == "receipt":
            return replace(written, removed=())
        with q.open(io.BytesIO(written.data)) as pdf:
            if damage == "action":
                pdf.Root.Left = pdf.make_indirect(
                    q.Dictionary(S=q.Name.JavaScript, JS=q.String("opaque"))
                )
            elif damage == "binding":
                pdf.Root.AA = q.Dictionary()
            elif damage == "catalog":
                pdf.Root.Names = q.Dictionary(JavaScript=q.Dictionary())
            elif damage == "widget":
                pdf.Root.Left = q.Dictionary(Subtype=q.Name.Widget)
            else:
                next(iter(pdf.pages[0].Resources.XObject.values())).write(b"q Q q Q")
            saved = io.BytesIO()
            pdf.save(saved, compress_streams=False)
        return replace(written, data=saved.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError):
        static(form())


def test_page_order_and_a_checkbox_sibling_with_indirect_containers():
    o = form()
    o[1] = b"<< /Type /Catalog /Pages 2 0 R /AcroForm 15 0 R >>"
    o[2] = o[2].replace(b"[3 0 R] /Count 1", b"[4 0 R 3 0 R] /Count 2")
    o[4] = o[3].replace(b"[5 0 R 6 0 R]", b"16 0 R")
    o[3] = o[3].replace(b"[5 0 R 6 0 R]", b"[5 0 R]")
    o[5] = o[5].replace(b"/F 11 0 R ", b"")
    o[6] = o[6].replace(b"/F 12 0 R", b"/#46 12 0 R")
    o[11] = (
        b"<< /Subtype /Widget /F 4 /FT /Btn /T (check) /Rect [10 10 30 30] "
        b"/V /On /AS /On /AP << /N << /Off 8 0 R /On 7 0 R >> >> >>"
    )
    o[14] = b"[5 0 R 11 0 R 6 0 R]"
    o[15] = b"<< /Fields 14 0 R >>"
    o[16] = b"[11 0 R 6 0 R]"
    answer = static(o)
    assert answer.page_count == 2
    assert answer.removed_actions == (
        p.RemovedAction(widget=SECOND, event="F", kind="JavaScript"),
        p.RemovedAction(widget=replace(FIRST, page_index=1), event="K", kind="JavaScript"),
    )
    for n in (14, 15, 16):
        with pytest.raises(p.FlattenFailedError):
            static({**o, 17: b"<< /Also %d 0 R >>" % n})
    o[11] = o[11][:-2] + b"/AA << /F 18 0 R >> >>"
    with pytest.raises(p.FlattenFailedError):
        static({**o, 18: ACTION})


@pytest.mark.parametrize(
    ("key", "old", "new"),
    [
        (6, b"(two)", b"(one)"),
        (5, b"/V (value-sentinel)", b"/V /NotText"),
        (5, b"/FT", b"/Ff 33554432 /FT"),
        (5, b"/T (one)", b"/T ()"),
        (1, b"/Fields", b"/Unexpected true /Fields"),
        (1, b"/Pages", b"/StructTreeRoot null /Pages"),
    ],
)
def test_ambiguous_names_and_non_plain_fields(key, old, new):
    o = form()
    o[key] = o[key].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        static(o)


def test_controlled_graph_budget_and_trailer_ownership():
    o = form()
    data = build(o, 1).replace(b"/Root 1 0 R", b"/Root 1 0 R /Info 10 0 R")
    with pytest.raises(p.FlattenFailedError):
        p.EditSession(data).add(p.FlattenForms(mode="static")).apply()
    for more in (
        {13: b"[" * 34 + b"1" + b"]" * 34},
        {i: b"1" for i in range(13, 4110)},
        {i: b"[" + b"1 " * 4096 + b"]" for i in range(13, 46)},
    ):
        with pytest.raises(p.FlattenFailedError, match="excessive static object graph|4096 xref"):
            static({**o, **more})


@pytest.mark.parametrize("stage", ["trigger", "object", "warnings", "saved"])
def test_action_walk_must_agree_on_both_reads(monkeypatch, stage):
    original = QpdfDocument.active_content

    def changed(self):
        actual = original(self)
        if stage == "trigger" and actual.triggers:
            return replace(
                actual, triggers=(replace(actual.triggers[0], owner=(19, 0)), *actual.triggers[1:])
            )
        if stage == "object" and actual.actions:
            return replace(
                actual,
                actions=(replace(actual.actions[0], written_in=(19, 0)), *actual.actions[1:]),
            )
        if stage == "warnings" and actual.actions or stage == "saved" and actual.actions == ():
            return replace(actual, warnings=("unverified",))
        return actual

    monkeypatch.setattr(QpdfDocument, "active_content", changed)
    with pytest.raises(p.FlattenFailedError):
        static(form())
