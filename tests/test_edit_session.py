"""The edit session: operations collected, applied and verified
(docs/architecture.md, rules 3 and 4; docs/conventions.md, "The edit session").

Files are built with the byte-level builder and encrypted by pikepdf; the
expected values are those written (AGENTS.md, rule 2).
"""

from __future__ import annotations

import io

import pikepdf
import pytest
from pikepdf import Encryption

import pdfacts
import pdfacts.edit.session as session_module
from pdfacts import decrypt, recover
from pdfacts.backends import qpdf
from pdfacts.backends.protocols import DecryptedBytes
from pdfacts.edit import Decrypt, EditSession, Rewrite
from synthetic.builder import build, stream
from synthetic.encryption import encrypt

PLAIN = build(
    {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R"
        b" /Resources << >> >>",
        4: stream(b"0 0 m 10 10 l S"),
    },
    1,
)


def encrypted(data: bytes, user: str = "", owner: str = "o") -> bytes:
    out = io.BytesIO()
    with pikepdf.open(io.BytesIO(data)) as pdf:
        pdf.save(
            out,
            encryption=Encryption(user=user, owner=owner, R=4, metadata=False),
            compress_streams=False,
        )
    return out.getvalue()


def damaged(data: bytes) -> bytes:
    return data + b"% garbage tail that hides the end of the file"


def test_the_session_takes_only_operations():
    with pytest.raises(TypeError):
        EditSession(PLAIN).add("decrypt")


def test_the_session_takes_only_bytes():
    with pytest.raises(TypeError):
        EditSession("not bytes")


def test_an_empty_session_rewrites():
    """No operation is one Rewrite: the file written anew, checked."""
    found = EditSession(PLAIN).apply()
    recovery = recover(PLAIN)
    assert found.data == recovery.data
    assert found.page_count == recovery.page_count == 1


def test_rewrite_alone_is_recover_on_an_intact_file():
    found = EditSession(PLAIN).add(Rewrite()).apply()
    assert found == EditSession(PLAIN).apply()


def test_decrypt_alone_is_decrypt():
    data = encrypted(PLAIN)
    found = EditSession(data).add(Decrypt()).apply()
    expected = decrypt(data)
    assert found.data == expected.data
    assert found.page_count == expected.page_count


def test_a_file_that_is_not_encrypted_is_refused():
    with pytest.raises(pdfacts.NotEncryptedError):
        EditSession(PLAIN).add(Decrypt()).apply()


def test_a_damaged_encrypted_file_both_operations():
    """What the functions cannot do apart: a damaged encrypted file rebuilt
    and decrypted."""
    data = damaged(encrypted(PLAIN))
    with pytest.raises(pdfacts.DamagedFileError):
        decrypt(data)
    recovery = recover(data)
    with pikepdf.open(io.BytesIO(recovery.data)) as pdf:
        assert pdf.is_encrypted
    found = EditSession(data).add(Rewrite()).add(Decrypt()).apply()
    with pikepdf.open(io.BytesIO(found.data)) as pdf:
        assert not pdf.is_encrypted
    assert found.page_count == 1
    with pdfacts.open(found.data) as document:
        assert document.warnings == ()


def test_what_the_rebuilding_warned_of_is_returned():
    """Pages may be lost where a file is rebuilt: the session says what
    recover() says of the same input."""
    data = broken_startxref(encrypted(PLAIN))
    warned = recover(data).warnings
    assert warned
    found = EditSession(data).add(Rewrite()).add(Decrypt()).apply()
    assert found.warnings == warned


def test_operations_in_any_order():
    data = damaged(encrypted(PLAIN))
    one = EditSession(data).add(Rewrite()).add(Decrypt()).apply()
    two = EditSession(data).add(Decrypt()).add(Rewrite()).apply()
    assert one.data == two.data


def test_a_wrong_password_is_refused():
    data = encrypted(PLAIN, user="u")
    with pytest.raises(pdfacts.PasswordRequiredError):
        EditSession(data, password="wrong").add(Decrypt()).apply()


def test_the_page_limit_of_the_result():
    from synthetic.builder import build as _build

    two = _build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R"
            b" /Resources << >> >>",
            4: stream(b"0 0 m 10 10 l S"),
            5: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 6 0 R"
            b" /Resources << >> >>",
            6: stream(b"0 0 m 10 10 l S"),
        },
        1,
    )
    with pytest.raises(pdfacts.LimitExceededError) as raised:
        EditSession(two).add(Rewrite()).apply(limits=pdfacts.Limits(max_pages=1))
    assert raised.value.limit == "max_pages"


def test_the_object_limit_of_the_result():
    with pytest.raises(pdfacts.LimitExceededError) as raised:
        EditSession(PLAIN).add(Rewrite()).apply(limits=pdfacts.Limits(max_objects=1))
    assert raised.value.limit == "max_objects"


def test_the_result_is_frozen():
    found = EditSession(PLAIN).apply()
    with pytest.raises(AttributeError):
        found.page_count = 2


def test_the_session_can_be_reused():
    session = EditSession(PLAIN)
    session.add(Rewrite())
    assert session.apply().data == session.apply().data


def test_it_is_exported():
    for name in ("Decrypt", "EditSession", "Edited", "Rewrite"):
        assert hasattr(pdfacts, name)


def test_an_empty_session_writes_the_file():
    """An empty session is one Rewrite: it writes the file anew, checked —
    the bytes differ from the input's (a new /ID) but open cleanly."""
    found = EditSession(PLAIN).apply()
    assert found.data != PLAIN
    with pdfacts.open(found.data) as document:
        assert document.page_count == 1


def test_a_damaged_input_with_decrypt_alone_is_refused():
    data = damaged(PLAIN)
    with pytest.raises(pdfacts.DamagedFileError):
        EditSession(data).add(Decrypt()).apply()


def test_the_written_file_is_not_encrypted():
    """A Decrypt session's written file, read by PDFium alone: no
    encryption. A fault that keeps the encryption must fail here."""
    data = encrypted(PLAIN)
    found = EditSession(data).add(Decrypt()).apply()
    with pdfacts.open(found.data) as document:
        with document._access() as access:
            assert access.security_handler_revision() is None


def test_the_written_file_opens_with_the_page_count_qpdf_wrote():
    data = damaged(encrypted(PLAIN))
    found = EditSession(data).add(Rewrite()).add(Decrypt()).apply()
    with pdfacts.open(found.data) as document:
        assert document.page_count == found.page_count == 1


def test_the_written_file_has_a_usable_size():
    data = damaged(encrypted(PLAIN))
    found = EditSession(data).add(Rewrite()).add(Decrypt()).apply()
    with pdfacts.open(found.data) as document:
        assert isinstance(document.object_count, int)


def test_the_written_file_gives_no_warning():
    data = damaged(encrypted(PLAIN))
    found = EditSession(data).add(Rewrite()).add(Decrypt()).apply()
    with pdfacts.open(found.data) as document:
        assert document.warnings == ()


def wrong_startxref(data: bytes) -> bytes:
    """A 9 before the number after startxref: the offset names the wrong place."""
    at = data.rindex(b"startxref\n") + len(b"startxref\n")
    return data[:at] + b"9" + data[at:]


def without_trailer(data: bytes) -> bytes:
    """The trailer cut away, its encryption dictionary left unreferenced."""
    return data[: data.rindex(b"trailer")]


def wider_result() -> bytes:
    """An encrypted input whose decrypted result is larger than it: QPDF
    compresses the 29 streams of one byte the catalog names, and what it writes
    for each is longer."""
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R /Extra ["
        + b" ".join(b"%d 0 R" % n for n in range(4, 34))
        + b"] >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 20 20] /Contents 4 0 R"
        b" /Resources << >> >>",
        4: stream(b"0 0 m 20 20 l S"),
    }
    for number in range(5, 34):
        objects[number] = stream(b"x")
    return encrypt(
        build(objects, 1), user="", owner="o", R=2, aes=False, metadata=False, compress=False
    )


def test_max_bytes_holds_the_input_not_the_result():
    """A result larger than its input is not refused for its size:
    max_bytes holds the input, in all three combinations."""
    data = wider_result()
    with pdfacts.open(data):
        pass
    result = decrypt(data).data
    assert len(result) > len(data)  # the construction
    for session in (
        EditSession(data).add(Rewrite()),
        EditSession(data).add(Decrypt()),
        EditSession(data).add(Rewrite()).add(Decrypt()),
    ):
        found = session.apply(limits=pdfacts.Limits(max_bytes=len(data)))
        assert isinstance(found, pdfacts.Edited)
    for session in (
        EditSession(data).add(Rewrite()),
        EditSession(data).add(Decrypt()),
        EditSession(data).add(Rewrite()).add(Decrypt()),
    ):
        with pytest.raises(pdfacts.LimitExceededError) as raised:
            session.apply(limits=pdfacts.Limits(max_bytes=len(data) - 1))
        assert raised.value.limit == "max_bytes"


def test_a_damaged_unencrypted_input_is_not_encrypted_error():
    """The rebuilt file is not encrypted, and a Decrypt is in the session:
    NotEncryptedError."""
    for order in ((Rewrite(), Decrypt()), (Decrypt(), Rewrite())):
        session = EditSession(damaged(PLAIN))
        for operation in order:
            session.add(operation)
        with pytest.raises(pdfacts.NotEncryptedError):
            session.apply()


@pytest.mark.parametrize("password", [None, "wrong", "u"])
def test_a_wrong_startxref_reads_as_recover_reads(password):
    """`Rewrite` alone reads as recover() reads, with the password mapping
    of recover(): the session gives what recover() gives."""
    data = wrong_startxref(encrypted(PLAIN, user="u"))
    try:
        expected = recover(data, password=password)
    except Exception as error:
        with pytest.raises(type(error)):
            EditSession(data, password=password).add(Rewrite()).apply()
        return
    found = EditSession(data, password=password).add(Rewrite()).apply()
    assert found.page_count == expected.page_count


def test_the_plain_file_with_a_wrong_startxref_rewrites():
    data = wrong_startxref(PLAIN)
    assert recover(data).page_count == 1
    assert EditSession(data).add(Rewrite()).apply().page_count == 1


def test_a_qpdf_write_warning_is_decryption_failed():
    """A stream nothing draws, /ASCIIHexDecode over data that is not hex:
    QPDF decodes it only when it writes, and warns; decrypt() refuses, and
    the session's Decrypt on an intact input is that check."""
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R /Extra 6 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R"
        b" /Resources << >> >>",
        4: stream(b"0 0 m 10 10 l S"),
        6: stream(b"zz not hex >", b"/Filter /ASCIIHexDecode"),
    }
    data = encrypt(build(objects, 1), user="", owner="o")
    with pytest.raises(pdfacts.DecryptionFailedError, match="QPDF reported"):
        EditSession(data).add(Decrypt()).apply()


def test_a_result_that_does_not_open_is_decryption_failed(monkeypatch):
    """A written file that does not open is a fault of the written file, not
    of the input: DecryptionFailedError, as _verify reports it."""

    def refused(*arguments):  # the result, opened inside _verify
        raise pdfacts.PasswordRequiredError(password_was_given=False)

    monkeypatch.setattr("pdfacts.core.decryption._open", refused)
    data = damaged(encrypted(PLAIN))
    with pytest.raises(pdfacts.DecryptionFailedError, match="does not open"):
        EditSession(data).add(Rewrite()).add(Decrypt()).apply()


@pytest.mark.parametrize("damage", [bytes, damaged], ids=["intact", "damaged"])
def test_the_checks_of_the_result_get_no_time_of_their_own(damage, monkeypatch, clock):
    """The result opens at 4 of 5 seconds and is open at 6: no page of either
    file is rendered, which max_render_pixels would refuse."""
    now = [0.0]
    real_open = pdfacts.core.decryption._open

    def slow(*arguments):  # the result, opened inside _verify
        now[0] = 4.0
        result = real_open(*arguments)
        now[0] = 6.0
        return result

    monkeypatch.setattr("pdfacts.core.decryption._open", slow)
    clock(lambda: now[0])
    with pytest.raises(pdfacts.LimitExceededError) as raised:
        EditSession(damage(encrypted(PLAIN))).add(Rewrite()).add(Decrypt()).apply(
            limits=pdfacts.Limits(deadline_seconds=5, max_render_pixels=1)
        )
    assert (raised.value.limit, raised.value.found) == ("deadline_seconds", 6.0)


KINDS = [
    ("plain", PLAIN),
    ("encrypted", encrypted(PLAIN)),
    ("damaged plain", damaged(PLAIN)),
    ("damaged encrypted, a tail", damaged(encrypted(PLAIN))),
    ("damaged encrypted, a wrong startxref", wrong_startxref(encrypted(PLAIN, user="u"))),
    ("a trailer cut, its encryption lost", without_trailer(encrypted(PLAIN))),
]


def the_kind(call):
    """How the call ends: a result, or the type of the exception."""
    try:
        call()
        return ("ok",)
    except Exception as error:
        return ("raised", type(error).__name__)


@pytest.mark.parametrize("password", [None, "wrong", "u"])
@pytest.mark.parametrize("name, data", KINDS, ids=[name for name, _ in KINDS])
def test_the_session_rewrites_as_recover_does(name, data, password):
    assert the_kind(
        lambda: EditSession(data, password=password).add(Rewrite()).apply()
    ) == the_kind(lambda: recover(data, password=password))


@pytest.mark.parametrize("password", [None, "wrong", "u"])
@pytest.mark.parametrize("name, data", KINDS, ids=[name for name, _ in KINDS])
def test_the_session_decrypts_as_decrypt_does(name, data, password):
    assert the_kind(
        lambda: EditSession(data, password=password).add(Decrypt()).apply()
    ) == the_kind(lambda: decrypt(data, password=password))


# --- the second review: no limit of the result's on the damaged input ---


def broken_startxref(data: bytes) -> bytes:
    """The last startxref's offset replaced by 7 on bytes already written."""
    at = data.rindex(b"startxref\n") + len(b"startxref\n")
    end = data.index(b"\n", at)
    return data[:at] + b"7\n" + data[end + 1 :]


def damaged_larger_result() -> bytes:
    """wider_result()'s construction encrypted with a user password, its
    startxref then set to 7 on the written bytes: recover() can rebuild it,
    open() cannot."""
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R /Extra ["
        + b" ".join(b"%d 0 R" % n for n in range(4, 34))
        + b"] >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 20 20] /Contents 4 0 R"
        b" /Resources << >> >>",
        4: stream(b"0 0 m 20 20 l S"),
    }
    for number in range(5, 34):
        objects[number] = stream(b"x")
    encrypted_wide = encrypt(
        build(objects, 1), user="u", owner="o", R=2, aes=False, metadata=False, compress=False
    )
    return broken_startxref(encrypted_wide)


def test_max_bytes_holds_the_damaged_input_not_the_result():
    """A damaged encrypted input is rebuilt before it is decrypted: the
    rebuilt bytes are not the input, so max_bytes is not held to them."""
    data = damaged_larger_result()
    with pytest.raises(pdfacts.DamagedFileError):
        pdfacts.open(data, password="u")
    result = decrypt(pdfacts.recover(data, password="u").data, password="u").data
    assert len(data) < len(result)  # the construction: the result grows
    session = EditSession(data, password="u").add(Rewrite()).add(Decrypt())
    found = session.apply(limits=pdfacts.Limits(max_bytes=len(data)))
    assert len(found.data) == len(result) > len(data)
    with pytest.raises(pdfacts.LimitExceededError) as raised:
        session.apply(limits=pdfacts.Limits(max_bytes=len(data) - 1))
    assert (raised.value.limit, raised.value.found) == ("max_bytes", len(data))


def test_a_damaged_page_of_an_openable_input_is_not_rebuilt(monkeypatch):
    """An encrypted input open() accepts whose second page is damaged raises
    DamagedFileError from the page check; that is not a damaged input to
    rebuild, even with a Rewrite in the session."""
    two_pages = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R"
            b" /Resources << >> >>",
            4: stream(b"0 0 m 10 10 l S"),
            5: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
            b" /CropBox [10 10 10 60] /Contents 4 0 R /Resources << >> >>",
        },
        1,
    )
    data = encrypted(two_pages)
    with pdfacts.open(data) as document:
        assert document.page_count == 2  # open() itself accepts it

    rebuilt_calls = []
    real_recovered = session_module._recovered

    def recorded_recovered(data, password, limits, deadline):
        rebuilt_calls.append(len(data))
        return real_recovered(data, password, limits, deadline)

    monkeypatch.setattr(session_module, "_recovered", recorded_recovered)
    for order in ((Rewrite(), Decrypt()), (Decrypt(), Rewrite()), (Decrypt(),)):
        session = EditSession(data)
        for operation in order:
            session.add(operation)
        with pytest.raises(pdfacts.DamagedFileError):
            session.apply()
    assert rebuilt_calls == []  # the input was never rebuilt


def test_the_deadline_precedes_the_refusal_of_qpdfs_warnings(monkeypatch, clock):
    """decrypt() checks the deadline before it refuses for QPDF's warnings;
    so does the session."""
    now = [0.0]
    real = qpdf.rewrite_decrypted

    def slow_and_warned(data, password):
        now[0] = 6.0
        return DecryptedBytes(data=real(data, password).data, warnings=("a warning",))

    monkeypatch.setattr(qpdf, "rewrite_decrypted", slow_and_warned)
    clock(lambda: now[0])
    with pytest.raises(pdfacts.LimitExceededError) as raised:
        EditSession(encrypted(PLAIN)).add(Decrypt()).apply(
            limits=pdfacts.Limits(deadline_seconds=5)
        )
    assert raised.value.limit == "deadline_seconds"


@pytest.mark.parametrize("data", [damaged(PLAIN), damaged(encrypted(PLAIN))], ids=["", "encrypted"])
@pytest.mark.parametrize(
    ("late", "steps"),
    [
        ("open the input", ["open the input"]),
        ("rebuild", ["open the input", "rebuild"]),
        ("open the rebuilt", ["open the input", "rebuild", "open the rebuilt", "check"]),
        ("check", ["open the input", "rebuild", "open the rebuilt", "check"]),
    ],
)
def test_nothing_is_begun_after_the_deadline(late, steps, data, monkeypatch, clock):
    """The time runs out in one step; the next one is not begun, "check" up to
    its first read, and the rebuilt file does not get the time again."""
    now = [0.0]
    done = []

    def recorded(function, name):
        def call(*arguments, **keywords):
            step = name() if callable(name) else name
            done.append(step)
            if step == late:
                now[0] = 6.0
            return function(*arguments, **keywords)

        return call

    monkeypatch.setattr(
        session_module,
        "_open",
        recorded(session_module._open, lambda: "open the rebuilt" if done else "open the input"),
    )
    monkeypatch.setattr(session_module, "_decrypted", recorded(session_module._decrypted, "check"))
    monkeypatch.setattr(qpdf, "rewrite_recovered", recorded(qpdf.rewrite_recovered, "rebuild"))
    monkeypatch.setattr(qpdf, "rewrite_decrypted", recorded(qpdf.rewrite_decrypted, "decrypt"))
    clock(lambda: now[0])
    with pytest.raises(pdfacts.LimitExceededError) as raised:
        EditSession(data).add(Rewrite()).add(Decrypt()).apply(
            limits=pdfacts.Limits(deadline_seconds=5)
        )
    assert (raised.value.limit, raised.value.found) == ("deadline_seconds", 6.0)
    assert done == steps


BOTH_ORDERS = pytest.mark.parametrize(
    "operations", [(Rewrite(), Decrypt()), (Decrypt(), Rewrite())], ids=["rewrite", "decrypt"]
)


def session_of(data, operations, password=None):
    session = EditSession(data, password=password)
    for operation in operations:
        session.add(operation)
    return session


@BOTH_ORDERS
def test_max_objects_holds_a_rebuilt_file(operations):
    session = session_of(damaged(encrypted(PLAIN, user="u")), operations, "u")
    with pytest.raises(pdfacts.LimitExceededError) as raised:
        session.apply(limits=pdfacts.Limits(max_objects=1))
    assert (raised.value.limit, raised.value.allowed) == ("max_objects", 1)
    assert raised.value.found > 1


@BOTH_ORDERS
@pytest.mark.parametrize(("password", "given"), [(None, False), ("wrong", True)])
def test_the_password_of_a_damaged_file(operations, password, given):
    session = session_of(damaged(encrypted(PLAIN, user="u")), operations, password)
    with pytest.raises(pdfacts.PasswordRequiredError) as raised:
        session.apply()
    assert raised.value.password_was_given is given


@pytest.mark.parametrize("limits", [None, pdfacts.Limits(max_bytes=1)], ids=["applied", "failed"])
def test_an_empty_session_stays_empty(limits):
    """No Rewrite is left behind by apply(): the Decrypt added later stands
    alone and refuses the damaged file."""
    session = EditSession(damaged(encrypted(PLAIN, user="u")), password="u")
    if limits is None:
        session.apply()
    else:
        with pytest.raises(pdfacts.LimitExceededError):
            session.apply(limits=limits)
    session.add(Decrypt())
    with pytest.raises(pdfacts.DamagedFileError):
        session.apply()


def test_what_the_rebuilding_warned_of_is_noted_on_a_failure(monkeypatch):
    data = broken_startxref(encrypted(PLAIN))
    warned = recover(data).warnings
    real = qpdf.rewrite_decrypted
    monkeypatch.setattr(
        qpdf,
        "rewrite_decrypted",
        lambda data, password: DecryptedBytes(data=real(data, password).data, warnings=("late",)),
    )
    with pytest.raises(pdfacts.DecryptionFailedError, match="late") as raised:
        session_of(data, (Rewrite(), Decrypt())).apply()
    (note,) = raised.value.__notes__
    assert all(message in note for message in warned)


def test_the_deadline_at_the_very_end_keeps_what_qpdf_reported(monkeypatch, clock):
    now = [0.0]
    real = session_module._decrypted

    def slow(*arguments):
        found = real(*arguments)
        now[0] = 6.0
        return found

    monkeypatch.setattr(session_module, "_decrypted", slow)
    session = EditSession(wrong_startxref(encrypted(PLAIN))).add(Rewrite()).add(Decrypt())
    clock(lambda: now[0])
    with pytest.raises(pdfacts.LimitExceededError) as raised:
        session.apply(limits=pdfacts.Limits(deadline_seconds=5))
    (note,) = raised.value.__notes__
    assert note.startswith("QPDF reported while it rebuilt the file: ")


def test_a_rewrite_of_a_derived_class_is_a_rewrite():
    class Derived(Rewrite):
        pass

    data = damaged(encrypted(PLAIN))
    found = EditSession(data).add(Derived()).add(Decrypt()).apply()
    assert found == EditSession(data).add(Rewrite()).add(Decrypt()).apply()
