"""Part 2 of #200: processor time and peak memory of five libraries on real files.

    uv run python bench/libraries/time_libraries.py            # fresh environments, full run
    uv run python bench/libraries/time_libraries.py --resume   # continue from progress JSONL
    uv run python bench/libraries/time_libraries.py --table    # tables of the last receipt

Reuses ask_libraries.py's ENVIRONMENTS, pinned versions and environments under
bench/out/libraries/. A process per file, library column and task, one child at
a time, ROUNDS=5 rounds: processor time (user+system of the child) is the
fastest round, peak resident size is the largest peak RSS of the five rounds.
Per column the median, the 90th percentile (linear interpolation) and the
slowest file are reported over the files that column read; a file a column
cannot read (error, refusal or a limit) is counted and named and left out of
every column's ratio for that task: ratios use only the files all offering
columns of the task read, against the median on them of the reference column
(pdfacts, or pdfacts V1 for words).

Limits per child are the same for all libraries: wall seconds (`wall_seconds`),
CPU seconds (`RLIMIT_CPU`, `cpu_seconds`) and resident memory (`memory_bytes`,
enforced by killing the process group when resident size exceeds it, read in
process without spawning helper processes). No text of a document is read into
a receipt: receipts hold counts, times, sizes, file names from the manifests
and error type names (or exit codes). Passwords come from the manifests into
the child environment `PDF_PASSWORD` and are never written to a receipt.
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import ctypes
import hashlib
import json
import math
import os
import platform
import resource
import signal
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from ask_libraries import BUILDS, COLUMNS, ENVIRONMENTS, OUT, install, isolated, python_of

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MANIFESTS = (ROOT / "bench" / "corpus" / "manifest.csv", ROOT / "bench" / "corpus" / "general.csv")
RECEIPT_PATH = OUT / "time_receipt.json"
PROGRESS_PATH = OUT / "time_progress.jsonl"

SECONDS = 60.0
CPU_SECONDS = 60
MEMORY_BYTES = 1500 * 1024 * 1024
ROUNDS = 5

TASKS = {
    "open-pages": "open and count pages",
    "words-boxes": "words of all pages with their boxes",
    "fields": "the form fields",
}

BASIC_COLUMNS = {
    "pdfacts": ("pdfacts", None),
    "pypdfium2": ("pypdfium2", None),
    "pypdf": ("pypdf", None),
    "pdfplumber": ("pdfplumber", None),
    "PyMuPDF": ("pymupdf", None),
}
TASK_COLUMNS = {
    "open-pages": BASIC_COLUMNS,
    "words-boxes": dict(COLUMNS),
    "fields": BASIC_COLUMNS,
}
REFERENCE_COLUMN = {"open-pages": "pdfacts", "words-boxes": "pdfacts V1", "fields": "pdfacts"}


@dataclass(frozen=True, slots=True)
class Limits:
    wall_seconds: float = SECONDS
    cpu_seconds: int = CPU_SECONDS
    memory_bytes: int = MEMORY_BYTES
    poll_seconds: float = 0.02


# --- Pure statistics (tested from constructed values) ------------------------------------


def percentile(values: list[float] | tuple[float, ...], q: float) -> float:
    """Linear-interpolated quantile `q` in [0, 1]: position (n-1)*q of sorted values."""
    if not values:
        raise ValueError("percentile of no values")
    if not 0.0 <= q <= 1.0:
        raise ValueError(f"q out of [0, 1]: {q}")
    ordered = sorted(float(v) for v in values)
    pos = (len(ordered) - 1) * q
    lo = math.floor(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def best_round(rounds: list[dict]) -> dict:
    """Of the rounds of one (column, task, file): fastest CPU time and largest peak RSS.

    Every round that ran counts: one failure in any round makes the file failed
    for that column and task (a timeout in one round is not dropped to take a
    lucky round). `count` is taken from the fastest round.
    """
    failed = [r for r in rounds if "failed" in r]
    if failed:
        return {"failed": failed[0]["failed"], "rounds_failed": len(failed)}
    fastest = min(rounds, key=lambda r: r["time"])
    return {
        "time": min(r["time"] for r in rounds),
        "rss_bytes": max(r["rss_bytes"] for r in rounds),
        "count": fastest["count"],
        "low level": bool(fastest.get("low level", False)),
    }


def summarize_task(
    columns: dict[str, dict[str, dict] | None],
    reference: str,
    files_total: int,
) -> dict:
    """Statistics of one task from per-file results of its columns.

    `columns` maps a column name to None (library has no interface for the task)
    or to {file name: entry}, an entry either {"time", "rss_bytes", "count"} for a
    success or {"failed": type name} for a failure. Ratios are median on the
    common successful files divided by the reference's median on those files.
    """
    offered = [c for c, entries in columns.items() if entries is not None]
    if reference not in offered:
        raise ValueError(f"reference {reference!r} has no interface for this task")

    per_column: dict[str, dict] = {}
    for col, entries in columns.items():
        if entries is None:
            per_column[col] = {"no interface": True, "ratio": None}
            continue
        ok = {name: e for name, e in entries.items() if "failed" not in e}
        failed = {name: e["failed"] for name, e in sorted(entries.items()) if "failed" in e}
        times = [e["time"] for _, e in sorted(ok.items())]
        rss = [e["rss_bytes"] for _, e in sorted(ok.items())]
        counts = [e["count"] for _, e in sorted(ok.items())]
        summary = {
            "no interface": False,
            "ok": len(ok),
            "failed": len(failed),
            "failed_files": failed,
            "low level": any(bool(e.get("low level")) for e in ok.values()),
            "median_time": statistics.median(times) if times else None,
            "p90_time": percentile(times, 0.9) if times else None,
            "median_rss_bytes": float(statistics.median(rss)) if rss else None,
            "median_count": float(statistics.median(counts)) if counts else None,
            "slowest_file": None,
            "slowest_time": None,
            "ratio": None,
            "common_median_time": None,
        }
        if ok:
            name, entry = min(ok.items(), key=lambda kv: (-kv[1]["time"], kv[0]))
            summary["slowest_file"] = name
            summary["slowest_time"] = entry["time"]
        per_column[col] = summary

    common: set[str] | None = None
    for c in offered:
        good = set(columns[c]) - set(per_column[c]["failed_files"])
        common = good if common is None else common & good
    common_files = sorted(common or set())
    ref_times = [columns[reference][f]["time"] for f in common_files]
    ref_median = statistics.median(ref_times) if ref_times else None
    for col in offered:
        ct = [columns[col][f]["time"] for f in common_files]
        cm = statistics.median(ct) if ct else None
        per_column[col]["common_median_time"] = cm
        if cm is not None and ref_median:
            per_column[col]["ratio"] = cm / ref_median
    return {
        "reference": reference,
        "files_total": files_total,
        "common_files": len(common_files),
        "reference_common_median": ref_median,
        "columns": per_column,
    }


def well_formed_result(said: object) -> bool:
    """Exact shapes of adapters/asking.py measure(); nothing else can enter a receipt.

    In particular no key for a message or text is accepted, so a document's text
    or an exception message cannot leak into a receipt.
    """
    if not isinstance(said, dict) or not isinstance(said.get("low level", True), bool):
        return False
    keys = set(said)
    if keys == {"no interface"}:
        return said["no interface"] is True
    if keys == {"value", "rss_bytes", "low level"}:
        return (
            type(said["value"]) is int
            and said["value"] >= 0
            and type(said["rss_bytes"]) is int
            and said["rss_bytes"] >= 0
        )
    if keys == {"refused", "error_type"}:
        return (
            said["refused"] in ("password", "not known", "error")
            and type(said["error_type"]) is str
            and said["error_type"].isidentifier()
        )
    return False


# --- Child process running (one at a time, no helper processes) --------------------------


# rusage_info_v2: ri_uuid[16] then 6 uint64 fields before ri_resident_size.
# 512-byte raw buffer holds every RUSAGE_INFO flavor so no struct size can overflow.
_RUSAGE_INFO_V2 = 2
_RSS_OFFSET = 64
_RSS_BUFFER_BYTES = 512


_LIBPROC: ctypes.CDLL | None = None


def _libproc() -> ctypes.CDLL:
    global _LIBPROC
    if _LIBPROC is None:
        _LIBPROC = ctypes.CDLL("/usr/lib/libproc.dylib")
        _LIBPROC.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        _LIBPROC.proc_pid_rusage.restype = ctypes.c_int
    return _LIBPROC


def process_rss_bytes(pid: int) -> int | None:
    """Resident size in bytes of a live process, read in this process (no ps fork)."""
    try:
        if sys.platform == "darwin":
            buf = ctypes.create_string_buffer(_RSS_BUFFER_BYTES)
            if _libproc().proc_pid_rusage(pid, _RUSAGE_INFO_V2, buf) != 0:
                return None
            data = buf.raw[_RSS_OFFSET : _RSS_OFFSET + 8]
            return int.from_bytes(data, sys.byteorder)
        statm = Path(f"/proc/{pid}/statm").read_text(encoding="ascii").split()
        return int(statm[1]) * int(os.sysconf("SC_PAGE_SIZE"))
    except (OSError, ValueError, IndexError):
        return None


def _cpu_preexec(cpu_seconds: int) -> Callable[[], None]:
    def set_cpu() -> None:
        resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds))

    return set_cpu


def _drain(pipe, chunks: list[str]) -> None:
    if pipe is not None:
        for line in pipe:
            chunks.append(line)


def _kill_group(proc) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(ProcessLookupError, OSError):
        proc.kill()


def measure_once(
    command: list[str],
    env: dict[str, str],
    limits: Limits,
    popen=None,
    rss_of: Callable[[int], int | None] = process_rss_bytes,
) -> dict:
    """Run one child to completion and return its result record.

    CPU time is resource.getrusage(RUSAGE_CHILDREN) user+system delta across this
    child's wait; nothing else spawns a child in that interval, so it is this
    child's CPU alone. Peak RSS reported is the child's own RUSAGE_SELF maxrss,
    which the adapter prints as `rss_bytes`.
    """
    spawn = popen if popen is not None else subprocess.Popen
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu0 = before.ru_utime + before.ru_stime
    t0 = time.monotonic()
    proc = spawn(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        env=env,
        start_new_session=True,
        preexec_fn=_cpu_preexec(limits.cpu_seconds),
    )
    chunks: list[str] = []
    reader = threading.Thread(target=_drain, args=(proc.stdout, chunks), daemon=True)
    reader.start()
    reason = None
    while proc.poll() is None:
        if time.monotonic() - t0 > limits.wall_seconds:
            reason = "TimeoutError"
            break
        rss = rss_of(proc.pid)
        if rss is not None and rss > limits.memory_bytes:
            reason = "MemoryLimit"
            break
        time.sleep(limits.poll_seconds)
    if reason is not None:
        _kill_group(proc)
    proc.wait()
    reader.join(timeout=10)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = (after.ru_utime + after.ru_stime) - cpu0
    if reason is not None:
        return {"failed": reason}
    said = None
    text = "".join(chunks).strip().splitlines()
    if text:
        with contextlib.suppress(ValueError):
            said = json.loads(text[-1])
    if proc.returncode == 0 and well_formed_result(said):
        if said.get("no interface"):
            return {"no interface": True}
        if "refused" in said:
            return {"failed": said["error_type"]}
        return {
            "time": cpu,
            "rss_bytes": said["rss_bytes"],
            "count": said["value"],
            "low level": said["low level"],
        }
    if proc.returncode == -getattr(signal, "SIGXCPU", -999):
        return {"failed": "TimeoutError"}
    return {"failed": "ChildExit", "exit": int(proc.returncode or 0)}


# --- Manifests, environments and suite orchestration -------------------------------------


def load_files(manifests=MANIFESTS) -> list[dict]:
    """Manifest entries with their local file path, hash checked before timing.

    Passwords are held in the returned dicts and never written into a receipt.
    """
    out: list[dict] = []
    for manifest in manifests:
        folder = manifest.parent / ("files" if manifest.name == "manifest.csv" else manifest.stem)
        with manifest.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        for row in rows:
            path = folder / row["file"]
            if not path.is_file():
                raise SystemExit(
                    f"missing corpus file {path}; run bench/corpus/fetch.py --from DIR"
                )
            data = path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if digest != row["sha256"]:
                raise SystemExit(f"hash mismatch on {path}; refusing to measure wrong bytes")
            out.append(
                {
                    "id": row["id"],
                    "file": row["file"],
                    "path": str(path.resolve()),
                    "sha256": digest,
                    "bytes": len(data),
                    "password": row.get("password") or "",
                }
            )
    return out


def machine_info() -> dict:
    model = platform.machine()
    cpu_model = ""
    if sys.platform == "darwin":
        for key in ("machdep.cpu.brand_string", "hw.model"):
            ran = subprocess.run(["sysctl", "-n", key], capture_output=True, text=True)
            value = ran.stdout.strip()
            if ran.returncode == 0 and value:
                if key == "hw.model":
                    model = value
                else:
                    cpu_model = value
    return {
        "model": model,
        "cpu_model": cpu_model,
        "cores": os.cpu_count(),
        "os": platform.platform(),
    }


def uptime() -> str:
    return subprocess.run(["uptime"], check=True, capture_output=True, text=True).stdout.strip()


def collect_environments(reuse: bool) -> dict:
    """Install (or reuse) the one environment per library under bench/out/libraries/.

    Returns environment dictionaries in ask_libraries.py's receipt format.
    """
    envs = {}
    for name in ENVIRONMENTS:
        py = python_of(name)
        if not (reuse and py.is_file()):
            envs[name] = install(name)
            continue
        ran = subprocess.run(
            [
                str(py),
                "-E",
                "-s",
                "-c",
                f"import json, sys; {BUILDS[name]};"
                " print(json.dumps([sys.version.split()[0], m.__file__, build]))",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        listed = subprocess.run(
            ["uv", "pip", "list", "--format", "json", "--python", str(py)],
            check=True,
            capture_output=True,
            text=True,
        )
        python_version, file, build = json.loads(ran.stdout.splitlines()[-1])
        if not Path(file).is_relative_to(OUT / name):
            raise SystemExit(f"{name} imported from {file}, outside its environment")
        envs[name] = {
            "python": python_version,
            "build": build,
            "packages": {e["name"]: e["version"] for e in json.loads(listed.stdout)},
        }
    return envs


def load_progress(path: Path) -> dict[tuple[str, str, str, int], dict]:
    done: dict[tuple[str, str, str, int], dict] = {}
    if not path.exists():
        return done
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            row = json.loads(line)
            done[(row["task"], row["column"], row["file"], row["round"])] = row["result"]
    return done


def run_suite(
    files: list[dict],
    tasks: tuple[str, ...] = tuple(TASKS),
    rounds: int = ROUNDS,
    limits: Limits | None = None,
    progress_path: Path | None = None,
    measure_fn: Callable[..., dict] = measure_once,
    resume: bool = True,
    uptime_fn: Callable[[], str] = uptime,
) -> dict:
    """Measure every task, column and file for `rounds` rounds, one child at a time.

    Round-major within each task: round 0 for all columns and files, then round 1,
    and so on. With progress_path given, each finished child is appended and
    flushed; a resume with resume=True skips children already recorded, never
    cutting a file's remaining rounds. A column whose answer is `no interface`
    is marked not offering the task and no further child of it is spawned
    (adapters hold `None` for such tasks, independent of the file).
    """
    lim = limits if limits is not None else Limits()
    done = load_progress(progress_path) if (progress_path is not None and resume) else {}
    no_interface: set[tuple[str, str]] = set()
    for (task, col, _file, _rnd), result in done.items():
        if result.get("no interface"):
            no_interface.add((task, col))

    task_blocks: dict[str, dict] = {}
    for task in tasks:
        up_before = uptime_fn()
        t_task = time.monotonic()
        for rnd in range(rounds):
            for col in TASK_COLUMNS[task]:
                for f in files:
                    name = f["file"]
                    if (task, col) in no_interface:
                        break
                    key = (task, col, name, rnd)
                    if key in done:
                        result = done[key]
                    else:
                        lib, rules = TASK_COLUMNS[task][col]
                        env = dict(os.environ, PYTHONHASHSEED="0")
                        env.pop("PDF_PASSWORD", None)
                        if f["password"]:
                            env["PDF_PASSWORD"] = f["password"]
                        env.pop("PDFACTS_RULES", None)
                        if rules is not None:
                            env["PDFACTS_RULES"] = rules
                        command = isolated(
                            lib, str(HERE / "adapters" / f"{lib}_.py"), task, f["path"]
                        )
                        result = measure_fn(command, env, lim)
                        done[key] = result
                        if progress_path is not None:
                            with progress_path.open("a", encoding="utf-8") as handle:
                                handle.write(
                                    json.dumps(
                                        {
                                            "task": task,
                                            "column": col,
                                            "file": name,
                                            "round": rnd,
                                            "result": result,
                                        }
                                    )
                                    + "\n"
                                )
                                handle.flush()
                    if result.get("no interface"):
                        no_interface.add((task, col))
        up_after = uptime_fn()

        columns_out: dict[str, dict[str, dict] | None] = {}
        for col in TASK_COLUMNS[task]:
            if (task, col) in no_interface:
                columns_out[col] = None
                continue
            per_file = {}
            for f in files:
                name = f["file"]
                entries = [
                    done[(task, col, name, r)]
                    for r in range(rounds)
                    if (task, col, name, r) in done
                ]
                if len(entries) < rounds:
                    raise RuntimeError(
                        f"incomplete rounds for {task}, {col}, {name}: {len(entries)}"
                    )
                per_file[name] = best_round(entries)
            columns_out[col] = per_file
        task_blocks[task] = {
            "question": TASKS[task],
            "wall_seconds": round(time.monotonic() - t_task, 2),
            "reference": REFERENCE_COLUMN[task],
            "files_total": len(files),
            "uptime": {"before": up_before, "after": up_after},
            "columns": columns_out,
        }
    return task_blocks


def table_for_task(task: str, block: dict) -> str:
    """Markdown table and failure lists of one task, computed from its columns."""
    summary = summarize_task(
        block["columns"], block.get("reference", REFERENCE_COLUMN[task]), block["files_total"]
    )
    ref = summary["reference"]
    common_note = (
        f"Common files in every ratio: {summary['common_files']} of {block['files_total']}."
    )
    if summary["reference_common_median"] is not None:
        common_note += f" Median of {ref} on them: {summary['reference_common_median']:.4f} s."
    lines = [
        f"### {block['question']}",
        "",
        common_note,
        "",
        "| Column | ok | failed | median s | p90 s | "
        + f"ratio vs {ref} | median items | median RSS MiB | slowest file (s) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for col, s in summary["columns"].items():
        if s.get("no interface"):
            lines.append(f"| {col} | no interface | — | — | — | — | — | — | — |")
            continue
        label = col + ("*" if s.get("low level") else "")
        if s["median_time"] is None:
            lines.append(f"| {label} | 0 | {s['failed']} | — | — | — | — | — | — |")
            continue
        ratio = f"{s['ratio']:.2f}" if s["ratio"] is not None else "—"
        slowest = s["slowest_file"].replace("|", "\\|") if s["slowest_file"] is not None else "—"
        lines.append(
            f"| {label} | {s['ok']} | {s['failed']} | {s['median_time']:.4f} | {s['p90_time']:.4f} "
            f"| {ratio} | {s['median_count']:.0f} | {s['median_rss_bytes'] / (1024 * 1024):.1f} "
            f"| {slowest} ({s['slowest_time']:.4f}) |"
        )
    failures = []
    for col, s in summary["columns"].items():
        if s.get("failed_files"):
            listing = ", ".join(f"{name} ({etype})" for name, etype in s["failed_files"].items())
            failures.append(f"- **{col}**: {listing}")
    if failures:
        lines.extend(["", "Files not read (error type names):", ""] + failures)
    if any(s.get("low level") for s in summary["columns"].values() if not s.get("no interface")):
        lines.extend(["", "* = way without a direct call of the library (`low level`)."])
    return "\n".join(lines).rstrip() + "\n"


def tables(receipt: dict) -> str:
    parts = []
    for task in TASKS:
        if task in receipt["tasks"]:
            parts.append(table_for_task(task, receipt["tasks"][task]))
    return "\n".join(p.rstrip() for p in parts).rstrip() + "\n"


def git_commit() -> str:
    return subprocess.run(
        ["git", "describe", "--always", "--dirty", "--abbrev=40", "--exclude=*"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--table", action="store_true", help="print tables of time_receipt.json")
    parser.add_argument(
        "--resume", action="store_true", help="keep existing envs and progress JSONL"
    )
    parser.add_argument("--rounds", type=int, default=ROUNDS)
    parser.add_argument(
        "--limit-files", type=int, default=0, help="first N files per manifest (smoke)"
    )
    parser.add_argument("--receipt", type=Path, default=RECEIPT_PATH)
    parser.add_argument("--progress", type=Path, default=PROGRESS_PATH)
    options = parser.parse_args(argv)

    if options.table:
        receipt = json.loads(options.receipt.read_text(encoding="utf-8"))
        print(tables(receipt), end="")
        return 0

    files = load_files(MANIFESTS)
    if options.limit_files:
        per_folder: dict[str, int] = {}
        kept = []
        for f in files:
            key = Path(f["path"]).parent.name
            seen = per_folder.get(key, 0)
            if seen < options.limit_files:
                kept.append(f)
                per_folder[key] = seen + 1
        files = kept
    if not options.resume:
        options.progress.unlink(missing_ok=True)
    options.receipt.parent.mkdir(parents=True, exist_ok=True)
    options.progress.parent.mkdir(parents=True, exist_ok=True)

    envs = collect_environments(reuse=options.resume)
    up_start = uptime()
    t_start_wall = time.monotonic()
    task_blocks = run_suite(
        files,
        rounds=options.rounds,
        progress_path=options.progress,
        resume=options.resume,
    )
    up_end = uptime()
    receipt = {
        "commit": git_commit(),
        "date": date.today().isoformat(),
        "platform": platform.platform(),
        "machine": machine_info(),
        "wall_seconds": round(time.monotonic() - t_start_wall, 2),
        "uptime": {"before": up_start, "after": up_end},
        "rounds": options.rounds,
        "limits": {
            "wall_seconds": SECONDS,
            "cpu_seconds": CPU_SECONDS,
            "memory_bytes": MEMORY_BYTES,
        },
        "environments": envs,
        "files": [{k: f[k] for k in ("id", "file", "sha256", "bytes")} for f in files],
        "tasks": task_blocks,
    }
    options.receipt.write_text(
        json.dumps(receipt, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(tables(receipt), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
