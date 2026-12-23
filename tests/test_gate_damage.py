"""The gate of damaged files: a variant is the same each time, and a fault is found.

The gate (bench/gates/damage.py) breaks files by a seed and runs every reader
on them in child processes. Here its parts run on files the byte-level builder
made, and on readers that are made to fail.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import signal
import sys
from pathlib import Path

import pytest

import pdfacts

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bench" / "gates"))

import compare  # noqa: E402
import damage  # noqa: E402

from synthetic import cases  # noqa: E402

FILES = [("three pages", cases.three_pages().data), ("text", cases.verdana_text().data)]


def test_a_number_and_a_seed_make_the_same_file():
    made = [damage.variant(FILES, 1, number) for number in range(200)]
    assert made == [damage.variant(FILES, 1, number) for number in range(200)]
    assert [name for name, _ in made[:3]] == ["three pages", "text", "three pages"]
    assert all(data != dict(FILES)[name] for name, data in made[:20])
    # Nearly all differ from each other, and from those of another seed.
    assert len({data for _, data in made}) > 190
    other = {data for _, data in (damage.variant(FILES, 2, number) for number in range(200))}
    assert len(other & {data for _, data in made}) < 10


def test_a_variant_is_pinned():
    """The same on every platform and in every later version of the script, or a
    number in a receipt would no longer lead to its file."""
    made = b"".join(
        damage.variant([("x", b"/Type /Page 1 0 R stream\nq 1 w Q\nendstream" * 9)], 1, n)[1]
        for n in range(50)
    )
    assert hashlib.sha256(made).hexdigest() == PINNED


PINNED = "11350344d3a8bc64dbe2dddb7b1d9f8b7fa4552c32ece0eaf9cc3595da8ecaea"


@pytest.mark.parametrize("change", dict.fromkeys(damage.CHANGES), ids=lambda one: one.__name__)
@pytest.mark.parametrize("data", [b"%", b"stream\nendstream", FILES[0][1]], ids=len)
def test_each_change_takes_any_file(change, data):
    for seed in range(50):
        assert isinstance(change(data, random.Random(seed)), bytes)


def test_a_value_that_fits_leaves_the_offsets():
    data = FILES[0][1]
    kept = sum(
        len(damage.with_value(data, random.Random(seed))) == len(data) for seed in range(100)
    )
    assert 60 < kept < 100


def test_a_sound_file_is_read():
    reading = damage.read(cases.three_pages().data)
    assert reading.failed == []
    assert reading.opened == 1
    # decrypt() of a file that is not encrypted, and the calls beyond a small limit.
    assert set(reading.tally) == {"given", "NotEncryptedError"}
    assert reading.hexdigest() == damage.read(cases.three_pages().data).hexdigest()
    assert reading.hexdigest() != damage.read(cases.verdana_text().data).hexdigest()


def test_an_error_of_another_kind_is_a_fault(monkeypatch):
    def fields(document):
        raise KeyError("a text of the document")

    monkeypatch.setattr(pdfacts, "fields", fields)
    reading = damage.read(cases.three_pages().data)
    # Without limits, with small ones and with the late deadline.
    assert len(reading.failed) == 3
    assert reading.failed[0].startswith("fields: KeyError at test_gate_damage.py:")
    assert "text of" not in "".join(reading.failed)


CHILD = """
import argparse, json, os, signal, sys, time
parser = argparse.ArgumentParser()
parser.add_argument("--child", action="store_true")
for name in ("first", "step", "count", "seed"):
    parser.add_argument("--" + name, type=int)
parser.add_argument("--corpus")
given = parser.parse_args()
for number in range(given.first, given.count, given.step):
    print(json.dumps({"begun": number}), flush=True)
    if number == 4:
        BODY
    print(json.dumps({"done": number, "result": {"failed": []}}), flush=True)
"""


def run(arguments: argparse.Namespace, monkeypatch, tmp_path, script: str) -> dict[int, dict]:
    """What run_child gathers with this script in place of the gate's own child."""
    (tmp_path / "child.py").write_text(script)
    monkeypatch.setattr(damage, "__file__", str(tmp_path / "child.py"))
    results: dict[int, dict] = {}
    damage.run_child(arguments, 0, 2, results)
    return results


@pytest.fixture
def arguments():
    return argparse.Namespace(count=9, seed=1, corpus=Path("nowhere"))


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("os.kill(os.getpid(), signal.SIGSEGV)", f"ended: {-signal.SIGSEGV}"),
        (f"sys.exit({damage.TOO_LARGE})", f"took more than {damage.MEMORY} bytes"),
        ("time.sleep(60)", "took longer than 3 s"),
    ],
    ids=["signal", "memory", "time"],
)
def test_a_child_that_ends_is_a_fault_of_its_file(arguments, monkeypatch, tmp_path, body, reason):
    monkeypatch.setattr(damage, "SECONDS", 3)
    results = run(arguments, monkeypatch, tmp_path, CHILD.replace("BODY", body))
    assert {number: result["failed"] for number, result in results.items()} == {
        0: [],
        2: [],
        4: [reason],
        6: [],
        8: [],
    }


def test_a_child_that_cannot_begin_is_an_error(arguments, monkeypatch, tmp_path):
    with pytest.raises(RuntimeError, match="status 3 between two files"):
        run(arguments, monkeypatch, tmp_path, "raise SystemExit(3)")


def corpus_of(folder: Path, monkeypatch) -> Path:
    """A corpus of one file, with its manifest."""
    data = cases.verdana_text().data
    (folder / "a.pdf").write_bytes(data)
    with (folder / "manifest.csv").open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["file", "bytes", "sha256"])
        writer.writerow(["a.pdf", len(data), hashlib.sha256(data).hexdigest()])
        writer.writerow(["large.pdf", damage.LARGEST + 1, "not read"])
    monkeypatch.setattr(damage, "MANIFEST", folder / "manifest.csv")
    return folder


def test_the_sources(monkeypatch, tmp_path):
    corpus = corpus_of(tmp_path, monkeypatch)
    names = [name for name, _ in damage.sources(corpus)]
    assert names == ["a.pdf", "a.pdf decompressed", *damage.CONSTRUCTED]
    assert list(damage.sources(corpus)) == list(damage.sources(corpus))
    (corpus / "a.pdf").write_bytes(b"other")
    with pytest.raises(SystemExit, match="SHA-256"):
        list(damage.sources(corpus))


def entry(**changes) -> dict:
    whole = {"variant_count": 2, "opened_count": 1, "calls": {"given": 3}}
    return whole | {"made": "a", "facts": "b", "failed": []} | changes


def test_when_it_fails():
    assert damage.exit_status({"a": entry()}) == 0
    assert damage.exit_status({"a": entry(), "b": entry(opened_count=0)}) == 0
    assert damage.exit_status({"a": entry(), "b": entry(failed=["3 ended: -11"])}) == 1
    # A run that only refuses shows nothing.
    assert damage.exit_status({"a": entry(opened_count=0)}) == 1


@pytest.mark.filterwarnings("ignore::UserWarning")
def test_a_run_and_its_comparison(monkeypatch, tmp_path, capsys):
    """The children read the project's own manifest, so this run has the names of
    the constructed files alone."""
    monkeypatch.setattr(damage, "sources", lambda corpus: iter(FILES))

    def children(arguments, first, step, results):
        for number in range(first, arguments.count, step):
            _, data = damage.variant(FILES, arguments.seed, number)
            reading = damage.read(data)
            results[number] = {
                "made": hashlib.sha256(data).hexdigest(),
                "facts": reading.hexdigest(),
                "opened": reading.opened,
                "calls": reading.tally,
                "failed": reading.failed,
            }

    monkeypatch.setattr(damage, "run_child", children)
    paths = [str(tmp_path / name) for name in ("one.json", "two.json", "other.json")]
    for path, seed in zip(paths, ("1", "1", "2"), strict=True):
        given = ["--commit", "a" * 40, "--out", path, "--count", "20", "--seed", seed]
        assert damage.main(given) == 0
    assert "20 damaged files of 2 sources" in capsys.readouterr().out
    receipt = json.loads(Path(paths[0]).read_text())
    assert receipt["seed"] == 1
    assert sum(one["variant_count"] for one in receipt["files"].values()) == 20
    assert compare.main(paths[:2]) == 0
    assert compare.main([paths[0], paths[2]]) == 1


def test_one_variant_is_written(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(damage, "sources", lambda corpus: iter(FILES))
    out = tmp_path / "one.pdf"
    assert damage.main(["--variant", "7", "--write", str(out)]) == 0
    assert out.read_bytes() == damage.variant(FILES, 1, 7)[1]
    assert capsys.readouterr().out.startswith("text: ")


def test_the_peak_is_in_bytes():
    assert 10 << 20 < damage.peak() < 64 << 30
