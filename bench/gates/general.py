"""The general-corpus gate: what pdfacts gives beyond official German forms.

Each selected row of bench/corpus/general.csv (manifest.csv columns plus
`pages` and `expect`, beside `password` and `licence`) is read in a process of
its own, at most four children at once, through pdfacts' public interface:
open(), geometry, glyphs, words and lines with TextRules.V1, V2 and V3,
widgets, annotations, paths, images, fields and inspect(). A published
password in `password` is given to open(). The receipt holds per function
the pages unknown by reason and detail, the count, the errors by page, the
time and a digest, and per file the page count, warning count and SHA-256
of the bytes the child read — never any text of a document. (An unknown
value's detail can name a font or a CMap of the file; that is a name, not
text.)

The time limit ends a child that hangs; it does not measure speed. It is
120 s plus 3 s per page (from the manifest's `pages`, known before the child
starts), the same on every platform. With 60 s + 1 s per page on three
platforms, the emulated Linux x86_64 container — 2.1 times slower at the
median and 3.4 at most than macOS — stopped children that were still at work
in tagged-nist-sp800-57.pdf (231 s; 92.8 s on macOS) and
tex-1207.7214v2.pdf (98 s; 38.2 s on macOS), both inside lines-v3 and
words-v3.

One child per file: Popen, then os.wait4 (WNOHANG) in a short loop to the
deadline, then kill and os.wait4 to reap. Peak resident size comes from
wait4's ru_maxrss for every child, however fast (bytes on macOS, KiB on
Linux; kept in KiB). Linux children set RLIMIT_AS; on macOS nothing stops a
child before its end or its deadline, so a peak above the memory limit is a
finding even after a normal end — and so is ending after the deadline.
Before each step the child writes `STEP <name>` to stderr, so the last one
names what a stopped or crashed child was in.

A report is exactly one complete entry or one error; anything else, a
missing key among them, is a finding. The child reports the SHA-256 of the
bytes it read; the parent compares it with the manifest. A finding is a
crash, a limit reached, an error other than `expect`, `expect` that does not
come, an EngineError from any function, a page count that is not the
manifest's, or a SHA-256 mismatch. Every other PdfactsError of a page is an
answer about the file and stands in the receipt. Every
future's result is collected, every selected row gets exactly one outcome,
and an empty selection is refused with status 2 and no receipt.

    uv run python bench/gates/general.py --commit SHA --out PATH [--only ID ...]
        [--corpus DIR] [--manifest CSV] [--seconds S] [--seconds-per-page P] [--memory MIB]

Exit status 0 with no findings, 1 with findings, 2 when refused.
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path

import pdfacts
from pdfacts import TextRules, Unknown
from pdfacts.core import runtime
from pdfacts.core.engines import engine_info

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bench"))

from digest import Digest  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "bench" / "corpus" / "general.csv"
RULES = (TextRules.V1, TextRules.V2, TextRules.V3)
AT_ONCE = 4
LOOP_SECONDS = 0.05
DEFAULT_SECONDS = 120.0
DEFAULT_SECONDS_PER_PAGE = 3.0
DEFAULT_MEMORY_MIB = 2048

TEXT_FUNCTIONS = tuple(f"{k}-{r.value}" for r in RULES for k in ("glyphs", "words", "lines"))
PAGE_FUNCTIONS = ("geometry", *TEXT_FUNCTIONS, "widgets", "annotations", "paths", "images")
ALL_FUNCTIONS = (*PAGE_FUNCTIONS, "fields", "inspect")
# What a child names as it goes; nothing else it writes is kept.
STEPS = frozenset(("open", *ALL_FUNCTIONS))

# --- the digest -----------------------------------------------------------

_FIELDS: dict[type, tuple[str, ...]] = {}


def _field_names(kind: type, value: object) -> tuple[str, ...]:
    names = _FIELDS.get(kind)
    if names is None:
        names = tuple(f.name for f in dataclasses.fields(value))  # type: ignore[arg-type]
        _FIELDS[kind] = names
    return names


def _hex(text: str) -> str:
    return text.encode("utf-8", "surrogatepass").hex()


def _qualname(value: object) -> str:
    cls = type(value)
    return f"{cls.__module__}.{cls.__qualname__}"


def _tokens(value: object) -> list[int | float | str]:
    """One value as tokens for bench/digest.py, unambiguously: a type token
    on every value, the length of every container and string, strings
    always hex-escaped, qualified dataclass and enum names, field names
    once per type. A value of an unknown type raises TypeError."""
    if value is None:
        return ["none"]
    if isinstance(value, Unknown):
        return ["unknown", value.reason.value, _hex(value.detail)]
    if isinstance(value, Enum):
        return ["enum", _qualname(value), value.name, *_tokens(value.value)]
    kind = type(value)
    if kind is bool:
        return ["bool", int(value)]
    if kind is int:
        return ["int", value]
    if kind is float:
        return ["float", value]
    if kind is str:
        return ["str", len(value), _hex(value)]
    if kind is bytes:
        return ["bytes", len(value), value.hex()]
    if kind in (tuple, list):
        out: list[int | float | str] = ["tuple" if kind is tuple else "list", len(value)]
        for item in value:
            out.extend(_tokens(item))
        return out
    if kind is dict:
        out = ["dict", len(value)]
        for key in sorted(value, key=_tokens):
            out.extend(_tokens(key))
            out.extend(_tokens(value[key]))
        return out
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        names = _field_names(kind, value)
        out = ["dataclass", _qualname(value), len(names), *names]
        for name in names:
            out.extend(_tokens(getattr(value, name)))
        return out
    raise TypeError(f"the digest walk does not know {type(value).__name__}")


def digest_of(value: object) -> str:
    """The digest of one value by the walk, for tests and checks."""
    digest = Digest()
    digest.update(*_tokens(value))
    return digest.hexdigest()


# --- reading in the child -------------------------------------------------


def _function_facts(per_page: bool, document, call) -> dict:
    """One loop over pages (per_page true) or one run for the document:
    each gives facts, an Unknown or a PdfactsError; the unit's key and kind
    of outcome enter the digest and a unit's error does not end the loop."""
    units = range(document.page_count) if per_page else ("document",)
    digest, count, unknown, errors = Digest(), 0, Counter(), {}
    for unit in units:
        try:
            value = call(document, unit) if per_page else call(document)
        except pdfacts.PdfactsError as error:
            kind = type(error).__name__
            errors.setdefault(kind, []).append(unit)
            digest.update(unit, "error", kind)
            continue
        if isinstance(value, Unknown):
            unknown[f"{value.reason.value} {value.detail}"] += 1
            digest.update(unit, "unknown", *_tokens(value))
            continue
        items = value if isinstance(value, tuple) else (value,)
        count += len(items)
        digest.update(unit, "facts", len(items))
        for item in items:
            digest.update(*_tokens(item))
    return {
        "digest": digest.hexdigest(),
        "count": count,
        "unknown": dict(unknown),
        "errors": errors,
    }


def _unit_call(name: str):
    """(call, per_page) for one function name of ALL_FUNCTIONS."""
    if name == "geometry":
        return lambda doc, i: doc.pages[i].geometry, True
    if name in ("widgets", "annotations", "paths", "images", "fields", "inspect"):
        return getattr(pdfacts, name), name not in ("fields", "inspect")
    kind, rule = name.rsplit("-", 1)
    fn = getattr(pdfacts, kind)
    rules = TextRules(rule)
    return lambda doc, i: fn(doc, i, rules=rules), True


def read_document(data: bytes, password: str | None, step) -> dict:
    step("open")
    t0 = time.perf_counter()
    document = pdfacts.open(data, password=password)
    entry: dict = {
        "page_count": document.page_count,
        "open_seconds": round(time.perf_counter() - t0, 3),
    }
    with document:
        # The warnings of opening, and, below, those of every reader as well.
        entry["warnings_at_open"] = len(document.warnings)
        functions = {}
        for name in ALL_FUNCTIONS:
            step(name)
            call, per_page = _unit_call(name)
            t0 = time.perf_counter()
            facts = _function_facts(per_page, document, call)
            facts["seconds"] = round(time.perf_counter() - t0, 3)
            functions[name] = facts
        entry["functions"] = functions
        entry["warnings"] = len(document.warnings)
    return entry


def child_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="read one file of the general corpus")
    parser.add_argument("--file", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--password", default="")
    parser.add_argument("--memory", type=int, default=0, help="MiB for RLIMIT_AS on Linux")
    arguments = parser.parse_args(argv)
    if arguments.memory and sys.platform.startswith("linux"):
        import resource

        limit = arguments.memory * 2**20
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    data = arguments.file.read_bytes()
    sha = hashlib.sha256(data).hexdigest()

    def step(name: str) -> None:
        sys.stderr.write(f"STEP {name}\n")
        sys.stderr.flush()

    runtime.start()
    started = time.perf_counter()
    try:
        report = {"entry": read_document(data, arguments.password or None, step), "sha256": sha}
    except MemoryError:
        raise
    except Exception as error:  # noqa: BLE001 - recorded, as a PdfactsError or not
        # Only the name of the exception is kept: its text can quote the file.
        report = {
            "error": type(error).__name__,
            "pdfacts": isinstance(error, pdfacts.PdfactsError),
            "seconds": round(time.perf_counter() - started, 3),
            "sha256": sha,
        }
    arguments.out.write_text(json.dumps(report), encoding="utf-8")
    return 0


# --- the parent process ---------------------------------------------------


def _valid_report(report: object) -> bool:
    """Exactly one complete entry or one error, every key present."""
    if not isinstance(report, dict):
        return False
    sha = report.get("sha256")
    if not isinstance(sha, str) or re.fullmatch(r"[0-9a-f]{64}", sha) is None:
        return False
    if "error" in report:
        return (
            set(report) == {"error", "pdfacts", "seconds", "sha256"}
            and isinstance(report["seconds"], (int, float))
            and isinstance(report["error"], str)
            and bool(report["error"])
            and isinstance(report["pdfacts"], bool)
        )
    if set(report) != {"entry", "sha256"} or not isinstance(report["entry"], dict):
        return False
    entry = report["entry"]
    if not {"page_count", "warnings_at_open", "warnings", "functions", "open_seconds"} <= set(
        entry
    ):
        return False
    if any(type(entry[k]) is not int for k in ("page_count", "warnings_at_open", "warnings")):
        return False
    functions = entry["functions"]
    if not isinstance(functions, dict) or set(functions) != set(ALL_FUNCTIONS):
        return False
    for facts in functions.values():
        if not isinstance(facts, dict):
            return False
        if not {"digest", "count", "unknown", "errors", "seconds"} <= set(facts):
            return False
        if not isinstance(facts["digest"], str) or type(facts["count"]) is not int:
            return False
        if not isinstance(facts["unknown"], dict) or not isinstance(facts["errors"], dict):
            return False
    return True


def child_command(row: dict, path: Path, out: Path, memory: int) -> list[str]:
    return [
        sys.executable,
        str(Path(__file__).resolve()),
        "--child",
        "--file",
        str(path),
        "--out",
        str(out),
        "--password",
        row.get("password") or "",
        "--memory",
        str(memory),
    ]


def run_child(row: dict, path: Path, work: Path, memory: int, limit_seconds: float) -> dict:
    """One child: Popen, os.wait4(WNOHANG) loop to the deadline, then kill
    and os.wait4. Peak resident size from wait4's ru_maxrss."""
    out, err_path = work / f"{row['id']}.json", work / f"{row['id']}.err"
    out.unlink(missing_ok=True)
    with open(err_path, "wb") as err:
        process = subprocess.Popen(
            child_command(row, path, out, memory), stdout=subprocess.DEVNULL, stderr=err
        )
        started = time.monotonic()
        deadline = started + limit_seconds
        killed_for_time = False
        while True:
            pid, status, usage = os.wait4(process.pid, os.WNOHANG)
            if pid == process.pid:
                break
            if time.monotonic() >= deadline:
                killed_for_time = True
                process.kill()
                _, status, usage = os.wait4(process.pid, 0)
                break
            time.sleep(LOOP_SECONDS)
    wall = time.monotonic() - started
    process.returncode = os.waitstatus_to_exitcode(status)
    peak_kib = usage.ru_maxrss // 1024 if sys.platform == "darwin" else usage.ru_maxrss
    # Only the names of known steps are taken from what the child wrote; the
    # rest, a traceback that can quote the file among it, stays out of the receipt.
    stderr_text = err_path.read_text(encoding="utf-8", errors="replace")
    steps = [
        line[5:]
        for line in stderr_text.splitlines()
        if line.startswith("STEP ") and line[5:] in STEPS
    ]
    report = None
    if not killed_for_time and out.exists():
        try:
            report = json.loads(out.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            report = None
    return {
        "exit": process.returncode,
        "wall": wall,
        "peak_kib": peak_kib,
        "killed_for_time": killed_for_time,
        "last_step": steps[-1] if steps else "before the first step",
        "report": report,
    }


def judge(row: dict, result: dict, memory_mib: int, limit_seconds: float) -> tuple[str, object]:
    """One row's single outcome: ("file", entry) or ("finding", reason)."""
    reasons: list[str] = []
    if result["killed_for_time"] or result["wall"] > limit_seconds:
        reasons.append(
            f"time limit ({result['wall']:.1f} s against {limit_seconds:.0f} s,"
            f" last step {result['last_step']})"
        )
    memory_kib = memory_mib * 1024
    if result["peak_kib"] > memory_kib:
        reasons.append(f"memory limit (peak {result['peak_kib']} KiB above {memory_kib} KiB)")
    if result["exit"] != 0 and not result["killed_for_time"]:
        reasons.append(f"crashed (exit {result['exit']}, last step {result['last_step']})")
    report = result["report"]
    if not reasons and not _valid_report(report):
        reasons.append(f"incomplete or malformed report (last step {result['last_step']})")
    if reasons:
        return "finding", "; ".join(reasons)

    sha, expect = report["sha256"], (row.get("expect") or "").strip()
    if sha != row["sha256"]:
        reasons.append(f"SHA-256 {sha} is not the manifest's {row['sha256']}")
    if "error" in report:
        kind = report["error"]
        if not report["pdfacts"]:
            reasons.append(
                f"{kind}: an exception that is no PdfactsError (last step {result['last_step']})"
            )
        elif not expect:
            reasons.append(f"unexpected error {kind} where the file is expected to open")
        elif kind != expect:
            reasons.append(f"error {kind} where {expect} is expected")
        if not reasons:
            return "file", {
                "error": kind,
                "open_seconds": report["seconds"],
                "peak_kib": result["peak_kib"],
            }
    else:
        if expect:
            reasons.append(f"the file opened where {expect} is expected")
        pages = report["entry"]["page_count"]
        if pages != int(row["pages"]):
            reasons.append(f"page count {pages} is not the manifest's {row['pages']}")
        for name, facts in report["entry"]["functions"].items():
            if units := facts["errors"].get("EngineError"):
                reasons.append(f"EngineError in {name}, first at {units[0]}")
    if reasons:
        return "finding", "; ".join(reasons)
    return "file", {**report["entry"], "peak_kib": result["peak_kib"]}


def exit_status(receipt: dict) -> int:
    return 1 if receipt["findings"] else 0


def commit_argument(value: str) -> str:
    if re.fullmatch(r"[0-9a-f]{40}", value) is None:
        raise argparse.ArgumentTypeError(f"40 lowercase hex digits expected, not {value!r}")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The general-corpus gate.")
    for flags, kw in (
        (("--commit",), dict(required=True, type=commit_argument, metavar="SHA")),
        (("--out",), dict(required=True, type=Path)),
        (("--only",), dict(nargs="+", default=[], metavar="ID")),
        (("--corpus",), dict(type=Path, default=ROOT / "bench" / "corpus" / "general")),
        (("--manifest",), dict(type=Path, default=None)),
        (("--seconds",), dict(type=float, default=DEFAULT_SECONDS)),
        (("--seconds-per-page",), dict(type=float, default=DEFAULT_SECONDS_PER_PAGE)),
        (("--memory",), dict(type=int, default=DEFAULT_MEMORY_MIB, help="MiB")),
    ):
        parser.add_argument(*flags, **kw)
    arguments = parser.parse_args(argv)

    manifest = arguments.manifest if arguments.manifest is not None else MANIFEST
    try:
        with manifest.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
    except (OSError, UnicodeDecodeError, csv.Error) as error:
        print(f"{manifest}: cannot be read: {error}", file=sys.stderr)
        return 2
    if arguments.only:
        known = {row["id"] for row in rows}
        unknown = [given for given in dict.fromkeys(arguments.only) if given not in known]
        if unknown:
            print(", ".join(unknown) + ": not in the manifest", file=sys.stderr)
            return 2
        rows = [row for row in rows if row["id"] in set(arguments.only)]
    if not rows:
        print("no files selected", file=sys.stderr)
        return 2
    for row in rows:
        try:
            pages = int(row["pages"])
            assert pages >= 0
        except (KeyError, TypeError, ValueError, AssertionError):
            print(f"{row.get('id')}: pages must be a non-negative integer", file=sys.stderr)
            return 2

    runtime.start()
    if engine_info().font_policy != "embedded-only":
        print("the font policy of the runtime is not embedded-only", file=sys.stderr)
        return 2

    started = time.perf_counter()
    files, errors, findings = {}, {}, {}
    with tempfile.TemporaryDirectory(prefix="pdfacts-general-") as work_name:
        work = Path(work_name)

        def one(row: dict):
            name, path = row["file"], arguments.corpus / row["file"]
            if not path.is_file():
                return name, "finding", f"corpus file {name} is missing"
            limit = arguments.seconds + arguments.seconds_per_page * int(row["pages"])
            kind, payload = judge(
                row, run_child(row, path, work, arguments.memory, limit), arguments.memory, limit
            )
            return name, kind, payload

        with ThreadPoolExecutor(max_workers=AT_ONCE) as pool:
            futures = [pool.submit(one, row) for row in rows]
        for row, future in zip(rows, futures, strict=True):
            name = row["file"]
            try:
                _, kind, payload = future.result()
            except Exception as error:  # noqa: BLE001 - every row gets an outcome
                kind, payload = "finding", f"gate error: {type(error).__name__}: {error}"
            if kind == "file":
                files[name] = payload
            else:
                errors[name] = findings[name] = str(payload)
                print(f"finding {name}: {payload}", flush=True)
    seconds = round(time.perf_counter() - started, 1)

    selected = {row["file"] for row in rows}
    assert set(files) | set(errors) == selected and not (set(files) & set(errors))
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
        "limits": {
            "seconds": arguments.seconds,
            "seconds_per_page": arguments.seconds_per_page,
            "memory_mib": arguments.memory,
        },
        "partial": bool(arguments.only),
        "seconds": seconds,
    }
    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    arguments.out.write_text(json.dumps(receipt, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(
        f"{len(rows)} files: {len(files)} as expected, {len(errors)} findings,"
        f" {seconds} s; receipt {arguments.out}"
    )
    return exit_status(receipt)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--child":
        raise SystemExit(child_main(sys.argv[2:]))
    raise SystemExit(main())
