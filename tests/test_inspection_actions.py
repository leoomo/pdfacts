"""Fields and flags of ResetForm and SubmitForm actions, and scripts under a
byte bound (issue #191).

Files come from the byte-level builder (or the synthetic byte-level
encryptor where encryption is the subject); every expected value comes from
the construction (AGENTS.md, rule 2). No script is executed or judged here.
"""

from __future__ import annotations

import dataclasses
import io
import json
import subprocess
import sys
import time
import zlib
from pathlib import Path

import pikepdf
import pytest

import pdfacts
from pdfacts import ObjectRef, Unknown, UnknownReason
from pdfacts.backends.qpdf import QpdfDocument
from pdfacts.core.strings import decode_text_string
from synthetic.builder import build, stream
from synthetic.encryption import encrypt

INVALID = UnknownReason.INVALID
UNREADABLE = UnknownReason.UNREADABLE
NOT_READ = UnknownReason.NOT_READ

FIELD_NOT_ARRAY = "/Fields is not an array"
FIELD_BAD_ENTRY = "/Fields holds an entry that is no string or reference"
FLAGS_NOT_INT = "the /Flags of the action is not an integer"

JS_ABSENT = "/JS of a JavaScript action is absent"
JS_NOT_STRING_OR_STREAM = "/JS of a JavaScript action is not a string or stream"
SCRIPT_WARN = "QPDF warns while the script's /JS is read"
SCRIPT_STREAM_UNREAD = "the Flate stream is damaged or truncated"


def hexstr(raw: bytes) -> bytes:
    return b"<" + raw.hex().encode("ascii") + b">"


def ref(number: int, generation: int = 0) -> ObjectRef:
    return ObjectRef(object_number=number, generation=generation)


def action_doc(
    entries: bytes,
    kind: bytes = b"/ResetForm",
    objects: dict[int, bytes] | None = None,
    as_stream: bool = False,
) -> bytes:
    if kind:
        head = b"<< /Type /Action /S " + kind + b" "
    else:
        head = b"<< /Type /Action "
    if as_stream:
        action = head + entries + b" /Length 0 >>\nstream\n\nendstream"
    else:
        action = head + entries + b" >>"
    whole = {
        1: b"<< /Type /Catalog /Pages 2 0 R /OpenAction 4 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> >>",
        4: action,
        10: b"(field one)",
        11: b"<< /T (target) >>",
        12: stream(b"stream target"),
        **(objects or {}),
    }
    return build(whole, 1)


def one_action(data: bytes, password: str | None = None):
    with pdfacts.open(data, password=password) as document:
        report = pdfacts.inspect(document)
    assert not isinstance(report.active_content, Unknown)
    actions = report.active_content.actions
    assert not isinstance(actions, Unknown)
    assert len(actions) == 1
    return actions[0]


# --- Action.fields and Action.flags --------------------------------------------


@pytest.mark.parametrize(
    "entries, kind",
    [
        (b"/JS (x) /Fields [(a) 10 0 R] /Flags 3", b"/JavaScript"),
        (b"/D [3 0 R /XYZ 0 0 1] /Fields [(a)] /Flags 1", b"/GoTo"),
        (b"/URI (https://example.invalid) /Flags 2", b"/URI"),
        (b"/Fields [(a)] /Flags 2", b""),
        (b"/S 5 /Fields [(a)] /Flags 2", b""),
    ],
    ids=["javascript", "goto", "uri", "no S", "S number"],
)
def test_fields_and_flags_none_for_kinds_other_than_reset_and_submit(entries, kind):
    (a,) = inspect_actions_list(action_doc(entries, kind=kind))
    assert a.fields is None
    assert a.flags is None


@pytest.mark.parametrize("kind", [b"/ResetForm", b"/SubmitForm"])
@pytest.mark.parametrize("as_stream", [False, True], ids=["dict", "stream"])
def test_fields_and_flags_absent(kind, as_stream):
    (a,) = inspect_actions_list(action_doc(b"", kind=kind, as_stream=as_stream))
    assert a.fields is None
    assert a.flags is None


def inspect_actions_list(data: bytes, password: str | None = None):
    with pdfacts.open(data, password=password) as document:
        report = pdfacts.inspect(document)
    assert not isinstance(report.active_content, Unknown)
    actions = report.active_content.actions
    assert not isinstance(actions, Unknown)
    return actions


@pytest.mark.parametrize("kind", [b"/ResetForm", b"/SubmitForm"])
@pytest.mark.parametrize(
    "fields_entry, flags_entry, expected_fields, expected_flags",
    [
        (b"/Fields []", b"/Flags 1", (), 1),
        (
            b"/Fields [(alpha) (\xfe\xff\x00b) (caf\xe9)]",
            b"/Flags 0",
            ("alpha", "b", "café"),
            0,
        ),
        (
            b"/Fields [10 0 R 11 0 R 12 0 R]",
            b"/Flags 1",
            (ref(10), ref(11), ref(12)),
            1,
        ),
        (b"/Fields [99 0 R]", None, Unknown(INVALID, FIELD_BAD_ENTRY), None),
        (
            b"/Fields [(direct) 10 0 R (5 0 R) 11 0 R]",
            b"/Flags 3",
            ("direct", ref(10), "5 0 R", ref(11)),
            3,
        ),
        (b"/Fields (one)", b"/Flags 3", Unknown(INVALID, FIELD_NOT_ARRAY), 3),
        (b"/Fields 4", None, Unknown(INVALID, FIELD_NOT_ARRAY), None),
        (
            b"/Fields [(ok) 7]",
            b"/Flags 5",
            Unknown(INVALID, FIELD_BAD_ENTRY),
            5,
        ),
        (b"/Fields [null]", None, Unknown(INVALID, FIELD_BAD_ENTRY), None),
        (b"/Fields [/Name]", b"/Flags 1", Unknown(INVALID, FIELD_BAD_ENTRY), 1),
        (b"/Fields [<< /A 1 >>]", None, Unknown(INVALID, FIELD_BAD_ENTRY), None),
        (b"/Fields [true]", None, Unknown(INVALID, FIELD_BAD_ENTRY), None),
        (b"/Fields [1.5]", None, Unknown(INVALID, FIELD_BAD_ENTRY), None),
        (b"/Fields [(ok)]", b"/Flags true", ("ok",), Unknown(INVALID, FLAGS_NOT_INT)),
        (b"/Fields [(ok)]", b"/Flags 1.5", ("ok",), Unknown(INVALID, FLAGS_NOT_INT)),
        (b"/Fields [(ok)]", b"/Flags (1)", ("ok",), Unknown(INVALID, FLAGS_NOT_INT)),
        (b"/Fields [(ok)]", b"/Flags /One", ("ok",), Unknown(INVALID, FLAGS_NOT_INT)),
        (b"/Fields [(ok)]", b"/Flags [1]", ("ok",), Unknown(INVALID, FLAGS_NOT_INT)),
        (
            b"/Fields 4",
            b"/Flags true",
            Unknown(INVALID, FIELD_NOT_ARRAY),
            Unknown(INVALID, FLAGS_NOT_INT),
        ),
        (b"/Fields [10 0 R]", b"/Flags null", (ref(10),), None),
        (b"/Fields null", b"/Flags 2", None, 2),
        (b"/Fields [(x)]", b"/Flags -1", ("x",), -1),
    ],
    ids=[
        "empty fields",
        "strings and flags 0",
        "references to string, dict, stream",
        "fields dangling ref reads null",
        "mixed with ref-like string",
        "fields string",
        "fields int",
        "fields entry int",
        "fields entry null",
        "fields entry name",
        "fields entry dict",
        "fields entry bool",
        "fields entry real",
        "flags bool",
        "flags real",
        "flags string",
        "flags name",
        "flags array",
        "both malformed",
        "flags null",
        "fields null",
        "negative flags",
    ],
)
def test_fields_and_flags_values(kind, fields_entry, flags_entry, expected_fields, expected_flags):
    entries = fields_entry + (b" " + flags_entry if flags_entry is not None else b"")
    data = action_doc(entries, kind=kind)
    (a,) = inspect_actions_list(data)
    assert a.fields == expected_fields
    assert a.flags == expected_flags
    if isinstance(expected_fields, tuple) and not isinstance(expected_flags, Unknown):
        assert a.fields == expected_fields and a.flags == expected_flags


def test_fields_and_flags_on_an_indirect_array_fields():
    """/Fields an indirect reference to an array: the array it resolves to."""
    data = action_doc(b"/Fields 15 0 R /Flags 1", objects={15: b"[(f1) 10 0 R]"})
    (a,) = inspect_actions_list(data)
    assert a.fields == ("f1", ref(10))
    assert a.flags == 1


def test_action_model_accepts_and_refuses_fields_and_flags():
    kind = pdfacts.Name(raw=b"ResetForm", text="ResetForm", encoding="utf-8")
    base = action_kwargs(kind)
    a = pdfacts.Action(**base, fields=("a", ref(3)), flags=1)
    assert a.fields == ("a", ref(3)) and a.flags == 1
    assert pdfacts.Action(**base).fields is None
    assert pdfacts.Action(**base).flags is None
    why = Unknown(INVALID, "why")
    assert pdfacts.Action(**base, fields=why, flags=why).fields is why
    for wrong_fields in ([1], (5,), 5, [("a",)]):
        with pytest.raises(TypeError):
            pdfacts.Action(**base, fields=wrong_fields)
    for wrong_flags in (True, 1.5, "1"):
        with pytest.raises(TypeError):
            pdfacts.Action(**base, flags=wrong_flags)


def action_kwargs(kind):
    return {"kind": kind, "ref": ref(4), "next": None}


# --- scripts(document, max_bytes) -------------------------------------------------


def js_openaction(action_body: bytes, objects: dict[int, bytes] | None = None) -> bytes:
    whole = {
        1: b"<< /Type /Catalog /Pages 2 0 R /OpenAction 4 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> >>",
        4: b"<< /S /JavaScript " + action_body + b" >>",
        **(objects or {}),
    }
    return build(whole, 1)


def one_script(data: bytes, max_bytes: int, password: str | None = None):
    with pdfacts.open(data, password=password) as document:
        found = pdfacts.scripts(document, max_bytes)
    assert not isinstance(found, Unknown) and len(found) == 1, found
    return found[0]


def test_script_direct_string_and_indirect_string():
    s = one_script(js_openaction(b"/JS (app.alert(1))"), 1000)
    assert isinstance(s, pdfacts.Script)
    assert s.action_index == 0
    assert s.ref is None
    assert s.script == "app.alert(1)"

    s2 = one_script(js_openaction(b"/JS 20 0 R", {20: hexstr(b"\xfe\xff\x00h\x00i")}), 1000)
    assert s2.ref == ref(20)
    assert s2.script == "hi"


def test_script_indices_and_only_javascript_actions():
    # Order from construction: catalog /OpenAction (10) at 0, catalog /AA /WC
    # (11, GoTo) at 1 with /Next 12 at 2 (depth first), then unreferenced
    # objects in object order: 13 (JavaScript) at 3, 14 (URI) at 4.
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /OpenAction 10 0 R /AA << /WC 11 0 R >> >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> >>",
            10: b"<< /S /JavaScript /JS 20 0 R >>",
            11: b"<< /S /GoTo /D [3 0 R /XYZ 0 0 1] /Next 12 0 R >>",
            12: b"<< /S /JavaScript /JS (second script direct) >>",
            13: b"<< /S /JavaScript /JS 21 0 R >>",
            14: b"<< /S /URI /URI (https://example.invalid) >>",
            20: stream(zlib.compress(b"first stream script"), b"/Filter /FlateDecode"),
            21: stream(b"third stream script"),
        },
        1,
    )
    with pdfacts.open(data) as document:
        report = pdfacts.inspect(document)
        found = pdfacts.scripts(document, 1000)
    assert not isinstance(found, Unknown)
    assert not isinstance(report.active_content, Unknown)
    actions = report.active_content.actions
    assert not isinstance(actions, Unknown)
    js_indices = [i for i, a in enumerate(actions) if getattr(a.kind, "raw", None) == b"JavaScript"]
    assert js_indices == [0, 2, 3]
    assert [s.action_index for s in found] == [0, 2, 3]
    assert [s.ref for s in found] == [ref(20), None, ref(21)]
    assert [s.script for s in found] == [
        "first stream script",
        "second script direct",
        "third stream script",
    ]


def test_script_on_a_stream_written_action():
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /OpenAction 4 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> >>",
            4: stream(b"", b"/S /JavaScript /JS (in stream action dict)"),
        },
        1,
    )
    s = one_script(data, 1000)
    assert s.ref is None
    assert s.script == "in stream action dict"


@pytest.mark.parametrize("source", ["string", "unfiltered-stream", "flate-stream"])
def test_script_exactly_max_bytes_and_one_more(source):
    text_bytes = b"abcde"
    if source == "string":
        data = js_openaction(b"/JS (abcde)")
    elif source == "unfiltered-stream":
        data = js_openaction(b"/JS 20 0 R", {20: stream(text_bytes)})
    else:
        data = js_openaction(
            b"/JS 20 0 R", {20: stream(zlib.compress(text_bytes), b"/Filter /FlateDecode")}
        )
    assert one_script(data, 5).script == "abcde"
    over = one_script(data, 4)
    assert isinstance(over.script, Unknown)
    assert over.script.reason is NOT_READ
    assert "4" in over.script.detail
    # A Flate stream whose compressed bytes exceed max_bytes still fits by decoded size.
    if source == "flate-stream":
        assert len(zlib.compress(text_bytes)) > 5


@pytest.mark.parametrize(
    "raw, expected_text",
    [
        (b"\xfe\xff\x00a\x00b", "ab"),
        (b"\xef\xbb\xbfhi", "hi"),
        (b"caf\xe9", "café"),
        (b"\xfe\xff\x00", "\ufffd"),
        (b"\xef\xbb\xbf\xff", "\ufffd"),
        (bytes(range(256)), decode_text_string(bytes(range(256)))),
    ],
    ids=["utf-16be bom", "utf-8 bom", "pdfdoc", "odd utf-16", "bad utf-8", "all byte values"],
)
def test_script_bytes_decoded_as_text_string(raw, expected_text):
    s = one_script(js_openaction(b"/JS " + hexstr(raw)), len(raw))
    assert s.script == expected_text
    s_stream = one_script(
        js_openaction(b"/JS 20 0 R", {20: stream(zlib.compress(raw), b"/Filter /FlateDecode")}),
        len(raw),
    )
    assert s_stream.script == expected_text


@pytest.mark.parametrize(
    "wrong",
    [True, False, 1.0, "10", None, [10]],
    ids=["True", "False", "float", "str", "None", "list"],
)
def test_max_bytes_refuses_non_ints(wrong):
    with pdfacts.open(js_openaction(b"/JS (a)")) as document:
        with pytest.raises(TypeError, match="max_bytes"):
            pdfacts.scripts(document, wrong)


def test_max_bytes_refuses_negative_missing_and_document_checked():
    data = js_openaction(b"/JS (a)")
    with pdfacts.open(data) as document:
        with pytest.raises(ValueError, match="max_bytes"):
            pdfacts.scripts(document, -1)
        with pytest.raises(TypeError):
            pdfacts.scripts(document)
    with pytest.raises(TypeError):
        pdfacts.scripts(b"not a document", 10)
    with pdfacts.open(data) as document:
        document.close()
        with pytest.raises(pdfacts.ClosedError):
            pdfacts.scripts(document, 10)


def test_max_bytes_zero_clean_cases():
    s1 = one_script(js_openaction(b"/JS ()"), 0)
    assert s1.script == ""
    s2 = one_script(js_openaction(b"/JS (a)"), 0)
    assert isinstance(s2.script, Unknown) and s2.script.reason is NOT_READ
    assert "0" in s2.script.detail
    s3 = one_script(
        js_openaction(b"/JS 20 0 R", {20: stream(zlib.compress(b""), b"/Filter /FlateDecode")}), 0
    )
    assert s3.script == ""
    s4 = one_script(js_openaction(b"/JS 20 0 R", {20: stream(b"")}), 0)
    assert s4.script == ""
    s5 = one_script(js_openaction(b"/JS 20 0 R", {20: stream(b"a")}), 0)
    assert isinstance(s5.script, Unknown) and s5.script.reason is NOT_READ
    s6 = one_script(
        js_openaction(b"/JS 20 0 R", {20: stream(zlib.compress(b"x"), b"/Filter /FlateDecode")}), 0
    )
    assert isinstance(s6.script, Unknown) and s6.script.reason is NOT_READ
    assert "0" in s6.script.detail


@pytest.mark.parametrize(
    "stream_body, should_read",
    [
        (lambda raw: stream(raw), True),
        (lambda raw: stream(zlib.compress(raw), b"/Filter /FlateDecode"), True),
        (lambda raw: stream(zlib.compress(raw), b"/Filter [/FlateDecode]"), True),
        (
            lambda raw: stream(
                zlib.compress(raw), b"/Filter /FlateDecode /DecodeParms << /Predictor 1 >>"
            ),
            True,
        ),
        (
            lambda raw: stream(
                zlib.compress(raw), b"/Filter /FlateDecode /DecodeParms << /Predictor 2 >>"
            ),
            False,
        ),
        (
            lambda raw: stream(
                zlib.compress(raw), b"/Filter /FlateDecode /DecodeParms << /Predictor 10 >>"
            ),
            False,
        ),
        (
            lambda raw: stream(
                zlib.compress(raw), b"/Filter /FlateDecode /DecodeParms << /Predictor 0 >>"
            ),
            False,
        ),
        (
            lambda raw: stream(zlib.compress(raw), b"/Filter /FlateDecode /DecodeParms /NotADict"),
            False,
        ),
        (lambda raw: stream(zlib.compress(raw), b"/Filter /FlateDecode /DecodeParms 5"), False),
        (lambda raw: stream(raw.hex().encode(), b"/Filter /ASCIIHexDecode"), False),
        (
            lambda raw: stream(
                zlib.compress(zlib.compress(raw)), b"/Filter [/FlateDecode /FlateDecode]"
            ),
            False,
        ),
        (
            lambda raw: stream(
                zlib.compress(raw),
                b"/Filter [/FlateDecode] /DecodeParms [<< /Predictor 1 >>]",
            ),
            False,
        ),
    ],
    ids=[
        "no filter",
        "flate name",
        "flate one-element array",
        "flate predictor 1",
        "predictor 2",
        "predictor 10",
        "predictor 0",
        "decodeparms name",
        "decodeparms int",
        "asciihex filter",
        "two flate filters",
        "decodeparms array",
    ],
)
def test_script_stream_filters_and_predictors(stream_body, should_read):
    raw = b"filter test script"
    data = js_openaction(b"/JS 20 0 R", {20: stream_body(raw)})
    s = one_script(data, 1000)
    assert s.ref == ref(20)
    if should_read:
        assert s.script == raw.decode("ascii")
    else:
        assert isinstance(s.script, Unknown) and s.script.reason is NOT_READ


def test_script_missing_and_non_string_non_stream_js():
    (s_absent,) = pdfacts_scripts_list(js_openaction(b""), 1000)
    assert isinstance(s_absent.script, Unknown)
    assert s_absent.script == Unknown(INVALID, JS_ABSENT)
    assert s_absent.ref is None

    for entry in (b"/JS null", b"/JS 99 0 R"):
        s = one_script(js_openaction(entry), 1000)
        assert s.script == Unknown(INVALID, JS_ABSENT) or (
            isinstance(s.script, Unknown) and s.script.reason is INVALID
        )
        assert s.ref is None

    for entry in (b"/JS 5", b"/JS /Name", b"/JS [1]", b"/JS << /A 1 >>"):
        s = one_script(js_openaction(entry), 1000)
        assert s.script == Unknown(INVALID, JS_NOT_STRING_OR_STREAM)
        assert s.ref is None


def pdfacts_scripts_list(data: bytes, max_bytes: int):
    with pdfacts.open(data) as document:
        return pdfacts.scripts(document, max_bytes)


def test_script_damaged_truncated_and_trailing_flate():
    # Data after the end of the Flate stream is ignored.
    raw = zlib.compress(b"keep this script") + b"TRAILING JUNK AFTER STREAM END"
    s_ok = one_script(
        js_openaction(b"/JS 20 0 R", {20: stream(raw, b"/Filter /FlateDecode")}), 1000
    )
    assert s_ok.script == "keep this script"

    # Damaged header: zlib raises, no partial script is given.
    s_bad = one_script(
        js_openaction(
            b"/JS 20 0 R",
            {20: stream(b"\xff\xff\xff\xff\xff\xff\xff\xff", b"/Filter /FlateDecode")},
        ),
        1000,
    )
    assert s_bad.script == Unknown(UNREADABLE, SCRIPT_STREAM_UNREAD)

    # Truncated Flate stream that decoded 140 partial bytes: unreadable, never partial.
    full = zlib.compress(bytes(range(256)) * 4)
    truncated = full[: len(full) // 2]
    s_cut = one_script(
        js_openaction(b"/JS 20 0 R", {20: stream(truncated, b"/Filter /FlateDecode")}), 1000
    )
    assert s_cut.script == Unknown(UNREADABLE, SCRIPT_STREAM_UNREAD)


def test_a_damaged_script_does_not_cost_the_other_scripts():
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /OpenAction 10 0 R /AA << /WC 11 0 R >> >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> >>",
            10: b"<< /S /JavaScript /JS 20 0 R >>",
            11: b"<< /S /JavaScript /JS (clean second script) >>",
            20: stream(b"\xff\xff\xff\xff\xff\xff", b"/Filter /FlateDecode"),
        },
        1,
    )
    with pdfacts.open(data) as document:
        found = pdfacts.scripts(document, 1000)
    assert not isinstance(found, Unknown) and len(found) == 2
    assert found[0].script == Unknown(UNREADABLE, SCRIPT_STREAM_UNREAD)
    assert found[1].script == "clean second script"


def test_script_is_inert_untrusted_text():
    code = b"import os; os.system('echo pwned'); while(true){throw 'x';}"
    s = one_script(js_openaction(b"/JS " + hexstr(code)), 1000)
    assert type(s.script) is str and s.script == code.decode("ascii")


def test_scripts_whole_unknown_where_inspect_actions_unknown():
    # Case 1: QPDF mis-reads an object (wrong /Length): inspect().active_content is Unknown.
    misread_data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /OpenAction 6 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
                b" /Resources << >> /Contents 4 0 R >>"
            ),
            4: stream(b"body"),
            5: b"<< /Length 10 >>\nstream\n123456789012345\nendstream",
            6: b"<< /S /JavaScript /JS (hi) >>",
        },
        1,
    )
    with pdfacts.open(misread_data) as document:
        report = pdfacts.inspect(document)
        found = pdfacts.scripts(document, 1000)
    assert isinstance(report.active_content, Unknown)
    assert found == report.active_content
    assert isinstance(found, Unknown) and found.reason is UNREADABLE

    # Case 2: pages QPDF found are not those the page tree lists: .actions is Unknown.
    pages_data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /OpenAction 4 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R 3 0 R] /Count 2 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> >>",
            4: b"<< /S /JavaScript /JS (hi) >>",
        },
        1,
    )
    with pdfacts.open(pages_data) as document:
        report = pdfacts.inspect(document)
        found = pdfacts.scripts(document, 1000)
    assert not isinstance(report.active_content, Unknown)
    assert isinstance(report.active_content.actions, Unknown)
    assert found == report.active_content.actions


@pytest.mark.parametrize("aes", [False, True], ids=["rc4", "aes"])
def test_encrypted_script_raw_bytes_decrypt_and_do_not_filter(aes):
    text_flate = "let secret = 'flated and encrypted';"
    text_plain = "let plain = 'unfiltered and encrypted';"
    comp = zlib.compress(text_flate.encode())
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /OpenAction 4 0 R /AA << /WC 6 0 R >> >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> >>",
            4: b"<< /S /JavaScript /JS 5 0 R >>",
            5: stream(comp, b"/Filter /FlateDecode"),
            6: b"<< /S /JavaScript /JS 7 0 R >>",
            7: stream(text_plain.encode()),
        },
        1,
    )
    enc_bytes = encrypt(
        data,
        user="u",
        owner="o",
        R=4 if not aes else 6,
        aes=aes,
        metadata=False,
        compress=False,
        object_streams=False,
    )
    assert text_flate.encode() not in enc_bytes
    assert text_plain.encode() not in enc_bytes
    assert comp not in enc_bytes, "compressed script bytes should also be encrypted"

    # The object numbers /JS names in the encrypted file (encryption rewrites numbering).
    with pikepdf.open(io.BytesIO(enc_bytes), password="u") as pdf:
        expected_refs = []
        holders = [pdf.Root.get("/OpenAction"), pdf.Root.get("/AA").get("/WC")]
        for holder in holders:
            objgen = holder.get("/JS").objgen
            expected_refs.append(ref(objgen[0], objgen[1]))

    with pdfacts.open(enc_bytes, password="u") as document:
        found = pdfacts.scripts(document, 1000)
    assert not isinstance(found, Unknown) and len(found) == 2, found
    assert [s.script for s in found] == [text_flate, text_plain]
    assert [s.ref for s in found] == expected_refs

    # An encrypted stream with another filter is not-read (read_bytes() was not used).
    hex_data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /OpenAction 4 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> >>",
            4: b"<< /S /JavaScript /JS 5 0 R >>",
            5: stream(b"app.alert(1)".hex().encode(), b"/Filter /ASCIIHexDecode"),
        },
        1,
    )
    hex_enc = encrypt(
        hex_data,
        user="u",
        owner="o",
        R=4,
        aes=False,
        metadata=False,
        compress=False,
        object_streams=False,
    )
    s = one_script(hex_enc, 1000, password="u")
    assert isinstance(s.script, Unknown) and s.script.reason is NOT_READ


def test_backend_warning_on_one_script_object_is_unreadable_for_that_entry_alone():
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /OpenAction 10 0 R /AA << /WC 11 0 R >> >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> >>",
            10: b"<< /S /JavaScript /JS 30 0 R >>",
            11: b"<< /S /JavaScript /JS (clean script B) >>",
            30: b"<< /A 1 /A 2 >>",
        },
        1,
    )
    qdoc = QpdfDocument.open(data, None)
    try:
        rows = qdoc.action_scripts(1000)
    finally:
        qdoc.close()
    assert len(rows) == 2
    by_index = {row[0]: row for row in rows}
    assert by_index[0][2] is None and by_index[0][3] == "unreadable"
    assert by_index[1][2] == b"clean script B" and by_index[1][3] is None

    # Public scripts(): inspect()'s list of actions is unknown on the misread object,
    # so scripts() is unknown as a whole with the same reason and detail.
    with pdfacts.open(data) as document:
        report = pdfacts.inspect(document)
        found = pdfacts.scripts(document, 1000)
    assert isinstance(report.active_content, Unknown)
    assert found == report.active_content


def test_script_model_validation():
    s = pdfacts.Script(action_index=0, ref=None, script="a")
    assert (s.action_index, s.ref, s.script) == (0, None, "a")
    assert (
        pdfacts.Script(action_index=1, ref=ref(5), script=Unknown(UNREADABLE, "why")).script.reason
        is UNREADABLE
    )
    with pytest.raises(TypeError):
        pdfacts.Script(action_index=True, ref=None, script="a")
    with pytest.raises(ValueError):
        pdfacts.Script(action_index=-1, ref=None, script="a")
    with pytest.raises(TypeError):
        pdfacts.Script(action_index=0, ref=5, script="a")
    with pytest.raises(TypeError):
        pdfacts.Script(action_index=0, ref=None, script=5)
    with pytest.raises(dataclasses.FrozenInstanceError):
        s.script = "changed"  # type: ignore[misc]


# --- memory under a small bound ------------------------------------------------

SCRIPT_MEMORY_BOUND = 1000
PROCESS_RSS_CAP = 1_200_000_000  # about 1.2 GB
PEAK_RSS_LIMIT_MB = 128  # stated peak-RSS limit for the child process (MiB)


@pytest.fixture(scope="session")
def bomb_pdf(tmp_path_factory) -> Path:
    """A PDF on disk whose one /JS Flate stream inflates to 256 MiB."""
    compressor = zlib.compressobj(1)
    chunk = b"\x00" * (4 * 1024 * 1024)
    parts = []
    for _ in range(64):  # 64 * 4 MiB = 256 MiB uncompressed
        parts.append(compressor.compress(chunk))
    parts.append(compressor.flush())
    comp = b"".join(parts)
    assert len(comp) < 2 * 1024 * 1024  # compressed form is tiny
    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R /OpenAction 4 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> >>",
            4: b"<< /S /JavaScript /JS 5 0 R >>",
            5: b"<< /Length %d /Filter /FlateDecode >>\nstream\n%s\nendstream" % (len(comp), comp),
        },
        1,
    )
    path = tmp_path_factory.mktemp("script-bound") / "bomb.pdf"
    path.write_bytes(data)
    return path


MEMORY_CHILD = r"""
import json
import os
import resource
import sys
import threading
import time
from pathlib import Path

CAP = int(sys.argv[2])
BOUND = int(sys.argv[3])
done = threading.Event()
FACTOR = 1 if sys.platform == "darwin" else 1024


def watch():
    while not done.is_set():
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * FACTOR
        if rss > CAP:
            os._exit(70)
        done.wait(0.01)


thread = threading.Thread(target=watch, daemon=True)
thread.start()

import pdfacts

baseline = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * FACTOR
t0 = time.monotonic()
with pdfacts.open(Path(sys.argv[1]).read_bytes()) as document:
    found = pdfacts.scripts(document, BOUND)
elapsed = time.monotonic() - t0
done.set()
peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * FACTOR

ok_tuple = isinstance(found, tuple) and len(found) == 1
s = found[0].script if ok_tuple else None
is_unk = isinstance(s, pdfacts.Unknown)
summary = {
    "count": len(found) if isinstance(found, tuple) else -1,
    "script_is_unknown": is_unk,
    "reason": s.reason.value if is_unk else None,
    "bound_in_detail": is_unk and "1000" in s.detail,
    "peak_mb": peak / (1024 * 1024),
    "baseline_mb": baseline / (1024 * 1024),
    "call_seconds": elapsed,
}
print(json.dumps(summary))
"""


def test_stream_inflating_to_200mb_under_bound_of_1000_uses_little_memory(bomb_pdf):
    t0 = time.monotonic()
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            MEMORY_CHILD,
            str(bomb_pdf),
            str(PROCESS_RSS_CAP),
            str(SCRIPT_MEMORY_BOUND),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    wall = time.monotonic() - t0
    assert result.returncode == 0, (result.returncode, result.stderr[-2000:])
    summary = json.loads(result.stdout.strip().splitlines()[-1])
    assert summary["count"] == 1
    assert summary["script_is_unknown"] is True
    assert summary["reason"] == "not-read"
    assert summary["bound_in_detail"] is True
    assert summary["peak_mb"] < PEAK_RSS_LIMIT_MB, summary
    assert summary["peak_mb"] - summary["baseline_mb"] < 64, summary
    assert summary["call_seconds"] < 2.0, summary
    assert wall < 2.0, f"child process took {wall:.3f}s"
