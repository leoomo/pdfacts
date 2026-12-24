"""What the adapters share: how one is called, and how it answers.

    python -E -s adapters/NAME.py CASE FILE

prints one line of JSON, which holds one of

    {"value": ...}
    {"refused": "password" | "not known" | "error", "why": "..."}
    {"no interface": true}

An adapter names every case. None stands for a fact the library has no
documented way to ask for. "low level" is added where the way is marked
LowLevel, "note" where a reader of the result has to know something.

Any other error, of the adapter or of the library, ends the process and is no
answer. Only the standard library is imported here, since each adapter runs in
the environment of its library.

For part 2 (time and memory) `measure()` answers a task of its own: `TASK FILE`
with `PDF_PASSWORD` set in the environment where the file has one. It prints
one line of JSON, which holds one of

    {"value": COUNT, "rss_bytes": RSS, "low level": BOOL}
    {"refused": "password" | "not known" | "error", "error_type": "Name"}
    {"no interface": true}

No text of a document and no exception message is printed by `measure()`.
"""

from __future__ import annotations

import json
import os
import resource
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path


class NeedsPassword(Exception):
    """The library says that the file needs a password."""


class NotKnown(Exception):
    """The library says, in the way it documents, that it does not know."""


class Failed(Exception):
    """The library reports a failure by what a call returns."""


@dataclass(frozen=True)
class LowLevel:
    """A question the library has no call for, answered from an entry of an object of the
    file, from the operators of a content, or by a function of a C interface."""

    ask: Callable[[str], object]


def answer(
    questions: dict[str, Callable[[str], object] | LowLevel | None],
    notes: dict[str, str],
    errors: tuple[type[Exception], ...],
) -> None:
    """`errors` are the exceptions the library documents for a file it cannot read."""
    case, path = sys.argv[1:]
    Path(path).read_bytes()  # a file that is not there is no question
    question = questions[case]
    said: dict = {}
    if question is None:
        said["no interface"] = True
    else:
        low = isinstance(question, LowLevel)
        try:
            said["value"] = (question.ask if low else question)(path)
        except (NeedsPassword, NotKnown, Failed, *errors) as error:
            kinds = {NeedsPassword: "password", NotKnown: "not known"}
            said["refused"] = kinds.get(type(error), "error")
            said["why"] = f"{type(error).__name__}: {error}".splitlines()[0][:200]
        if low:
            said["low level"] = True
    if case in notes:
        said["note"] = notes[case]
    # The libraries print what they like; the answer is the last line.
    print("\n" + json.dumps(said))


def measure(
    tasks: dict[str, Callable[[str, str | None], int] | LowLevel | None],
    errors: tuple[type[Exception], ...],
) -> None:
    """Part 2: run one task of `tasks` on one file, printing count and peak RSS.

    The callable gets `(path, password)`; `password` is from `PDF_PASSWORD`, None
    when unset. It returns how many items (pages, words, fields or widgets) it
    read. `LowLevel` marks a way the library has no direct call for. Errors of
    the library, `MemoryError` and the adapter's own three exceptions are
    reported by error type name alone; anything else exits non-zero.
    """
    task, path = sys.argv[1], sys.argv[2]
    if not Path(path).is_file():
        raise SystemExit(2)
    password = os.environ.get("PDF_PASSWORD") or None
    question = tasks[task]
    if question is None:
        print("\n" + json.dumps({"no interface": True}))
        return
    low = isinstance(question, LowLevel)
    fn = question.ask if low else question
    try:
        count = fn(path, password)
        if type(count) is not int or count < 0:
            raise Failed("task returned a count that is not a non-negative int")
        scale = 1 if sys.platform == "darwin" else 1024
        rss = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale)
        said = {"value": count, "rss_bytes": rss, "low level": low}
    except (MemoryError, NeedsPassword, NotKnown, Failed, *errors) as error:
        kinds = {NeedsPassword: "password", NotKnown: "not known"}
        said = {
            "refused": kinds.get(type(error), "error"),
            "error_type": type(error).__name__,
        }
    print("\n" + json.dumps(said))
