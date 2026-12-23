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
"""

from __future__ import annotations

import json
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
