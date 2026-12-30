"""Optional type lookups in synthetic form preflight and page graphs."""

import io
from collections import Counter

import pikepdf as q
import pytest

from pdfacts.backends import qpdf
from synthetic.builder import stream
from test_static_xref_reuse import source


def document(packed, entry, *, in_stream):
    record = stream(b"", entry) if in_stream else b"[<< " + entry + b" >>]"
    data = source(packed, extra={11: record, 12: b"/Sig", 13: b"/Widget"})
    return q.open(io.BytesIO(data), attempt_recovery=False)


@pytest.mark.parametrize("packed", [False, True])
def test_no_missing_type_fetches_in_write_scans(monkeypatch, packed):
    missing = Counter()
    found = Counter()

    def counted(read):
        def count(obj, key, *args):
            value = read(obj, key, *args)
            if key in ("/Type", "/FT", "/Subtype"):
                (missing if value is None else found)[key] += 1
            return value

        return count

    with document(packed, b"/Type null /Subtype null /FT null", in_stream=False) as pdf:
        monkeypatch.setattr(q.Object, "get", counted(q.Object.get))
        monkeypatch.setattr(q.Object, "__getitem__", counted(q.Object.__getitem__))
        qpdf._check_form_write(pdf)
        graph = qpdf._FlatGraph([], [])
        graph.add(pdf.get_object((11, 0)))
        graph.add(pdf.get_object((9, 0)))
        assert found.keys() == {"/Type", "/FT", "/Subtype"}
        assert not missing


@pytest.mark.parametrize("in_stream", [False, True])
@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize(
    "entry",
    [
        b"/Ty#70e /Sig",
        b"/Type (DocTimeStamp)",
        b"/FT (/Sig)",
        b"/ByteRange []",
        b"/Type 12 0 R",
        b"/FT 12 0 R",
        b"/Type null /FT /Sig",
    ],
)
def test_preflight_still_rejects_signatures(packed, entry, in_stream):
    with document(packed, entry, in_stream=in_stream) as pdf:
        with pytest.raises(qpdf.EngineFailure, match="cannot preserve a signature"):
            qpdf._check_form_write(pdf)


@pytest.mark.parametrize("in_stream", [False, True])
@pytest.mark.parametrize(
    "entry", [b"/Subty#70e /Widget", b"/Subtype 13 0 R", b"/FT /Tx", b"/OC << >>"]
)
def test_graph_still_rejects_interactive_resources(in_stream, entry):
    with document(False, entry, in_stream=in_stream) as pdf:
        with pytest.raises(qpdf.EngineFailure, match="widget, field or optional content"):
            qpdf._FlatGraph([], []).add(pdf.get_object((11, 0)))
