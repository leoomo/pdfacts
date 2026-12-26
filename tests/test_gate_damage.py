"""The gate of damaged files: a variant is the same each time, and a fault is found.

The gate (bench/gates/damage.py) breaks files by a seed and runs every reader
on them in child processes. Here its parts run on files the byte-level builder
made, and on readers that are made to fail.
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import hashlib
import json
import random
import signal
import subprocess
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


def test_no_variant_is_the_sound_file():
    """Number 214 put back what it had replaced."""
    assert all(damage.variant(FILES, 1, n)[1] != FILES[n % 2][1] for n in range(400))


def test_a_sound_file_is_read():
    reading = damage.read(cases.three_pages().data)
    assert reading.failed == []
    assert reading.opened == 1
    # decrypt() of a file that is not encrypted, twice, and after the deadline the
    # first page and the 16 readers.
    assert reading.tally["NotEncryptedError"] == 2
    assert reading.tally["LimitExceededError"] == 17
    assert set(reading.tally) == {"given", "NotEncryptedError", "LimitExceededError"}
    assert reading.digests() == damage.read(cases.three_pages().data).digests()
    assert reading.digests() != damage.read(cases.verdana_text().data).digests()


def test_every_reader_is_called(monkeypatch):
    names = ["inspect", "scripts", "fields", "widgets", "annotations", "paths", "images"]
    names += ["glyphs", "words", "lines", "recover", "decrypt"]
    for name in names:
        monkeypatch.setattr(pdfacts, name, broken(name))
    failed = damage.read(cases.three_pages().data).failed
    for name in names:
        assert any(f"{name}: KeyError" in one or f"{name} v" in one for one in failed), name
    for rules in ("v1", "v2", "v3"):
        for name in ("glyphs", "words", "lines"):
            for label in ("", "small limits, ", "late, "):
                assert any(one.startswith(f"{label}{name} {rules}: KeyError") for one in failed)
    assert "text of" not in "".join(failed)


def broken(name: str):
    def reader(*given, **named):
        raise KeyError("a text of the document")

    reader.__name__ = name
    return reader


def test_a_deadline_that_is_not_held_is_a_fault(monkeypatch):
    monkeypatch.setattr(pdfacts, "words", lambda *given, **named: ())
    pdfacts.words.__name__ = "words"
    failed = damage.read(cases.three_pages().data).failed
    assert failed == [f"late, words v{n}: given after the deadline" for n in (1, 2, 3)]


def test_pixels_have_a_digest_of_their_own():
    with pdfacts.open(cases.red_rectangle().data) as document:
        bitmap = document.pages[0].render()
    other = dataclasses.replace(bitmap, data=bytes(len(bitmap.data)))
    with pdfacts.open(cases.red_rectangle().data) as document:
        wider = document.pages[0].render(scale=2)
    digests = []
    for result in (bitmap, other, wider):
        reading = damage.Reading()
        reading.call("render", lambda given=result: given)
        digests.append(reading.digests())
    one, two, three = digests
    assert one["facts"] == two["facts"]
    assert one["pixels"] != two["pixels"]
    # The size of what was rendered is a fact.
    assert one["facts"] != three["facts"]


@pytest.mark.parametrize(
    "error",
    [
        pdfacts.LimitExceededError(limit="max_pages", allowed=1, found=3),
        pdfacts.DamagedFileError(detail="bad"),
    ],
)
def test_another_error_after_the_deadline_is_a_fault(monkeypatch, error):
    def fields(document):
        raise error

    monkeypatch.setattr(pdfacts, "fields", fields)
    (fault,) = damage.read(cases.three_pages().data).failed
    assert fault == f"late, fields: {type(error).__name__} after the deadline"


def test_a_page_loaded_after_the_deadline_is_a_fault(monkeypatch):
    late = pdfacts.Document._page

    def page(document, *given):
        document._deadline, kept = (lambda: None), document._deadline
        try:
            return late(document, *given)
        finally:
            document._deadline = kept

    monkeypatch.setattr(pdfacts.Document, "_page", page)
    assert "late, page: given after the deadline" in damage.read(cases.three_pages().data).failed


def test_a_deadline_that_is_over_too_early_is_a_fault(monkeypatch):
    def early(seconds, *given):
        def check():
            if seconds is not None:
                raise pdfacts.LimitExceededError(limit="deadline_seconds", allowed=1, found=0)

        return check

    monkeypatch.setattr("pdfacts.core.document._deadline", early)
    failed = damage.read(cases.three_pages().data).failed
    assert failed == ["deadline, page: not as without a deadline"]


def test_a_file_that_opens_only_without_a_deadline_is_a_fault(monkeypatch):
    real = pdfacts.open

    def opened(data, limits, now):
        if limits.deadline_seconds is not None:
            raise pdfacts.DamagedFileError(detail="bad")
        return real(data, limits=limits)

    monkeypatch.setattr(damage, "opened_at", opened)
    failed = damage.read(cases.three_pages().data).failed
    assert failed == ["deadline, open: not as without a deadline"]


CHILD = """
import json, os, signal, sys, time
START
for line in sys.stdin:
    number = int(line)
    AHEAD
    print(number, flush=True)
    answer = {"number": number, "source": "ab"[number % 2], "made": "0" * 64}
    answer |= {"facts": "0" * 64, "pixels": "0" * 64}
    answer |= {"opened": 1, "calls": {"given": 1}, "failed": []}
    answer |= {"simd": SIMD_REPORT}
    if number == 4:
        BODY
    print(json.dumps(answer), flush=True)
    AFTER
END
"""


def fake_child(tmp_path, monkeypatch, body: str = "pass", **parts: str) -> None:
    """A child in place of the gate's own, `parts` written into its script."""
    script = CHILD.replace("BODY", body)
    for name in ("start", "ahead", "after", "end"):
        script = script.replace(name.upper(), parts.get(name, "pass"))
    script = script.replace(
        "SIMD_REPORT", parts.get("simd_report", "os.environ.get('JSIMD_FORCENONE')")
    )
    (tmp_path / "child.py").write_text(script)
    monkeypatch.setattr(damage, "__file__", str(tmp_path / "child.py"))


def run(
    monkeypatch, tmp_path, body: str = "pass", scalar: bool = False, **parts: str
) -> dict[int, list[str]]:
    """What the gate finds with this child in place of its own, for each number."""
    fake_child(tmp_path, monkeypatch, body, **parts)
    arguments = argparse.Namespace(seed=1, corpus=Path("nowhere"), jpeg_scalar=scalar)
    results = damage.read_variants(arguments, "ab", [0, 2, 4, 6])
    return {number: result["failed"] for number, result in results.items()}


LATE = "took longer than 3 s"


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("pass", None),
        ("os.kill(os.getpid(), signal.SIGSEGV)", f"ended: {-signal.SIGSEGV}"),
        ("sys.exit(0)", "ended: 0"),
        (f"os._exit({damage.TOO_LARGE})", f"took more than {damage.MEMORY} bytes"),
        ("time.sleep(60)", LATE),
        ("os.close(1); time.sleep(60)", LATE),
        ("sys.stdout.write(json.dumps(answer)); sys.stdout.flush(); time.sleep(60)", LATE),
        ("os.write(1, b'\\xff\\n'); time.sleep(60)", "answered something else"),
        ("while True: os.write(1, b'x' * 65536)", "answered something else"),
        ("answer['number'] = False", "answered something else"),
        ("answer['calls'] = {}", "answered something else"),
        ("answer['facts'] = ''", "answered something else"),
        ("answer['failed'] = [1]", "answered something else"),
        ("answer = [answer]", "answered something else"),
        ("print('{')", "answered something else"),
        ("answer['number'] = 6", "answered something else"),
        ("answer['source'] = 'b'", "answered something else"),
        ("answer['simd'] = 1", "answered something else"),
        ("del answer['simd']", "answered something else"),
    ],
)
def test_a_child_that_ends_is_a_fault_of_its_file(monkeypatch, tmp_path, body, reason):
    monkeypatch.setattr(damage, "SECONDS", 3)
    assert run(monkeypatch, tmp_path, body) == {0: [], 2: [], 4: [reason] if reason else [], 6: []}


@pytest.mark.parametrize(
    ("end", "reason"),
    [
        ("os.write(1, b'{')", "answered something else"),
        ("time.sleep(2); os.close(1); time.sleep(2)", LATE),
        ("os.kill(os.getpid(), signal.SIGKILL)", f"ended: {-signal.SIGKILL}"),
        ("sys.exit(3)", "ended: 3"),
        ("time.sleep(60)", LATE),
        ("print('{', flush=True)", "answered without a question"),
    ],
)
def test_a_child_that_ends_badly_after_its_last_file(monkeypatch, tmp_path, end, reason):
    monkeypatch.setattr(damage, "SECONDS", 3)
    found = run(monkeypatch, tmp_path, end=end)
    assert found == {0: [], 2: [], 4: [], 6: [f"after it the child {reason}"]}


@pytest.mark.parametrize(
    ("part", "reason"),
    [
        ({"after": "if number == 2: os.kill(os.getpid(), signal.SIGKILL)"}, "ended: -9"),
        ({"after": "if number == 2: sys.exit(0)"}, "ended: 0"),
        ({"ahead": "if number == 4 and files: time.sleep(60)", "after": "files = 1"}, LATE),
    ],
)
def test_a_child_that_ends_between_two_files(monkeypatch, tmp_path, part, reason):
    """The next file was not begun: it is read by a new child, and is not to blame."""
    monkeypatch.setattr(damage, "SECONDS", 3)
    found = run(monkeypatch, tmp_path, start="files = 0", **part)
    assert found == {0: [], 2: [f"after it the child {reason}"], 4: [], 6: []}


def test_a_line_longer_than_an_answer_is_no_answer(monkeypatch, tmp_path):
    monkeypatch.setattr(damage, "LONGEST_ANSWER", 2000)
    found = run(monkeypatch, tmp_path, "answer = dict(answer, failed=['x' * 2000])")
    assert found == {0: [], 2: [], 4: ["answered something else"], 6: []}


def test_what_comes_with_an_answer_is_a_fault(monkeypatch, tmp_path):
    body = "os.write(1, (json.dumps(answer) + '\\n5\\n').encode()); time.sleep(60)"
    found = run(monkeypatch, tmp_path, body)
    assert found == {0: [], 2: [], 4: ["answered something else"], 6: []}


def test_a_child_that_cannot_begin(monkeypatch, tmp_path):
    with pytest.raises(RuntimeError, match="a new child ended: 1 before its first file"):
        run(monkeypatch, tmp_path, start="import nothing_of_this_name")


def test_a_scalar_run_starts_its_children_with_the_variable(monkeypatch, tmp_path):
    """--jpeg-scalar: every child starts with JSIMD_FORCENONE=1, whatever the
    gate's own environment holds; the default run's children report unset."""
    monkeypatch.setenv("JSIMD_FORCENONE", "0")
    assert run(monkeypatch, tmp_path, scalar=True) == {0: [], 2: [], 4: [], 6: []}
    monkeypatch.delenv("JSIMD_FORCENONE")
    assert run(monkeypatch, tmp_path) == {0: [], 2: [], 4: [], 6: []}


def test_a_scalar_child_without_the_variable_refuses_the_run(monkeypatch, tmp_path):
    with pytest.raises(
        damage.Refused,
        match="JSIMD_FORCENONE is unset in the child, the run is the scalar one",
    ):
        run(monkeypatch, tmp_path, scalar=True, simd_report="None")


def test_a_default_child_with_the_variable_refuses_the_run(monkeypatch, tmp_path):
    """A variable inherited from the environment is refused: the receipt could
    not say which mode it holds."""
    with pytest.raises(
        damage.Refused,
        match="JSIMD_FORCENONE is '1' in the child, the run is the default one",
    ):
        run(monkeypatch, tmp_path, simd_report='"1"')


def test_a_default_run_refuses_an_inherited_variable(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(damage, "sources", lambda corpus: iter(FILES))
    monkeypatch.setenv("JSIMD_FORCENONE", "1")
    out = tmp_path / "one.json"
    assert damage.main(["--commit", "a" * 40, "--out", str(out), "--count", "3"]) == 2
    assert not out.exists()
    assert "--jpeg-scalar" in capsys.readouterr().err


def test_a_refused_child_ends_the_run_without_a_receipt(monkeypatch, tmp_path, capsys):
    # Sources of the names the fake child answers with.
    monkeypatch.setattr(damage, "sources", lambda corpus: iter([("a", b"x"), ("b", b"y")]))
    fake_child(tmp_path, monkeypatch, simd_report="None")
    out = tmp_path / "one.json"
    given = ["--commit", "a" * 40, "--out", str(out), "--count", "3", "--jpeg-scalar"]
    assert damage.main(given) == 2
    assert not out.exists()
    assert "JSIMD_FORCENONE" in capsys.readouterr().err


def test_no_child_is_left(monkeypatch, tmp_path):
    """Whatever ends the reading, an interrupt too, the child ends with it."""
    begun = []
    real = damage.Child.begin

    def begin(self, number):
        real(self, number)
        begun.append(self._process)
        if number == 2:
            raise KeyboardInterrupt

    monkeypatch.setattr(damage.Child, "begin", begin)
    with pytest.raises(KeyboardInterrupt):
        run(monkeypatch, tmp_path)
    assert {process.returncode for process in begun} == {-9}
    assert all(process.stdin.closed and process.stdout.closed for process in begun)


@pytest.mark.parametrize(
    "part",
    [
        {"end": "os.close(1); held = bytearray(os.urandom(200 << 20)); time.sleep(60)"},
        {
            "after": "if number == 6:\n"
            "        held = bytearray(os.urandom(200 << 20))\n"
            "        while True: os.write(1, b' '); time.sleep(0.05)"
        },
    ],
)
def test_memory_is_looked_at_whatever_the_child_writes(monkeypatch, tmp_path, part):
    monkeypatch.setattr(damage, "SECONDS", 20)
    monkeypatch.setattr(damage, "MEMORY", 150 << 20)
    found = run(monkeypatch, tmp_path, **part)
    assert found == {
        0: [],
        2: [],
        4: [],
        6: [f"after it the child took more than {150 << 20} bytes"],
    }


def test_memory_that_is_held_in_one_call_is_seen_from_outside(monkeypatch, tmp_path):
    """The child of this test does not look at its own memory."""
    monkeypatch.setattr(damage, "SECONDS", 20)
    monkeypatch.setattr(damage, "MEMORY", 150 << 20)
    found = run(monkeypatch, tmp_path, "held = bytearray(os.urandom(200 << 20)); time.sleep(60)")
    assert found == {0: [], 2: [], 4: [f"took more than {150 << 20} bytes"], 6: []}


@pytest.mark.parametrize("where", ["read", "digests"])
def test_memory_that_is_taken_and_given_back(tmp_path, where):
    """The largest size counts, though no one looks at the moment it is reached."""
    (tmp_path / "small.py").write_text(
        f"import sys; sys.path.insert(0, {str(ROOT / 'bench' / 'gates')!r})\n"
        "import damage, argparse\n"
        "damage.sources = lambda corpus: iter([('a', b'x')])\n"
        "damage.variant = lambda files, seed, number: ('a', b'x')\n"
        "damage.time.sleep = lambda seconds, real=damage.time.sleep: real(3600)\n"
        "class Reading(damage.Reading):\n"
        "    def digests(self):\n"
        f"        bytearray({200 << 20 if where == 'digests' else 0})\n"
        "        return super().digests()\n"
        "def read(data):\n"
        f"    bytearray({200 << 20 if where == 'read' else 0})\n"
        "    reading = Reading()\n"
        "    reading.call('open', int)\n"
        "    return reading\n"
        "damage.read = read\n"
        "damage.MEMORY = damage.peak() + (50 << 20)\n"
        "sys.exit(damage.child(argparse.Namespace(corpus=None, seed=1)))\n"
    )
    # The child is started from a small process of its own, not from pytest: on
    # Linux a child's peak can include the memory of its parent's address space
    # before exec, so the 200 MiB would not pass pytest's size (#255).
    (tmp_path / "parent.py").write_text(
        f"import sys; sys.path.insert(0, {str(ROOT / 'bench' / 'gates')!r})\n"
        "import argparse, json, damage\n"
        "from pathlib import Path\n"
        f"damage.__file__ = {str(tmp_path / 'small.py')!r}\n"
        "arguments = argparse.Namespace(seed=1, corpus=Path('nowhere'), jpeg_scalar=False)\n"
        "print(json.dumps(damage.read_variants(arguments, 'a', [0])))\n"
    )
    done = subprocess.run(
        [sys.executable, str(tmp_path / "parent.py")], capture_output=True, text=True, timeout=120
    )
    assert done.returncode == 0, done.stderr
    results = json.loads(done.stdout.splitlines()[-1])
    assert results["0"]["failed"] == [f"took more than {damage.MEMORY} bytes"]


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
    assert names[:2] == ["a.pdf", "a.pdf decompressed"]
    assert names[2::2] == list(damage.CONSTRUCTED)
    assert names[3::2] == [f"{name} decompressed" for name in damage.CONSTRUCTED]
    assert list(damage.sources(corpus)) == list(damage.sources(corpus))
    (corpus / "a.pdf").write_bytes(b"other")
    with pytest.raises(SystemExit, match="SHA-256"):
        list(damage.sources(corpus))


def entry(**changes) -> dict:
    whole = {"variant_count": 2, "opened_count": 1, "calls": {"given": 3}}
    return whole | {"made": "a", "facts": "b", "pixels": "c", "failed": []} | changes


def test_when_it_fails():
    assert damage.exit_status({"a": entry()}) == 0
    assert damage.exit_status({"a": entry(), "b": entry(opened_count=0)}) == 0
    assert damage.exit_status({"a": entry(), "b": entry(failed=["3 ended: -11"])}) == 1
    # A run that only refuses shows nothing.
    assert damage.exit_status({"a": entry(opened_count=0)}) == 1


@pytest.mark.filterwarnings("ignore::UserWarning")
def test_a_run_and_its_comparison(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(damage, "sources", lambda corpus: iter(FILES))

    def children(arguments, names, numbers):
        results = {}
        for number in numbers:
            _, data = damage.variant(FILES, arguments.seed, number)
            reading = damage.read(data)
            results[number] = {
                "made": hashlib.sha256(data).hexdigest(),
                **reading.digests(),
                "opened": reading.opened,
                "calls": reading.tally,
                "failed": reading.failed,
            }
        return results

    monkeypatch.setattr(damage, "read_variants", children)
    paths = [str(tmp_path / name) for name in ("one.json", "two.json", "other.json")]
    for path, seed in zip(paths, ("1", "1", "2"), strict=True):
        given = ["--commit", "a" * 40, "--out", path, "--count", "20", "--seed", seed]
        assert damage.main(given) == 0
    assert "20 damaged files of 2 sources" in capsys.readouterr().out
    receipt = json.loads(Path(paths[0]).read_text())
    assert receipt["seed"] == 1
    assert receipt["environment"]["jpeg_simd"] == "default"
    assert sum(one["variant_count"] for one in receipt["files"].values()) == 20
    assert compare.main(paths[:2]) == 0
    assert compare.main([paths[0], paths[2]]) == 1
    receipt["files"]["text"]["failed"] = ["1 ended: -11"]
    Path(paths[2]).write_text(json.dumps(receipt))
    assert compare.main([paths[0], paths[2]]) == 1
    scalar = str(tmp_path / "scalar.json")
    again = str(tmp_path / "scalar-two.json")
    for path in (scalar, again):
        given = ["--commit", "a" * 40, "--out", path, "--count", "20", "--jpeg-scalar"]
        assert damage.main(given) == 0
    written = json.loads(Path(scalar).read_text())
    assert written["environment"]["jpeg_simd"] == "scalar"
    assert compare.main([scalar, again]) == 0
    assert compare.main([paths[0], scalar]) == 2
    assert "jpeg_simd" in capsys.readouterr().err


def test_a_worker_that_raises_ends_the_run(monkeypatch, tmp_path):
    def raising(arguments, names, numbers):
        raise OSError("no process could be started")

    monkeypatch.setattr(damage, "sources", lambda corpus: iter(FILES))
    monkeypatch.setattr(damage, "read_variants", raising)
    out = tmp_path / "one.json"
    with pytest.raises(OSError, match="no process"):
        damage.main(["--commit", "a" * 40, "--out", str(out), "--count", "3"])
    assert not out.exists()


def test_one_variant_is_written(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(damage, "sources", lambda corpus: iter(FILES))
    out = tmp_path / "one.pdf"
    assert damage.main(["--variant", "7", "--write", str(out)]) == 0
    assert out.read_bytes() == damage.variant(FILES, 1, 7)[1]
    assert capsys.readouterr().out.startswith("text: ")


def test_the_peak_is_in_bytes():
    assert 10 << 20 < damage.peak() < 64 << 30


def test_a_run_that_lost_a_file_ends_without_a_receipt(monkeypatch, tmp_path):
    monkeypatch.setattr(damage, "sources", lambda corpus: iter(FILES))
    monkeypatch.setattr(damage, "read_variants", lambda arguments, names, numbers: {})
    out = tmp_path / "one.json"
    with pytest.raises(RuntimeError, match="not every file"):
        damage.main(["--commit", "a" * 40, "--out", str(out), "--count", "3"])
    assert not out.exists()
