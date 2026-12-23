"""The general-corpus gate: what pdfacts gives for files beyond official
German forms.

Every file of bench/corpus/general.csv is read in a process of its own, with
a wall time limit (--seconds, 60 by default) and a memory limit (--memory,
MiB, 2048 by default). At most four children run at once. The child uses the
public interface only: open(), geometry, glyphs, words and lines with each of
TextRules.V1, V2 and V3, widgets, fields, annotations, paths, images and
inspect(). The receipt holds per file and per function the pages known, the
pages unknown by reason and detail, the count, the time and a digest, and
per file the child's peak resident size and wall time; it holds no text of
a document.

A password that the source publishes stands in the manifest's password
column and is given to open(); for a file with none, PasswordRequiredError
is the expected result. A PdfactsError is recorded under errors with its
type, whatever the file. A crash of the child, a limit reached, or an
exception that is no PdfactsError is a finding; the gate exits 1 when there
is one. The gate never asks for a wrong page index, so an IndexError it sees
is such an exception.

The memory limit is enforced two ways. The child sets RLIMIT_AS, which Linux
enforces. macOS does not enforce it reliably, so the parent measures each
child's resident size from the outside -- the peak on Linux, `ps` polled
twice a second on macOS -- and kills a child past the limit; the peak is
reported either way, in KiB.

Run from the repository root:

    uv run python bench/gates/general.py --commit SHA --out PATH [--only ID ...]
        [--corpus DIR] [--seconds S] [--memory MIB]

Exit status 0 when no file produced a finding, 1 when one did, 2 when the
run was refused and no receipt was written.
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import hashlib
import json
import platform
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pdfacts
from pdfacts import TextRules, Unknown
from pdfacts.core import runtime
from pdfacts.core.engines import engine_info

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bench"))

from digest import Digest  # noqa: E402
from gates.m4a import commit_argument  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "bench" / "corpus" / "general.csv"

RULES = (TextRules.V1, TextRules.V2, TextRules.V3)
PAGE_FACTS = ("widgets", "annotations", "paths", "images")
# At most this many children read at once.
AT_ONCE = 4
# Seconds between two measurements of a child's resident size.
RSS_POLL_SECONDS = 0.5


def _put(digest: Digest, value: object) -> None:
    """A fact's value into the digest, its type told from its Python kind."""
    if value is None:
        digest.update("none")
    elif isinstance(value, Unknown):
        digest.update(f"unknown {value.reason.value} {value.detail}")
    elif isinstance(value, bool):
        digest.update(f"bool {value}")
    elif isinstance(value, int):
        digest.update(f"int {value}")
    elif isinstance(value, float):
        digest.update(f"float {value!r}")
    elif isinstance(value, str):
        # Hex, not the bytes: a digest takes int, float or str, and the text
        # of a PDF string may hold the separator.
        digest.update(value.encode("utf-8", "surrogatepass").hex())
    elif isinstance(value, bytes):
        # The exact bytes of a name ("Text strings and names").
        digest.update("bytes " + value.hex())
    elif isinstance(value, (tuple, list)):
        digest.update(type(value).__name__)
        for item in value:
            _put(digest, item)
    elif isinstance(value, dict):
        digest.update("dict")
        for key in sorted(value, key=str):
            _put(digest, key)
            _put(digest, value[key])
    else:
        # Point, Rect, Glyph, Word, Line, Widget, Field, Annotation, Path,
        # Image, Inspection: a dataclass of plain values.
        digest.update(type(value).__name__)
        for field in dataclasses.fields(value):  # type: ignore[type-info]
            _put(digest, getattr(value, field.name))


class _Reader:
    """Digests one kind of fact, counting the values unknown by reason."""

    def __init__(self) -> None:
        self.digest = Digest()
        self.unknown: Counter[str] = Counter()

    def put(self, value: object) -> None:
        if isinstance(value, Unknown):
            self.unknown[f"{value.reason.value} {value.detail}"] += 1
        _put(self.digest, value)


def _timed(entry: dict, key: str, read) -> object:
    """One function's reading, with the time it took; a PdfactsError of the
    function alone is recorded in its own entry. The facts read are merged
    into the entry."""
    started = time.perf_counter()
    try:
        value = read()
    except pdfacts.PdfactsError as error:
        entry[key] = {
            "seconds": round(time.perf_counter() - started, 3),
            "error": type(error).__name__,
        }
        return None
    entry[key] = {"seconds": round(time.perf_counter() - started, 3)}
    if isinstance(value, dict):
        entry[key].update(value)
    return value


def _page_facts(document, call) -> dict:
    """One page-function's facts over every page, read by index so that a
    damaged page does not stop the pages after it."""
    reader = _Reader()
    facts: dict = {"pages_known": 0, "pages_unknown": {}, "page_errors": {}, "count": 0}
    for index in range(document.page_count):
        try:
            page = document.pages[index]
        except pdfacts.PdfactsError as error:
            name = type(error).__name__
            facts["page_errors"][name] = facts["page_errors"].get(name, 0) + 1
            continue
        value = call(document, page.index)
        if isinstance(value, Unknown):
            key = f"{value.reason.value} {value.detail}"
            facts["pages_unknown"][key] = facts["pages_unknown"].get(key, 0) + 1
            continue
        facts["pages_known"] += 1
        facts["count"] += len(value)
        reader.digest.update(len(value))
        for fact in value:
            reader.put(fact)
    facts["digest"] = reader.digest.hexdigest()
    if reader.unknown:
        facts["unknown"] = dict(reader.unknown)
    if not facts["page_errors"]:
        del facts["page_errors"]
    return facts


def _geometry(document) -> dict:
    """The geometry of every page: visible box, rotation, user unit."""
    reader = _Reader()
    facts: dict = {"pages_known": 0, "pages_unknown": {}, "page_errors": {}}
    for index in range(document.page_count):
        try:
            geometry = document.pages[index].geometry
        except pdfacts.PdfactsError as error:
            name = type(error).__name__
            facts["page_errors"][name] = facts["page_errors"].get(name, 0) + 1
            continue
        facts["pages_known"] += 1
        user_unit = geometry.user_unit
        if isinstance(user_unit, Unknown):
            reader.unknown[f"{user_unit.reason.value} {user_unit.detail}"] += 1
            user_unit = user_unit.reason.value
        box = geometry.visible_box
        reader.digest.update(
            geometry.index, box.x0, box.y0, box.x1, box.y1, geometry.rotation, user_unit
        )
    facts["digest"] = reader.digest.hexdigest()
    if reader.unknown:
        facts["unknown"] = dict(reader.unknown)
    if not facts["page_errors"]:
        del facts["page_errors"]
    return facts


def _document_facts(document, call) -> dict:
    """fields(): the terminal fields of the document, a digest of each."""
    reader = _Reader()
    value = call(document)
    if isinstance(value, Unknown):
        return {"unknown": {f"{value.reason.value} {value.detail}": 1}}
    reader.digest.update(len(value))
    for fact in value:
        reader.put(fact)
    facts = {"count": len(value), "digest": reader.digest.hexdigest()}
    if reader.unknown:
        facts["unknown"] = dict(reader.unknown)
    return facts


def _inspect(document) -> dict:
    """inspect(): every value of the report, the unknowns counted."""
    reader = _Reader()
    reader.put(pdfacts.inspect(document))
    facts = {"digest": reader.digest.hexdigest()}
    if reader.unknown:
        facts["unknown"] = dict(reader.unknown)
    return facts


def read_document(data: bytes, password: str | None) -> dict:
    """The receipt entry of one file: every function of the public interface,
    the time each took, and one digest of each kind of fact.

    A PdfactsError of open() is raised: it is the whole file's error.
    """
    entry: dict = {}
    started = time.perf_counter()
    document = pdfacts.open(data, password=password)
    entry["open"] = {
        "seconds": round(time.perf_counter() - started, 3),
        "page_count": document.page_count,
    }
    try:
        entry["open"]["warnings"] = len(document.warnings)
    except pdfacts.PdfactsError:
        pass
    with document:
        _timed(entry, "geometry", lambda: _geometry(document))
        for rules in RULES:
            for name in ("glyphs", "words", "lines"):
                call = getattr(pdfacts, name)
                _timed(
                    entry,
                    f"{name}-{rules.value}",
                    lambda call=call, rules=rules: _page_facts(
                        document, lambda d, i: call(d, i, rules=rules)
                    ),
                )
        for name in PAGE_FACTS:
            _timed(
                entry,
                name,
                lambda name=name: _page_facts(document, getattr(pdfacts, name)),
            )
        _timed(entry, "fields", lambda: _document_facts(document, pdfacts.fields))
        _timed(entry, "inspect", lambda: _inspect(document))
    entry["page_count"] = entry["open"]["page_count"]
    return entry


# --- the child process ------------------------------------------------------


def child_main(argv: list[str]) -> int:
    """One file read in one process; the report goes to the file --out names.

    The child writes a report and exits 0 whatever it read; an exit other
    than 0 is a crash. MemoryError stays uncaught, as everywhere.
    """
    parser = argparse.ArgumentParser(description="read one file of the general corpus")
    parser.add_argument("--file", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--password", default="")
    parser.add_argument(
        "--memory", type=int, default=0, help="MiB, RLIMIT_AS where Linux enforces it"
    )
    arguments = parser.parse_args(argv)
    if arguments.memory and sys.platform.startswith("linux"):
        import resource

        limit = arguments.memory * 2**20
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    data = arguments.file.read_bytes()
    try:
        runtime.start()
        report = {"entry": read_document(data, arguments.password or None)}
    except MemoryError:
        raise
    except pdfacts.PdfactsError as error:
        report = {"error": {"type": type(error).__name__, "pdfacts": True}}
    except Exception as error:  # noqa: BLE001 - what the run found
        import traceback

        traceback.print_exc()
        report = {"error": {"type": type(error).__name__, "pdfacts": False}}
    arguments.out.write_text(json.dumps(report), encoding="utf-8")
    return 0


# --- the parent process -----------------------------------------------------


def child_argv(path: Path, password: str, out: Path, memory: int) -> list[str]:
    """The command of one child process."""
    return [
        sys.executable,
        str(Path(__file__).resolve()),
        "--child",
        "--file",
        str(path),
        "--out",
        str(out),
        "--password",
        password,
        "--memory",
        str(memory),
    ]


def _resident_kb(pid: int, peak: bool) -> int:
    """A child's resident size in KiB; on Linux, the peak it reached."""
    status = Path(f"/proc/{pid}/status")
    if status.exists():
        wanted = "VmHWM" if peak else "VmRSS"
        for line in status.read_text().splitlines():
            if line.startswith(wanted):
                return int(line.split()[1])
        return 0
    if sys.platform == "darwin":
        out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True)
        if out.returncode == 0 and out.stdout.strip():
            return int(out.stdout.strip().splitlines()[-1])
    return 0


def measure(
    path: Path, password: str, out: Path, error_log: Path, seconds: float, memory: int
) -> tuple[str | None, dict | None, int, int, float]:
    """One child process: the finding, the report it wrote, its exit status,
    its peak resident size in KiB, and its wall time.

    The finding is None when the child wrote a report; otherwise "time
    limit", "memory limit" or "crashed". The child's stderr stays in
    `error_log` for the run's report.
    """
    started = time.perf_counter()
    with open(error_log, "wb") as errors:
        process = subprocess.Popen(
            child_argv(path, password, out, memory),
            stdout=subprocess.DEVNULL,
            stderr=errors,
        )
    peak_kb = 0
    finding: str | None = None
    while True:
        try:
            process.wait(timeout=RSS_POLL_SECONDS)
            break
        except subprocess.TimeoutExpired:
            peak_kb = max(peak_kb, _resident_kb(process.pid, peak=True))
            if time.perf_counter() - started > seconds:
                finding = "time limit"
            elif memory and peak_kb > memory * 1024:
                finding = "memory limit"
            if finding is not None:
                process.kill()
                process.wait()
                break
    wall = time.perf_counter() - started
    if process.returncode != 0 and finding is None:
        finding = "crashed"
    report: dict | None = None
    if finding is None and out.exists():
        try:
            report = json.loads(out.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            report = None
    return finding, report, process.returncode, peak_kb, wall


def _run(
    rows: list[dict], corpus: Path, work: Path, seconds: float, memory: int
) -> tuple[dict, dict, dict]:
    """Every file through a child of its own; files, errors and findings."""
    files: dict[str, dict] = {}
    errors: dict[str, str] = {}
    findings: dict[str, str] = {}
    lock = threading.Lock()

    def one(row: dict) -> None:
        name = row["file"]
        try:
            finding, report, code, peak_kib, wall = measure(
                corpus / name,
                row.get("password") or "",
                work / f"{row['id']}.json",
                work / f"{row['id']}.err",
                seconds,
                memory,
            )
        except Exception as error:  # noqa: BLE001 - recorded, never silent
            import traceback

            traceback.print_exc()
            with lock:
                errors[name] = f"gate: {type(error).__name__}"
                findings[name] = "gate error"
            return
        with lock:
            if finding is not None:
                if finding == "memory limit":
                    errors[name] = f"memory limit (peak {peak_kib} KiB)"
                elif finding == "time limit":
                    errors[name] = f"time limit ({wall:.1f} s)"
                else:
                    errors[name] = f"crashed (exit {code})"
                findings[name] = finding
                print(f"finding {name} {finding}", flush=True)
                tail = (
                    (work / f"{row['id']}.err")
                    .read_text(encoding="utf-8", errors="replace")
                    .strip()
                    .splitlines()[-4:]
                )
                if tail:
                    print("\n".join(f"  {line}" for line in tail), file=sys.stderr, flush=True)
                return
            if report is None:
                errors[name] = f"crashed (exit {code}, no report)"
                findings[name] = "crashed"
                print(f"finding {name} crashed, no report", flush=True)
                return
            if "error" in report:
                kind = report["error"]
                errors[name] = kind["type"]
                if not kind["pdfacts"]:
                    findings[name] = "not a PdfactsError"
                    print(f"finding {name} {kind['type']} (no PdfactsError)", flush=True)
                else:
                    print(f"error {name} {kind['type']}", flush=True)
                return
            entry = report["entry"]
            entry["peak_rss_kib"] = peak_kib
            entry["wall_seconds"] = round(wall, 2)
            files[name] = entry
            unknown_pages = sum(
                sum(f.get("pages_unknown", {}).values())
                for f in entry.values()
                if isinstance(f, dict) and "pages_unknown" in f
            )
            print(
                f"ok {name} {entry['page_count']} pages, {unknown_pages} page facts unknown",
                flush=True,
            )

    with ThreadPoolExecutor(max_workers=AT_ONCE) as pool:
        for row in rows:
            pool.submit(one, row)
    return files, errors, findings


def exit_status(receipt: dict) -> int:
    """1 when a child crashed, hit a limit, or raised no PdfactsError."""
    return 1 if receipt["findings"] else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="The general-corpus gate: what pdfacts gives beyond official German forms."
    )
    parser.add_argument("--commit", required=True, type=commit_argument, metavar="SHA")
    parser.add_argument("--out", required=True, type=Path, help="the receipt to write")
    parser.add_argument("--only", nargs="+", default=[], metavar="ID", help="manifest ids")
    parser.add_argument("--corpus", type=Path, default=ROOT / "bench" / "corpus" / "general")
    parser.add_argument("--seconds", type=float, default=60.0, help="a child's wall time limit")
    parser.add_argument("--memory", type=int, default=2048, help="a child's memory limit, MiB")
    arguments = parser.parse_args(argv)

    with MANIFEST.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if arguments.only:
        known = {row["id"] for row in rows}
        unknown = [given for given in dict.fromkeys(arguments.only) if given not in known]
        if unknown:
            print(", ".join(unknown) + ": not in the manifest", file=sys.stderr)
            return 2
        wanted = set(arguments.only)
        rows = [row for row in rows if row["id"] in wanted]

    for row in rows:
        path = arguments.corpus / row["file"]
        try:
            data = path.read_bytes()
        except OSError as error:
            print(f"{row['file']}: cannot be read: {error}", file=sys.stderr)
            return 2
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            print(f"{row['file']}: the SHA-256 is not {row['sha256']}", file=sys.stderr)
            return 2

    runtime.start()
    if engine_info().font_policy != "embedded-only":
        print("the font policy of the runtime is not embedded-only", file=sys.stderr)
        return 2

    started = time.perf_counter()
    with tempfile.TemporaryDirectory(prefix="pdfacts-general-") as work:
        files, errors, findings = _run(
            rows, arguments.corpus, Path(work), arguments.seconds, arguments.memory
        )
    seconds = round(time.perf_counter() - started, 1)

    receipt = {
        "gate": "general",
        "environment": {
            "commit": arguments.commit,
            "date": datetime.now(UTC).isoformat(timespec="seconds"),
            "engine_info": engine_info().as_dict(),
            "machine": platform.machine(),
            "platform": platform.platform(),
            "python": platform.python_version(),
        },
        "errors": errors,
        "findings": findings,
        "files": files,
        "limits": {"seconds": arguments.seconds, "memory_mib": arguments.memory},
        "partial": bool(arguments.only),
        "seconds": seconds,
    }
    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    arguments.out.write_text(json.dumps(receipt, indent=1, sort_keys=True) + "\n", encoding="utf-8")

    pages = sum(entry["page_count"] for entry in files.values())
    print(
        f"{len(rows)} files: {len(files)} read, {len(errors)} errors, "
        f"{len(findings)} findings, {pages} pages, {seconds} s; receipt {arguments.out}"
    )
    return exit_status(receipt)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--child":
        raise SystemExit(child_main(sys.argv[2:]))
    raise SystemExit(main())
