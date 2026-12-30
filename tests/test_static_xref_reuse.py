"""Cross-reference lifetimes on synthetic forms with and without object streams."""

import io
from collections import defaultdict

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends import qpdf
from synthetic.builder import build, build_with_object_stream
from test_flatten_static import BLUE, FIRST, form


def source(packed, *, generated=False, extra=None, invalid=False):
    objects = form(False)
    # Reserve 7 and 8 for the builder. The copy must renumber the saved art.
    objects[9], objects[10] = objects.pop(7), objects.pop(8)
    objects[5] = objects[5].replace(b"7 0 R", b"9 0 R")
    objects[6] = objects[6].replace(b"8 0 R", b"10 0 R")
    if generated:
        # Only the unused On key can have this spelling.
        objects[5] = (
            b"<< /FT /Btn /T (one) /F 4 /Subtype /Widget /Rect [10 10 30 30]"
            b" /AS /Off /AP << /N << /O#FCn 9 0 R >> >> >>"
        )
    if invalid:
        objects[1] = objects[1].replace(b"/Fields", b"/Unsupported 1 /Fields")
    objects.update(extra or {})
    if not packed:
        return build(objects, 1)
    members = [(n, objects.pop(n)) for n in (1, 5, 6)]
    return build_with_object_stream(objects, members, {1: 0, 5: 1, 6: 2}, 1, deflate=True)


def flatten(data, mode="static"):
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    return p.EditSession(data).add(op).apply()


@pytest.fixture
def lookups(monkeypatch):
    # Keep the actual handles as keys so a closed source cannot be confused
    # with a newly opened handle at the same address.
    tables = defaultdict(list)
    get = q.Pdf.get_xref_table

    def trace(pdf):
        table = get(pdf)
        tables[pdf].append(table)
        return table

    monkeypatch.setattr(q.Pdf, "get_xref_table", trace)
    return tables


def rows(table):
    return [
        (ref, e.type, e.offset, e.obj_stream_number, e.obj_stream_index) for ref, e in table.items()
    ]


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("generated", [False, True])
def test_one_table_per_private_static_view(monkeypatch, lookups, packed, generated):
    walk = qpdf._StaticStorage.walk
    walks = []

    def observe(storage, table, *args):
        before = rows(table)
        walk(storage, table, *args)
        assert before == rows(table)
        walks.append((storage.pdf, storage.raw, table))

    monkeypatch.setattr(qpdf._StaticStorage, "walk", observe)
    result = flatten(source(packed, generated=generated))
    assert result.warnings == ()
    assert result.generated_appearances == ((FIRST,) if generated else ())
    assert len(walks) == 2
    assert walks[0][0] is not walks[1][0]
    assert walks[0][2] is not walks[1][2]
    for pdf, raw, table in walks:
        assert len(lookups[pdf]) == 1
        assert lookups[pdf][0] is table is raw._table
        assert raw.view is pdf
    assert walks[0][1].compressed == ({1, 5, 6} if packed else set())
    assert walks[1][1].compressed == set()
    if generated:
        assert (5, 0) not in walks[0][1]._dicts
    else:
        with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
            art = list(copy.pages[0].Resources.XObject.values())
            assert {obj.read_bytes() for obj in art} == {BLUE, b"q Q"}
            assert all(obj.objgen not in {(9, 0), (10, 0)} for obj in art)


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("mode", [None, "strict", "compatible", "static"])
def test_compressed_members_still_come_from_each_unwalked_view(monkeypatch, lookups, packed, mode):
    compressed = qpdf.QpdfDocument._compressed
    members = {}

    def record(doc):
        result = compressed(doc)
        members[doc._unwalked] = result
        return result

    monkeypatch.setattr(qpdf.QpdfDocument, "_compressed", record)
    assert flatten(source(packed), mode).warnings == ()
    original, saved = members.values()
    assert original == ({1, 5, 6} if packed else set())
    # Only the static writer forces conventional output for a packed input.
    assert bool(saved) == (packed and mode != "static")
    # Preparation, object identity, and the independent compressed member set.
    assert all(len(lookups[pdf]) == 3 for pdf in members)
    other = [len(tables) for pdf, tables in lookups.items() if pdf not in members]
    assert other == ([1, 1] if mode == "static" else [1])


@pytest.mark.parametrize("static", [False, True])
def test_raw_lookup_keeps_pending_warning_order(lookups, static):
    duplicate = b"<< /Probe 1 /Probe 2 >>"
    data = source(False, extra={11: duplicate, 12: duplicate})
    with q.open(io.BytesIO(data), attempt_recovery=False, inherit_page_attributes=False) as pdf:
        pdf.get_object(12, 0)
        if static:
            raw = qpdf._StaticStorage(pdf, data, frozenset(), None, {}, pdf.get_xref_table()).raw
        else:
            raw = qpdf._RawObjects(pdf, data, frozenset())
            assert not lookups[pdf]
        assert raw.dict_at((1, 0))[b"/Pages"] == (2, 0)
        pdf.get_object(11, 0)
        warnings = pdf.get_warnings()
        assert len(warnings) == 2
        for number, warning in zip((12, 11), warnings, strict=True):
            assert f"object {number} 0," in warning and "duplicated key /Probe" in warning
        assert not pdf.get_warnings()
        assert len(lookups[pdf]) == 1


def test_conventional_rows_checked_before_form_and_raw_declarations():
    # Seven live objects plus 4089 extras. Free positions do not count as rows.
    extra = dict.fromkeys(range(11, 4100), b"0")
    assert flatten(source(False, extra=extra)).warnings == ()
    extra[4100] = b"<< /Bad 1 /Bad 2 >>"
    with pytest.raises(p.FlattenFailedError, match="more than 4096 xref entries"):
        flatten(source(False, extra=extra, invalid=True))


def test_packed_size_includes_free_positions_and_precedes_form_syntax():
    assert flatten(source(True, extra={4095: b"0"})).warnings == ()
    with pytest.raises(p.FlattenFailedError, match="unverified static copy declarations"):
        flatten(source(True, extra={4096: b"0"}, invalid=True))
    with pytest.raises(p.FlattenFailedError, match="unsupported static form declarations"):
        flatten(source(True, extra={4095: b"0"}, invalid=True))
