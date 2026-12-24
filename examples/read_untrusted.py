"""Read the words of a PDF from a stranger in a process of its own.

    python examples/read_untrusted.py FILE

The engines are native code, which a crafted file can crash or keep busy. So a
child reads the file, for a limited time, and the parent takes nothing from a
child that did not end well, and no more than REPLY bytes from one that did.

On Linux the child also limits its own memory. macOS does not hold that limit:
there, limit the memory of the child from outside, or this script does not
bound it. The child runs as the same user: this guards against a crash and a
flood, not against a file that takes the child over (SECURITY.md).
"""

import json
import os
import signal
import stat
import subprocess
import sys
import threading
from pathlib import Path

SECONDS = 60
MEMORY = 2 * 2**30
FILE = 20 * 2**20
REPLY = 16 * 2**20


def child() -> None:
    """Read a PDF from the standard input; write its words, or why there are none."""
    if sys.platform == "linux":
        import resource

        _, hard = resource.getrlimit(resource.RLIMIT_AS)
        memory = MEMORY if hard == resource.RLIM_INFINITY else min(MEMORY, hard)
        resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    import pdfacts

    limits = pdfacts.Limits(
        max_bytes=FILE,
        max_pages=500,
        max_objects=100_000,
        max_items_per_page=50_000,
        max_forms_per_page=5_000,
        deadline_seconds=SECONDS / 2,
    )
    pages = []
    try:
        # One byte more than allowed is enough for open() to refuse the file.
        with pdfacts.open(sys.stdin.buffer.read(FILE + 1), limits=limits) as document:
            for page in document.pages:
                words = pdfacts.words(document, page.index, rules=pdfacts.TextRules.V3)
                if isinstance(words, pdfacts.Unknown):
                    pages.append({"unknown": words.reason.value})
                else:
                    known = [word for word in words if not isinstance(word.text, pdfacts.Unknown)]
                    pages.append(
                        {"words": [w.text for w in known], "unreadable": len(words) - len(known)}
                    )
    except pdfacts.PdfactsError as error:
        print(json.dumps({"error": type(error).__name__}))
    else:
        print(json.dumps({"pages": pages}))


def words_of(path: Path) -> dict:
    """What the child says of the file; {"error": ...} where it did not end well.

    The process that calls this must not wait for children elsewhere, as a
    handler of SIGCHLD may: the status of this child would be lost.
    """
    if signal.getsignal(signal.SIGCHLD) is signal.SIG_IGN:
        raise RuntimeError("SIGCHLD is ignored, so no child's status can be known")
    late = threading.Event()

    def stop() -> None:
        late.set()
        process.kill()

    # Without O_NONBLOCK, opening a pipe waits for its writer.
    with open(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):  # it may never end
            return {"error": "not a regular file"}
        process = subprocess.Popen(
            [sys.executable, __file__, "--child"],
            stdin=file,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    with process:
        timer = threading.Timer(SECONDS, stop)
        timer.start()
        try:
            reply = process.stdout.read(REPLY + 1)
            if len(reply) > REPLY:
                process.kill()
            status = process.wait()
        finally:
            timer.cancel()
            process.kill()
    if late.is_set():
        return {"error": f"took longer than {SECONDS} seconds"}
    if len(reply) > REPLY:
        return {"error": f"answered with more than {REPLY} bytes"}
    if status != 0:
        return {"error": f"ended with status {status}"}
    try:
        said = json.loads(reply)
    except (ValueError, RecursionError):
        said = None
    return said if isinstance(said, dict) else {"error": "answered with something else"}


if __name__ == "__main__":
    if sys.argv[1:] == ["--child"]:
        child()
    elif len(sys.argv) == 2:
        print(json.dumps(words_of(Path(sys.argv[1])), ensure_ascii=False, indent=2))
    else:
        sys.exit(__doc__)
