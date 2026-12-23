"""Closing what belongs together, for both engines' documents."""

from __future__ import annotations

from typing import Protocol


class Closable(Protocol):
    def close(self) -> object: ...


def close_each(*closables: Closable) -> None:
    """Close each of them, in order, whatever a close before it raised.

    A close that raises is tried once more, which finishes one that broke off
    before it began and does nothing where the first got through: the bindings
    of both engines free a document at most once. Then the first interrupt or
    MemoryError goes up, or else the first error; the others are notes on it.
    """
    raised: list[BaseException] = []
    for closable in closables:
        for _attempt in range(2):
            try:
                closable.close()
                break
            except BaseException as error:  # noqa: BLE001 - raised below
                raised.append(error)
    if not raised:
        return
    first = next((error for error in raised if _goes_first(error)), raised[0])
    for other in raised:
        if other is not first:
            first.add_note(f"also, while closing: {other!r}")
    try:
        raise first
    finally:
        # The errors hold this frame, and it would hold them.
        del raised, first


def _goes_first(error: BaseException) -> bool:
    return isinstance(error, MemoryError) or not isinstance(error, Exception)
