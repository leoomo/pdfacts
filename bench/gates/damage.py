"""The gate of damaged files: what pdfacts does with files broken at random.

Files are made from the corpus and from tests/synthetic, each as it is and with
its streams decompressed, and changed by a seed: the value of a known key
replaced, bytes overwritten, removed or cut off, a word of a content or a font
replaced. Every public reader, recover(), decrypt() and an edit session run on
each file without limits and with small ones, and every reader again after its
deadline.

No damaged file is stored: the seed and the number of a variant make it again
(--variant N --write PATH). The files are read in child processes, one question
and one answer for each file, so that a crash ends a child and not the gate, and
is told of its file. What a child writes to its standard error is dropped: it may
hold a text of a document. The receipt holds, for each source, what the
readers gave as counts and a digest, and a digest of the pixels rendered; it holds
no value and no text of a document.

The platforms may decode the JPEG of a damaged file differently: PDFium's
libjpeg-turbo reads its pixels with SIMD instructions where it can, and the SIMD
and scalar decoders differ by a pixel in places. The opt-in scalar run
(--jpeg-scalar) starts every child, on the host and in the containers alike,
with JSIMD_FORCENONE=1 in its environment, so libjpeg-turbo decodes scalar and
the platforms agree on the decoded pixels. The variable is set only in the
environment a child starts with, never on library import and never in the
caller's environment, and its effect is process-wide: everything in such a
child that decodes JPEG decodes scalar, which can cost time. Each child answers
with the value the variable has for it, and the run refuses a child that
reports another mode than the run asks for; a default run refuses an
environment that already sets the variable, for its children would inherit it.
The receipt records the mode as jpeg_simd, default or scalar; the receipts of
the scalar run are kept apart (bench/gates/run.py --jpeg-scalar), and
compare.py refuses receipts whose modes differ or are not recorded. Nothing
else changes: the same seed, the same limits, the same digests, and a
comparison can still fail, as it does on a damaged font.

Exit status 1 when a call raises what is not a PdfactsError, when a reader gives
an answer after its deadline, when a child ends before its answer, takes longer
than SECONDS over a file or more than MEMORY, or when no damaged file could be
opened, which would show nothing; 2 when the run is refused, for the
environment of a mode it cannot keep; 0 otherwise. A pass
says that these files found no fault, not that none exists. Run from the
repository root:

    uv run python bench/gates/damage.py --commit SHA --out PATH [--count N] [--seed N]
        [--jpeg-scalar]
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import csv
import dataclasses
import hashlib
import io
import json
import os
import platform
import random
import re
import resource
import select
import subprocess
import sys
import threading
import time
import traceback
import unittest.mock
import warnings
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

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
# What a child may write as one line, in bytes.
LONGEST_ANSWER = 1 << 20
# How often the memory of a child is looked at, in seconds.
LOOK = 0.25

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
# Beyond the 32 bits PDFium keeps of a number, and beyond a float.
WORDS += [b"1" + b"0" * 40 + b".", b"1" + b"0" * 400 + b"."]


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
        yield f"{name} decompressed", decompressed(data)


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
    name, sound = files[number % len(files)]
    dice = random.Random(f"{seed} {number}")
    data = sound
    # A change can put back what was there.
    while data == sound:
        for _ in range(dice.randint(1, 3)):
            data = dice.choice(CHANGES)(data, dice) or b"%"
    return name, data


# Of the file made, of what the readers gave, and of what was rendered.
DIGESTS = ("made", "facts", "pixels")
# The variable that makes libjpeg-turbo decode JPEG scalar, set in the
# environment every child of a --jpeg-scalar run starts with (#345). Its
# presence alone counts, whatever the value, so the default run needs it unset.
JPEG_FORCENONE = "JSIMD_FORCENONE"
# The modes of a run, and the value each child must report: the default run
# needs the variable unset, the scalar run sets it to 1. Recorded in the
# receipt as jpeg_simd.
MODES = {"default": None, "scalar": "1"}

SMALL = pdfacts.Limits(
    max_objects=200,
    max_pages=3,
    max_items_per_page=50,
    max_forms_per_page=2,
    max_render_pixels=10_000,
)


class Reading:
    """What the calls on one damaged file gave."""

    def __init__(self) -> None:
        self.opened = 0
        # Whether the first page could be read, without a deadline.
        self.first_page = False
        self.tally: collections.Counter[str] = collections.Counter()
        self.failed: list[str] = []
        self._facts = hashlib.sha256()
        # The pixels of what was rendered are no facts, and are compared apart.
        self._pixels = hashlib.sha256()

    def call(self, name: str, function: Callable[[], object], *, late: bool = False) -> object:
        """The result of a call, None where it raised; `late` for one that has to
        raise because its deadline is over."""
        result = None
        try:
            result = function()
        except pdfacts.PdfactsError as error:
            if isinstance(error, pdfacts.LimitExceededError) and error.limit == "deadline_seconds":
                late = False
            # The message may hold a text of the document: the digest alone gets it.
            kind, told = type(error).__name__, str(error)
        except Exception as error:
            last = traceback.extract_tb(error.__traceback__)[-1]
            where = f"{Path(last.filename).name}:{last.lineno}"
            kind = told = f"{type(error).__name__} at {where}"
            self.failed.append(f"{name}: {kind}")
        else:
            kind = f"unknown {result.reason.value}" if isinstance(result, Unknown) else "given"
            if isinstance(result, pdfacts.Bitmap):
                self._pixels.update(hashlib.sha256(result.data).digest())
            told = told_by(result)
        if late:
            self.failed.append(f"{name}: {kind} after the deadline")
        self.tally[kind] += 1
        self._facts.update(f"{name}\n{kind}\n{told}\n".encode("utf-8", "surrogatepass"))
        return result

    def digests(self) -> dict[str, str]:
        return {"facts": self._facts.hexdigest(), "pixels": self._pixels.hexdigest()}


def told_by(result: object) -> str:
    """The value of a result as a text, the same on every platform."""
    if isinstance(result, (pdfacts.Document, pdfacts.Page)):
        # No value: its repr is an address.
        return ""
    return repr(result)


def read(data: bytes) -> Reading:
    """Every public reader and writer on `data`."""
    reading = Reading()
    for label, limits in (("", None), ("small limits, ", SMALL)):
        read_document(reading, label, data, limits)
        # What is written is not compared: the ID and the salts of a file are its own.
        for name, function in (
            ("recover", lambda n=limits: pdfacts.recover(data, limits=n).warnings),
            ("decrypt", lambda n=limits: pdfacts.decrypt(data, limits=n).page_count),
            ("session", lambda n=limits: session(data, n).page_count),
        ):
            reading.call(label + name, function)
    read_late(reading, data)
    return reading


def session(data: bytes, limits: pdfacts.Limits | None) -> pdfacts.Edited:
    return pdfacts.EditSession(data).add(pdfacts.Rewrite()).apply(limits=limits)


def of_document(document: pdfacts.Document) -> Iterator[tuple[str, Callable[[], object]]]:
    """The readers of a document as a whole."""
    yield "inspect", lambda: pdfacts.inspect(document)
    yield "scripts", lambda: pdfacts.scripts(document, max_script_bytes=10_000)
    yield "fields", lambda: pdfacts.fields(document)


def of_page(document: pdfacts.Document, index: int) -> Iterator[tuple[str, Callable[[], object]]]:
    """The readers of one page."""
    for reader in (pdfacts.widgets, pdfacts.annotations, pdfacts.paths, pdfacts.images):
        yield reader.__name__, lambda f=reader: f(document, index)
    for rules in TextRules:
        for reader in (pdfacts.glyphs, pdfacts.words, pdfacts.lines):
            yield (
                f"{reader.__name__} {rules.value}",
                lambda f=reader, r=rules: f(document, index, rules=r),
            )


def read_document(reading: Reading, label: str, data: bytes, limits: pdfacts.Limits | None) -> None:
    def call(name: str, function: Callable[[], object]) -> object:
        return reading.call(label + name, function)

    document = call("open", lambda: pdfacts.open(data, limits=limits))
    if document is None:
        return
    if not label:
        reading.opened = 1
    pages = call("page_count", lambda: document.page_count)
    for name, function in of_document(document):
        call(name, function)
    for index in range(min(PAGES, pages or 0)):
        page = call("page", lambda i=index: document.pages[i])
        if page is None:
            continue
        if not label and index == 0:
            reading.first_page = True
        call("geometry", lambda p=page: (p.ref, p.geometry))
        for name, function in of_page(document, index):
            call(name, function)
        call("render", lambda p=page: p.render(scale=0.25))
    call("warnings", lambda: document.warnings)
    call("close", document.close)


def opened_at(data: bytes, limits: pdfacts.Limits, now: list[float]) -> pdfacts.Document:
    """open(), its deadline reading the clock now[0]. The document keeps the
    clock it was opened with; pdfacts has no argument for it (#272)."""
    with unittest.mock.patch("pdfacts.core.document._now", lambda: now[0]):
        return pdfacts.open(data, limits=limits)


def read_late(reading: Reading, data: bytes) -> None:
    """The readers after the deadline, which passes when the file is open: once
    before its first page is loaded, and once after."""
    limits = pdfacts.Limits(deadline_seconds=1)
    for loaded in (False, True):
        now = [0.0]
        document = reading.call("deadline, open", lambda n=now: opened_at(data, limits, n))
        if (document is not None) != bool(reading.opened):
            reading.failed.append("deadline, open: not as without a deadline")
        if document is None:
            return
        with document:
            page = None
            if loaded:
                page = reading.call("deadline, page", lambda d=document: d.pages[0])
                if (page is not None) != reading.first_page:
                    reading.failed.append("deadline, page: not as without a deadline")
            now[0] = 2.0
            if not loaded:
                reading.call("late, page", lambda d=document: d.pages[0], late=True)
                continue
            for name, function in of_document(document):
                reading.call("late, " + name, function, late=True)
            if page is not None:
                for name, function in of_page(document, 0):
                    reading.call("late, " + name, function, late=True)


def peak() -> int:
    """The largest size this process had, in bytes. On Linux it can include
    the memory of the parent's address space before exec, which the gate's
    parent keeps small (#255); on macOS it does not."""
    found = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return found if sys.platform == "darwin" else found * 1024


def child(arguments: argparse.Namespace) -> int:
    """Read the variant of each number that comes in, and answer with one line."""

    def watch() -> None:
        while peak() <= MEMORY:
            time.sleep(0.05)
        os._exit(TOO_LARGE)

    threading.Thread(target=watch, daemon=True).start()
    warnings.simplefilter("ignore")
    files = list(sources(arguments.corpus))
    for line in sys.stdin:
        number = int(line)
        print(number, flush=True)
        name, data = variant(files, arguments.seed, number)
        reading = read(data)
        answer = {
            "number": number,
            "source": name,
            "made": hashlib.sha256(data).hexdigest(),
            # The JPEG mode this child runs in, as its environment has it.
            "simd": os.environ.get(JPEG_FORCENONE),
            **reading.digests(),
            "opened": reading.opened,
            "calls": reading.tally,
            "failed": reading.failed,
        }
        line = json.dumps(answer)
        if peak() > MEMORY:
            # The other thread may not have had its turn.
            os._exit(TOO_LARGE)
        print(line, flush=True)
    return TOO_LARGE if peak() > MEMORY else 0


def resident(process: int) -> int:
    """The bytes of memory a process holds now; 0 when it has ended."""
    if sys.platform == "linux":
        try:
            pages = Path(f"/proc/{process}/statm").read_text().split()[1]
        except (OSError, IndexError):
            return 0
        return int(pages) * os.sysconf("SC_PAGE_SIZE")
    told = subprocess.run(
        ["ps", "-o", "rss=", "-p", str(process)], capture_output=True, text=True, check=False
    )
    return int(told.stdout or 0) * 1024


class Ended(Exception):
    """A child gave no answer; the text says why, and the process has ended."""


class Refused(Exception):
    """A child runs in another JPEG mode than the run asks for; the text says
    which, and no receipt is written."""


class Child:
    """A process that reads the variants it is asked for. It says the number of
    each before it begins with it, and gives one line of JSON when it is done."""

    def __init__(self, arguments: argparse.Namespace) -> None:
        command = [sys.executable, __file__, "--child", "--seed", str(arguments.seed)]
        command += ["--corpus", str(arguments.corpus)]
        self._process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            # The scalar run starts each child with the variable in its
            # environment, before it imports anything; None inherits as before.
            env={**os.environ, JPEG_FORCENONE: "1"} if arguments.jpeg_scalar else None,
        )
        self._read = b""
        # When its memory is looked at next.
        self._look = time.monotonic() + LOOK

    def begin(self, number: int) -> None:
        """Ask for a variant, and wait until the child begins with it."""
        try:
            self._process.stdin.write(b"%d\n" % number)
            self._process.stdin.flush()
        except BrokenPipeError:
            pass
        if self._line() != b"%d" % number:
            self._end("answered something else")

    def answer(self, number: int, name: str) -> dict:
        """What the child found in the variant it began with, of the source `name`."""
        try:
            answer = json.loads(self._line())
        except ValueError:
            answer = None
        if self._read or not is_answer(answer, number, name):
            self._end("answered something else")
        return answer

    def finish(self) -> None:
        """Let the process end after its last variant."""
        self._process.stdin.close()
        try:
            self._line()
        except Ended as ended:
            if str(ended) == "ended: 0":
                return
            raise
        self._end("answered without a question")

    def close(self) -> None:
        """End the process, whatever it does."""
        self._process.kill()
        self._process.wait()
        with contextlib.suppress(BrokenPipeError):
            self._process.stdin.close()
        self._process.stdout.close()

    def _end(self, reason: str) -> NoReturn:
        self.close()
        raise Ended(reason)

    def _line(self) -> bytes:
        """The next line, whole and within SECONDS, of a child that keeps to MEMORY."""
        over = time.monotonic() + SECONDS
        out = self._process.stdout.fileno()
        while b"\n" not in self._read:
            if len(self._read) > LONGEST_ANSWER:
                self._end("answered something else")
            if select.select([out], [], [], self._pause(over))[0]:
                part = os.read(out, 1 << 16)
                if not part:
                    self._wait(over)
                self._read += part
        line, _, self._read = self._read.partition(b"\n")
        if len(line) > LONGEST_ANSWER:
            self._end("answered something else")
        return line

    def _pause(self, over: float) -> float:
        """How long to wait before the child is looked at again: not beyond the
        time `over`. The child looks at its memory itself, but not within a call
        that keeps Python's lock."""
        now = time.monotonic()
        if now >= over:
            self._end(f"took longer than {SECONDS} s")
        if now >= self._look:
            if resident(self._process.pid) > MEMORY:
                self._end(f"took more than {MEMORY} bytes")
            self._look = time.monotonic() + LOOK
        return max(0.0, min(over, self._look) - time.monotonic())

    def _wait(self, over: float) -> NoReturn:
        """The end of a child that closed its output."""
        while self._process.poll() is None:
            with contextlib.suppress(subprocess.TimeoutExpired):
                self._process.wait(self._pause(over))
        status = self._process.returncode
        if status == TOO_LARGE:
            self._end(f"took more than {MEMORY} bytes")
        if self._read:
            self._end("answered something else")
        self._end(f"ended: {status}")


def is_answer(answer: object, number: int, name: str) -> bool:
    """Whether a child's line has what child() writes for this variant."""
    if not isinstance(answer, dict):
        return False
    kinds = {"number": int, "source": str, "made": str, "facts": str, "pixels": str}
    kinds |= {"opened": int, "calls": dict, "failed": list}
    # The mode a child reports is a string, the variable's value, or None for
    # unset; the run checks it against its mode apart.
    typed = {key: type(value) for key, value in answer.items() if key != "simd"}
    simd = answer.get("simd")
    return (
        set(answer) == set(kinds) | {"simd"}
        and typed == kinds
        and (simd is None or type(simd) is str)
        and (answer["number"], answer["source"]) == (number, name)
        and all(re.fullmatch("[0-9a-f]{64}", answer[key]) for key in DIGESTS)
        and answer["opened"] in (0, 1)
        and bool(answer["calls"])
        and all(type(count) is int and count > 0 for count in answer["calls"].values())
        and all(type(fault) is str for fault in answer["failed"])
    )


def read_variants(
    arguments: argparse.Namespace, names: Sequence[str], numbers: Sequence[int]
) -> dict[int, dict]:
    """The answer for each of `numbers`, a new child after one that ended.

    A child that reports another JPEG mode than the run asks for refuses the
    run: its receipt could not say which mode it holds.
    """
    results: dict[int, dict] = {}
    child, last = None, -1
    try:
        for number in numbers:
            if child is not None:
                try:
                    child.begin(number)
                except Ended as ended:
                    # It had not begun with this one: the one before is to blame.
                    results[last]["failed"].append(f"after it the child {ended}")
                    child = None
            if child is None:
                child = Child(arguments)
                try:
                    child.begin(number)
                except Ended as ended:
                    raise RuntimeError(f"a new child {ended} before its first file") from None
            try:
                results[number] = child.answer(number, names[number % len(names)])
            except Ended as ended:
                child = None
                results[number] = {"failed": [str(ended)], "opened": 0, "calls": {}}
                results[number] |= dict.fromkeys(DIGESTS, "")
            else:
                check_mode(arguments, results[number], number)
            last = number
        if child is not None:
            try:
                child.finish()
            except Ended as ended:
                results[last]["failed"].append(f"after it the child {ended}")
    finally:
        if child is not None:
            child.close()
    return results


def check_mode(arguments: argparse.Namespace, answer: dict, number: int) -> None:
    """That a child's answer reports the mode the run asks for, or Refused."""
    mode = "scalar" if arguments.jpeg_scalar else "default"
    expected = MODES[mode]
    if answer["simd"] != expected:
        found = "unset" if answer["simd"] is None else repr(answer["simd"])
        raise Refused(
            f"variant {number}: {JPEG_FORCENONE} is {found} in the child, the run is the {mode} one"
        )


def gathered(names: Sequence[str], results: dict[int, dict]) -> dict[str, dict]:
    """The results of the variants by their source."""
    entries: dict[str, dict] = {}
    for number, result in sorted(results.items()):
        name = names[number % len(names)]
        entry = entries.setdefault(
            name,
            {
                "variant_count": 0,
                "opened_count": 0,
                "calls": collections.Counter(),
                **{key: hashlib.sha256() for key in DIGESTS},
                "failed": [],
            },
        )
        entry["variant_count"] += 1
        entry["opened_count"] += result["opened"]
        entry["calls"].update(result["calls"])
        for key in DIGESTS:
            entry[key].update(result[key].encode())
        entry["failed"] += [f"{number} {reason}" for reason in result["failed"]]
    for entry in entries.values():
        entry["calls"] = dict(sorted(entry["calls"].items()))
        entry |= {key: entry[key].hexdigest() for key in DIGESTS}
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
    parser.add_argument(
        "--jpeg-scalar",
        action="store_true",
        help="start every child with JSIMD_FORCENONE=1, so libjpeg-turbo"
        " decodes scalar; the receipt records jpeg_simd scalar",
    )
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    arguments = parser.parse_args(argv)
    if arguments.child:
        return child(arguments)
    mode = "scalar" if arguments.jpeg_scalar else "default"
    if arguments.variant is None:
        # The checks of a run, before the corpus is read; --variant writes a
        # file and reads nothing, so it takes neither --commit nor --out.
        if arguments.commit is None or arguments.out is None:
            parser.error("a run needs --commit and --out")
        if arguments.count < 1:
            parser.error("a run needs at least one file")
        if mode == "default" and JPEG_FORCENONE in os.environ:
            # A child inherits it, and the receipt could then not say which
            # mode the pixels it holds were read in.
            print(
                f"refused: {JPEG_FORCENONE} is set in the environment; a default"
                " run needs it unset, or ask for the scalar run with --jpeg-scalar",
                file=sys.stderr,
            )
            return 2
    files = list(sources(arguments.corpus))
    if arguments.variant is not None:
        if arguments.write is None:
            parser.error("--variant needs --write")
        name, data = variant(files, arguments.seed, arguments.variant)
        arguments.write.write_bytes(data)
        print(f"{name}: {len(data)} bytes, SHA-256 {hashlib.sha256(data).hexdigest()}")
        return 0

    names = [name for name, _ in files]
    workers = min(4, os.cpu_count() or 1, arguments.count)
    results: dict[int, dict] = {}
    started = time.perf_counter()
    try:
        with ThreadPoolExecutor(workers) as pool:
            parts = [range(first, arguments.count, workers) for first in range(workers)]
            for part in pool.map(lambda numbers: read_variants(arguments, names, numbers), parts):
                results.update(part)
    except Refused as refused:
        print(f"refused: {refused}", file=sys.stderr)
        return 2
    seconds = round(time.perf_counter() - started, 1)

    if set(results) != set(range(arguments.count)):
        raise RuntimeError("not every file has an answer")
    entries = gathered(names, results)
    receipt = {
        "gate": "damage",
        "environment": {
            "commit": arguments.commit,
            "date": datetime.now(UTC).isoformat(timespec="seconds"),
            "engine_info": dataclasses.asdict(pdfacts.engine_info()),
            "jpeg_simd": mode,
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
    print(f"{seconds} s, seed {arguments.seed}, jpeg {mode}; receipt {arguments.out}")
    return exit_status(entries)


if __name__ == "__main__":
    raise SystemExit(main())
