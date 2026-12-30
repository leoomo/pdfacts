"""Synthetic, byte-built form dictionaries with private declarations (#421)."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, build_with_object_stream
from test_flatten_static import BLUE, FIRST, SECOND, form
from test_flatten_static_blank import PAPER, objects, packed, snapshot
from test_static_appearances import MARK, marked
from test_static_revisions import direct_update, update

PRIVATE = b"/TEST_Empty1"
EMPTY = PRIVATE + b" << >>"
REFUSED = (p.FlattenFailedError, p.DamagedFileError)


def source(extra=EMPTY, *, indirect=False, storage="plain", marker=False, changes=None):
    o = marked() if marker else objects()
    catalog, declarations = o[1].split(b"/AcroForm ")
    assert declarations.endswith(b" >>")
    declarations = declarations[:-3].replace(b"/Fields", extra + b" /Fields")
    if indirect:
        o[14] = declarations
        declarations = b"14 0 R"
    o[1] = catalog + b"/AcroForm " + declarations + b" >>"
    o.update(changes or {})
    if storage == "plain":
        return build(o, 1)
    members = [(n, o.pop(n)) for n in (1, 5, 6, 10, 11, 12, 14) if n in o]
    data = build_with_object_stream(
        o, members, {n: i for i, (n, _) in enumerate(members)}, 1, deflate=True
    )
    if storage == "revision":
        return update(data, members[1][1])
    return data


@pytest.mark.parametrize("storage", ["plain", "packed", "revision"])
@pytest.mark.parametrize("indirect", [False, True])
@pytest.mark.parametrize("marker", [False, True])
def test_one_inventory_for_visible_art_blank_and_marker(storage, indirect, marker):
    data = source(EMPTY + b" /DEMO_2 <<>>", storage=storage, indirect=indirect, marker=marker)
    result = snapshot(data)
    assert result == snapshot(data)
    assert result.static_loss == p.StaticLoss(
        fields=2,
        widgets=2,
        blank_widgets=1,
        alternate_names=1,
        unlinked_widgets=0,
        field_actions=(),
        normalized_markers=(FIRST,) if marker else (),
        discarded_empty_extensions=2,
    )
    assert [(a.widget, a.event) for a in result.removed_actions] == [
        (FIRST, "K"),
        (FIRST, "F"),
        (SECOND, "F"),
    ]
    assert result.warnings == result.generated_appearances == ()
    assert PRIVATE not in result.data and PRIVATE.decode() not in repr(result)
    with p.open(result.data) as doc:
        assert p.fields(doc) == p.widgets(doc, 0) == p.annotations(doc, 0) == ()
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        assert "/AcroForm" not in doc.Root
        page = doc.pages[0]
        assert page.Contents[1].read_bytes() == PAPER
        assert page.Resources.XObject.PdfactsW0.read_bytes() == (MARK if marker else BLUE)
        assert not doc.get_warnings()


def test_independent_count_bound_and_name_limits():
    entries = b" ".join(b"/TEST_X%d << >>" % i for i in range(16))
    result = snapshot(source(entries))
    assert result.static_loss.discarded_empty_extensions == 16
    assert (
        snapshot(source(b"/TEST_" + b"x" * 32 + b" <<>>")).static_loss.discarded_empty_extensions
        == 1
    )
    with pytest.raises(p.FlattenFailedError):
        snapshot(source(entries + b" " + EMPTY))
    loss = snapshot(source(b"")).static_loss
    assert loss.discarded_empty_extensions == 0
    for bad in [True, False, 1.0, None, "1"]:
        with pytest.raises(TypeError):
            replace(loss, discarded_empty_extensions=bad)
    for bad in [-1, 17]:
        with pytest.raises(ValueError):
            replace(loss, discarded_empty_extensions=bad)


@pytest.mark.parametrize("indirect", [False, True])
@pytest.mark.parametrize("storage", ["plain", "packed"])
@pytest.mark.parametrize(
    "value",
    [
        b"null",
        b"13 0 R",
        b"99 0 R",
        b"[]",
        b"()",
        b"false",
        b"0",
        b"<< /Key null >>",
        b"<< /Key 99 0 R >>",
        b"<< /Key << >> >>",
        b"<< /S /JavaScript /JS (private-value) >>",
        b"<< /Type /Sig >>",
        b"<< /Perms null >>",
        b"<< /ByteRange [] >>",
    ],
)
def test_only_direct_empty_dictionaries(storage, indirect, value):
    with pytest.raises(REFUSED) as caught:
        snapshot(
            source(
                PRIVATE + b" " + value, indirect=indirect, storage=storage, changes={13: b"<< >>"}
            )
        )
    assert "private-value" not in str(caught.value) and "Empty1" not in str(caught.value)


@pytest.mark.parametrize(
    "entry",
    [
        b"/Other << >>",
        b"/TEST << >>",
        b"/TEST_ << >>",
        b"/TES_A << >>",
        b"/TESTS_A << >>",
        b"/TesT_A << >>",
        b"/TEST_a_b << >>",
        b"/TEST_a-b << >>",
        b"/TEST_a#zz << >>",
        b"/TEST_a#20 << >>",
        b"/TEST_" + b"A" * 33 + b" << >>",
        EMPTY,
        b"/TE#53T_Empty1 << >>",
        b"/TE#53T_Empty1 null",
        b"/Fields []",
        b"/AA << >>",
        b"/XFA []",
        b"/CO []",
        b"/SigFlags 1",
        b"/SigFlags null",
        b"/NeedAppearances true",
        b"/NeedAppearances null",
        b"/XFA null",
        b"/JS null",
        b"/A 10 0 R",
        b"/Perms << >>",
    ],
)
def test_extension_is_not_a_wildcard(entry):
    with pytest.raises(REFUSED):
        snapshot(source(EMPTY + b" " + entry, storage="packed", indirect=True))


@pytest.mark.parametrize("storage", ["plain", "packed", "revision"])
def test_indirect_form_must_still_have_one_owner(storage):
    with pytest.raises(p.FlattenFailedError, match="ownership"):
        snapshot(source(storage=storage, indirect=True, changes={13: b"[14 0 R]"}))


def test_only_the_active_form_declarations_supply_the_receipt():
    def fields(extra):
        return b"<< /Fields [6 0 R 5 0 R] " + extra + b" >>"

    o = objects()
    o[1] = b"<< /Type /Catalog /Pages 2 0 R /AcroForm 14 0 R >>"
    o[14] = fields(EMPTY)
    original = packed(o)
    for extra, expected in ((b"", 0), (EMPTY + b" /TEST_B <<>>", 2)):
        result = snapshot(direct_update(original, 14, fields(extra)))
        assert result.static_loss.discarded_empty_extensions == expected
    with pytest.raises(REFUSED):
        snapshot(direct_update(original, 14, fields(PRIVATE + b" << /Key null >>")))


def test_no_blank_required_and_no_change_to_ordinary_modes():
    o = form(False)
    o[1] = o[1].replace(b"/Fields", EMPTY + b" /Fields")
    data = build(o, 1)
    assert snapshot(data).static_loss.discarded_empty_extensions == 1
    for operation in (
        p.FlattenForms(),
        p.FlattenForms(mode="strict"),
        p.FlattenForms(mode="compatible"),
    ):
        assert p.EditSession(data).add(operation).apply().static_loss is None
        blank = {**o, 6: o[6].replace(b"/AP << /N 8 0 R >>", b"")}
        with pytest.raises(p.FlattenFailedError, match="blank text declarations"):
            p.EditSession(build(blank, 1)).add(operation).apply()


@pytest.mark.parametrize("extra", [b"/Q 3", b"/DR false", b"/DA (illegal)"])
def test_blank_defaults_are_still_checked(extra):
    o = form(False)
    o[1] = o[1].replace(b"/Fields", EMPTY + b" " + extra + b" /Fields")
    o[6] = o[6].replace(b"/AP << /N 8 0 R >>", b"")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("change", ["catalog", "page", "form", "art", 0, 2, 17, True])
def test_reopen_checks_the_removed_declarations_and_retained_graph(monkeypatch, change):
    write = QpdfDocument.write_flattened
    changed = False

    def tamper(*args):
        nonlocal changed
        result = write(*args)
        changed = True
        if not isinstance(change, str):
            return replace(result, static=replace(result.static, discarded_empty_extensions=change))
        with q.open(io.BytesIO(result.data)) as doc:
            if change == "catalog":
                doc.Root.Other = q.Dictionary()
            elif change == "page":
                doc.pages[0].obj.Other = q.Dictionary()
            elif change == "form":
                doc.Root.AcroForm = q.Dictionary(Fields=q.Array())
            else:
                doc.pages[0].Resources.XObject.PdfactsW0.write(b"q Q")
            output = io.BytesIO()
            doc.save(output, compress_streams=False)
            return replace(result, data=output.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", tamper)
    with pytest.raises(p.FlattenFailedError):
        snapshot(source())
    assert changed


@pytest.mark.parametrize("storage", ["plain", "packed", "revision"])
def test_hidden_keys_and_secondary_declarations_still_fail_without_a_blank(storage):
    complete = objects()
    complete[6] = complete[6].replace(b"/MK << >>", b"/AP << /N 17 0 R >>")
    for declarations in (
        EMPTY + b" /SigFlags null",
        EMPTY + b" /NeedAppearances 99 0 R",
        EMPTY + b" /TE#53T_Empty1 <<>>",
    ):
        with pytest.raises(REFUSED):
            snapshot(source(declarations, storage=storage, changes={6: complete[6]}))
    with pytest.raises(REFUSED):
        snapshot(source(storage=storage, changes={6: complete[6], 13: b"<< /Fields [] >>"}))


@pytest.mark.parametrize(
    "limit", ["max_items_per_page", "max_content_bytes_per_page", "max_objects", "max_bytes"]
)
def test_form_inventory_keeps_existing_limits(limit):
    session = p.EditSession(source(storage="revision")).add(p.FlattenForms(mode="static"))
    with pytest.raises(p.LimitExceededError):
        session.apply(limits=p.Limits(**{limit: 1}))
