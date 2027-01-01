"""One identity per caller occurrence, even for the same operation added twice."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True, eq=False)
class Slot[T]:
    """Original session index and frozen operation, including its page."""

    index: int
    source: T
