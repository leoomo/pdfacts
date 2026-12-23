"""The lifecycle of a document: copying, close(), threads and processes.

Issues #205 and #209. Files are built with the byte-level builder; expected
values come from how they were built (AGENTS.md, rule 2).
"""

from __future__ import annotations

import contextlib
import copy
import gc
import os
import pickle
import subprocess
import sys
import threading
import types
from pathlib import Path

import pikepdf
import pypdfium2
import pypdfium2.raw as pdfium_c
import pytest

import pdfacts
from pdfacts.backends.pdfium import PdfiumDocument
from pdfacts.core import runtime
from pdfium_handles import collect
from synthetic.builder import build, stream
from synthetic.encryption import encrypt

PAGE_CONTENT = b"BT /F1 12 Tf 10 50 Td (hello lifecycle) Tj ET"
PLAIN = build(
    {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        4: stream(PAGE_CONTENT),
        5: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    },
    1,
)


@pytest.mark.parametrize("kind", ["Document", "Page", "Pages"])
@pytest.mark.parametrize("operation", [copy.copy, copy.deepcopy])
def test_a_document_and_its_pages_cannot_be_copied(kind, operation):
    with pdfacts.open(PLAIN) as document:
        target = {"Document": document, "Page": document.pages[0], "Pages": document.pages}[kind]
        with pytest.raises(TypeError) as raised:
            operation(target)
        assert "neither copied nor pickled" in str(raised.value)


@pytest.mark.parametrize("kind", ["Document", "Page", "Pages"])
def test_a_document_and_its_pages_cannot_be_pickled(kind):
    with pdfacts.open(PLAIN) as document:
        target = {"Document": document, "Page": document.pages[0], "Pages": document.pages}[kind]
        with pytest.raises(TypeError) as raised:
            pickle.dumps(target)
        assert "neither copied nor pickled" in str(raised.value)


@pytest.mark.parametrize("rendered", [False, True], ids=["no render", "after render"])
def test_close_lets_go_of_the_input_bytes_and_the_password(rendered):
    """After close(), while the Document object itself is still alive, neither
    the input bytes nor the password is reachable from it — checked through
    gc.get_referents from the Document, without reading private names."""
    data, secret = _make_inputs()
    document = pdfacts.open(data, password=secret)
    assert _contains(document, data), "the open document does not hold the input bytes"
    assert _contains(document, secret), "the open document does not hold the password"
    if rendered:
        document.pages[0].render(1.0)  # the drawing document renders too
    document.close()
    gc.collect()

    assert not _contains(document, data), "the closed document still holds the input bytes"
    assert not _contains(document, secret), "the closed document still holds the password"
    # What a closed document answers per the conventions, it still answers.
    assert document.closed is True
    document.close()  # a further close does nothing
    for member in (
        lambda: document.page_count,
        lambda: document.object_count,
        lambda: document.pages,
        lambda: document.warnings,
    ):
        with pytest.raises(pdfacts.ClosedError):
            member()


def _make_inputs():
    """Fresh, uninterned bytes and password str of their own, created in a
    frame that returns and leaves no reference on it."""
    payload = bytes(bytearray(PLAIN))
    secret = "".join(chr(0xE0 + (i % 20)) for i in range(40))
    data = encrypt(payload, user=secret, owner="owner-pass")
    del payload
    return data, secret


def _contains(root, target) -> bool:
    """Whether `target` (by identity) is reachable from `root` through object
    attributes and containers, without walking into module globals or types."""
    seen = set()
    stack = [(root, 0)]
    while stack:
        item, depth = stack.pop()
        if id(item) in seen or depth > 10:
            continue
        seen.add(id(item))
        if item is target:
            return True
        if isinstance(item, (type, types.ModuleType)):
            continue
        for referent in gc.get_referents(item):
            if isinstance(referent, dict) and "__name__" in referent and "__doc__" in referent:
                continue  # a module's or class's namespace dict
            stack.append((referent, depth + 1))
    return False


def test_the_bytes_live_until_pdfium_has_closed_both_documents(monkeypatch):
    """PDFium reads from the bytes it was given for as long as a document is open."""
    data = bytes(bytearray(PLAIN))
    document = pdfacts.open(data)
    document.pages[0].render(1.0)
    held: list[bool] = []
    real = pypdfium2.PdfDocument.close

    def close(self):
        # From PDFium's side: QPDF, where it could open the file, holds them too.
        held.append(_contains(document._pdfium, data))
        real(self)

    monkeypatch.setattr(pypdfium2.PdfDocument, "close", close)
    document.close()
    assert held == [True, True]
    assert not _contains(document, data)


ENGINES = pytest.mark.parametrize(
    "kind", [pypdfium2.PdfDocument, pikepdf.Pdf], ids=["PDFium", "QPDF"]
)


def native_closes(monkeypatch) -> list[bool]:
    """For each document PDFium frees from here on, whether the engine lock was
    held. What earlier tests dropped is closed first."""
    collect()
    held: list[bool] = []
    real = pdfium_c.FPDF_CloseDocument

    def close(raw):
        held.append(runtime.engine_lock._is_owned())
        real(raw)

    monkeypatch.setattr(pdfium_c, "FPDF_CloseDocument", close)
    return held


@ENGINES
@pytest.mark.parametrize("fails", ["before", "after"])
@pytest.mark.parametrize("which", [0, 1], ids=["first", "second"])
@pytest.mark.parametrize("error", [KeyboardInterrupt, MemoryError, RuntimeError])
def test_one_close_that_fails_leaves_nothing_open(kind, fails, which, error, monkeypatch):
    """Closing one of an engine's two documents raises, before or after it is
    closed. The error goes up, PDFium has freed both documents under the lock,
    and one more close() has let go of the input and the password."""
    data, secret = _make_inputs()
    document = pdfacts.open(data, password=secret)
    document.pages[0].render(1.0)
    freed = native_closes(monkeypatch)
    real, seen, failed = kind.close, [], []

    def close(self):
        if not any(self is other for other in seen):
            seen.append(self)
        fail = not failed and self is seen[-1] and len(seen) == which + 1
        if fail:
            failed.append(error)
        if fail and fails == "before":
            raise error("e")
        real(self)
        if fail:
            raise error("e")

    monkeypatch.setattr(kind, "close", close)
    with pytest.raises(pdfacts.EngineError if error is RuntimeError else error):
        document.close()
    assert document.closed
    document.close()
    seen.clear()
    assert freed == [True, True]
    assert not _contains(document, data)
    assert not _contains(document, secret)
    del document
    gc.collect()
    assert freed == [True, True]


@ENGINES
@pytest.mark.parametrize("error", [KeyboardInterrupt, MemoryError])
def test_an_interrupt_in_closing_is_not_replaced_by_a_later_error(kind, error, monkeypatch):
    document = pdfacts.open(PLAIN)
    document.pages[0].render(1.0)
    real = kind.close
    errors = [error("first"), RuntimeError("second")]

    def close(self):
        real(self)
        if errors:
            raise errors.pop(0)

    monkeypatch.setattr(kind, "close", close)
    with pytest.raises(error, match="first") as raised:
        document.close()
    assert raised.value.__notes__ == ["also, while closing: RuntimeError('second')"]


def test_what_pdfium_did_not_close_is_closed_under_the_lock_when_the_document_goes(monkeypatch):
    """Both attempts of close() fail; the document is closed to its caller,
    and the finalizer tries again."""
    data = bytes(bytearray(PLAIN))
    document = pdfacts.open(data)
    freed = native_closes(monkeypatch)
    with monkeypatch.context() as patched:

        def close(self):
            raise RuntimeError("e")

        patched.setattr(pypdfium2.PdfDocument, "close", close)
        with pytest.raises(pdfacts.EngineError):
            document.close()
        document.close()
    assert document.closed
    assert freed == []
    assert _contains(document._pdfium, data)
    del document
    collect()
    assert freed == [True]


def test_the_garbage_collector_runs_no_code_of_the_library(monkeypatch):
    """What it runs can be interrupted anywhere, and the document would be lost
    or the lock stay taken; so nothing of core/runtime.py is called."""
    document = pdfacts.open(PLAIN)
    document.pages[0].render(1.0)
    freed = native_closes(monkeypatch)
    called: list[str] = []

    def trace(frame, event, argument):
        if "pdfacts" in Path(frame.f_code.co_filename).parts:
            called.append(frame.f_code.co_qualname)

    monkeypatch.setattr(runtime, "engine_lock", None)
    before = sys.gettrace()
    sys.settrace(trace)
    try:
        del document
        gc.collect()
    finally:
        sys.settrace(before)
    assert called == []
    assert freed == []
    monkeypatch.undo()
    freed = native_closes(monkeypatch)  # which closes it


def test_a_dropped_document_is_closed_by_the_next_open(monkeypatch):
    document = pdfacts.open(PLAIN)
    document.pages[0].render(1.0)
    freed = native_closes(monkeypatch)
    del document
    gc.collect()
    assert freed == []
    with pdfacts.open(PLAIN):
        assert freed == [True, True]


def test_nothing_is_kept_of_documents_that_were_closed():
    collect()
    kept = len(runtime._closes)
    for _ in range(3):
        with pdfacts.open(PLAIN):
            assert len(runtime._closes) == kept + 1
    pdfacts.open(PLAIN)
    collect()
    assert (len(runtime._closes), runtime._gone) == (kept, [])


def test_a_close_is_not_run_again_from_within_itself():
    """As a signal handler that opens a document would: the engine still needs
    what the close under way has not released."""
    collect()

    class Owner:
        pass

    runs: list[str] = []

    def close():
        runs.append("begins")
        with runtime.engine():
            runs.append("within")
        runs.append("ends")

    owner = Owner()
    runtime.close_when_gone(owner, close)
    del owner
    with runtime.engine():
        assert runs == ["begins", "within", "ends"]
    with runtime.engine():
        assert len(runs) == 3


def test_the_bytes_stay_until_pdfium_has_closed_the_document(monkeypatch):
    """A document is opened in the middle of the close of a dropped one, just
    before PDFium is called, which still reads the input's bytes then."""
    data = bytes(bytearray(PLAIN))
    document = pdfacts.open(data)
    document.pages[0].render(1.0)
    held: list[int] = []

    def opening():
        if not held:
            held.append(sys.getrefcount(data))
            with pdfacts.open(PLAIN):
                pass
            held.append(sys.getrefcount(data))

    free = pdfium_c.FPDF_CloseDocument
    monkeypatch.setattr(pdfium_c, "FPDF_CloseDocument", lambda handle: (opening(), free(handle))[1])
    del document
    collect()
    assert held[1] == held[0]
    assert sys.getrefcount(data) < held[0]


def test_an_interrupt_at_any_line_keeps_no_later_document_open():
    """Of the function that closes the dropped ones, one line after the other."""
    collect()
    kept = len(runtime._closes)
    code = runtime._close_the_gone.__code__
    lines = 0
    while True:
        pdfacts.open(PLAIN)
        gc.collect()
        left = [lines]

        def trace(frame, event, argument, left=left):
            if frame.f_code is not code:
                return None
            if event == "line":
                if left[0] == 0:
                    raise KeyboardInterrupt
                left[0] -= 1
            return trace

        before = sys.gettrace()
        interrupted = False
        sys.settrace(trace)
        try:
            with runtime.engine():
                pass
        except KeyboardInterrupt:
            interrupted = True
        finally:
            sys.settrace(before)
        pdfacts.open(PLAIN)
        collect()
        assert (len(runtime._closes), runtime._gone) == (kept, []), lines
        if not interrupted:
            break
        lines += 1
    assert lines > 5


@pytest.mark.parametrize("interrupted", [False, True])
def test_a_run_that_is_over_keeps_no_later_document_open(monkeypatch, interrupted):
    """Though somebody keeps its frame, as a debugger or a failed Future does."""
    collect()
    kept = len(runtime._closes)
    frames: list[types.FrameType] = []
    close_document = PdfiumDocument.close

    def close(self):
        frames.append(sys._getframe())
        if interrupted:
            raise KeyboardInterrupt
        close_document(self)

    pdfacts.open(PLAIN)
    gc.collect()
    with monkeypatch.context() as patched:
        patched.setattr(PdfiumDocument, "close", close)
        with pytest.raises(KeyboardInterrupt) if interrupted else contextlib.nullcontext():
            with runtime.engine():
                pass
    callers = [frame.f_code for frame in chain(frames[0])]
    assert runtime._close_the_gone.__code__ in callers
    pdfacts.open(PLAIN)
    collect()
    assert (len(runtime._closes), runtime._gone) == (kept, [])


def chain(frame: types.FrameType | None):
    while frame is not None:
        yield frame
        frame = frame.f_back


def test_a_close_of_a_dropped_document_that_is_interrupted_is_run_again(monkeypatch):
    """The operation that closes a dropped document is interrupted before PDFium
    closes; the next one closes it."""
    document = pdfacts.open(PLAIN)
    freed = native_closes(monkeypatch)
    del document
    gc.collect()
    assert freed == []
    with monkeypatch.context() as patched:

        def close(self):
            raise KeyboardInterrupt

        patched.setattr(PdfiumDocument, "close", close)
        with pytest.raises(KeyboardInterrupt), runtime.engine():
            pass
    with runtime.engine():
        pass
    assert freed == [True]


@pytest.mark.skipif(not hasattr(os, "fork"), reason="the platform has no os.fork")
def test_a_fork_waits_for_the_engine_call_of_another_thread():
    """Another thread holds the engine when the process forks, and lets it go
    only some time after the fork was begun. The child opens a file; an alarm
    ends it if it finds the lock held."""
    done = subprocess.run(
        [sys.executable, "-c", FORK_PROBE], input=PLAIN, capture_output=True, timeout=60
    )
    assert (done.returncode, done.stdout) == (0, b"1 page"), done.stderr.decode()


FORK_PROBE = r"""
import os, signal, sys, threading, time
import pdfacts
from pdfacts.core import runtime

data = sys.stdin.buffer.read()
held, forking = threading.Event(), threading.Event()

def hold():
    with runtime.engine():
        held.set()
        forking.wait()
        time.sleep(0.2)

# Registered after pdfacts' own, so run before it.
os.register_at_fork(before=forking.set)
thread = threading.Thread(target=hold)
thread.start()
held.wait()
child = os.fork()
if child == 0:
    signal.alarm(20)
    with pdfacts.open(data) as document:
        os.write(1, b"%d page" % document.page_count)
    os._exit(0)
thread.join()
sys.exit(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]))
"""


def test_a_read_that_has_begun_when_the_document_closes(monkeypatch):
    """The page is read, then another thread closes the document: the glyphs
    still have to be asked for."""
    document = pdfacts.open(PLAIN)
    real = document._page

    def page(index):
        found = real(index)
        thread = threading.Thread(target=document.close)
        thread.start()
        thread.join(timeout=30)
        assert document.closed
        return found

    monkeypatch.setattr(document, "_page", page)
    with pytest.raises(pdfacts.ClosedError):
        pdfacts.glyphs(document, 0)


def test_reads_in_other_threads_while_the_document_closes():
    """Each read of each thread gives its result or ClosedError."""
    rounds, repeats = 15, 5
    outcomes: list[str] = []
    for _ in range(rounds):
        document = pdfacts.open(PLAIN)
        reads = [
            lambda document=document: document.pages[0].geometry,
            lambda document=document: pdfacts.glyphs(document, 0),
            lambda document=document: pdfacts.widgets(document, 0),
            lambda document=document: document.pages[0].render(1.0),
        ]
        ready = threading.Barrier(len(reads) + 1)

        def reader(read, ready=ready) -> None:
            ready.wait(timeout=30)
            for _ in range(repeats):
                try:
                    read()
                    outcomes.append("result")
                except pdfacts.ClosedError:
                    outcomes.append("closed")
                except Exception as error:  # noqa: BLE001 - the test is that there is none
                    outcomes.append(repr(error))

        threads = [threading.Thread(target=reader, args=(read,)) for read in reads]
        for thread in threads:
            thread.start()
        ready.wait(timeout=30)
        document.close()
        for thread in threads:
            thread.join(timeout=30)
            assert not thread.is_alive()
    assert len(outcomes) == rounds * repeats * 4
    assert set(outcomes) <= {"result", "closed"}
