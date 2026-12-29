"""One private attachment on synthetic forms. Only compare stored bytes."""

import io
import zlib
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build, stream
from test_flatten_static import form
from test_flatten_static_blank import snapshot
from test_gate_static_review import gate, review
from test_static_navigation import navigation
from test_static_passive_indexes import packed, refused

STORED = zlib.compress(b"synthetic opaque bytes")
META = (
    b"/Subtype /application#2Foctet-stream /Filter /FlateDecode /DL 22 "
    b"/Params << /Size 22 /CreationDate (D:20260101) /ModDate (D:20260102) "
    b"/CheckSum <000102030405060708090a0b0c0d0e0f> >>"
)


def attached(*, destinations=True):
    o = navigation() if destinations else form(False)
    if not destinations:
        o[1] = o[1].replace(b"/Pages", b"/Names 21 0 R /Pages")
    o[21] = b"<< /EmbeddedFiles 40 0 R" + (b" /Dests 22 0 R" if destinations else b"") + b" >>"
    o[40] = b"<< /Names [(index-sentinel) 41 0 R] >>"
    o[41] = b"<< /Type /Filespec /F (file-sentinel) /UF (file-sentinel) /EF << /F 42 0 R >> >>"
    o[42] = stream(STORED, META)
    return o


@pytest.mark.parametrize("layout", ["only", "destinations", "packed"])
def test_one_private_file_survives(layout):
    o = attached(destinations=layout != "only")
    data = packed(o) if layout == "packed" else build(o, 1)
    result = snapshot(data)
    assert result.static_loss.retained_embedded_files == 1
    assert "sentinel" not in repr(result)
    assert result.static_loss.retained_bookmarks == (0 if layout == "only" else 3)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        assert "/AcroForm" not in doc.Root
        key, spec = doc.Root.Names.EmbeddedFiles.Names
        assert bytes(key) == b"index-sentinel"
        assert bytes(spec.F) == bytes(spec.UF) == b"file-sentinel"
        body = spec.EF.F
        assert body.read_raw_bytes() == STORED
        assert body.Length == len(STORED) and body.DL == body.Params.Size == 22
        assert bytes(body.Params.CheckSum) == bytes(range(16))
        assert not doc.get_warnings()
    record = gate.run_mode(data, "static")
    assert record["verifications"] == []
    assert record["loss"]["retained_embedded_files"] == 1
    assert record.pop("_data") == result.data
    assert "sentinel" not in repr(record)


def test_create_discloses_attachment_without_names(tmp_path, capsys):
    source, target = tmp_path / "source", tmp_path / "target"
    source.write_bytes(build(attached(destinations=False), 1))
    assert review.main(["--create", str(source), str(target)]) == 0
    out = capsys.readouterr().out
    assert "retained_embedded_files 1" in out and "attachments" in out
    assert "sentinel" not in out
    assert out.count("outside 0") == 8


@pytest.mark.parametrize("role", [21, 40, 41, 42])
@pytest.mark.parametrize("compressed", [False, True])
def test_unlisted_current_owner_refuses(role, compressed):
    o = attached()
    o[49] = b"<< /Extra [<< /Alias %d 0 R >>] >>" % role
    with pytest.raises(p.FlattenFailedError):
        snapshot(packed(o) if compressed else build(o, 1))


@pytest.mark.parametrize(
    ("owner", "old", "new"),
    [
        (1, b"/Pages", b"/AF [41 0 R] /Pages"),
        (21, b"/Dests", b"/AP 40 0 R /Dests"),
        (21, b"/EmbeddedFiles", b"/EmbeddedFiles 40 0 R /Embedded#46iles"),
        (21, b"40 0 R", b"40 1 R"),
        (40, b"41 0 R", b"41 0 R (more) 41 0 R"),
        (40, b"41 0 R", b"41 1 R"),
        (40, b"(index-sentinel)", b"43 0 R"),
        (41, b"/Type /Filespec", b"/Type /Action"),
        (41, b"/F (file-sentinel)", b"/F 43 0 R"),
        (41, b"/UF (file-sentinel)", b"/UF (other)"),
        (41, b"/EF", b"/FS /URL /EF"),
        (41, b"/EF", b"/RF null /EF"),
        (41, b"/EF", b"/A 19 0 R /EF"),
        (41, b"/EF", b"/EF null /E#46"),
        (41, b"/EF << /F 42 0 R >>", b"/EF 44 0 R"),
        (41, b"/F 42 0 R", b"/F 42 0 R /UF 42 0 R"),
        (41, b"/F 42 0 R", b"/F 42 1 R"),
        (42, b"/Subtype", b"/Type /XObject /Subtype"),
        (42, b"/DL 22", b"/DL 22 /DecodeParms null"),
        (42, b"/Size 22", b"/Size 23"),
        (42, b"/Size 22", b"/Size 45 0 R"),
        (42, b"/FlateDecode", b"/Crypt"),
        (42, b"/FlateDecode", b"[/FlateDecode]"),
        (42, b"/CreationDate", b"/CreationDate null /CreationDate"),
        (42, b"/ModDate (D:20260102)", b"/ModDate 43 0 R"),
        (42, b"/CheckSum", b"/Unknown"),
        (42, b"00010203", b"00"),
        (42, b"endstream", b"\nendstream"),
        (42, b"endstream", b"endstream skip"),
    ],
)
def test_unproved_file_bindings_refuse(owner, old, new):
    o = attached()
    assert old in o[owner]
    o[owner] = o[owner].replace(old, new)
    if b"43 0 R" in new:
        o[43] = b"(file-sentinel)"
    if b"44 0 R" in new:
        o[44] = b"<< /F 42 0 R >>"
    if b"45 0 R" in new:
        o[45] = b"22"
    refused(o)


@pytest.mark.parametrize("extra", [b"/Type /Filespec", b"/Type /EmbeddedFile", b"/EF << >>"])
def test_other_file_declarations_refuse(extra):
    o = attached()
    o[49] = b"<< " + extra + b" >>"
    refused(o)


@pytest.mark.parametrize("mode", [None, "strict", "compatible"])
def test_ordinary_file_handling_stays_separate(mode):
    data = build(attached(destinations=False), 1)
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    answer = p.EditSession(data).add(op).apply()
    assert answer.static_loss is None
    with q.open(io.BytesIO(answer.data)) as doc:
        assert doc.Root.Names.EmbeddedFiles.Names[1].EF.F.read_raw_bytes() == STORED


@pytest.mark.parametrize("wrong", ["missing", "extra", "index", "specification", "stream"])
@pytest.mark.parametrize("saved", [True, False])
def test_active_walk_must_match_each_read(monkeypatch, wrong, saved):
    read = QpdfDocument.active_content

    def change(self):
        found = read(self)
        if (b"/AcroForm" not in self._data) != saved:
            return found
        (file,) = found.embedded_files
        if wrong == "missing":
            return replace(found, embedded_files=(), embedded_streams=())
        if wrong == "extra":
            return replace(found, embedded_files=(file, file))
        if wrong == "index":
            return replace(found, embedded_files=(replace(file, streams=1),))
        if wrong == "specification":
            return replace(found, embedded_files=(replace(file, specification=(60, 0)),))
        return replace(found, embedded_streams=(((60, 0),),))

    monkeypatch.setattr(QpdfDocument, "active_content", change)
    with pytest.raises(p.FlattenFailedError, match="embedded file inventory"):
        snapshot(build(attached(), 1))


@pytest.mark.parametrize("what", ["key", "filename", "metadata", "body"])
def test_actual_copy_must_preserve_bytes(monkeypatch, what):
    save = QpdfDocument.write_flattened

    def tamper(*args):
        result = save(*args)
        if what == "body":
            assert result.data.count(STORED) == 1
            changed = result.data.replace(STORED, STORED[:-1] + bytes([STORED[-1] ^ 1]))
        else:
            with q.open(io.BytesIO(result.data)) as doc:
                pairs = doc.Root.Names.EmbeddedFiles.Names
                if what == "key":
                    pairs[0] = q.String("other")
                elif what == "filename":
                    pairs[1].F = pairs[1].UF = q.String("other")
                else:
                    pairs[1].EF.F.Params.ModDate = q.String("D:20260103")
                output = io.BytesIO()
                doc.save(
                    output, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none
                )
                changed = output.getvalue()
        return replace(result, data=changed)

    monkeypatch.setattr(QpdfDocument, "write_flattened", tamper)
    with pytest.raises(p.FlattenFailedError, match="differ from plan"):
        snapshot(build(attached(), 1))


def test_gate_recomputes_embedded_count(monkeypatch):
    data = build(attached(), 1)
    result = snapshot(data)
    for count, error in ((False, TypeError), (-1, ValueError), (2, ValueError)):
        with pytest.raises(error):
            replace(result.static_loss, retained_embedded_files=count)
    wrong = replace(result.static_loss, retained_embedded_files=0)
    monkeypatch.setattr(p.EditSession, "apply", lambda self: replace(result, static_loss=wrong))
    record = gate.run_mode(data, "static")
    assert len(record["verifications"]) == 1
    assert "retained_embedded_files" in record["verifications"][0]


def test_packed_file_specification_and_typed_stream():
    from synthetic.builder import build_with_object_stream

    o = attached(destinations=False)
    for widget, old in ((5, 7), (6, 8)):
        o[widget] = o[widget].replace(b"/N %d " % old, b"/N %d " % (old + 10))
        o[old + 10] = o.pop(old)
    o[42] = stream(STORED, b"/Type /EmbeddedFile " + META)
    members = [(i, o.pop(i)) for i in (1, 21, 40, 41)]
    data = build_with_object_stream(
        o, members, {n: i for i, (n, _) in enumerate(members)}, 1, deflate=True
    )
    result = snapshot(data)
    assert result.static_loss.retained_embedded_files == 1
    with q.open(io.BytesIO(result.data)) as doc:
        payload = doc.Root.Names.EmbeddedFiles.Names[1].EF.F
        assert payload.Type == q.Name.EmbeddedFile
        assert payload.read_raw_bytes() == STORED


def test_indirect_file_length_refused():
    o = attached()
    o[42] = o[42].replace(b"/Length %d" % len(STORED), b"/Length 49 0 R")
    o[49] = str(len(STORED)).encode()
    refused(o)


def test_attachment_uses_the_shared_storage_budget(monkeypatch):
    from pdfacts.backends.qpdf import _StaticStorage

    walk = _StaticStorage.walk

    def restrict(self, *args):
        walk(self, *args)
        self.remaining = len(STORED) - 1

    monkeypatch.setattr(_StaticStorage, "walk", restrict)
    with pytest.raises(p.FlattenFailedError, match="excessive embedded file storage"):
        snapshot(build(attached(), 1))


def test_gate_rejects_an_unreachable_second_owner():
    o = attached()
    good = build(o, 1)
    o[49] = b"<< /Other 42 0 R >>"
    bad = build(o, 1)
    inventory = gate.action_inventory(good)["embedded"]
    assert inventory == gate.action_inventory(bad)["embedded"]
    for first, second in [(bad, good), (good, bad)]:
        with pytest.raises(gate.VerificationError, match="embedded file storage"):
            gate.embedded_count(first, inventory, second, inventory)


def test_rendering_controls_do_not_carry_the_attachment():
    data = build(attached(), 1)
    record = gate.run_mode(data, "static")
    assert record["verifications"] == []
    for source in (data, record["_data"]):
        control = gate.inert_control(source, record if source is data else {"actions": []})
        assert STORED not in control and b"file-sentinel" not in control
        with q.open(io.BytesIO(control)) as doc:
            assert "/Names" not in doc.Root
            assert not any(isinstance(o, q.Dictionary) and "/EF" in o for o in doc.objects)
