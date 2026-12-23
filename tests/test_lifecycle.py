"""The lifecycle of a document: copying, close(), threads and processes.

Issues #205 and #209. Files are built with the byte-level builder; expected
values come from how they were built (AGENTS.md, rule 2).
"""

from __future__ import annotations

import copy
import gc
import os
import subprocess
import sys
import threading
import time
import types

import pytest

import pdfacts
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
        assert "copy" in str(raised.value).lower()


@pytest.mark.parametrize("kind", ["Document", "Page", "Pages"])
def test_a_document_and_its_pages_cannot_be_pickled(kind):
    import pickle

    with pdfacts.open(PLAIN) as document:
        target = {"Document": document, "Page": document.pages[0], "Pages": document.pages}[kind]
        with pytest.raises(TypeError) as raised:
            pickle.dumps(target)
        assert "pickle" in str(raised.value).lower()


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


@pytest.mark.skipif(not hasattr(os, "fork"), reason="the platform has no os.fork")
def test_a_fork_while_two_threads_read_does_not_hang(tmp_path):
    """Run in a child process of the test with a wall time limit: on main,
    a child forked while two threads hold the engine lock in a reader hangs
    for good, so without a limit the whole test session would hang."""
    script = tmp_path / "fork_probe.py"
    script.write_text(FORK_PROBE, encoding="utf-8")
    import signal

    started = time.monotonic()
    with subprocess.Popen(
        [sys.executable, "-I", str(script)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    ) as process:
        try:
            stdout, stderr = process.communicate(timeout=20)
        except subprocess.TimeoutExpired as error:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate(timeout=10)
            raise AssertionError("the forked child hung while two threads read") from error
    elapsed = time.monotonic() - started
    assert process.returncode == 0, f"the probe failed after {elapsed:.1f} s:\n{stdout}\n{stderr}"
    assert stdout.strip().splitlines()[-1] == "FORK-OK"


FORK_PROBE = r"""
import os
import sys
import threading
import time

import pdfacts
from pdfacts.core import runtime

# The test inputs are built byte by byte here, as the outer test builds them.
def build_pdf(content):
    objects = [
        (1, b"<< /Type /Catalog /Pages 2 0 R >>"),
        (2, b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"),
        (3, b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R"
            b" /Resources << /Font << /F1 5 0 R >> >> >>"),
        (4, b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content)),
        (5, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"),
    ]
    out = bytearray(b"%PDF-1.7\n")
    offsets = {}
    for number, body in objects:
        offsets[number] = len(out)
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    table = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n"
    for number in range(1, 6):
        out += b"%010d 00000 n \n" % offsets[number]
    out += b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % table
    return bytes(out)

DATA = build_pdf(b"BT /F1 12 Tf 10 50 Td (fork probe) Tj ET")
runtime.start()
with pdfacts.open(DATA) as warm:
    pdfacts.glyphs(warm, 0)

errors = []
stop = threading.Event()
start_barrier = threading.Barrier(3)

def reader():
    start_barrier.wait()
    while not stop.is_set():
        try:
            with pdfacts.open(DATA) as doc:
                pdfacts.glyphs(doc, 0)
        except Exception as error:  # noqa: BLE001
            errors.append(error)
            stop.set()

threads = [threading.Thread(target=reader) for _ in range(2)]
for thread in threads:
    thread.start()
start_barrier.wait()
time.sleep(0.05)

results = []
for trial in range(20):
    pid = os.fork()
    if pid == 0:
        try:
            with pdfacts.open(DATA) as doc:
                found = pdfacts.glyphs(doc, 0)
            results.append(len(found) if isinstance(found, tuple) else 0)
            os._exit(0 if isinstance(found, tuple) and len(found) > 0 else 1)
        except BaseException:
            os._exit(2)
    _, status = os.waitpid(pid, 0)
    results.append(status)

stop.set()
for thread in threads:
    thread.join(timeout=10)
assert not errors, errors
statuses = [s for s in results if isinstance(s, int)]
clean = len(statuses) == 20 and all(os.WIFEXITED(s) and os.WEXITSTATUS(s) == 0 for s in statuses)
assert clean, statuses
print("FORK-OK", flush=True)
"""


def test_close_against_reads_in_other_threads_gives_result_or_closed_error():
    """close() racing readers: every read ends with its result or ClosedError,
    and afterwards the document stays closed."""
    outcomes: list[str] = []
    lock = threading.Lock()

    def read_once(document):
        return [
            lambda: document.pages[0].geometry,
            lambda: pdfacts.glyphs(document, 0),
            lambda: pdfacts.widgets(document, 0),
            lambda: document.pages[0].render(1.0),
        ]

    for _trial in range(15):
        document = pdfacts.open(PLAIN)
        trials = read_once(document)
        barrier = threading.Barrier(4)

        def reader(index: int, barrier=barrier, trials=trials) -> None:
            barrier.wait(timeout=10)
            for _ in range(5):
                try:
                    trials[index]()
                    outcome = "result"
                except pdfacts.ClosedError:
                    outcome = "closed"
                except Exception as error:  # noqa: BLE001 - what we assert is none
                    outcome = f"unexpected {type(error).__name__}: {error}"
                with lock:
                    outcomes.append(outcome)

        threads = [threading.Thread(target=reader, args=(i,)) for i in range(4)]
        for thread in threads:
            thread.start()
        document.close()
        for thread in threads:
            thread.join(timeout=15)
        assert document.closed is True

    assert outcomes and set(outcomes) <= {"result", "closed"}, set(outcomes)
