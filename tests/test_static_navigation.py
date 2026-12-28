"""Synthetic static copies with inert navigation. Never follow any action."""

import io
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import build
from test_flatten_static import FIRST, form
from test_flatten_static_blank import snapshot


def navigation():
    """Two top-level bookmarks, a child, two pages and one external link."""
    o = form()
    o[1] = o[1].replace(b"/Pages", b"/Names 21 0 R /Outlines 24 0 R /Pages")
    o[2] = o[2].replace(b"3 0 R]", b"3 0 R 16 0 R]").replace(b"/Count 1", b"/Count 2")
    o[3] = o[3].replace(b"5 0 R 6", b"5 0 R 18 0 R 6")
    o.update(
        {
            16: b"<< /Type /Page /Parent 2 0 R /Rotate 90 /Resources << >> >>",
            18: b"<< /Type /Annot /Subtype /Link /P 3 0 R /Rect [80 10 95 25]"
            b" /Border [0 0 0] /A 19 0 R >>",
            19: b"<< /S /URI /URI (https://example.invalid/sentinel) /IsMap false >>",
            21: b"<< /Dests 22 0 R >>",
            22: b"<< /Names [(first) [3 0 R /Fit] (last) [16 0 R /XYZ 12 null 1]] >>",
            24: b"<< /Type /Outlines /First 25 0 R /Last 27 0 R /Count 3 >>",
            25: b"<< /Parent 24 0 R /Title (A) /First 26 0 R /Last 26 0 R"
            b" /Count 1 /Next 27 0 R /A 28 0 R >>",
            26: b"<< /Title (B) /Parent 25 0 R /Dest [3 0 R /FitH 20] >>",
            27: b"<< /Title (C) /Parent 24 0 R /Prev 25 0 R /A 29 0 R >>",
            28: b"<< /Type /Action /S /GoTo /D (last) >>",
            29: b"<< /S /GoTo /D [3 0 R /Fit] >>",
        }
    )
    return o


def test_local_views_and_external_link_survive_widget_removal():
    data = build(navigation(), 1)
    result = snapshot(data)
    assert result == snapshot(data) and data == build(navigation(), 1)
    assert "sentinel" not in repr(result)
    assert result.static_loss.retained_links == 1
    assert result.static_loss.retained_bookmarks == 3
    assert [(a.widget.annotation_index, a.event) for a in result.removed_actions] == [
        (0, "K"),
        (0, "F"),
        (2, "F"),
    ]
    assert result.removed_actions[0].widget == FIRST
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        front, back = (pg.obj for pg in doc.pages)
        assert "/AcroForm" not in doc.Root and len(front.Annots) == 1
        link = front.Annots[0]
        assert link.P.objgen == front.objgen and link.Subtype == q.Name.Link
        assert bytes(link.A.URI) == b"https://example.invalid/sentinel"
        outlines = doc.Root.Outlines
        a, c = outlines.First, outlines.Last
        assert a.Next.objgen == c.objgen and c.Prev.objgen == a.objgen
        assert a.First.Parent.objgen == a.objgen and str(a.First.Title) == "B"
        assert a.First.Dest[0].objgen == c.A.D[0].objgen == front.objgen
        names = doc.Root.Names.Dests.Names
        assert bytes(a.A.D) == bytes(names[2]) == b"last"
        assert names[3][0].objgen == back.objgen and list(names[3])[1:] == [q.Name.XYZ, 12, None, 1]
        assert not doc.get_warnings()


@pytest.mark.parametrize(
    "num,old,new",
    [
        (22, b"(last)", b"(first)"),
        (22, b"(last)", b"(aaa)"),
        (22, b"16 0 R", b"2 0 R"),
        (22, b"/XYZ 12 null 1", b"/XYZ 12 null -1"),
        (22, b"/XYZ 12 null 1", b"/XYZ 12 88 0 R 1"),
        (21, b"/Dests", b"/JavaScript"),
        (24, b"/Last 27", b"/Last 25"),
        (25, b"/Next 27", b"/Next 25"),
        (25, b"/Count 1", b"/Count 0"),
        (26, b"/Parent 25", b"/Parent 24"),
        (27, b"/Prev 25", b"/Prev 26"),
        (28, b"(last)", b"(missing)"),
        (28, b"/GoTo", b"/GoToR"),
        (28, b"/GoTo", b"/GoTo /Next 10 0 R"),
        (29, b"/Fit", b"/Fit null"),
        (19, b"https:", b"file:"),
        (19, b"/IsMap false", b"/Next 10 0 R"),
        (18, b"/P 3", b"/P 16"),
        (18, b"/A 19", b"/AA << /U 10 0 R >> /A 19"),
        (18, b"/A 19", b"/A 29"),
        (3, b"18 0 R", b"18 0 R 18 0 R"),
        (1, b"/Names", b"/Other 19 0 R /Names"),
    ],
)
def test_ambiguous_navigation_is_not_a_snapshot(num, old, new):
    o = navigation()
    assert old in o[num]
    o[num] = o[num].replace(old, new)
    with pytest.raises((p.FlattenFailedError, p.DamagedFileError)):
        snapshot(build(o, 1))


@pytest.mark.parametrize("change", ["page", "uri", "title"])
def test_reopen_checks_the_actual_navigation(monkeypatch, change):
    write = QpdfDocument.write_flattened

    def changed(*args):
        written = write(*args)
        with q.open(io.BytesIO(written.data)) as doc:
            if change == "page":
                doc.Root.Names.Dests.Names[3][0] = doc.pages[0].obj
            if change == "uri":
                doc.pages[0].obj.Annots[0].A.URI = q.String("https://example.invalid/elsewhere")
            if change == "title":
                doc.Root.Outlines.Last.Title = q.String("Changed")
            out = io.BytesIO()
            doc.save(out, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none)
            return replace(written, data=out.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", changed)
    with pytest.raises(p.FlattenFailedError, match="differ from plan"):
        snapshot(build(navigation(), 1))


def old_subtree():
    o = navigation()
    o[32] = b"<< /Parent 24 0 R /Title (Old) /A 33 0 R /Count 1 /First 34 0 R /Last 34 0 R >>"
    o[33] = b"<< /S /GoTo /D (first) >>"
    o[34] = b"<< /Parent 32 0 R /Title (Old child) /A 35 0 R >>"
    o[35] = b"<< /S /GoTo /D (last) >>"
    return o


def test_separate_old_subtree_is_not_a_live_bookmark():
    result = snapshot(build(old_subtree(), 1))
    loss = result.static_loss
    assert (loss.retained_bookmarks, loss.discarded_bookmarks) == (3, 2)
    with q.open(io.BytesIO(result.data)) as doc:
        titles = {
            bytes(o.Title) for o in doc.objects if isinstance(o, q.Dictionary) and "/Title" in o
        }
        assert titles == {b"A", b"B", b"C"}
    for key in ("retained_bookmarks", "retained_links", "discarded_bookmarks"):
        with pytest.raises(ValueError):
            replace(loss, **{key: -1})
        with pytest.raises(TypeError):
            replace(loss, **{key: True})


@pytest.mark.parametrize("ref", [32, 33, 34, 35])
def test_unaccounted_reference_to_old_subtree(ref):
    o = old_subtree()
    o[1] = o[1].replace(b"/Pages", b"/Other %d 0 R /Pages" % ref)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def linked_form():
    from synthetic.builder import stream
    from test_flatten_page_group import grouped
    from test_flatten_tagged import MARKED

    o = grouped()
    o[13] = o[13].replace(b"/P 3", b"/A 50 0 R /P 3")
    o[50] = b"<< /S /GoTo /D [4 0 R /Fit] >>"
    o[14] = o[14].replace(b"/Border", b"/Dest [3 0 R /Fit] /Border")
    o[40] = stream(
        b"/Tx BMC\nEMC", b"/Type /XObject /Subtype /Form /BBox [0 0 20 20] /Resources << >>"
    )
    o[4] = o[4].replace(b"/Contents 6", b"/Contents 53")
    o[53] = o[6]
    o[6] = stream(MARKED + b" /Figure << /MCID 2 >> BDC EMC")
    o[31] = b"[null 22 0 R 51 0 R]"
    o[51] = (
        b"<< /S /Figure /Pg 3 0 R /K 2 /Alt (Chart) /ActualText (Plot)"
        b" /A << /O /Layout /BBox [0 0 15 15] /Placement /Block >> >>"
    )
    o[22] = o[22].replace(b"/K 1", b"/K 1 /A [52 0 R << /O /Table /Summary (A table) >>]")
    o[52] = b"<< /O /Table /Scope /Column /RowSpan 2 >>"
    return o


def test_detached_figure_keeps_its_page_slot_outside_the_reading_order():
    result = snapshot(build(linked_form(), 1))
    assert result.static_loss.unlinked_widgets == 0
    assert result.static_loss.retained_links == 2
    with q.open(io.BytesIO(result.data)) as doc:
        tree = doc.Root.StructTreeRoot
        row = tree.ParentTree.Nums[1]
        assert row[2].Alt == q.String("Chart") and row[2].K == 2 and "/P" not in row[2]
        assert row[2].Pg.objgen == doc.pages[0].obj.objgen
        assert [x.S for x in tree.K.K] == [
            q.Name.P,
            q.Name.Form,
            q.Name.Intro,
            q.Name.Link,
            q.Name.Form,
        ]
        assert tree.K.K[4].K.MCID == 3
        assert row[3].objgen == tree.K.K[4].objgen
        assert doc.pages[0].Resources.XObject.PdfactsW1.read_bytes() == b"/Tx BMC\nEMC"
        assert not doc.get_warnings()


@pytest.mark.parametrize(
    "ref,old,new",
    [
        (10, b"/FT", b"/V (filled) /FT"),
        (10, b"/FT", b"/DV (filled) /FT"),
        (40, b"/Tx", b"/XX"),
        (40, b"BMC", b" BT"),
        (51, b"/K 2", b"/K 1"),
        (51, b"/Pg 3", b"/Pg 4"),
        (51, b"/Alt", b"/P 21 0 R /Alt"),
        (51, b"/Alt", b"/AA << >> /Alt"),
        (20, b"/Intro", b"/Figure /Span /Intro"),
        (6, b"/Figure", b"/Header"),
        (52, b"/Scope", b"/JS (never) /Scope"),
        (1, b"/Pages", b"/Extra 51 0 R /Pages"),
        (1, b"/Pages", b"/Extra 11 0 R /Pages"),
    ],
)
def test_no_implicit_repair_of_marked_artwork(ref, old, new):
    o = linked_form()
    assert old in o[ref]
    o[ref] = o[ref].replace(old, new)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_inert_link_retains_its_rectangle_without_inventing_a_target():
    o = navigation()
    o[18] = o[18].replace(b"/A 19 0 R", b"")
    del o[19]
    result = snapshot(build(o, 1))
    with q.open(io.BytesIO(result.data)) as doc:
        link = doc.pages[0].obj.Annots[0]
        assert list(link.Rect) == [80, 10, 95, 25] and "/A" not in link and "/Dest" not in link
        assert result.static_loss.retained_links == 1
    o[18] = o[18].replace(b"/Rect", b"/A null /Rect")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize("saved", [False, True])
@pytest.mark.parametrize("change", ["index", "owner", "event"])
def test_verify_every_link_binding_before_and_after_removal(monkeypatch, saved, change):
    read = QpdfDocument.active_content

    def changed(self):
        facts = read(self)
        triggers = list(facts.triggers)
        for i, t in enumerate(triggers):
            if t.event == b"A" and t.annotation is not None and (t.annotation == 0) == saved:
                triggers[i] = replace(
                    t,
                    **{
                        "index": {"annotation": 9},
                        "owner": {"owner": (999, 0)},
                        "event": {"event": b"U"},
                    }[change],
                )
        return replace(facts, triggers=tuple(triggers))

    monkeypatch.setattr(QpdfDocument, "active_content", changed)
    with pytest.raises(p.FlattenFailedError, match="unverified static copy actions"):
        snapshot(build(navigation(), 1))


@pytest.mark.parametrize("mode", [b"/N", b"/I", b"/O", b"/P", b"/T"])
def test_button_highlight_never_selects_pressed_art(mode):
    o = form(False)
    o[6] = (
        b"<< /T (off) /FT /Btn /F 4 /Subtype /Widget /Rect [50 10 70 30] /H "
        + mode
        + b" /AS /Off /AP << /N << /Off 8 0 R /On 7 0 R >> /D << /Off 7 0 R /On 8 0 R >> >> >>"
    )
    with q.open(io.BytesIO(snapshot(build(o, 1)).data)) as doc:
        assert doc.pages[0].Resources.XObject.PdfactsW1.read_bytes() == b"q Q"
    o[6] = o[6].replace(b"/H " + mode, b"/H /Other")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_a_catalog_view_does_not_authorize_an_unrelated_action_key():
    o = navigation()
    o[1] = o[1].replace(b"/Pages", b"/OpenAction 30 0 R /A << /O /Layout >> /Pages")
    o[30] = b"<< /S /GoTo /D [3 0 R /Fit] >>"
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def web_input(address, *, extra=b""):
    o = navigation()
    uri = b"<" + address.hex().encode("ascii") + b">"
    o[19] = o[19].replace(b"(https://example.invalid/sentinel)", uri + b" " + extra)
    return build(o, 1)


@pytest.mark.parametrize(
    "address",
    [
        "https://café.invalid/path?query=%C3%A9#section",
        "http://MÜNCHEN.invalid",
        "https://são-1.école.invalid?x=3",
        "https://tést.invalid#q",
        "https://" + "é" * 63 + ".invalid",
        "http://á.invalid/" + "p" * (4096 - len("http://á.invalid/".encode())),
    ],
)
def test_static_latin_domain_keeps_the_exact_string(address):
    raw = address.encode()
    data = web_input(raw)
    answer = snapshot(data)
    assert answer == snapshot(data)
    assert address not in repr(answer) and answer.static_loss.retained_links == 1
    with q.open(io.BytesIO(answer.data), attempt_recovery=False) as doc:
        assert bytes(doc.pages[0].obj.Annots[0].A.URI) == raw
        assert not doc.get_warnings()


@pytest.mark.parametrize(
    "suffix",
    [
        "cafe\u0301.invalid",
        "cаfé.invalid",  # Cyrillic a
        "a😀.invalid",
        "café。invalid",
        "café..invalid",
        "-café.invalid",
        "café-.invalid",
        "á.invalid.",
        "user@é.invalid",
        "é.invalid:80",
        "á%2e.invalid",
        "á.invalid\\other.invalid",
        "é.invalid/ü",
        "é.invalid?x=é",
        "é.invalid# á",
        "example.invalid?é.invalid",
        "é" * 64 + ".invalid",
        "á.invalid/" + "a" * (4097 - len("https://á.invalid/".encode())),
        b"e\xc0\xaf.invalid",
        b"\xe9.invalid",
        b"\xc3\xa9.invalid/\0",
    ],
)
def test_non_ascii_links_require_a_plain_latin_host(suffix):
    raw = suffix if isinstance(suffix, bytes) else suffix.encode()
    with pytest.raises(p.FlattenFailedError, match="unverified static navigation"):
        snapshot(web_input(b"https://" + raw))


@pytest.mark.parametrize("mode", [None, "strict", "compatible"])
def test_other_modes_keep_their_navigation_rules(mode):
    op = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    with pytest.raises(p.FlattenFailedError):
        p.EditSession(web_input("https://café.invalid".encode())).add(op).apply()


@pytest.mark.parametrize("extra", [b"/Next 10 0 R", b"/Other true"])
def test_utf8_domain_does_not_authorize_other_actions(extra):
    with pytest.raises(p.FlattenFailedError):
        snapshot(web_input("http://über.invalid".encode(), extra=extra))


def test_changed_latin_domain_on_reopen_is_rejected(monkeypatch):
    write = QpdfDocument.write_flattened
    raw = "https://café.invalid/".encode()
    changed = "https://cafè.invalid/".encode()
    calls = []

    def substitute(*args):
        written = write(*args)
        with q.open(io.BytesIO(written.data), attempt_recovery=False) as doc:
            link = doc.pages[0].obj.Annots[0]
            assert bytes(link.A.URI) == raw
            link.A.URI = q.String(changed)
            out = io.BytesIO()
            doc.save(out, compress_streams=False, stream_decode_level=q.StreamDecodeLevel.none)
            calls.append(True)
            return replace(written, data=out.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", substitute)
    with pytest.raises(p.FlattenFailedError, match="differ from plan"):
        snapshot(web_input(raw))
    assert calls == [True]


def article():
    """A two-page article cycle. Page two has no widget."""
    o = form(False)
    o[1] = o[1].replace(b"/Pages", b"/Threads 30 0 R /SpiderInfo 34 0 R /Pages")
    o[2] = o[2].replace(b"3 0 R]", b"3 0 R 16 0 R]").replace(b"/Count 1", b"/Count 2")
    o[3] = o[3].replace(b"/Annots", b"/B [32 0 R] /ID (front) /Annots")
    o[16] = b"<< /Type /Page /Parent 2 0 R /Resources << >> /B [33 0 R] /ID (other) >>"
    o[30] = b"[31 0 R]"
    o[31] = b"<< /F 32 0 R /I << /Title (Section) >> >>"
    o[32] = b"<< /T 31 0 R /N 33 0 R /V 33 0 R /P 3 0 R /R [5 5 80 40] >>"
    o[33] = b"<< /N 32 0 R /V 32 0 R /P 16 0 R /R [5 5 90 40] >>"
    o[34] = b"<< /V 1 /C [] >>"
    o[35] = b"<< /Title (Document) >>"
    return o


def article_pdf(objects):
    return build(objects, 1).replace(b"trailer\n<<", b"trailer\n<< /Info 35 0 R")


def test_retained_article_on_widget_and_nonwidget_pages():
    data = article_pdf(article())
    result = snapshot(data)
    assert result.static_loss.discarded_empty_extensions == 0
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as doc:
        first = doc.Root.Threads[0].F
        assert first.objgen != (32, 0)
        assert first.objgen == first.N.N.objgen == doc.pages[0].obj.B[0].objgen
        assert first.N.objgen == first.V.objgen == doc.pages[1].obj.B[0].objgen
        assert first.N.P.objgen == doc.pages[1].obj.objgen
        assert bytes(doc.docinfo.Title) == b"Document"
        assert not doc.get_warnings()


@pytest.mark.parametrize(
    "old,new",
    [
        (b"(Section)", b"(Changed)"),
        (b"(Document)", b"(Replaced)"),
        (b"5 5 90 40", b"5 5 70 40"),
        (b"(other)", b"(front)"),
        (b"/V 1 ", b"/V 2 "),
    ],
)
def test_reopen_checks_retained_entries_without_private_declarations(monkeypatch, old, new):
    write = QpdfDocument.write_flattened

    def change(*args):
        result = write(*args)
        assert result.data.count(old) == 1 and len(old) == len(new)
        return replace(result, data=result.data.replace(old, new))

    monkeypatch.setattr(QpdfDocument, "write_flattened", change)
    with pytest.raises(p.FlattenFailedError, match="differ from plan"):
        snapshot(article_pdf(article()))


def test_retained_graph_uses_existing_depth_limit():
    o = article()
    o[1] = o[1].replace(b"/Pages", b"/Other 40 0 R /Pages")
    # Each dictionary is shallow. Only the complete graph exceeds the bound.
    for n in range(40, 74):
        o[n] = b"<< /Child %d 0 R >>" % (n + 1)
    o[74] = b"<< >>"
    data = article_pdf(o)
    with pytest.raises(p.FlattenFailedError, match="excessive flattened page resources"):
        snapshot(data)
    for operation in (
        p.FlattenForms(),
        p.FlattenForms(mode="strict"),
        p.FlattenForms(mode="compatible"),
    ):
        assert p.EditSession(data).add(operation).apply().static_loss is None


@pytest.mark.parametrize("address", [b"private", b"file:///private", b"https://private-\xff"])
def test_failed_address_policy_locates_link_without_disclosing_target(address):
    with pytest.raises(p.FlattenFailedError) as caught:
        snapshot(web_input(address))
    assert (
        caught.value.detail
        == "unverified static navigation (link address at input page 0, annotation 1)"
    )
    assert "private" not in repr(caught.value).lower()


def test_action_shape_failure_precedes_link_address_check():
    with pytest.raises(p.FlattenFailedError) as caught:
        snapshot(web_input(b"private", extra=b"/Next 10 0 R"))
    assert caught.value.detail == "unverified static navigation"


def test_changed_copy_address_reports_the_shifted_slot(monkeypatch):
    write = QpdfDocument.write_flattened

    def change(*args):
        written = write(*args)
        with q.open(io.BytesIO(written.data)) as doc:
            doc.pages[0].obj.Annots[0].A.URI = q.String("private")
            out = io.BytesIO()
            doc.save(out, compress_streams=False)
        return replace(written, data=out.getvalue())

    monkeypatch.setattr(QpdfDocument, "write_flattened", change)
    with pytest.raises(p.FlattenFailedError) as caught:
        snapshot(build(navigation(), 1))
    assert (
        caught.value.detail
        == "unverified static navigation (link address at copy page 0, annotation 0)"
    )
