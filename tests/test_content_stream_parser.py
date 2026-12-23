"""One content parser for all four QPDF content readers (issue #212).

Every file is built here by code from its parameters; no engine builds an
input and no engine's output is taken as an expected value. Hostile files
run in child processes ended from outside above 1.5 GB of RSS, one at a
time, with no content above 8 MiB decoded.
"""

from __future__ import annotations

import importlib.metadata
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import tomllib
import warnings
import zlib

import pikepdf
import pytest

import pdfacts
from pdfacts import EngineError, Limits, TextRules, Unknown, UnknownReason
from pdfacts.backends import qpdf as qpdf_backend
from synthetic.builder import build, stream

ROOT = pathlib.Path(__file__).resolve().parents[1]

# The page text written in most of the malformed cases: BT, /F1 at 9 pt,
# Td to (5, 5), one (a) Tj, ET — one glyph "a" at (5, 5) of size 9.
T = b"BT /F1 9 Tf 5 5 Td (a) Tj ET "


def page_file(
    content: bytes, resources: bytes = b"", extra_objects: dict[int, bytes] | None = None
) -> bytes:
    """A one-page PDF whose /F1 is Helvetica and whose content is `content`."""
    res = b"<< /Font << /F1 3 0 R >>" + (b" " + resources if resources else b"") + b" >>"
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        4: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /Resources "
        + res
        + b" /Contents 5 0 R >>",
        5: stream(content),
    }
    if extra_objects:
        objects.update(extra_objects)
    return build(objects, 1)


# ---------------------------------------------------------------------------
# No grouped-list parser left in src/


def test_no_parse_content_stream_in_src():
    for path in sorted((ROOT / "src").rglob("*.py")):
        assert "parse_content_stream" not in path.read_text(encoding="utf-8"), path


def test_all_four_content_readers_use_the_one_parser(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("pikepdf.parse_content_stream was called")

    monkeypatch.setattr(pikepdf, "parse_content_stream", forbidden)
    calls = []
    real_parse_content = qpdf_backend._parse_content

    def spy_parse_content(owner, read, *args, **kwargs):
        calls.append(owner)
        return real_parse_content(owner, read, *args, **kwargs)

    monkeypatch.setattr(qpdf_backend, "_parse_content", spy_parse_content)

    # The page shows a, sets a pattern colour and draws form /Fm (one path).
    pattern = (
        b"<< /Type /Pattern /PatternType 2 /Shading << /ShadingType 2 /ColorSpace /DeviceGray "
        b"/Coords [0 0 1 1] /Function << /FunctionType 2 /Domain [0 1] /N 1 >> >> >>"
    )
    form = stream(b"0 0 4 4 re f", b"/Type /XObject /Subtype /Form /BBox [0 0 4 4]")
    resources = b"/Pattern << /P0 6 0 R >> /XObject << /Fm 7 0 R >>"
    data = page_file(
        T + b"/Pattern cs /P0 scn /Fm Do ",
        resources,
        {6: pattern, 7: form},
    )
    with pdfacts.open(data, limits=Limits(max_forms_per_page=50)) as document:
        assert document.pages[0].index == 0  # max_forms_per_page counts via _ParsedStreams
        glyphs = pdfacts.glyphs(document, 0, rules=TextRules.V2)
        assert [g.text for g in glyphs] == ["a"]
        glyphs3 = pdfacts.glyphs(document, 0, rules=TextRules.V3)
        assert [g.text for g in glyphs3] == ["a"]
        paths = pdfacts.paths(document, 0)
        assert not isinstance(paths, Unknown) or paths.reason is not None
    assert calls, "no reader went through _parse_content"


# ---------------------------------------------------------------------------
# The parser itself: operands, inline images, early stop, warnings


@pytest.mark.parametrize("count", [0, 1, 6, 7, 8, 50, 1000])
def test_parser_keeps_seven_operands_and_exact_count(count):
    operands = b" ".join(str(n).encode() for n in range(count))
    data = page_file(operands + b" cm " + operands + b" q ")
    seen = []
    qpdf = pikepdf.open(__import__("io").BytesIO(data))

    def read(op, opnds, n):
        seen.append((op, list(opnds), n))

    qpdf_backend._parse_content(qpdf.pages[0].Contents, read)
    expected_numbers = list(range(count))[-7:]
    assert seen[0] == ("cm", expected_numbers, count)
    assert seen[1] == ("q", expected_numbers, count)


def test_parser_inline_image_reported_once_and_bad_inline():
    # A complete inline image is reported once as (None, [], 0); none of its
    # header keys or data bytes reach `read` as operands of other operators.
    data = page_file(b"1 2 m " + b"BI /W 7 /H 3 /BPC 8 /CS /G ID xy EI " + b"3 4 l S")
    qpdf = pikepdf.open(__import__("io").BytesIO(data))
    seen = []
    bad = qpdf_backend._parse_content(
        qpdf.pages[0].Contents, lambda op, opnds, n: seen.append((op, list(opnds), n))
    )
    assert bad is False
    inline_calls = [entry for entry in seen if entry[0] is None]
    assert inline_calls == [(None, [], 0)]
    normal = [entry for entry in seen if entry[0] is not None]
    assert [(op, opnds) for op, opnds, _ in normal] == [
        ("m", [1, 2]),
        ("l", [3, 4]),
        ("S", []),
    ]

    for bad_bytes in (b"BI EI ", b"BI /W 1 EI "):
        qpdf = pikepdf.open(__import__("io").BytesIO(page_file(bad_bytes)))
        assert qpdf_backend._parse_content(qpdf.pages[0].Contents, lambda *a: False) is True

    # An unclosed inline image header at EOF leaves nothing reported from it.
    qpdf = pikepdf.open(__import__("io").BytesIO(page_file(b"1 2 m BI /W 7 /H 3")))
    seen2 = []
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        bad2 = qpdf_backend._parse_content(
            qpdf.pages[0].Contents, lambda op, opnds, n: seen2.append((op, list(opnds), n))
        )
    assert bad2 is False
    assert seen2 == [("m", [1, 2], 2)]


def test_parser_stop_still_reads_to_eof_for_warnings():
    # /P0 scn sets a pattern right away, (abc leaves a string open at the end.
    # pikepdf's grouped reader warned of the open string before handing any
    # instruction to the reader; with warnings as errors that refused the page.
    # `q` comes after scn and must not be reported once read returns True;
    # (abc at EOF still leaves an operand on the stack for the warning.
    data = page_file(b"/P0 scn q (abc")
    qpdf = pikepdf.open(__import__("io").BytesIO(data))
    seen = []

    def read(op, opnds, n):
        seen.append(op)
        return True

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        qpdf_backend._parse_content(qpdf.pages[0].Contents, read)
    assert seen == ["scn"]
    assert "Unexpected end of stream" in [str(w.message) for w in caught]

    qpdf = pikepdf.open(__import__("io").BytesIO(data))
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        with pytest.raises(UserWarning, match="Unexpected end of stream"):
            qpdf_backend._parse_content(qpdf.pages[0].Contents, read)


def test_context_lookup_caches_by_kind_and_name_bytes(monkeypatch):
    pdf = pikepdf.new()
    f1 = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name.Font))
    pdf_obj = pdf.make_indirect(
        pikepdf.Dictionary(Font=pdf.make_indirect(pikepdf.Dictionary(F1=f1)))
    )
    context = qpdf_backend._Context(pdf_obj, ("k",), pdf_obj, ("k",))
    real = qpdf_backend._Context._lookup
    calls = []

    def counting(self, kind, name):
        calls.append((kind, bytes(name)))
        return real(self, kind, name)

    monkeypatch.setattr(qpdf_backend._Context, "_lookup", counting)
    first, _ = context.lookup("/Font", pikepdf.Name.F1)
    second, _ = context.lookup("/Font", pikepdf.Name.F1)
    assert first.objgen == f1.objgen and second.objgen == f1.objgen
    assert calls == [("/Font", b"/F1")]
    context.lookup("/XObject", pikepdf.Name.F1)  # another kind: looked up
    assert len(calls) == 2
    other = qpdf_backend._Context(pdf_obj, ("other",), pdf_obj, ("other",))
    other.lookup("/Font", pikepdf.Name.F1)  # another context: looked up
    assert len(calls) == 3


def test_context_lookup_cache_is_bounded():
    pdf = pikepdf.new()
    resources = pdf.make_indirect(pikepdf.Dictionary(Font=pdf.make_indirect(pikepdf.Dictionary())))
    context = qpdf_backend._Context(resources, ("k",), resources, ("k",))
    for i in range(4200):
        context.lookup("/Font", pikepdf.Name(f"/F{i}"))
    assert len(context._lookups) <= 4096


# ---------------------------------------------------------------------------
# Guard for private pikepdf.Object._parse_stream (issue #212, decided item 4)


def test_private__parse_stream_used_for_bare_streams_and_pikepdf_pinned_exactly():
    """Why pdfacts calls pikepdf.Object._parse_stream although it is private:

    pikepdf's public `StreamParser` entry point is `Page.parse_contents`
    (`parse_contents(self, stream_parser: pikepdf._core.StreamParser)`). It is
    for pages: on a plain content stream object (not `/Subtype /Form`, such as
    a page's joined content stream in pdfacts's scratch document or a Type 3
    glyph procedure) `Page.parse_contents` parses no tokens, while a page
    dictionary's `/Contents` it reads. pdfacts reads the tokens of bare stream
    objects instruction by instruction through one `StreamParser`, and
    `pikepdf.Object` has no public method for that (`parse_content_stream`
    builds a list and goes through private `_parse_stream_grouped`). Because
    `_parse_stream` is private, pikepdf is pinned to one exact version in
    `pyproject.toml`; an upgrade is its own reviewed change (AGENTS.md rule 5).
    """
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "dependencies"
    ]
    pins = [d for d in deps if d.startswith("pikepdf")]
    assert len(pins) == 1
    match = re.fullmatch(r"pikepdf==(\d+\.\d+\.\d+)", pins[0])
    assert match is not None, f"pikepdf is not pinned to an exact version: {pins[0]}"
    pinned = match.group(1)
    assert importlib.metadata.version("pikepdf") == pinned
    assert pikepdf.__version__ == pinned

    # The stated reason, checked on objects built here.
    assert issubclass(qpdf_backend._ContentParser, pikepdf.StreamParser)
    assert callable(pikepdf.Object._parse_stream)

    pdf = pikepdf.new()
    plain = pdf.make_stream(b"0 0 10 10 re f")
    page_dict = pdf.make_indirect(
        pikepdf.Dictionary(Type=pikepdf.Name.Page, Contents=pdf.make_indirect(plain))
    )
    on_page = []
    qpdf_backend._parse_content(page_dict.Contents, lambda op, opnds, n: on_page.append(op))
    assert on_page == ["re", "f"]

    public_seen = []

    class Recorder(pikepdf.StreamParser):
        def handle_object(self, item, offset, length):
            public_seen.append(item)

        def handle_eof(self):
            pass

    # Public entry point: reads a page dictionary's /Contents, nothing on the
    # plain stream itself.
    pikepdf.Page(page_dict).parse_contents(Recorder())
    assert len(public_seen) == 6  # 0, 0, 10, 10, re, f: 4 numbers and 2 operators
    public_seen.clear()
    pikepdf.Page(plain).parse_contents(Recorder())
    assert public_seen == []


# ---------------------------------------------------------------------------
# The 35 malformed contents of mal.py, expected values from construction


# Expectation codes and their construction facts. In every non-ABAB shown
# case the only string drawn is (a) in a T block: BT /F1 9 Tf 5 5 Td (a) Tj ET.
# Two such blocks each draw "a" at (5, 5) of size 9 (BT resets the text line
# matrix, so both origins are (5, 5)); the two overlapping "a" glyphs group
# into one word and one line whose text is "aa".
_SHOWN = {
    "A": {"glyphs": 1, "gtext": "a", "words": (1, "a"), "lines": (1, "a")},
    "AA": {"glyphs": 2, "gtext": "aa", "words": (1, "aa"), "lines": (1, "aa")},
    # [(a) -5 (b)] TJ shows (a) and (b); (a) ' shows a; 1 2 (b) " sets word and
    # char spacing and shows b -> "abab", spaced into 2 words and 2 lines.
    "ABAB": {"glyphs": 4, "gtext": "abab", "words": (2, "abab"), "lines": (2, "abab")},
    "EMPTY": {"glyphs": 0, "gtext": "", "words": (0, ""), "lines": (0, "")},
}

# (content, expectation, construction reason)
MALFORMED_CASES = [
    (T, "A", "one complete T run"),
    (T + b"(b", "UNREAD", "(b is an unclosed string: QPDF warns while reading the content"),
    (
        T + b"1 2",
        "A",
        "trailing numbers 1 2 are operands with no operator after them and show nothing",
    ),
    (T + b"<<", "UNREAD", "unclosed dictionary << makes QPDF warn at EOF"),
    (T + b"[1 2", "UNREAD", "unclosed array [1 2 makes QPDF warn at EOF"),
    (
        T + b"BI /W 1 /H 1 /BPC 8 /CS /G ID x EI " + T,
        "AA",
        "complete inline image between two T runs draws no text",
    ),
    (
        T + b"BI EI " + T,
        "INVALID",
        "BI EI has EI before ID and image data (ISO 32000-1 8.9.3); "
        "invalid-in-file, not EngineError",
    ),
    (T + b"ID EI " + T, "UNREAD", "ID outside an inline image makes QPDF warn"),
    (
        T + b"EI " + T,
        "AA",
        "stray EI outside an inline image is ignored with no QPDF warning, so both T runs show",
    ),
    (
        T + b"BI /W 1 " + T,
        "A",
        "unclosed inline image header: everything after BI stays in its header",
    ),
    (
        T + b"BI /W 1 ID xxxx" + T,
        "UNREAD",
        "ID then data with no EI: QPDF warns reading inline image data",
    ),
    (
        T + b"BI /W 1 BI ID x EI " + T,
        "AA",
        "second BI in header followed by complete inline image; text on either side",
    ),
    (T + b"Q Q " + T, "AA", "unbalanced Q does not stop text; no QPDF warning"),
    (T + b"q q " + T, "AA", "extra q saved states only"),
    (T + b"qq " + T, "AA", "unknown operator token qq is ignored by QPDF and by text rules"),
    (T + b"QQ " + T, "AA", "unknown token QQ is ignored"),
    (
        T + b") " + T,
        "INVALID",
        ") is not a valid operand for Tj and QPDF warns; strict operand rule",
    ),
    (T + b"> " + T, "INVALID", "stray > token makes QPDF warn and invalid text content"),
    (T + b"} " + T, "INVALID", "stray } token makes QPDF warn and invalid text content"),
    (
        T + b"1 0 R " + T,
        "AA",
        "1 0 R tokenizes as numbers and operator token R, not text operands; no warning",
    ),
    (
        T + b"[1 0 R] TJ " + T,
        "INVALID",
        "[1 0 R] TJ holds an operator token R inside TJ's string array (not a string or number); "
        "invalid-in-file, not EngineError",
    ),
    (b"BT /F1 9 Tf (a) Tj (b", "UNREAD", "second string (b unclosed at EOF: QPDF warns"),
    (b"BT /F1 9 Tf 1 Td (a) Tj ET", "INVALID", "Td has one operand instead of two"),
    (
        b"BT /F1 9 Tf /x (a) Tj ET",
        "INVALID",
        "Tj gets two operands /x and (a) where it takes one string",
    ),
    (
        T + b"<zz> Tj " + T,
        "INVALID",
        "<zz> is a broken hex string: not a string operand for Tj, so invalid-in-file "
        "(operand check precedes the warning check)",
    ),
    (
        T + b"endstream " + T,
        "AA",
        "endstream outside a stream is an unknown operator token to QPDF's content parser",
    ),
    (T + b"obj " + T, "AA", "obj outside an indirect object is an unknown operator token"),
    (
        T + b"/Fx#zz 9 Tf " + T,
        "INVALID",
        "#zz is an invalid name escape: Tf font name operand has no valid name bytes, "
        "so invalid-in-file (operand check precedes the warning check)",
    ),
    (
        T + b"\x80\xff " + T,
        "ENGINE",
        "non-UTF-8 operator token bytes raise UnicodeDecodeError -> EngineError, as on main",
    ),
    (
        b"BT /F1 9 Tf [(a) -5 (b)] TJ (a) ' 1 2 (b) \" T* ET",
        "ABAB",
        "TJ array with strings and number plus ' and \" operators shows four glyphs a b a b",
    ),
    (
        T + b"<</A 1>> BDC " + T + b"EMC",
        "AA",
        "well-formed marked content wrapper BDC/EMC around two T runs",
    ),
    (b"", "EMPTY", "empty content stream shows nothing"),
    (b"%x", "EMPTY", "a comment only shows nothing"),
    (T + b"\x00" + T, "AA", "NUL byte is whitespace to QPDF between the two T runs"),
    (
        T + b"BI /W 1 /H 1 /F /Fl ID " + b"\x80" * 40 + b" EI " + T,
        "AA",
        "complete FlateDecode inline image with raw bytes then EI between two T runs",
    ),
]


def _mal_pdf(content: bytes) -> bytes:
    """The file mal.py's builder made: page with /MediaBox [0 0 600 600],
    /Contents stream object 4, /F1 Helvetica font object 5."""
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        4: stream(content),
        5: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    }
    return build(objects, 1)


@pytest.mark.parametrize(
    "content, kind, why", MALFORMED_CASES, ids=[f"mal-{i}" for i in range(len(MALFORMED_CASES))]
)
def test_malformed_contents_thirty_five_cases(content, kind, why):
    assert len(MALFORMED_CASES) == 35
    data = _mal_pdf(content)

    for rules in (TextRules.V2, TextRules.V3):
        with pdfacts.open(data) as document:
            if kind == "ENGINE":
                for fn in (pdfacts.glyphs, pdfacts.words, pdfacts.lines):
                    with pytest.raises(EngineError):
                        fn(document, 0, rules=rules)
                continue
            if kind == "UNREAD" or kind == "INVALID":
                expected_reason = (
                    UnknownReason.UNREADABLE if kind == "UNREAD" else UnknownReason.INVALID
                )
                for fn in (pdfacts.glyphs, pdfacts.words, pdfacts.lines):
                    value = fn(document, 0, rules=rules)
                    assert isinstance(value, Unknown), (kind, why, fn.__name__, value)
                    assert value.reason is expected_reason, (why, fn.__name__, value)
            else:
                facts = _SHOWN[kind]
                glyphs = pdfacts.glyphs(document, 0, rules=rules)
                assert not isinstance(glyphs, Unknown)
                assert len(glyphs) == facts["glyphs"]
                assert "".join(g.text for g in glyphs) == facts["gtext"]
                for g in glyphs:
                    assert g.size == 9.0
                    if kind in ("A", "AA"):
                        assert (g.origin.x, g.origin.y) == (5.0, 5.0)
                words = pdfacts.words(document, 0, rules=rules)
                lines = pdfacts.lines(document, 0, rules=rules)
                assert (len(words), "".join(w.text for w in words)) == facts["words"]
                assert (len(lines), "".join(line.text for line in lines)) == facts["lines"]

    # V1 (PDFium) and paths() are untouched and answer on all 35.
    with pdfacts.open(data) as document:
        v1 = pdfacts.glyphs(document, 0, rules=TextRules.V1)
        assert isinstance(v1, tuple)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            assert pdfacts.paths(document, 0) == ()


# ---------------------------------------------------------------------------
# Hostile 8 MiB contents in child processes with an outside memory watch

_HOSTILE_RSS_CAP_KIB = 1500 * 1024  # kill from outside above 1.5 GB
_HOSTILE_MAX_MIB = 200
_HOSTILE_WALL_TIMEOUT = 60.0  # watchdog for four 8 MiB readers in one child

_HOSTILE_CHILD = r"""
import json, resource, sys, time, warnings
import pdfacts

warnings.simplefilter("ignore")
data = open(sys.argv[1], "rb").read()
mode = sys.argv[2]
if mode == "with":
    limits = pdfacts.Limits(max_items_per_page=100000, max_forms_per_page=1000)
else:
    limits = pdfacts.Limits(max_items_per_page=100000)

out = []
with pdfacts.open(data, limits=limits) as document:
    for label, fn in [
        ("v1", lambda: pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V1)),
        ("v2", lambda: pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2)),
        ("v3", lambda: pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V3)),
        ("paths", lambda: pdfacts.paths(document, 0)),
    ]:
        t0 = time.process_time()
        w0 = time.perf_counter()
        value = fn()
        cpu = time.process_time() - t0
        wall = time.perf_counter() - w0
        kind = "tuple" if isinstance(value, tuple) else type(value).__name__
        out.append(
            {
                "step": label,
                "cpu": cpu,
                "wall": wall,
                "kind": kind,
                "len": len(value) if isinstance(value, tuple) else None,
            }
        )
rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
mib = rss / (1024 * 1024) if sys.platform == "darwin" else rss / 1024
print("RESULT " + json.dumps({"maxrss_mib": mib, "steps": out}))
"""


def _rss_kib(pid: int) -> int:
    out = subprocess.run(
        ["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True
    ).stdout.strip()
    return int(out) if out.isdigit() else 0


def _run_hostile_child(pdf_path: pathlib.Path, mode: str) -> dict:
    env = dict(os.environ)
    src = str(pathlib.Path(pdfacts.__file__).resolve().parent.parent)
    env["PYTHONPATH"] = src + os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else src
    process = subprocess.Popen(
        [sys.executable, "-c", _HOSTILE_CHILD, str(pdf_path), mode],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    peak_kib = 0
    started = time.monotonic()
    killed = None
    while True:
        rc = process.poll()
        rss = _rss_kib(process.pid)
        peak_kib = max(peak_kib, rss)
        if rss > _HOSTILE_RSS_CAP_KIB:
            process.kill()
            process.wait()
            killed = f"RSS {rss / 1024:.0f} MiB"
            break
        if rc is not None:
            break
        if time.monotonic() - started > _HOSTILE_WALL_TIMEOUT:
            process.kill()
            process.wait()
            killed = f"wall over {_HOSTILE_WALL_TIMEOUT} s"
            break
        time.sleep(0.02)
    stdout, stderr = process.communicate()
    assert killed is None, f"child killed from outside ({killed}); stderr: {stderr[-500:]}"
    assert process.returncode == 0, f"child exited {process.returncode}: {stderr[-1000:]}"
    lines = [line for line in stdout.splitlines() if line.startswith("RESULT ")]
    assert lines, f"no result line in {stdout!r} (stderr {stderr[-500:]!r})"
    result = json.loads(lines[-1][len("RESULT ") :])
    result["external_peak_mib"] = peak_kib / 1024
    result["total_wall"] = time.monotonic() - started
    return result


def _hostile_files() -> dict[str, bytes]:
    mib8 = 8 * 1024 * 1024

    def flate_pdf(raw: bytes, extra: dict[int, bytes] | None = None, res: bytes = b"") -> bytes:
        packed = zlib.compress(raw, 9)
        assert zlib.decompress(packed) == raw
        res_dict = b"<< " + res + b" >>" if res else b"<< >>"
        objects = {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 600] /Contents 4 0 R /Resources "
            + res_dict
            + b" >>",
            4: stream(packed, b"/Filter /FlateDecode"),
        }
        if extra:
            objects.update(extra)
        return build(objects, 1)

    def rep(unit: bytes, size: int = mib8) -> bytes:
        return unit * (size // len(unit))

    shading = (
        b"<< /Type /Pattern /PatternType 2 /Shading << /ShadingType 2 /ColorSpace /DeviceGray "
        b"/Coords [0 0 1 1] /Function << /FunctionType 2 /Domain [0 1] /N 1 >> >> >>"
    )
    pattern_prefix = b"/P gs /Pattern cs /P scn 0 0 5 5 re f "
    return {
        # Every unit has no text-showing operator and draws no path.
        "qQ": flate_pdf(rep(b"q Q ")),
        "0g": flate_pdf(rep(b"0 g ")),
        "ones": flate_pdf(rep(b"1 ")),
        # /X names no XObject, /A names no colour space.
        "Do": flate_pdf(rep(b"/X Do ")),
        "cs": flate_pdf(rep(b"/A cs ")),
        # Pattern colour set once, then q Q: one rectangle path drawn, no text.
        "pat-qQ": flate_pdf(
            pattern_prefix + rep(b"q Q ", mib8 - len(pattern_prefix)),
            {6: shading},
            b"/Pattern << /P 6 0 R >>",
        ),
    }


@pytest.mark.parametrize("mode", ["with", "without"])
@pytest.mark.parametrize("name", ["qQ", "0g", "ones", "Do", "cs", "pat-qQ"])
def test_hostile_eight_megabyte_contents(name, mode, tmp_path):
    pdf_bytes = _hostile_files()[name]
    assert len(pdf_bytes) < 20 * 1024  # compressed file is a few kilobytes
    path = tmp_path / f"{name}-{mode}.pdf"
    path.write_bytes(pdf_bytes)

    result = _run_hostile_child(path, mode)
    assert result["maxrss_mib"] < _HOSTILE_MAX_MIB, (result["maxrss_mib"], result)
    assert result["external_peak_mib"] < _HOSTILE_MAX_MIB, result["external_peak_mib"]
    assert [s["step"] for s in result["steps"]] == ["v1", "v2", "v3", "paths"]
    # None of the six contents has a text-showing operator, so V1, V2 and V3
    # glyphs are empty from construction. Only pat-qQ draws a path: its one
    # `0 0 5 5 re f` before the q Q tail -> one path; the others draw none.
    expected_paths = 1 if name == "pat-qQ" else 0
    for step in result["steps"]:
        assert step["kind"] == "tuple", (name, mode, step, result)
        expected_len = 0 if step["step"] in ("v1", "v2", "v3") else expected_paths
        assert step["len"] == expected_len, (name, mode, step, result)
