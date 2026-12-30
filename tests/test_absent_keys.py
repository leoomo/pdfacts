"""Dictionary and stream lookups with missing and present keys (#315).

Synthetic PDFs built byte by byte. Each lookup must give the written
value and cause the same warnings at the same time as pikepdf's get().
"""

from __future__ import annotations

import pikepdf
import pytest

import pdfacts
from pdfacts.backends import qpdf
from synthetic.builder import build, stream

# Key, PDF syntax and the value expected from the construction.
ENTRIES = [
    ("/Int", b"0", 0),
    ("/Bool", b"false", False),
    ("/Name", b"/X", ("name", b"/X")),
    ("/Str", b"(s)", ("string", b"s")),
    ("/Arr", b"[1 2]", ("array", (1, 2))),
    ("/Dict", b"<< /X 1 >>", ("dictionary", (0, 0), 1)),
    ("/Null", b"null", None),
    ("/RefNull", b"4 0 R", None),
    ("/RefMissing", b"99 0 R", None),
    ("/RefBroken", b"5 0 R", None),
    ("/RefStream", b"6 0 R", ("stream", (6, 0), b"a")),
    ("/RefInt", b"7 0 R", 2),
    ("/RefDamaged", b"9 0 R", None),
    ("/RefDuplicate", b"10 0 R", ("dictionary", (10, 0), 2)),
]


def lookup_file() -> bytes:
    """The dictionary and stream have the same entries. Objects 5 and 9
    have stray closing tokens. Object 10 keeps the last value of /X."""
    written = b" ".join(key.encode() + b" " + value for key, value, _ in ENTRIES)
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /D 3 0 R /S 8 0 R >>",
            2: b"<< /Type /Pages /Kids [] /Count 0 >>",
            3: b"<< " + written + b" >>",
            4: b"null",
            5: b"]",
            6: stream(b"a"),
            7: b"2",
            8: stream(b"b", written),
            9: b">>",
            10: b"<< /X 1 /X 2 >>",
        },
        1,
    )


def comparable(value: object) -> object:
    if isinstance(value, pikepdf.Stream):
        return ("stream", value.objgen, value.read_bytes())
    if isinstance(value, pikepdf.Dictionary):
        return ("dictionary", value.objgen, value["/X"])
    if isinstance(value, pikepdf.Array):
        return ("array", tuple(value))
    if isinstance(value, pikepdf.Name):
        return ("name", bytes(value))
    if isinstance(value, pikepdf.String):
        return ("string", bytes(value))
    return value


def lookups(receiver: str, keys: list[str], look):
    # QPDF puts the source's repr in each warning. _Input keeps it stable.
    with qpdf._Input(lookup_file()) as source, pikepdf.open(source) as pdf:
        target = pdf.Root[receiver]
        assert not pdf.get_warnings()
        found = []
        for key in keys:
            value = look(target, key)
            said = pdf.get_warnings()
            found.append((comparable(value), said))
        return found


@pytest.mark.parametrize("receiver", ["/D", "/S"], ids=["dictionary", "stream"])
@pytest.mark.parametrize("order", [1, -1], ids=["written", "reversed"])
def test_a_key_is_looked_up_as_get_gives_it(receiver, order):
    written = {key: value for key, _, value in ENTRIES} | {"/Absent": None}
    keys = list(written)[::order]
    # QPDF warns on first resolution only, including for a non-null result.
    warnings = {"/RefBroken": 5, "/RefDamaged": 9, "/RefDuplicate": 10}
    keys += list(warnings)
    looked = lookups(receiver, keys, qpdf._looked_up)
    assert looked == lookups(receiver, keys, pikepdf.Object.get)
    for key, (value, said) in zip(keys, looked, strict=True):
        assert type(value) is type(written[key]) and value == written[key]
        number = warnings.pop(key, None)
        if number is not None:
            (warning,) = said
            assert f"(object {number} 0," in warning
        else:
            assert not said


def test_annotation_warnings_follow_lookup_order_once():
    """The reader asks for /Contents before /C, even though /C is written
    first and points to the earlier object. Both references are damaged."""
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 10 10]"
                b" /Resources << >> /Annots [4 0 R] >>"
            ),
            4: b"<< /Subtype /Text /Rect [1 2 3 4] /C 5 0 R /Contents 6 0 R >>",
            5: b"]",
            6: b">>",
        },
        1,
    )
    lost = pdfacts.Unknown(
        pdfacts.UnknownReason.UNREADABLE, "QPDF warns that it mis-read an object of the file"
    )
    with pdfacts.open(data) as document:
        assert document.warnings == ()
        for _ in range(2):
            assert pdfacts.annotations(document, 0) == lost
            first, second = document.warnings
            assert "(object 6 0," in first
            assert "(object 5 0," in second


def test_readers_avoid_get_on_frequently_absent_keys(monkeypatch):
    """Count expensive misses on the marked objects without a timing threshold."""
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [4 0 R] >> >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 10 10]"
                b" /Resources << >> /Annots [5 0 R] >>"
            ),
            4: b"<< /Probe true /FT /Tx /T (t) >>",
            5: b"<< /Probe true /Subtype /Text /Rect [1 2 3 4] >>",
            6: stream(b"", b"/Probe true"),
        },
        1,
    )
    get = pikepdf.Object.get
    misses = []

    def counted(obj, key, *args, **kwargs):
        if isinstance(obj, pikepdf.Dictionary | pikepdf.Stream) and "/Probe" in obj:
            if key not in obj:
                misses.append(key)
        return get(obj, key, *args, **kwargs)

    with pdfacts.open(data) as document:
        monkeypatch.setattr(pikepdf.Object, "get", counted)
        assert pdfacts.inspect(document).objects.streams == 1
        assert not {"/S", "/Type", "/EF", "/A", "/AA"}.intersection(misses)

        misses.clear()
        assert len(pdfacts.fields(document)) == 1
        assert not {"/TU", "/Ff", "/V", "/DV", "/Opt"}.intersection(misses)
        assert not {"/Kids", "/Parent", "/Subtype"}.intersection(misses)

        misses.clear()
        (annotation,) = pdfacts.annotations(document, 0)
        assert annotation.annotation_flags == 0
        assert not {"/F", "/Contents", "/C", "/AP"}.intersection(misses)


def test_sparse_widget_and_stream_probes_do_not_fetch_absent_values(monkeypatch):
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [4 0 R] >> >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 10 10]"
                b" /Resources << >> /Annots [4 0 R] >>"
            ),
            4: b"<< /Subtype /Widget /FT /Tx /T (t) /Rect [1 2 3 4] /AP 5 0 R >>",
            5: b"<< /N 6 0 R >>",
            6: stream(b"q Q", b"/Subtype /Form /BBox [0 0 2 2]"),
        },
        1,
    )
    get = pikepdf.Object.get
    misses = []

    def counted(obj, key, *args, **kwargs):
        if key not in obj:
            misses.append(key)
        return get(obj, key, *args, **kwargs)

    with qpdf._Input(data) as source, pikepdf.open(source) as pdf:
        widget = pdf.get_object((4, 0))
        art = pdf.get_object((6, 0))
        kept = qpdf._Kept()
        monkeypatch.setattr(pikepdf.Object, "get", counted)
        assert not qpdf._encryption_dictionary(widget)
        entry = qpdf._widget_entry(widget, qpdf._annotation_entry(0, widget), kept)
        assert entry.chain[0].subtype_widget and not entry.chain[0].kids
        assert entry.parent_kids is None and entry.states is None
        contents, colour, appearance, page = qpdf._quiet_annotation(widget, False, kept)
        assert contents is colour is page is None
        assert appearance.object_number == 6 and appearance.matrix is None
        assert qpdf._ap_kind_step(pdf, ((5, 0), ("/R",))) == ("absent", None)
        assert qpdf._stream_under_bound(art, 3, qpdf._Filters()) == (b"q Q", None, None)
        assert not pdf.get_warnings()
        assert not misses


@pytest.mark.parametrize("filter_value", [b"/Standard", b"4 0 R"])
def test_resolved_handler_name_is_still_checked(filter_value):
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [] /Count 0 >>",
            3: b"<< /Filt#65r " + filter_value + b" /V 4 >>",
            4: b"/Standard",
        },
        1,
    )
    with qpdf._Input(data) as source, pikepdf.open(source) as pdf:
        assert qpdf._encryption_dictionary(pdf.get_object((3, 0)))
        assert qpdf._lost_encryption(pdf)
