"""What the adapters share: how one is called, and how it answers.

    python adapters/NAME.py CASE FILE

prints one line of JSON: {"value": ...}, {"refused": "why"} where the library
raises or says that it does not know, or {"no interface": true} where the
library has no documented way to ask. "low level" is added where the answer
comes from a single object of the file, or from the C interface, instead of
the interface the library offers for the fact. "note" says what a reader of the
result has to know. An adapter that ends with an error gave no answer.

Only the standard library is imported here, since each adapter runs in the
environment of its library.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass


class NotSaid(Exception):
    """The library says, in the way it documents, that it does not know."""


@dataclass(frozen=True)
class LowLevel:
    """A question put to an object of the file or to the C interface."""

    ask: Callable[[str], object]


def answer(questions: dict[str, Callable[[str], object] | LowLevel], notes: dict[str, str]) -> None:
    case, path = sys.argv[1:]
    question = questions.get(case)
    if question is None:
        said: dict = {"no interface": True}
    else:
        low = isinstance(question, LowLevel)
        try:
            said = {"value": (question.ask if low else question)(path)}
        except (AttributeError, ImportError, NameError, TypeError):
            # More likely a mistake of the adapter than an answer of the library.
            raise
        except Exception as error:
            said = {"refused": f"{type(error).__name__}: {error}".splitlines()[0][:200]}
        if low:
            said["low level"] = True
    if case in notes:
        said["note"] = notes[case]
    # The libraries print what they like; the answer is the last line.
    print("\n" + json.dumps(said))
