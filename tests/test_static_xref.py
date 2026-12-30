"""Constructed cross-reference rows and ownership across saves (#552)."""

import pytest

from pdfacts.backends import static_xref
from pdfacts.backends.protocols import EngineFailure


def test_sparse_ranges_keep_their_original_row_numbers():
    assert static_xref.row_numbers(9, [0, 1, 4, 2, 8, 1]) == [0, 4, 5, 8]
    assert static_xref.row_numbers(4096, [4095, 1]) == [4095]


@pytest.mark.parametrize("index", [[0, 0], [-1, 1], [1, 2, 2, 1], [3, 1, 1, 1], [3, 2]])
def test_ranges_cannot_repeat_reorder_or_overrun(index):
    with pytest.raises(EngineFailure):
        static_xref.row_numbers(4, index)


def test_up_prediction_wraps_each_byte_and_uses_the_previous_decoded_row():
    encoded = bytes([2, 1, 250, 2, 1, 10, 2, 255, 8])
    assert static_xref.undo_up(encoded, 3, 2) == bytes([1, 250, 2, 4, 1, 12])


@pytest.mark.parametrize("data", [b"\x00ab", b"\x02a", b"\x02abc"])
def test_only_complete_up_rows_are_permitted(data):
    with pytest.raises(EngineFailure):
        static_xref.undo_up(data, 1, 2)


@pytest.mark.parametrize("size", [0, 1, 2])
def test_big_endian_records_with_optional_final_column(size):
    generation = 65535 if size == 2 else 0
    slot = (1 << (size * 8)) - 1
    data = (
        b"\0\0\0"
        + generation.to_bytes(size)
        + b"\1\1\x02"
        + bytes(size)
        + b"\2\0\x01"
        + slot.to_bytes(size)
    )
    assert static_xref.parse_rows(data, [0, 1, 3], 4, 2, size) == {
        0: (0, 0, generation),
        1: (1, 258, 0),
        3: (2, 1, slot),
    }


@pytest.mark.parametrize(
    "number,record",
    [
        (0, b"\0\0\1"),
        (1, b"\0\4\0"),
        (0, b"\1\1\0"),
        (2, b"\1\1\1"),
        (0, b"\2\1\0"),
        (1, b"\2\0\0"),
        (1, b"\2\4\0"),
        (2, b"\3\1\0"),
    ],
)
def test_invalid_record_kind_generation_or_target(number, record):
    with pytest.raises(EngineFailure):
        static_xref.parse_rows(record, [number], 4, 1, 1)


FIRST = {0: (0, 0, 65535), 1: (1, 10, 0), 2: (2, 3, 0), 3: (1, 30, 0)}


def test_repeated_rows_do_not_reassign_ownership_or_retire_unchanged_values():
    retired = []

    def retire(number, offset):
        retired.append((number, offset))

    history = static_xref.History(5)
    history.add(4, None, FIRST, offset=70, end=100, retire=retire)
    history.add(4, 70, FIRST, offset=130, end=150, retire=retire)
    changed = {1: (1, 160, 0), 2: (2, 4, 0), 4: (1, 180, 0)}
    history.add(5, 130, changed, offset=210, end=240, retire=retire)
    assert retired == [(1, 10)]
    assert history.active == {**FIRST, **changed}
    assert history.containers == {3: (0, 100), 4: (150, 240)}
    assert history.slots == {(3, 0): 2, (4, 0): 2}


def unexpected_retirement(number, offset):
    pytest.fail("the save must not retire an ordinary object")


@pytest.mark.parametrize(
    "limit,previous,rows",
    [
        (4, 69, FIRST),
        (3, 70, {}),
        (6, 70, {}),
        (5, 70, {}),
        (5, 70, {4: (1, 99, 0)}),
        (5, 70, {4: (1, 150, 0)}),
        (4, 70, {2: (2, 3, 1)}),
        (5, 70, {4: (2, 3, 0)}),
        (5, 70, {4: (2, 4, 0)}),
        (4, 70, {2: (1, 120, 0)}),
        (4, 70, {0: (0, 1, 0)}),
        (5, 70, {2: (2, 4, 0), 4: (2, 4, 0)}),
    ],
)
def test_invalid_save_chain_bounds_storage_and_slot_claims(limit, previous, rows):
    history = static_xref.History(5)
    history.add(4, None, FIRST, offset=70, end=100, retire=unexpected_retirement)
    with pytest.raises(EngineFailure):
        history.add(limit, previous, rows, offset=130, end=150, retire=unexpected_retirement)


@pytest.mark.parametrize("ranges", [[], [0], [1, 1, 3]])
def test_index_requires_a_complete_pair(ranges):
    with pytest.raises(EngineFailure):
        static_xref.row_numbers(5, ranges)


@pytest.mark.parametrize("record", [b"", b"\1", b"\1\1\1"])
def test_decoded_row_length_is_exact(record):
    with pytest.raises(EngineFailure):
        static_xref.parse_rows(record, [1], 2, 1, 0)


def test_free_chain_cannot_be_reused():
    history = static_xref.History(4)
    start = {0: (0, 1, 65535), 1: (0, 0, 1)}
    history.add(2, None, start, offset=50, end=80, retire=unexpected_retirement)
    with pytest.raises(EngineFailure):
        history.add(2, 50, {1: (1, 85, 0)}, offset=90, end=110, retire=unexpected_retirement)


def test_superseded_check_runs_before_using_a_new_offset():
    history = static_xref.History(4)
    history.add(4, None, FIRST, offset=70, end=100, retire=unexpected_retirement)

    def stop(number, offset):
        assert (number, offset) == (3, 30)
        raise EngineFailure("format", "protected earlier value")

    with pytest.raises(EngineFailure, match="protected earlier value"):
        history.add(4, 70, {3: (1, 90, 0)}, offset=130, end=150, retire=stop)
    assert history.active[3] == FIRST[3]
