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
