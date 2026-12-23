"""Synthetic source buffers with independently counted hash and join costs."""

import zlib
from dataclasses import replace
from hashlib import sha256

import pytest

import pdfacts
from pdfacts.backends.exact_numbers import source_ledger
from pdfacts.backends.exact_stream import ExactSourceLimit, UnsupportedExactSource
from synthetic.builder import build, stream
from test_source_evidence import Budget, Exhausted, source_limits


class ParserStart(Exception):
    pass


class BeforeParser(Budget):
    def reserve(self, cost):
        if cost == 8192:  # Parser workspace starts after hashing and assembly.
            raise ParserStart
        super().reserve(cost)


@pytest.mark.parametrize("streams", [(b"q Q",), (b"q ", b"Q"), (b"", b"q ", b"Q")])
def test_ledger_prepays_each_digest_and_only_needed_join(streams):
    parts = tuple(((i, 0), data) for i, data in enumerate(streams, 1))
    count = len(streams)
    size = sum(map(len, streams))
    joined = size if count > 1 else 0
    storage = 1024 + 512 * count + 1024 + 256 * count + joined
    work = 8 * count + size + joined
    bank = BeforeParser(storage, work)
    with pytest.raises(ParserStart):
        source_ledger(parts, bank, limits=source_limits())
    assert (bank.bytes, bank.work) == (storage, work)
    for lower in (BeforeParser(storage - 1, work), BeforeParser(storage, work - 1)):
        with pytest.raises(Exhausted):
            source_ledger(parts, lower, limits=source_limits())


@pytest.mark.parametrize("streams", [(b"10 20 m 90 20 l S",), (b"10 20 m 9", b"0 20 l S")])
def test_ledger_keeps_original_stream_identities_and_token_boundaries(streams):
    parts = tuple(((i, 0), data) for i, data in enumerate(streams, 1))
    (path,) = source_ledger(parts, Budget(8_388_608, 655_360), limits=source_limits())
    assert path.stream_identity == tuple(
        ((i, 0), sha256(data).hexdigest()) for i, data in enumerate(streams, 1)
    )
    assert [(op, args) for op, args, _ in path.operations] == [("m", (10, 20)), ("l", (90, 20))]


def compressed_pdf(encoded):
    return build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R >>",
            4: stream(encoded, b"/Filter /FlateDecode"),
        },
        1,
    )


def read_stream(data, bank, limits):
    with pdfacts.open(data) as document, document._access() as access:
        return access._qpdf_ready().exact_root_stream(0, bank, limits)


@pytest.mark.parametrize("size", [0, 257, 65_536])
def test_single_flate_output_exact_and_one_below(size):
    raw = b" " * size
    encoded = zlib.compress(raw)
    data = compressed_pdf(encoded)
    # Stream inventory and file hash, length, encoded bytes, decoder, output
    # list, one bounded decode and both possible encoded tail copies.
    storage = 5120 + 256 + 64 + len(data) + 1024 + 64 + 65536 + 64 + 2 * len(encoded)
    work = 5 + len(data) + 6 + len(encoded)
    bank = Budget(storage, work)
    assert read_stream(data, bank, source_limits())[2] == (((4, 0), raw),)
    assert (bank.bytes, bank.work) == (storage, work)
    for lower in (Budget(storage - 1, work), Budget(storage, work - 1)):
        with pytest.raises(Exhausted):
            read_stream(data, lower, source_limits())


def test_second_flate_output_still_joins_and_checks_decoded_limit():
    raw = b" " * 65536 + b"Q"
    data = compressed_pdf(zlib.compress(raw))
    limits = replace(source_limits(), max_decoded_bytes=len(raw))

    class OutputBudget(Budget):
        def __init__(self):
            super().__init__(8_388_608, 655_360)
            self.calls = []

        def reserve(self, cost):
            self.calls.append(("reserve", cost))
            super().reserve(cost)

        def charge(self, cost=1):
            self.calls.append(("charge", cost))
            super().charge(cost)

    bank = OutputBudget()
    assert read_stream(data, bank, limits)[2] == (((4, 0), raw),)
    assert bank.calls[-2:] == [("reserve", len(raw)), ("charge", 2)]
    with pytest.raises(ExactSourceLimit, match="decoded_size"):
        read_stream(data, Budget(8_388_608, 655_360), replace(limits, max_decoded_bytes=65536))


@pytest.mark.parametrize("trailing", [True, False])
def test_single_flate_output_must_end_at_eof(trailing):
    encoded = zlib.compress(b"q Q")
    data = compressed_pdf(encoded + b"x" if trailing else encoded[:-1])
    reason = "trailing_flate" if trailing else "truncated_flate"
    with pytest.raises(UnsupportedExactSource, match=reason):
        read_stream(data, Budget(8_388_608, 655_360), source_limits())
