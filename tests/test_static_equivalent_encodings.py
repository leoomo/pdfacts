"""Synthetic editing tables and retained text resources with independent bindings."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, build_with_object_stream
from test_flatten_static_blank import snapshot
from test_static_appearances import marker
from test_static_blank_evidence import blanks
from test_static_text_resources import resources

TABLE = b"<< /Type /Encoding /Differences [66 /B /C 90 /Z] >>"
TWIN = b"<< /Differences [+066 /#42 /C 090 /Z] /Type /Encoding >>"
FONT = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding 40 0 R >>"
LOCAL = b"<< /Font << /F 30 0 R >> /Encoding << /E 31 0 R >> >>"
SAVED = LOCAL.replace(b"31 0 R", b"42 0 R")


def pair(*, font=True, drawing=True):
    o = blanks(reverse=True)
    o[30] = FONT if font else FONT.replace(b"40 0 R", b"31 0 R")
    o[31] = TABLE
    o[40] = TWIN
    o[42] = TWIN
    o[6] = o[6][:-2] + b" /DR " + LOCAL + b" >>"
    o[15] = o[15].replace(b"/Resources << >>", b"/Resources " + (SAVED if drawing else LOCAL))
    return o


def encode(o, packed):
    if not packed:
        return build(o, 1)
    o = o.copy()
    rows = [(n, o.pop(n)) for n in (42, 30, 5, 6, 12, 31, 40)]
    return build_with_object_stream(
        o, rows, {n: i for i, (n, _) in enumerate(rows)}, 1, deflate=True
    )


@pytest.mark.parametrize("packed", [True, False])
@pytest.mark.parametrize("font,drawing", [(True, False), (False, True), (True, True)])
def test_separate_tables_keep_distinct_saved_bindings(packed, font, drawing):
    data = encode(pair(font=font, drawing=drawing), packed)
    result = snapshot(data)
    assert result == snapshot(data)
    assert result.static_loss.blank_widgets == result.static_loss.discarded_widget_dates == 1
    assert not result.generated_appearances and not result.warnings
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        page = doc.pages[1]
        assert "/AcroForm" not in doc.Root
        assert b"/PdfactsW0 Do" in page.Contents[-1].read_bytes()
        saved = page.Resources.XObject.PdfactsW0
        assert saved.read_raw_bytes() == b""
        a, b = saved.Resources.Encoding.E, saved.Resources.Font.F.Encoding
        assert a.is_indirect and b.is_indirect and a.objgen != b.objgen
        for table in (a, b):
            assert table.objgen[0] < 30
            assert list(table.Differences) == [66, q.Name.B, q.Name.C, 90, q.Name.Z]
        assert not doc.get_warnings()


def test_only_editing_uses_disappear_including_the_global_map():
    o = resources(absent=True)
    o[1] = o[1].replace(b"/DR << >>", b"/DR " + LOCAL)
    o[30] = FONT
    o[40] = TWIN
    result = snapshot(build(o, 1))
    with q.open(io.BytesIO(result.data)) as doc:
        assert all(
            obj.get("/Type") not in (q.Name.Font, q.Name.Encoding)
            for obj in doc.objects
            if isinstance(obj, q.Dictionary)
        )


@pytest.mark.parametrize("n", [31, 40, 42])
@pytest.mark.parametrize(
    "bad",
    [
        TABLE.replace(b"/B", b"/X"),
        TABLE.replace(b"66", b"65"),
        TABLE.replace(b"66 /B /C 90 /Z", b"90 /Z 66 /B /C"),
        TABLE.replace(b"66", b"66.0"),
        TABLE.replace(b"66", b"45 0 R"),
        TABLE.replace(b"/B", b"46 0 R"),
        TABLE.replace(b"/Type /Encoding", b""),
        TABLE.replace(b"/Type", b"/Extra null /Type"),
        TABLE.replace(b"/Type", b"/BaseEncoding /WinAnsiEncoding /Type"),
        TABLE.replace(b"/Encoding", b"47 0 R"),
        TABLE.replace(b"[66 /B /C 90 /Z]", b"48 0 R"),
        TABLE.replace(b"66 /B /C 90 /Z", b"0 /X " * 257),
    ],
)
def test_both_declarations_need_the_same_ordered_direct_items(n, bad):
    o = pair()
    o.update({n: bad, 45: b"66", 46: b"/B", 47: b"/Encoding", 48: b"[66 /B /C 90 /Z]"})
    with pytest.raises(p.FlattenFailedError):
        snapshot(encode(o, True))


@pytest.mark.parametrize("codes", [b"90 /A 66 /B", b"66 /A /B 67 /B", b"255 /A /B", b"0 true"])
def test_equal_malformed_or_overlapping_ranges_do_not_qualify(codes):
    o = pair()
    o[31] = o[40] = o[42] = TABLE.replace(b"66 /B /C 90 /Z", codes)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "n,old,new",
    [
        (15, b"/F 30", b"/K 30"),
        (15, b"/F 30", b"/F 32"),
        (15, b"/E 42", b"/G 42"),
        (15, b"/E 42 0 R", b"/E 42 1 R"),
        (15, b"/E 42 0 R", b"/E " + TWIN),
        (15, b"/E 42 0 R", b"/E 42 0 R /X 31 0 R"),
        (6, b"/E 31 0 R", b"/E 31 0 R /F 42 0 R"),
        (6, b"/E 31 0 R", b"/E " + TABLE),
        (30, b"40 0 R", TWIN),
        (30, b"40 0 R", b"40 1 R"),
    ],
)
def test_resource_keys_kinds_references_and_font_identity(n, old, new):
    o = pair()
    # The second dictionary is byte-identical but cannot replace the font.
    o[32] = FONT.replace(b"40 0 R", b"/WinAnsiEncoding")
    if n == 15 and new == b"/F 32":
        o[30] = o[32]
    assert old in o[n]
    o[n] = o[n].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("extra", [b"/E 31 0 R", b"/E 40 0 R", b"/E 42 0 R", b"/F 30 0 R"])
@pytest.mark.parametrize("owner", ["page", "detached"])
def test_additional_reference_cannot_hide_behind_a_known_binding(extra, owner):
    o = pair()
    if owner == "page":
        o[3] = o[3].replace(b"/Resources << >>", b"/Resources << /Font << " + extra + b" >> >>")
    else:
        o[50] = b"<< /DR << /Encoding << " + extra + b" >> >> >>"
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("mode", [None, "strict", "compatible"])
def test_other_modes_still_refuse_the_pair(mode):
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    with pytest.raises(p.FlattenFailedError):
        p.EditSession(build(pair(), 1)).add(op).apply()


@pytest.mark.parametrize("change", ["name", "collapse", "split", "indirect", "font", "body"])
def test_reopen_checks_the_actual_encodings_and_font_after_renumbering(monkeypatch, change):
    original = QpdfDocument.write_flattened
    edited = []

    def changed(*args):
        written = original(*args)
        with q.open(io.BytesIO(written.data)) as doc:
            saved = doc.pages[1].Resources.XObject.PdfactsW0
            table = saved.Resources.Encoding.E
            font = saved.Resources.Font.F
            if change == "name":
                table.Differences[1] = q.Name.X
            elif change == "collapse":
                font.Encoding = table
            elif change == "split":
                font.Encoding = doc.make_indirect(q.Dictionary(table))
            elif change == "indirect":
                table.Differences[0] = doc.make_indirect(66)
            elif change == "font":
                font.BaseFont = q.Name.Courier
            else:
                saved.write(b" ")
            target = io.BytesIO()
            doc.save(target, compress_streams=False)
        edited.append(True)
        return replace(written, data=target.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    o = pair()
    if change == "split":
        o[30] = FONT.replace(b"40 0 R", b"42 0 R")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))
    assert edited


def shared():
    o = pair()
    # The form map reaches the saved table both directly and through a
    # separate removed font. Only the appearance decides what survives.
    o[1] = o[1].replace(
        b"/Fields [", b"/DR " + SAVED.replace(b"30 0 R", b"32 0 R") + b" /Fields [16 0 R 18 0 R "
    )
    o[32] = FONT.replace(b"40 0 R", b"42 0 R")
    o[33] = FONT
    for n, left, font in ((16, 35, 30), (18, 65, 33)):
        o[3] = o[3].replace(b"/Annots [", b"/Annots [%d 0 R " % n)
        o[n] = (
            b"<< /Subtype /Widget /F 4 /FT /Tx /T (child%d) " % n
            + b"/Rect [%d 5 %d 25] /AP << /N %d 0 R >> >>" % (left, left + 20, n + 1)
        )
        o[n + 1] = marker(resources=b"/Resources << /Font << /F %d 0 R >> >>" % font)
    return o


def test_each_verified_map_and_font_has_its_own_role():
    result = snapshot(encode(shared(), True))
    assert len(result.static_loss.normalized_markers) == 2
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        page, sibling = doc.pages
        a, b = [page.Resources.XObject[k].Resources.Font.F for k in ("/PdfactsW0", "/PdfactsW1")]
        c = sibling.Resources.XObject.PdfactsW0.Resources
        assert a.objgen != b.objgen == c.Font.F.objgen
        assert a.Encoding.objgen == b.Encoding.objgen != c.Encoding.E.objgen
        assert (
            sum(
                isinstance(x, q.Dictionary) and x.get("/Type") == q.Name.Encoding
                for x in doc.objects
            )
            == 2
        )


@pytest.mark.parametrize("bad", ["dormant", "font", "overload", "ambiguous", "missing", "page"])
def test_known_owners_do_not_cover_other_edges(bad):
    o = shared()
    if bad == "dormant":
        o[35] = FONT
    elif bad == "font":
        o[33] = FONT.replace(b"/Type1", b"/TrueType")
    elif bad == "overload":
        o[33] = FONT.replace(b"/Type1", b"/Type1 /Extra true")
    elif bad == "ambiguous":
        o[34] = FONT.replace(b"40 0 R", b"42 0 R")
        for n in (6, 15):
            o[n] = o[n].replace(b"/F 30", b"/Other 34 0 R /F 30")
    elif bad == "missing":
        o[6] = o[6].replace(b"/Encoding << /E 31 0 R >>", b"")
    else:
        o[3] = o[3].replace(b"/Resources << >>", b"/Resources << /Encoding << /K 42 0 R >> >>")
    with pytest.raises(p.FlattenFailedError):
        snapshot(encode(o, True))


def test_identity_path_does_not_need_exclusive_ownership():
    o = pair(font=False, drawing=False)
    o[3] = o[3].replace(b"/Resources << >>", b"/Resources " + LOCAL)
    result = snapshot(build(o, 1))
    with q.open(io.BytesIO(result.data)) as doc:
        a, b = doc.pages
        assert (
            a.Resources.Encoding.E.objgen
            == b.Resources.XObject.PdfactsW0.Resources.Encoding.E.objgen
        )


def test_equal_tables_consume_the_remaining_static_work_budget():
    o = pair()
    o[31] = o[40] = o[42] = TABLE.replace(b"66 /B /C 90 /Z", b"0 " + b"/A " * 256)
    o[50] = b"[" + (b"[" + b"1 " * 4096 + b"]") * 31 + b"[" + b"1 " * 2350 + b"]]"
    with pytest.raises(p.FlattenFailedError, match="excessive static object graph"):
        snapshot(build(o, 1))
    o[30] = FONT.replace(b"40 0 R", b"31 0 R")
    o[15] = o[15].replace(SAVED, LOCAL)
    assert snapshot(build(o, 1)).static_loss.blank_widgets == 1


def test_form_wide_map_cannot_supply_a_missing_local_binding():
    o = resources(absent=True)
    o[1] = o[1].replace(b"/DR << >>", b"/DR " + LOCAL)
    o[6] = o[6].replace(b"/Encoding << /E1 31 0 R >>", b"")
    with pytest.raises(p.FlattenFailedError, match="unsupported widget editing resources"):
        snapshot(build(o, 1))


def test_ordered_comparison_includes_unused_entries_and_range_boundaries():
    o = pair()
    for codes in (b"66 /B /C 90 /z", b"66 /B 67 /C 90 /Z"):
        o[42] = TABLE.replace(b"66 /B /C 90 /Z", codes)
        with pytest.raises(p.FlattenFailedError, match="different static encoding tables"):
            snapshot(build(o, 1))


def test_saved_owner_counts_must_also_match(monkeypatch):
    original = QpdfDocument.write_flattened
    plan = []

    def changed(*args):
        written = original(*args)
        uses = written.static.encoding_uses
        plan.append(len(uses))
        return replace(written, static=replace(written.static, encoding_uses=uses[:-1]))

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError, match="differ.*plan"):
        snapshot(build(pair(), 1))
    # Two distinct retained tables and their one shared font.
    assert plan == [3]
