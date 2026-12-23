"""The gate of damaged files: what pdfacts does with files broken at random.

Files are made from the corpus and from tests/synthetic, each as it is and with
its streams decompressed, and changed by a seed: the value of a known key
replaced, bytes overwritten, removed or cut off, a word of a content or a font
replaced. Every public reader, recover(), decrypt() and an edit session run on
each file, without limits, with small ones and with a deadline that has passed.

No damaged file is stored: the seed and the number of a variant make it again
(--variant N --write PATH). The files run in child processes, so that a crash
ends one of them and not the gate. The receipt holds, for each source, what the
readers gave as counts and one digest; it holds no value and no text of a
document.

Exit status 1 when a call raises what is not a PdfactsError, when a child ends
by a signal, takes longer than SECONDS over a file or more than MEMORY, or when
no damaged file could be opened, which would show nothing; 0 otherwise. A pass
says that these files found no fault, not that none exists. Run from the
repository root:

    uv run python bench/gates/damage.py --commit SHA --out PATH [--count N] [--seed N]
"""

from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import io
import json
import os
import platform
import random
import re
import resource
import subprocess
import sys
import threading
import time
import traceback
import warnings
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path

import pikepdf

import pdfacts
from pdfacts import TextRules, Unknown

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "bench"), str(ROOT / "tests")]

from gates.m4a import commit_argument  # noqa: E402
from synthetic import cases  # noqa: E402

MANIFEST = ROOT / "bench" / "corpus" / "manifest.csv"
# Larger corpus files are left out: they would take most of the time.
LARGEST = 300_000
# The pages of a file that are read.
PAGES = 2
# What a file may take, in seconds and in bytes of the child that reads it.
SECONDS = 120
MEMORY = 2 << 30
# The exit status of a child that took more than MEMORY.
TOO_LARGE = 77

KEYS = (
    b"AP AS Annots BBox BaseFont BitsPerComponent C CA CF Catalog CharProcs ColorSpace Colors"
    b" Columns Contents Count CropBox D DA DR DW Decode DecodeParms DescendantFonts Differences"
    b" Encoding Encrypt Encryption ExtGState F FT Ff Fields Filter First FirstChar Flags Font"
    b" FontBBox FontDescriptor FontFile FontFile2 FontFile3 FontMatrix Group Height ID Index"
    b" JS Kids LastChar Length Length1 Matrix MediaBox N Names Next O Off OpenAction Opt P Pages"
    b" Parent Predictor Prev R Rect Resources Root Rotate S SMask Size StmF StrF Subtype T TU"
    b" ToUnicode Type U UserUnit V W Widths Width XObject XRefStm Yes ca"
).split()
# A key and its value as written, where that is one token or a flat array.
ENTRY = re.compile(
    rb"/(?:" + rb"|".join(KEYS) + rb")\b[ \r\n]*"
    rb"(\d{1,10} \d{1,5} R|\[[^\[\]]{0,400}\]|<[0-9A-Fa-f]{0,400}>|\([^()\\]{0,400}\)"
    rb"|/[^\s/<>\[\]()%]{1,100}|[-+.\d]{1,40}|true|false|null)"
)
VALUES = (
    b"null true false 0 1 -1 2 3 .5 -.5 1e5 255 256 65536 2147483647 2147483648 -2147483649"
    b" 4294967296 99999999999999999999 0.00000000000000000001 /X / /FlateDecode /LZWDecode"
    b" /Identity-H /Pattern () (x) <> <FF> <FEFF00> [] [0] [null] [[]] [/X] [(x)] <<>> <</X/X>>"
).split() + [
    b"1 0 R",
    b"3 0 R",
    b"5 0 R",
    b"9 1 R",
    b"99999 0 R",
    b"[0 0 0 0]",
    b"[1 0 0 1 0 0]",
    b"[1 0 0 1 1e30 0]",
    b"[3 0 R 3 0 R]",
    b"[" * 300,
]
STREAM = re.compile(rb"stream\r?\n(.*?)endstream", re.DOTALL)
WORD = re.compile(rb"[^\s]+")
WORDS = (
    b"q Q cm Do BT ET Tf Tj TJ ' \" Td TD Tm T* Tr Tz TL Ts Tc Tw gs cs CS sc scn SCN rg RG g k"
    b" re m l c h W n f f* S B b BI ID EI BDC BMC EMC sh d0 d1 BX EX 0 1 -1 1e9 .001 99999999999"
    b" /X /F1 /P [ ] << >> ( ) < > <00> (x) [(a)-9(b)] % \x0b \x80 begincmap endcmap beginbfchar"
    b" endbfchar beginbfrange usefont def dup eexec endcodespacerange"
).split()


def sources(corpus: Path) -> Iterator[tuple[str, bytes]]:
    """The files that are damaged, with their names; the order is part of what a
    variant's number means."""
    with MANIFEST.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        if int(row["bytes"]) > LARGEST:
            continue
        data = (corpus / row["file"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise SystemExit(f"{row['file']}: the SHA-256 is not {row['sha256']}")
        yield row["file"], data
        yield f"{row['file']} decompressed", decompressed(data)
    for name in CONSTRUCTED:
        data = getattr(cases, name)().data
        yield name, data


CONSTRUCTED = (
    "an_image_in_an_appearance",
    "an_inline_image",
    "appearance_turned_by_its_matrix",
    "forms_nested_two_deep",
    "incremental_update",
    "linearized",
    "media_box_and_rotation_on_pages",
    "one_image_in_a_form_drawn_twice",
    "paths_and_images_in_drawing_order",
    "three_pages",
    "update_in_a_cross_reference_stream",
    "verdana_text",
)


def decompressed(data: bytes) -> bytes:
    """The file with its streams and object streams written out, so that a change
    can meet their content; without encryption."""
    out = io.BytesIO()
    with pikepdf.open(io.BytesIO(data)) as pdf:
        pdf.save(
            out,
            compress_streams=False,
            stream_decode_level=pikepdf.StreamDecodeLevel.generalized,
            object_stream_mode=pikepdf.ObjectStreamMode.disable,
            encryption=False,
            deterministic_id=True,
        )
    return out.getvalue()


def replaced(data: bytes, start: int, end: int, new: Sequence[bytes], dice: random.Random) -> bytes:
    """`data` with one of `new` in place of start:end; mostly one that fits, filled
    up with spaces, so that the offsets of the file still hold."""
    fitting = [value for value in new if len(value) <= end - start]
    if fitting and dice.random() < 0.8:
        return data[:start] + dice.choice(fitting).ljust(end - start) + data[end:]
    return data[:start] + dice.choice(new) + data[end:]


def with_value(data: bytes, dice: random.Random) -> bytes:
    found = list(ENTRY.finditer(data))
    if not found:
        return with_bytes(data, dice)
    start, end = dice.choice(found).span(1)
    return replaced(data, start, end, VALUES, dice)


def with_word(data: bytes, dice: random.Random) -> bytes:
    """One word of a stream replaced, or taken out."""
    streams = list(STREAM.finditer(data))
    if not streams:
        return with_value(data, dice)
    start, end = dice.choice(streams).span(1)
    words = list(WORD.finditer(data, start, end))
    if not words:
        return with_value(data, dice)
    return replaced(data, *dice.choice(words).span(), [*WORDS, b""], dice)


def with_bytes(data: bytes, dice: random.Random) -> bytes:
    at = dice.randrange(len(data))
    size = dice.randint(1, 16)
    return data[:at] + dice.randbytes(size) + data[at + size :]


def without_part(data: bytes, dice: random.Random) -> bytes:
    at = dice.randrange(len(data))
    if dice.random() < 0.3:
        return data[:at]
    return data[:at] + data[at + dice.randint(1, 200) :]


CHANGES = (with_value, with_value, with_value, with_word, with_word, with_bytes, without_part)


def variant(files: Sequence[tuple[str, bytes]], seed: int, number: int) -> tuple[str, bytes]:
    """The damaged file of this number, with the name of its source."""
    name, data = files[number % len(files)]
    dice = random.Random(f"{seed} {number}")
    for _ in range(dice.randint(1, 3)):
        data = dice.choice(CHANGES)(data, dice) or b"%"
    return name, data


SMALL = pdfacts.Limits(
    max_objects=200,
    max_pages=3,
    max_items_per_page=50,
    max_forms_per_page=2,
    max_render_pixels=10_000,
)
# The words are read for the lines, and V2's glyphs are V3's.
TEXT = (
    (pdfacts.glyphs, TextRules.V1),
    (pdfacts.lines, TextRules.V1),
    (pdfacts.glyphs, TextRules.V2),
    (pdfacts.lines, TextRules.V3),
)
LATE = pdfacts.Limits(deadline_seconds=1e-9)


class Reading:
    """What the calls on one damaged file gave."""

    def __init__(self) -> None:
        self.opened = 0
        self.tally: collections.Counter[str] = collections.Counter()
        self.failed: list[str] = []
        self._digest = hashlib.sha256()

    def call(self, name: str, function: Callable[[], object], *, timed: bool = False) -> object:
        """The result of a call, None where it raised. `timed` for one that ends by
        the clock: it has to end properly, but not the same way everywhere."""
        result = None
        try:
            result = function()
        except pdfacts.PdfactsError as error:
            # The message may hold a text of the document: the digest alone gets it.
            kind, told = type(error).__name__, str(error)
        except Exception as error:
            last = traceback.extract_tb(error.__traceback__)[-1]
            where = f"{Path(last.filename).name}:{last.lineno}"
            kind = told = f"{type(error).__name__} at {where}"
            self.failed.append(f"{name}: {kind}")
        else:
            kind = f"unknown {result.reason.value}" if isinstance(result, Unknown) else "given"
            # A document or a page is no value: its repr is an address.
            told = "" if isinstance(result, (pdfacts.Document, pdfacts.Page)) else repr(result)
        if not timed:
            self.tally[kind] += 1
            self._digest.update(f"{name}\n{kind}\n{told}\n".encode("utf-8", "surrogatepass"))
        return result

    def hexdigest(self) -> str:
        return self._digest.hexdigest()


def read(data: bytes) -> Reading:
    """Every public reader and writer on `data`."""
    reading = Reading()
    read_document(reading, "", data, None)
    read_document(reading, "small limits, ", data, SMALL)
    read_document(reading, "late, ", data, LATE, timed=True)
    # What is written is not compared: the ID and the salts of a file are its own.
    for name, function in (
        ("recover", lambda: pdfacts.recover(data).warnings),
        ("decrypt", lambda: pdfacts.decrypt(data).page_count),
        ("session", lambda: session(data).page_count),
        ("small limits, recover", lambda: pdfacts.recover(data, limits=SMALL).warnings),
    ):
        reading.call(name, function)
    return reading


def session(data: bytes) -> pdfacts.Edited:
    return pdfacts.EditSession(data).add(pdfacts.Rewrite()).apply()


def read_document(
    reading: Reading,
    label: str,
    data: bytes,
    limits: pdfacts.Limits | None,
    *,
    timed: bool = False,
) -> None:
    def call(name: str, function: Callable[[], object]) -> object:
        return reading.call(label + name, function, timed=timed)

    document = call("open", lambda: pdfacts.open(data, limits=limits))
    if document is None:
        return
    if not label:
        reading.opened = 1
    pages = call("page_count", lambda: document.page_count)
    call("inspect", lambda: pdfacts.inspect(document))
    call("scripts", lambda: pdfacts.scripts(document, max_bytes=10_000))
    call("fields", lambda: pdfacts.fields(document))
    for index in range(min(PAGES, pages or 0)):
        page = call("page", lambda i=index: document.pages[i])
        if page is None:
            continue
        call("geometry", lambda p=page: (p.ref, p.geometry))
        call("widgets", lambda i=index: pdfacts.widgets(document, i))
        call("annotations", lambda i=index: pdfacts.annotations(document, i))
        call("paths", lambda i=index: pdfacts.paths(document, i))
        call("images", lambda i=index: pdfacts.images(document, i))
        for reader, rules in TEXT:
            call(
                f"{reader.__name__} {rules.value}",
                lambda f=reader, i=index, r=rules: f(document, i, rules=r),
            )
        call("render", lambda p=page: p.render(scale=0.25) and None)
    call("warnings", lambda: document.warnings)
    call("close", document.close)


def peak() -> int:
    """The largest size this process had, in bytes."""
    found = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return found if sys.platform == "darwin" else found * 1024


def child(arguments: argparse.Namespace) -> int:
    """Read every `step`th variant from `first` on; one line before each, one after."""

    def watch() -> None:
        while peak() <= MEMORY:
            time.sleep(0.05)
        os._exit(TOO_LARGE)

    threading.Thread(target=watch, daemon=True).start()
    warnings.simplefilter("ignore")
    files = list(sources(arguments.corpus))
    for number in range(arguments.first, arguments.count, arguments.step):
        print(json.dumps({"begun": number}), flush=True)
        name, data = variant(files, arguments.seed, number)
        reading = read(data)
        done = {
            "source": name,
            "made": hashlib.sha256(data).hexdigest(),
            "facts": reading.hexdigest(),
            "opened": reading.opened,
            "calls": reading.tally,
            "failed": reading.failed,
        }
        print(json.dumps({"done": number, "result": done}), flush=True)
    return 0


def run_child(
    arguments: argparse.Namespace, first: int, step: int, results: dict[int, dict]
) -> None:
    """The variants from `first` on, in steps; a new child after one that ended."""
    while first < arguments.count:
        command = [sys.executable, __file__, "--child", "--first", str(first), "--step", str(step)]
        command += ["--count", str(arguments.count), "--seed", str(arguments.seed)]
        command += ["--corpus", str(arguments.corpus)]
        begun = None
        with subprocess.Popen(command, stdout=subprocess.PIPE, text=True, bufsize=1) as process:
            late = threading.Event()

            def stop(process=process, late=late) -> None:
                late.set()
                process.kill()

            while True:
                timer = threading.Timer(SECONDS, stop)
                timer.start()
                line = process.stdout.readline()
                timer.cancel()
                if not line:
                    break
                told = json.loads(line)
                if "begun" in told:
                    begun = told["begun"]
                else:
                    results[told["done"]] = told["result"]
                    begun = None
            status = process.wait()
        if begun is None:
            if status:
                raise RuntimeError(f"a child ended with status {status} between two files")
            return
        if late.is_set():
            reason = f"took longer than {SECONDS} s"
        elif status == TOO_LARGE:
            reason = f"took more than {MEMORY} bytes"
        else:
            reason = f"ended: {status}"
        results[begun] = {"failed": [reason], "opened": 0, "calls": {}, "made": "", "facts": ""}
        first = begun + step


def gathered(files: Sequence[tuple[str, bytes]], results: dict[int, dict]) -> dict[str, dict]:
    """The results of the variants by their source."""
    entries: dict[str, dict] = {}
    for number, result in sorted(results.items()):
        name = files[number % len(files)][0]
        entry = entries.setdefault(
            name,
            {
                "variant_count": 0,
                "opened_count": 0,
                "calls": collections.Counter(),
                "made": hashlib.sha256(),
                "facts": hashlib.sha256(),
                "failed": [],
            },
        )
        entry["variant_count"] += 1
        entry["opened_count"] += result["opened"]
        entry["calls"].update(result["calls"])
        entry["made"].update(result["made"].encode())
        entry["facts"].update(result["facts"].encode())
        entry["failed"] += [f"{number} {reason}" for reason in result["failed"]]
    for entry in entries.values():
        entry["calls"] = dict(sorted(entry["calls"].items()))
        entry["made"], entry["facts"] = entry["made"].hexdigest(), entry["facts"].hexdigest()
    return entries


def exit_status(entries: dict[str, dict]) -> int:
    failed = any(entry["failed"] for entry in entries.values())
    return 1 if failed or not any(entry["opened_count"] for entry in entries.values()) else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The gate of damaged files.")
    parser.add_argument("--commit", type=commit_argument, metavar="SHA")
    parser.add_argument("--out", type=Path, help="the receipt to write")
    parser.add_argument("--count", type=int, default=600, help="how many files are made")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--corpus", type=Path, default=ROOT / "bench" / "corpus" / "files")
    parser.add_argument("--variant", type=int, help="write the file of this number and stop")
    parser.add_argument("--write", type=Path, help="where to, with --variant")
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--first", type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument("--step", type=int, default=1, help=argparse.SUPPRESS)
    arguments = parser.parse_args(argv)
    if arguments.child:
        return child(arguments)
    files = list(sources(arguments.corpus))
    if arguments.variant is not None:
        if arguments.write is None:
            parser.error("--variant needs --write")
        name, data = variant(files, arguments.seed, arguments.variant)
        arguments.write.write_bytes(data)
        print(f"{name}: {len(data)} bytes, SHA-256 {hashlib.sha256(data).hexdigest()}")
        return 0
    if arguments.commit is None or arguments.out is None:
        parser.error("a run needs --commit and --out")

    results: dict[int, dict] = {}
    workers = min(4, os.cpu_count() or 1)
    started = time.perf_counter()
    threads = [
        threading.Thread(target=run_child, args=(arguments, first, workers, results))
        for first in range(workers)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    seconds = round(time.perf_counter() - started, 1)
    if len(results) != arguments.count:
        print(f"{len(results)} of {arguments.count} files were read", file=sys.stderr)
        return 1

    entries = gathered(files, results)
    receipt = {
        "gate": "damage",
        "environment": {
            "commit": arguments.commit,
            "date": datetime.now(UTC).isoformat(timespec="seconds"),
            "engine_info": pdfacts.engine_info().as_dict(),
            "machine": platform.machine(),
            "platform": platform.platform(),
            "python": platform.python_version(),
        },
        "seed": arguments.seed,
        "errors": {},
        "files": entries,
        "partial": False,
        "seconds": seconds,
    }
    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    arguments.out.write_text(json.dumps(receipt, indent=1, sort_keys=True) + "\n", encoding="utf-8")

    calls: collections.Counter[str] = collections.Counter()
    for name, entry in entries.items():
        calls.update(entry["calls"])
        for reason in entry["failed"]:
            print(f"FAILED {name}: {reason}")
    opened = sum(entry["opened_count"] for entry in entries.values())
    print(f"{arguments.count} damaged files of {len(entries)} sources, {opened} opened; calls:")
    for kind, count in calls.most_common():
        print(f"  {count} {kind}")
    print(f"{seconds} s, seed {arguments.seed}; receipt {arguments.out}")
    return exit_status(entries)


if __name__ == "__main__":
    raise SystemExit(main())
