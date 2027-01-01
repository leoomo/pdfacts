"""One identity per caller occurrence, even for the same operation added twice."""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from pdfacts.core.errors import OverlayFailedError


@dataclass(frozen=True, slots=True, eq=False)
class Slot[T]:
    """Original session index and frozen operation, including its page."""

    index: int
    source: T


def checked_bindings[T, R](
    expected: tuple[Slot[T], ...],
    pairs: tuple[tuple[Slot[T], R], ...],
    operations: tuple[object, ...],
) -> Mapping[Slot[T], R]:
    """Validate the entire batch before making any result available by identity."""
    if len(pairs) != len(expected) or any(
        actual is not slot or actual.source is not operations[slot.index]
        for slot, (actual, _) in zip(expected, pairs, strict=True)
    ):
        raise OverlayFailedError(detail="placement binding order or count changed")
    return MappingProxyType(dict(pairs))
