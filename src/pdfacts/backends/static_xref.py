"""Cross-reference stream records and ownership in static form copies.

The QPDF adapter bounds and charges the streams, verifies their dictionaries
and compares the decoded bytes and final table with the engine. Only the
original save intervals and integer rows are needed to reconstruct history.
"""

from collections.abc import Callable

from pdfacts.backends.protocols import EngineFailure, FailureKind

# Free list link and generation, byte offset and generation, or object
# stream number and slot. The first column distinguishes the three.
type Row = tuple[int, int, int]


def _check(ok: bool) -> None:
    if not ok:
        raise EngineFailure(FailureKind.FORMAT, "unverified static copy declarations")


def row_numbers(limit: int, ranges: list[int]) -> list[int]:
    """Expand ordered disjoint /Index ranges within the verified /Size."""
    _check(1 <= limit <= 4096 and 2 <= len(ranges) <= 2 * limit and len(ranges) % 2 == 0)
    numbers: list[int] = []
    for start, count in zip(ranges[::2], ranges[1::2], strict=True):
        _check(
            start >= 0
            and count > 0
            and start + count <= limit
            and (not numbers or start > numbers[-1])
        )
        numbers.extend(range(start, start + count))
    return numbers


def undo_up(rows: bytes, count: int, width: int) -> bytes:
    """Undo PNG Up with a filter byte on every row."""
    _check(len(rows) == count * (width + 1))
    output = bytearray()
    prior = bytes(width)
    for i in range(0, len(rows), width + 1):
        _check(rows[i] == 2)
        prior = bytes(
            (v + w) % 256 for v, w in zip(prior, rows[i + 1 : i + 1 + width], strict=True)
        )
        output.extend(prior)
    return bytes(output)


def parse_rows(
    rows: bytes, numbers: list[int], limit: int, value_bytes: int, slot_bytes: int
) -> dict[int, Row]:
    """Interpret verified /W columns with a one-byte storage kind."""
    width = 1 + value_bytes + slot_bytes
    _check(len(rows) == len(numbers) * width)
    result = {}
    for j, n in enumerate(numbers):
        i = j * width
        kind = rows[i]
        value = int.from_bytes(rows[i + 1 : i + 1 + value_bytes])
        gen = int.from_bytes(rows[i + 1 + value_bytes : i + width])
        if kind == 0:
            _check(value < limit and (n != 0 or gen in (0, 65535)))
        elif kind == 1:
            _check(n > 0 and gen == 0)
        else:
            _check(n > 0 and kind == 2 and 0 < value < limit)
        result[n] = kind, value, gen
    return result


class History:
    """Replay complete saves in order. Discard the history on any failure."""

    def __init__(self, size: int) -> None:
        self.size = size
        self.active: dict[int, Row] = {}
        self.containers: dict[int, tuple[int, int]] = {}
        self.slots: dict[tuple[int, int], int] = {}
        self._start = 0
        self._previous: int | None = None

    def add(
        self,
        limit: int,
        previous: int | None,
        rows: dict[int, Row],
        *,
        offset: int,
        end: int,
        retire: Callable[[int, int], None],
    ) -> None:
        """Charge displaced standalone values now. Packed values stay bound
        to their original slots for inspection when reading each container.
        """
        prior_size = len(self.active)
        _check(prior_size <= limit <= self.size)
        _check(previous == self._previous and offset < end)
        for n, row in rows.items():
            kind, value, slot = row
            old = self.active.get(n)
            if old is not None:
                # A free number cannot be reused or a live object reclassified.
                _check(kind == old[0])
                if kind and old == row:
                    continue
                if kind == 1:
                    retire(n, old[1])
            if kind == 1:
                _check(self._start <= value < end)
            elif kind == 2:
                # Only a new container can introduce a slot. Repeated rows
                # above never move a container into a later save interval.
                _check(value >= prior_size and (value, slot) not in self.slots)
                self.containers[value] = (self._start, end)
                self.slots[value, slot] = n
            self.active[n] = row
        _check(len(self.active) == limit)
        # Forward references are allowed within a complete save.
        for kind, value, _ in rows.values():
            if kind == 2:
                _check(value in self.active and self.active[value][0] == 1)
            if kind == 0 and value:
                _check(value in self.active and self.active[value][0] == 0)
        self._start, self._previous = end, offset
