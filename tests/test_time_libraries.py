"""Runner, limits and statistics of time_libraries.py, with constructed results.

The other libraries are not installed in this environment and are never
imported here; child-process tests run small stdlib Python scripts.
"""

from __future__ import annotations

import ast
import contextlib
import json
import os
import signal
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

LIBRARIES = Path(__file__).resolve().parents[1] / "bench" / "libraries"
sys.path.insert(0, str(LIBRARIES))

import time_libraries as tl  # noqa: E402

MIB = 1024 * 1024


@pytest.fixture(autouse=True)
def _constructed_git_commit(monkeypatch, tmp_path_factory):
    """Tests inject a constructed commit so no .git checkout is needed; git_commit stays strict.

    The machine identity is kept in a temporary directory of its own, beside
    the test's directory, so no test writes into the user's state directory.
    """
    monkeypatch.setattr(tl, "git_commit", lambda: "a" * 40)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("xdg-state-home")))


def ok(time_s: float, rss: int = 10 * MIB, count: int = 5, low: bool = False) -> dict:
    return {"time": time_s, "rss_bytes": rss, "count": count, "low level": low}


# --- percentile -------------------------------------------------------------------


def test_percentile_is_linear_on_sorted_values():
    values = [10, 2, 8, 4, 6, 1, 9, 3, 7, 5]  # 1..10 unsorted
    assert tl.percentile(values, 0.0) == 1.0
    assert tl.percentile(values, 1.0) == 10.0
    assert tl.percentile(values, 0.5) == pytest.approx(5.5)
    assert tl.percentile(values, 0.9) == pytest.approx(9.1)
    assert tl.percentile((4.0,), 0.9) == 4.0


@pytest.mark.parametrize("bad_q", [-0.1, 1.1])
def test_percentile_refuses_out_of_range_q(bad_q):
    with pytest.raises(ValueError):
        tl.percentile([1.0], bad_q)


def test_percentile_of_nothing_raises():
    with pytest.raises(ValueError):
        tl.percentile([], 0.5)


# --- best_round -------------------------------------------------------------------


def test_best_round_is_fastest_cpu_and_largest_rss_over_all_five():
    rounds = [
        {"time": 0.5, "rss_bytes": 100, "count": 9, "low level": False},
        {"time": 0.2, "rss_bytes": 120, "count": 7, "low level": True},
        {"time": 0.3, "rss_bytes": 150, "count": 8, "low level": False},
        {"time": 0.4, "rss_bytes": 110, "count": 6, "low level": False},
        {"time": 0.25, "rss_bytes": 90, "count": 5, "low level": False},
    ]
    assert tl.best_round(rounds) == {
        "time": 0.2,
        "rss_bytes": 150,
        "count": 7,
        "low level": True,
    }


def test_best_round_one_failed_round_makes_file_failed():
    rounds = [{"time": 0.1, "rss_bytes": 100, "count": 1}] * 4 + [{"failed": "TimeoutError"}]
    assert tl.best_round(rounds) == {"failed": "TimeoutError", "rounds_failed": 1}


# --- summarize_task ---------------------------------------------------------------


def test_summary_keeps_common_files_only_in_ratios_and_names_failures():
    columns = {
        "pdfacts V1": {
            "a.pdf": ok(2.0, count=10),
            "b.pdf": ok(4.0, count=20),
            "c.pdf": {"failed": "TimeoutError"},
            "d.pdf": ok(8.0, count=40),
        },
        "other": {
            "a.pdf": ok(3.0, count=100),
            "b.pdf": ok(6.0, count=200),
            "c.pdf": ok(1.0, count=1),
            "d.pdf": {"failed": "PdfError"},
        },
        "no-way": None,
    }
    s = tl.summarize_task(columns, "pdfacts V1", 4)
    assert s["common_files"] == 2  # only a.pdf and b.pdf succeeded for both
    assert s["reference_common_median"] == 3.0  # median of A's [2, 4], not [2, 4, 8]
    ref = s["columns"]["pdfacts V1"]
    assert (ref["ok"], ref["failed"]) == (3, 1)
    assert ref["failed_files"] == {"c.pdf": "TimeoutError"}
    assert ref["median_time"] == 4.0  # median of [2, 4, 8]
    assert ref["p90_time"] == pytest.approx(7.2)  # pos 1.8 of [2, 4, 8]
    assert (ref["slowest_file"], ref["slowest_time"]) == ("d.pdf", 8.0)
    assert ref["median_count"] == 20.0
    assert ref["median_rss_bytes"] == 10.0 * MIB
    assert ref["common_median_time"] == 3.0 and ref["ratio"] == 1.0

    oth = s["columns"]["other"]
    assert (oth["ok"], oth["failed"]) == (3, 1)
    assert oth["failed_files"] == {"d.pdf": "PdfError"}
    # Own median of [3, 6, 1] = 3; ratio median over a,b only: [3, 6] = 4.5.
    assert oth["median_time"] == 3.0
    assert oth["common_median_time"] == 4.5
    assert oth["ratio"] == pytest.approx(4.5 / 3.0)

    none_col = s["columns"]["no-way"]
    assert none_col["no interface"] is True and none_col["ratio"] is None


def test_summary_tie_on_slowest_is_deterministic_by_file_name():
    columns = {
        "ref": {"z.pdf": ok(5.0), "a.pdf": ok(5.0), "m.pdf": ok(1.0)},
    }
    s = tl.summarize_task(columns, "ref", 3)
    assert s["columns"]["ref"]["slowest_file"] == "a.pdf"


def test_summary_all_failed_or_no_common_has_none_stats_not_made_up_values():
    columns = {
        "ref": {"a.pdf": ok(2.0), "b.pdf": {"failed": "E1"}},
        "x": {"a.pdf": {"failed": "E2"}, "b.pdf": ok(4.0)},
    }
    s = tl.summarize_task(columns, "ref", 2)
    assert s["common_files"] == 0
    assert s["reference_common_median"] is None
    for col in ("ref", "x"):
        assert s["columns"][col]["ratio"] is None
        assert s["columns"][col]["common_median_time"] is None
    only_bad = tl.summarize_task({"ref": {"a.pdf": {"failed": "E"}}}, "ref", 1)["columns"]["ref"]
    assert only_bad["median_time"] is None and only_bad["slowest_file"] is None
    assert only_bad["ok"] == 0 and only_bad["failed"] == 1


def test_summary_requires_reference_offered():
    with pytest.raises(ValueError):
        tl.summarize_task({"ref": None, "a": {"f.pdf": ok(1.0)}}, "ref", 1)


# --- well_formed_result ------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "good"),
    [
        ({"value": 0, "rss_bytes": 1024, "low level": False}, True),
        ({"value": 5, "rss_bytes": 1024, "low level": True}, True),
        ({"refused": "password", "error_type": "NeedsPassword"}, True),
        ({"refused": "error", "error_type": "PdfError"}, True),
        ({"no interface": True}, True),
        ({"refused": "error", "error_type": "PdfError", "why": "document text"}, False),
        ({"refused": "error", "error_type": "ValueError: document text"}, False),
        ({"refused": "error", "error_type": ""}, False),
        ({"refused": "broken kind", "error_type": "PdfError"}, False),
        ({"value": True, "rss_bytes": 1, "low level": False}, False),
        ({"value": -1, "rss_bytes": 1, "low level": False}, False),
        ({"value": 1, "rss_bytes": -1, "low level": False}, False),
        ({"value": 1, "rss_bytes": 1, "low level": "yes"}, False),
        ({"value": 1, "rss_bytes": 1}, False),
        ({"no interface": False}, False),
        ({"no interface": True, "value": 1}, False),
        ("text", False),
        (None, False),
    ],
)
def test_result_shape_admits_no_document_text_or_message(said, good):
    assert tl.well_formed_result(said) is good


# --- measure_once on real stdlib children --------------------------------------------


def run_script(tmp_path: Path, body: str, limits: tl.Limits, file_name: str = "child.py"):
    script = tmp_path / file_name
    script.write_text(body, encoding="utf-8")
    return tl.measure_once([sys.executable, str(script)], {"PATH": "/usr/bin:/bin"}, limits)


def test_measure_once_reads_last_json_and_child_cpu_not_sleep_wall(tmp_path):
    lim = tl.Limits(wall_seconds=10, cpu_seconds=5, memory_bytes=512 * MIB, poll_seconds=0.005)
    body = (
        "import json, time\n"
        "print('library noise line')\n"
        "t0 = time.process_time()\n"
        "while time.process_time() - t0 < 0.05: pass\n"
        "time.sleep(1.0)\n"
        "print(json.dumps({'value': 7, 'rss_bytes': 1234567, 'low level': True}))\n"
    )
    got = run_script(tmp_path, body, lim)
    assert got["count"] == 7 and got["rss_bytes"] == 1234567 and got["low level"] is True
    assert got["time"] > 0.01  # CPU work measured
    # The 1 s sleep is wall time, not CPU time. The child's start-up CPU varies by
    # machine (about 0.5 s under emulation), so compare with the same child
    # without the sleep instead of with a fixed bound.
    awake = run_script(tmp_path, body.replace("time.sleep(1.0)", "pass"), lim, "awake.py")
    assert got["time"] - awake["time"] < 0.5


def test_measure_once_wall_timeout_kills_process_group(tmp_path):
    lim = tl.Limits(wall_seconds=0.3, cpu_seconds=20, memory_bytes=1024 * MIB, poll_seconds=0.01)
    t0 = time.monotonic()
    got = run_script(tmp_path, "import time\ntime.sleep(30)\n", lim)
    assert got == {"failed": "TimeoutError"}
    assert time.monotonic() - t0 < 5.0


def test_measure_once_memory_limit_kills_large_child(tmp_path):
    lim = tl.Limits(wall_seconds=15, cpu_seconds=20, memory_bytes=64 * MIB, poll_seconds=0.005)
    body = (
        "import time\n"
        "x = bytearray(200 * 1024 * 1024)\n"
        "for i in range(0, len(x), 4096): x[i] = 1\n"
        "time.sleep(20)\n"
    )
    t0 = time.monotonic()
    got = run_script(tmp_path, body, lim)
    assert got["failed"] in ("MemoryLimit", "MemoryError")
    assert time.monotonic() - t0 < 10.0


def test_measure_once_cpu_limit_stops_spinning_child(tmp_path):
    lim = tl.Limits(wall_seconds=12, cpu_seconds=1, memory_bytes=1024 * MIB, poll_seconds=0.01)
    t0 = time.monotonic()
    got = run_script(tmp_path, "while True: pass\n", lim)
    assert got["failed"] in ("TimeoutError", "ChildExit")
    assert time.monotonic() - t0 < 9.0


@pytest.mark.parametrize(
    "body",
    [
        "import sys\nprint('secret words')\nsys.stderr.write('secret words')\nsys.exit(3)\n",
        "import json\nprint(json.dumps({'refused': 'error', 'error_type': 'E', 'why': 's'}))\n",
        "print('not json secret')\n",
    ],
)
def test_measure_once_never_puts_stdout_or_stderr_text_into_failures(tmp_path, body):
    lim = tl.Limits(wall_seconds=5, cpu_seconds=5, memory_bytes=512 * MIB, poll_seconds=0.01)
    got = run_script(tmp_path, body, lim)
    assert "failed" in got
    assert "secret" not in json.dumps(got)
    assert "document" not in json.dumps(got)


def test_process_rss_bytes_live_and_gone_process():
    import subprocess

    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1.0)"])
    try:
        time.sleep(0.1)
        rss = tl.process_rss_bytes(proc.pid)
        assert isinstance(rss, int) and rss > 0
    finally:
        proc.wait()
    assert tl.process_rss_bytes(proc.pid) is None


# --- run_suite with constructed measure_fn ------------------------------------------


def fake_files():
    return [
        {"id": "1", "file": "a.pdf", "path": "/nonexistent/a.pdf", "password": ""},
        {"id": "2", "file": "b.pdf", "path": "/nonexistent/b.pdf", "password": "topsecret"},
    ]


def test_run_suite_rounds_no_interface_failures_resume_and_passwords(tmp_path, monkeypatch):
    monkeypatch.setenv("PDF_PASSWORD", "parent-leak")
    monkeypatch.setenv("PDFACTS_RULES", "v3")  # must not leak into basic columns
    progress = tmp_path / "progress.jsonl"
    calls = []

    def col_label_of(task, adapter_name, rules_env):
        for label, (lib, rules) in tl.TASK_COLUMNS[task].items():
            if f"{lib}_.py" == adapter_name and rules == rules_env:
                return label
        raise AssertionError((task, adapter_name, rules_env))

    def measure(command, env, limits):
        task, adapter, file = command[-2], Path(command[-3]).name, Path(command[-1]).name
        label = col_label_of(task, adapter, env.get("PDFACTS_RULES"))
        assert env.get("PDF_PASSWORD") != "parent-leak"
        assert "PDFACTS_RULES" not in env or task == "words-boxes"
        calls.append((task, label, file))
        if label == "pypdf" and task == "words-boxes":
            return {"no interface": True}
        if task == "open-pages" and file == "b.pdf" and label != "pypdfium2":
            return {"failed": "TimeoutError"}
        return ok(1.0 + len(calls) % 3, count=4)

    state = {"left": 15}

    def flaky(command, env, limits):
        if state["left"] == 0:
            raise RuntimeError("simulated interruption")
        state["left"] -= 1
        return measure(command, env, limits)

    lim = tl.Limits(wall_seconds=1, cpu_seconds=1, memory_bytes=MIB)
    with pytest.raises(RuntimeError, match="simulated interruption"):
        tl.run_suite(
            fake_files(),
            tasks=("open-pages", "words-boxes"),
            rounds=3,
            limits=lim,
            progress_path=progress,
            measure_fn=flaky,
            uptime_fn=lambda: "load 0",
        )
    progress_text = progress.read_text(encoding="utf-8")
    assert "topsecret" not in progress_text and "parent-leak" not in progress_text

    calls.clear()
    blocks = tl.run_suite(
        fake_files(),
        tasks=("open-pages", "words-boxes"),
        rounds=3,
        limits=lim,
        progress_path=progress,
        measure_fn=measure,
        resume=True,
        uptime_fn=lambda: "load 1",
    )

    # Non-no-interface (task, column, file) cells ran for every missing round and no others.
    done_before = {}
    for line in progress_text.splitlines():
        row = json.loads(line)
        key = (row["task"], row["column"], row["file"])
        done_before[key] = done_before.get(key, 0) + 1
    ran_after = {}
    for key in calls:
        ran_after[key] = ran_after.get(key, 0) + 1
    ni_cols = {
        (t, col_label)
        for t, blk in blocks.items()
        for col_label, val in blk["columns"].items()
        if val is None
    }
    assert ("words-boxes", "pypdf") in ni_cols
    for key in set(done_before) | set(ran_after):
        if key[:2] in ni_cols:
            # Either already no interface before (0 new calls), or discovered now (1 new call).
            assert ran_after.get(key, 0) <= 1
        else:
            assert done_before.get(key, 0) + ran_after.get(key, 0) == 3, key
    # b.pdf of no-interface pypdf words never ran at all.
    assert ("words-boxes", "pypdf", "b.pdf") not in ran_after

    # A further resume with no interface already in progress runs nothing for it.
    def no_pypdf_words(command, env, limits):
        if "pypdf_.py" in command and "words-boxes" in command:
            raise AssertionError("no-interface column ran again after resume")
        return ok(2.0)

    tl.run_suite(
        fake_files(),
        tasks=("words-boxes",),
        rounds=3,
        limits=lim,
        progress_path=progress,
        measure_fn=no_pypdf_words,
        resume=True,
        uptime_fn=lambda: "load 2",
    )

    for blk in blocks.values():
        assert blk["wall_seconds"] >= 0
    words = blocks["words-boxes"]["columns"]
    assert words["pypdf"] is None
    open_cols = blocks["open-pages"]["columns"]
    for col in ("pdfacts", "pypdf", "pdfplumber", "PyMuPDF"):
        assert open_cols[col]["b.pdf"]["failed"] == "TimeoutError"
        assert open_cols[col]["b.pdf"]["rounds_failed"] == 3
        assert open_cols[col]["a.pdf"]["time"] in (1.0, 2.0, 3.0)
    s = tl.summarize_task(open_cols, "pdfacts", 2)
    assert s["common_files"] == 1


def test_table_for_task_formats_known_cells_and_marks_no_interface():
    block = {
        "question": "words of all pages with their boxes",
        "reference": "pdfacts V1",
        "files_total": 3,
        "columns": {
            "pdfacts V1": {"a.pdf": ok(2.0), "b.pdf": ok(4.0), "c.pdf": ok(8.0)},
            "pdfplumber": {
                "a.pdf": ok(1.0, count=10),
                "b.pdf": ok(3.0, count=30),
                "c.pdf": {"failed": "PdfError"},
            },
            "pypdf": None,
        },
    }
    md = tl.table_for_task("words-boxes", block)
    lines = [line for line in md.splitlines() if line.startswith("|")]
    assert all(line.count("|") == lines[0].count("|") for line in lines)
    assert "| pypdf | no interface |" in md
    assert "* = way without" not in md
    # Common files across offering columns are {a, b}: medians there are ref 3.0 and pdfplumber 2.0.
    assert "Common files in every ratio: 2 of 3." in md
    row = next(line for line in lines if line.startswith("| pdfacts V1 |"))
    assert "| 3 | 0 | 4.0000 | 7.2000 | 1.00 | 5 | 10.0 | c.pdf (8.0000) |" in row
    row_p = next(line for line in lines if line.startswith("| pdfplumber |"))
    # Ratio of common median 2.0 over ref common median 3.0 = 0.67.
    assert "| 2 | 1 | 2.0000 | 2.8000 | 0.67 |" in row_p
    assert "c.pdf (PdfError)" in md


def test_table_shows_low_level_asterisk_and_common_set():
    block = {
        "question": "open and count pages",
        "reference": "pdfacts",
        "files_total": 2,
        "columns": {
            "pdfacts": {"a.pdf": ok(2.0), "b.pdf": ok(4.0)},
            "pypdfium2": {"a.pdf": ok(1.0, low=True), "b.pdf": {"failed": "E"}},
        },
    }
    md = tl.table_for_task("open-pages", block)
    assert "| pypdfium2* |" in md
    assert "Common files in every ratio: 1 of 2." in md
    assert "b.pdf (E)" in md
    assert "* = way without a direct call" in md


def test_modules_import_no_pdf_library_bindings():
    forbidden = {
        "pymupdf",
        "fitz",
        "pypdf",
        "pdfplumber",
        "pdfminer",
        "pypdfium2",
        "pikepdf",
        "pdfacts",
    }
    for rel in ("bench/libraries/time_libraries.py", "bench/libraries/adapters/asking.py"):
        tree = ast.parse((LIBRARIES.parents[1] / rel).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in forbidden, (rel, alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] not in forbidden, (rel, node.module)


def test_tables_puts_blank_line_between_task_sections():
    block = {
        "question": "q",
        "reference": "pdfacts",
        "files_total": 1,
        "columns": {"pdfacts": {"a.pdf": ok(1.0)}},
    }
    receipt = {
        "tasks": {
            "open-pages": dict(block, question="open"),
            "fields": dict(block, question="fields"),
        }
    }
    md = tl.tables(receipt)
    assert "### open" in md and "### fields" in md
    assert "\n\n### fields" in md


# --- Review of bfff5ca: five blocking findings and process-group cleanup on Ctrl-C -----


def test_measure_once_child_exiting_between_polls_held_to_wall_deadline():
    # Reviewer repro: sleeps 40 ms (> 20 ms wall limit) and exits during the
    # runner's 250 ms poll sleep.
    cmd = [
        sys.executable,
        "-c",
        "import time,json,resource; time.sleep(.04); x=bytearray(32*1024**2); "
        'print(json.dumps({"value":1,"rss_bytes":resource.getrusage('
        'resource.RUSAGE_SELF).ru_maxrss,"low level":False}))',
    ]
    lim = tl.Limits(wall_seconds=0.02, cpu_seconds=20, memory_bytes=1024 * MIB, poll_seconds=0.25)
    for _ in range(3):
        got = tl.measure_once(cmd, dict(os.environ), lim)
        assert got == {"failed": "TimeoutError"}, got


def test_measure_once_child_reported_peak_above_memory_limit_fails():
    # Child's own RUSAGE_SELF peak is above 20 MiB; no runner poll sees it live
    # because the child exits inside the 250 ms poll interval.
    scale = 1 if sys.platform == "darwin" else 1024
    code = (
        "import time,json,resource,sys; time.sleep(.04); x=bytearray(32*1024**2); "
        f"r=int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*{scale}); "
        'print(json.dumps({"value":1,"rss_bytes":r,"low level":False}))'
    )
    lim = tl.Limits(wall_seconds=10, cpu_seconds=20, memory_bytes=20 * MIB, poll_seconds=0.25)
    got = tl.measure_once([sys.executable, "-c", code], dict(os.environ), lim)
    assert got == {"failed": "MemoryLimit"}, got

    # Even a purely reported peak above the limit fails, with real RSS tiny.
    fake_peak = [
        sys.executable,
        "-c",
        'import json; print(json.dumps({"value":1,"rss_bytes":40*1024**2,"low level":False}))',
    ]
    got_fake = tl.measure_once(fake_peak, dict(os.environ), lim)
    assert got_fake == {"failed": "MemoryLimit"}, got_fake


def test_measure_once_keyboard_interrupt_kills_process_group(tmp_path):
    pidfile = tmp_path / "pids.json"
    child_py = tmp_path / "spawner.py"
    child_py.write_text(
        "import json, os, subprocess, sys, time\n"
        # The grandchild must not hold the stdout pipe, or measure_once waits
        # for its own sleep to end and a kill of the child alone passes too.
        "gc = subprocess.Popen("
        '[sys.executable, "-c", "import time; time.sleep(30)"], stdout=subprocess.DEVNULL)\n'
        # Written whole and then renamed into place, so that the file exists
        # only once it holds both numbers.
        f"with open({str(pidfile)!r} + '.part', 'w') as f:\n"
        "    json.dump([os.getpid(), gc.pid], f)\n"
        f"os.replace({str(pidfile)!r} + '.part', {str(pidfile)!r})\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )

    def running(pid: int) -> bool:
        stat = Path(f"/proc/{pid}/stat")
        if Path("/proc/self/stat").exists():
            # Linux: the state follows the parenthesised command name.
            try:
                state = stat.read_text(encoding="ascii").rsplit(")", 1)[1].split()[0]
            except (FileNotFoundError, ProcessLookupError):
                # Gone before the read (ENOENT) or during it (ESRCH).
                return False
            return state != "Z"
        out = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True
        ).stdout.strip()
        return bool(out) and not out.startswith("Z")

    def rss_hook(_pid: int) -> int:
        deadline = time.monotonic() + 5.0
        while not pidfile.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        raise KeyboardInterrupt

    lim = tl.Limits(wall_seconds=25, cpu_seconds=20, memory_bytes=1024 * MIB, poll_seconds=0.05)
    pids: list[int] = []
    try:
        with pytest.raises(KeyboardInterrupt):
            tl.measure_once([sys.executable, str(child_py)], dict(os.environ), lim, rss_of=rss_hook)
        pids = json.loads(pidfile.read_text(encoding="utf-8"))
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and any(running(p) for p in pids):
            time.sleep(0.05)
        assert not any(running(p) for p in pids), (
            f"processes still running: {[p for p in pids if running(p)]}"
        )
    finally:
        if pidfile.exists():
            for p in json.loads(pidfile.read_text(encoding="utf-8")):
                with contextlib.suppress(OSError):
                    os.kill(p, signal.SIGKILL)
            if pids:
                with contextlib.suppress(OSError):
                    os.killpg(pids[0], signal.SIGKILL)


def _extract_time_fields(fake_c, fake_pdfium, failed_cls):
    adapter = LIBRARIES / "adapters" / "pypdfium2_.py"
    tree = ast.parse(adapter.read_text(encoding="utf-8"))
    fn = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "time_fields"
    )
    module = ast.fix_missing_locations(ast.Module(body=[fn], type_ignores=[]))
    ns = {"c": fake_c, "pypdfium2": fake_pdfium, "Failed": failed_cls}
    exec(compile(module, str(adapter), "exec"), ns)  # noqa: S102 - adapter function under test
    return ns["time_fields"]


def _stub_pdfium(raw_c):
    state = {"doc_closed": False, "pages_closed": []}

    class FakeDoc:
        def __init__(self, path, password=None):
            self.path = path

        def init_forms(self):
            pass

        def __len__(self):
            return 1

        def __getitem__(self, index):
            page = types.SimpleNamespace(raw=999, close=lambda: state["pages_closed"].append(index))
            return page

        def close(self):
            state["doc_closed"] = True

    fake_mod = types.SimpleNamespace(PdfDocument=FakeDoc)
    return fake_mod, state


@pytest.mark.parametrize(
    ("count", "handles"),
    [(-1, {}), (1, {0: None}), (1, {0: 0})],
    ids=["negative-count", "null-handle-none", "null-handle-zero"],
)
def test_pypdfium2_time_fields_fails_on_negative_count_or_null_handle(monkeypatch, count, handles):
    monkeypatch.syspath_prepend(str(LIBRARIES / "adapters"))
    from asking import Failed

    closed_annots = []

    def get_annot(_raw, j):
        return handles.get(j)

    raw_c = types.SimpleNamespace(
        FPDF_ANNOT_WIDGET=20,
        FPDFPage_GetAnnotCount=lambda _raw: count,
        FPDFPage_GetAnnot=get_annot,
        FPDFAnnot_GetSubtype=lambda _a: 20,
        FPDFPage_CloseAnnot=lambda a: closed_annots.append(a),
    )
    fake_mod, state = _stub_pdfium(raw_c)
    fn = _extract_time_fields(raw_c, fake_mod, Failed)
    with pytest.raises(Failed):
        fn("constructed.pdf", None)
    assert state["pages_closed"] == [0] and state["doc_closed"] is True


def test_pypdfium2_time_fields_control_counts_and_closes_valid_handles(monkeypatch):
    monkeypatch.syspath_prepend(str(LIBRARIES / "adapters"))
    from asking import Failed

    handles = {0: 101, 1: 102, 2: 103}
    subtypes = {101: 20, 102: 7, 103: 20}
    closed = []
    raw_c = types.SimpleNamespace(
        FPDF_ANNOT_WIDGET=20,
        FPDFPage_GetAnnotCount=lambda _raw: 3,
        FPDFPage_GetAnnot=lambda _raw, j: handles[j],
        FPDFAnnot_GetSubtype=lambda a: subtypes[a],
        FPDFPage_CloseAnnot=lambda a: closed.append(a),
    )
    fake_mod, state = _stub_pdfium(raw_c)
    fn = _extract_time_fields(raw_c, fake_mod, Failed)
    assert fn("constructed.pdf", None) == 2
    assert closed == [101, 102, 103]
    assert state["pages_closed"] == [0] and state["doc_closed"] is True

    # Zero annotations is still a valid count of zero widgets.
    raw_c0 = types.SimpleNamespace(
        FPDF_ANNOT_WIDGET=20,
        FPDFPage_GetAnnotCount=lambda _raw: 0,
        FPDFPage_GetAnnot=lambda _raw, j: (_ for _ in ()).throw(AssertionError("looked up")),
        FPDFAnnot_GetSubtype=lambda a: 20,
        FPDFPage_CloseAnnot=lambda a: None,
    )
    fake_mod0, _ = _stub_pdfium(raw_c0)
    assert _extract_time_fields(raw_c0, fake_mod0, Failed)("constructed.pdf", None) == 0


def test_pypdfium2_fields_adapter_synthetic_null_annot_fails_file(tmp_path):
    from synthetic.builder import build, stream

    data = build(
        {
            1: b"<< /Type /Catalog /Pages 2 0 R >>",
            2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            3: (
                b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200]"
                b" /Contents 4 0 R /Annots [6 0 R] >>"
            ),
            4: stream(b""),
        },
        1,
    )
    pdf = tmp_path / "null-annot.pdf"
    pdf.write_bytes(data)
    adapter = str(LIBRARIES / "adapters" / "pypdfium2_.py")
    r = subprocess.run(
        [sys.executable, adapter, "fields", str(pdf)], capture_output=True, text=True, timeout=30
    )
    lines = r.stdout.strip().splitlines()
    assert lines, (r.returncode, r.stderr[-300:])
    said = json.loads(lines[-1])
    assert "value" not in said and said.get("refused") == "error", said

    lim = tl.Limits(wall_seconds=30, cpu_seconds=20, memory_bytes=1024 * MIB, poll_seconds=0.01)
    got = tl.measure_once([sys.executable, adapter, "fields", str(pdf)], dict(os.environ), lim)
    assert "failed" in got and got["failed"] != "MemoryLimit", got


def _one_file_suite(files, progress, **kw):
    return tl.run_suite(
        files,
        tasks=("open-pages",),
        rounds=1,
        progress_path=progress,
        uptime_fn=lambda: "constructed load",
        **kw,
    )["open-pages"]["columns"]["pdfacts"]["x.pdf"]


def test_run_suite_resume_refuses_changed_file_hash_like_reviewer():
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        fs = [{"file": "x.pdf", "path": "x.pdf", "password": "", "sha256": "0" * 64}]
        p = Path(d) / "p"

        def run(k):
            return _one_file_suite(
                fs,
                p,
                measure_fn=lambda *a: {"time": 1.0, "count": k, "rss_bytes": 4},
            )

        first = run(1)
        assert first["count"] == 1
        fs[0]["sha256"] = "1" * 64
        with pytest.raises(ValueError):
            run(2)
        # With the original hash unchanged, resume still reuses recorded rounds.
        fs[0]["sha256"] = "0" * 64

        def forbidden(*a):
            raise AssertionError("measured a cell already recorded in matching progress")

        again = _one_file_suite(fs, p, measure_fn=forbidden)
        assert again["count"] == 1


def test_run_suite_resume_refuses_changed_limits_commit_environment(tmp_path, monkeypatch):
    fs = [{"file": "x.pdf", "path": "x.pdf", "password": "supersecretpw", "sha256": "a" * 64}]
    fn = lambda *a: {"time": 1.0, "count": 1, "rss_bytes": 4}  # noqa: E731

    # Limits change
    p1 = tmp_path / "limits.jsonl"
    lim_a = tl.Limits(wall_seconds=10, cpu_seconds=5, memory_bytes=100 * MIB)
    lim_b = tl.Limits(wall_seconds=10, cpu_seconds=5, memory_bytes=200 * MIB)
    tl.run_suite(
        fs,
        tasks=("open-pages",),
        rounds=1,
        limits=lim_a,
        progress_path=p1,
        measure_fn=fn,
        uptime_fn=lambda: "",
    )
    with pytest.raises(ValueError):
        tl.run_suite(
            fs,
            tasks=("open-pages",),
            rounds=1,
            limits=lim_b,
            progress_path=p1,
            measure_fn=fn,
            uptime_fn=lambda: "",
        )

    # Code commit change (monkeypatched git_commit, no new parameters needed)
    p2 = tmp_path / "commit.jsonl"
    monkeypatch.setattr(tl, "git_commit", lambda: "commit-one")
    _one_file_suite(fs, p2, limits=lim_a, measure_fn=fn)
    monkeypatch.setattr(tl, "git_commit", lambda: "commit-two")
    with pytest.raises(ValueError):
        _one_file_suite(fs, p2, limits=lim_a, measure_fn=fn)

    # Environment change (default bound environment or platform summary)
    p3 = tmp_path / "env.jsonl"
    monkeypatch.setattr(tl.platform, "platform", lambda: "platform-A")
    _one_file_suite(fs, p3, limits=lim_a, measure_fn=fn)
    monkeypatch.setattr(tl.platform, "platform", lambda: "platform-B")
    with pytest.raises(ValueError):
        _one_file_suite(fs, p3, limits=lim_a, measure_fn=fn)

    # Passwords never appear in progress file or its metadata sidecar.
    sidecars = list(tmp_path.glob("*.meta.json"))
    assert sidecars, "expected metadata sidecar files beside progress JSONL"
    for f in list(tmp_path.iterdir()):
        assert "supersecretpw" not in f.read_text(encoding="utf-8"), f.name


def test_run_suite_refuses_legacy_unbound_progress_and_overwrites_on_fresh_run(tmp_path):
    fs = [{"file": "x.pdf", "path": "x.pdf", "password": "", "sha256": "b" * 64}]
    p = tmp_path / "legacy.jsonl"
    # Old bfff5ca format: plain rows, no binding sidecar and no row hash.
    old_row = {
        "task": "open-pages",
        "column": "pdfacts",
        "file": "x.pdf",
        "round": 0,
        "result": {"time": 9.0, "count": 111, "rss_bytes": 4},
    }
    p.write_text(json.dumps(old_row) + "\n", encoding="utf-8")
    with pytest.raises(ValueError):
        _one_file_suite(fs, p, measure_fn=lambda *a: {"time": 1.0, "count": 222, "rss_bytes": 4})

    # A fresh run (resume=False) replaces the legacy file so old rows never linger.
    _one_file_suite(
        fs, p, resume=False, measure_fn=lambda *a: {"time": 1.0, "count": 111, "rss_bytes": 4}
    )
    _one_file_suite(
        fs, p, resume=False, measure_fn=lambda *a: {"time": 2.0, "count": 222, "rss_bytes": 4}
    )
    rows = [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert rows and all(row["result"]["count"] == 222 for row in rows), rows


# --- Re-review of 5521b18: three remaining blocking findings --------------------------


def test_r3_delayed_rss_sample_rejects_completion_after_deadline():
    # Reviewer repro: child sleeps 40 ms (> 20 ms wall budget); one delayed
    # parent RSS sample (0.2 s) sees it already exited and must not accept it.
    cmd = [
        sys.executable,
        "-c",
        "import time,json; time.sleep(.04); "
        'print(json.dumps({"value":1,"rss_bytes":4,"low level":False}))',
    ]
    got = tl.measure_once(
        cmd, dict(os.environ), tl.Limits(wall_seconds=0.02), rss_of=lambda pid: time.sleep(0.2)
    )
    assert got == {"failed": "TimeoutError"}, got


def test_r3_slow_rss_sampler_within_budget_control_succeeds():
    # Control: slow RSS sampler (0.05 s) but generous 5 s wall budget: timely.
    cmd = [
        sys.executable,
        "-c",
        'import json; print(json.dumps({"value":3,"rss_bytes":4,"low level":False}))',
    ]
    got = tl.measure_once(
        cmd,
        dict(os.environ),
        tl.Limits(wall_seconds=5, memory_bytes=512 * MIB),
        rss_of=lambda pid: (time.sleep(0.05), 1024)[1],
    )
    assert got["count"] == 3, got


def test_r3_keyboard_interrupt_on_thread_start_kills_child():
    # Reviewer repro: Thread.start raises KeyboardInterrupt after Popen
    # already spawned the child. Child process group must be killed and child reaped.
    from unittest.mock import patch

    held = []

    def start_popen(*a, **kw):
        proc = subprocess.Popen(*a, **kw)
        held.append(proc)
        return proc

    try:
        with patch.object(tl.threading.Thread, "start", side_effect=KeyboardInterrupt):
            with pytest.raises(KeyboardInterrupt):
                tl.measure_once(
                    [sys.executable, "-c", "import time;time.sleep(2)"],
                    dict(os.environ),
                    tl.Limits(),
                    popen=start_popen,
                )
        assert held and held[0].poll() is not None, (
            f"child still running after interrupt on Thread.start: "
            f"{held[0].poll() if held else None}"
        )
    finally:
        for proc in held:
            if proc.poll() is None:
                with contextlib.suppress(OSError):
                    os.killpg(proc.pid, signal.SIGKILL)
                with contextlib.suppress(OSError):
                    proc.kill()
            proc.wait()


def test_r3_resume_refuses_host_change_even_with_package_env(tmp_path):
    from unittest.mock import patch

    # Reviewer repro 3: environment= given replaces platform check; host B
    # must not silently reuse host A's progress or report A's load/wall for it.
    fs = [{"file": "x.pdf", "path": "x.pdf", "password": "", "sha256": "0" * 64}]

    def run(host, k):
        with patch.object(tl.platform, "platform", return_value=host):
            return tl.run_suite(
                fs,
                tasks=("open-pages",),
                rounds=1,
                progress_path=tmp_path / "p",
                measure_fn=lambda *a, _k=k: {"time": 1.0, "count": _k, "rss_bytes": 4},
                uptime_fn=lambda _h=host: _h,
                environment={"pdfacts": {"python": "3.13"}},
            )["open-pages"]

    run("A", 1)
    with pytest.raises(ValueError):
        run("B", 2)


def test_r3_resume_refuses_machine_change_with_same_platform(tmp_path, monkeypatch):
    fs = [{"file": "x.pdf", "path": "x.pdf", "password": "", "sha256": "0" * 64}]
    info_a = {"model": "HostModel-A", "cpu_model": "CPU-A", "cores": 8, "os": "same-platform"}
    info_b = {"model": "HostModel-B", "cpu_model": "CPU-B", "cores": 16, "os": "same-platform"}
    monkeypatch.setattr(tl, "machine_info", lambda: info_a, raising=False)
    _one_cell(fs, tmp_path / "p", lambda *a: {"time": 1.0, "count": 1, "rss_bytes": 4})
    monkeypatch.setattr(tl, "machine_info", lambda: info_b, raising=False)
    with pytest.raises(ValueError):
        _one_cell(fs, tmp_path / "p", lambda *a: {"time": 1.0, "count": 2, "rss_bytes": 4})


def _one_cell(files, progress, fn, uptime_label="up"):
    return tl.run_suite(
        files,
        tasks=("open-pages",),
        rounds=1,
        progress_path=progress,
        measure_fn=fn,
        uptime_fn=lambda: uptime_label,
    )["open-pages"]


def test_r3_run_suite_distinguishes_segments_and_labels_invocation_metadata(tmp_path):
    files = [
        {
            "id": str(i),
            "file": f"f{i}.pdf",
            "path": f"/constructed/f{i}.pdf",
            "password": "",
            "sha256": (f"{i}" * 64),
        }
        for i in range(4)
    ]
    lim = tl.Limits(wall_seconds=10, cpu_seconds=10, memory_bytes=512 * MIB)
    total_cells = 4 * len(tl.TASK_COLUMNS["open-pages"])  # 1 round

    state = {"left": 7}

    def flaky(command, env, limits):
        if state["left"] == 0:
            raise RuntimeError("constructed interruption after 7 cells")
        state["left"] -= 1
        return {"time": 1.0, "count": 10, "rss_bytes": 4}

    p = tmp_path / "progress.jsonl"
    with pytest.raises(RuntimeError, match="constructed interruption"):
        tl.run_suite(
            files,
            tasks=("open-pages",),
            rounds=1,
            limits=lim,
            progress_path=p,
            measure_fn=flaky,
            uptime_fn=lambda: "up-seg-A",
        )

    calls_b = []

    def measure_b(command, env, limits):
        calls_b.append(1)
        return {"time": 2.0, "count": 20, "rss_bytes": 4}

    blk_b = tl.run_suite(
        files,
        tasks=("open-pages",),
        rounds=1,
        limits=lim,
        progress_path=p,
        measure_fn=measure_b,
        uptime_fn=lambda: "up-seg-B",
    )["open-pages"]
    assert len(calls_b) == total_cells - 7

    segs = blk_b.get("execution_segments")
    assert isinstance(segs, list) and len(segs) == 2, segs
    seg_up_starts = sorted(s.get("uptime_start") for s in segs)
    assert seg_up_starts == ["up-seg-A", "up-seg-B"], seg_up_starts
    assert blk_b.get("measured_this_invocation") == len(calls_b), blk_b.get(
        "measured_this_invocation"
    )
    assert blk_b.get("reused_rounds_from_progress") == 7, blk_b.get("reused_rounds_from_progress")
    assert "wall_seconds_this_invocation" in blk_b and "uptime_this_invocation" in blk_b
    assert blk_b["uptime_this_invocation"]["before"] == "up-seg-B"

    # Third run with zero work: labels current invocation separately from segments of results.
    def forbidden(*a):
        raise AssertionError("zero-work resume measured a cell")

    blk_c = tl.run_suite(
        files,
        tasks=("open-pages",),
        rounds=1,
        limits=lim,
        progress_path=p,
        measure_fn=forbidden,
        uptime_fn=lambda: "up-seg-C",
    )["open-pages"]
    assert blk_c.get("measured_this_invocation") == 0
    assert blk_c.get("reused_rounds_from_progress") == total_cells
    assert blk_c.get("uptime_this_invocation", {}).get("before") == "up-seg-C"
    seg_c_starts = sorted(s.get("uptime_start") for s in blk_c.get("execution_segments") or [])
    assert seg_c_starts == ["up-seg-A", "up-seg-B"], seg_c_starts

    # Passwords never written into sidecar segments or metadata.
    sidecar = tmp_path / "progress.jsonl.meta.json"
    assert sidecar.is_file()
    assert "topsecret" not in sidecar.read_text(encoding="utf-8")


def test_r3_main_receipt_labels_invocation_scope(tmp_path, monkeypatch):
    files = [
        {
            "id": "1",
            "file": "a.pdf",
            "path": "/constructed/a.pdf",
            "password": "",
            "sha256": "1" * 64,
            "bytes": 120,
        }
    ]
    monkeypatch.setattr(tl, "load_files", lambda *a, **k: files)
    monkeypatch.setattr(tl, "collect_environments", lambda reuse: {"pdfacts": {"python": "3.13"}})
    block = {
        "open-pages": {
            "question": "open",
            "reference": "pdfacts",
            "files_total": 1,
            "wall_seconds": 0.0,
            "uptime": {"before": "u", "after": "u"},
            "columns": {
                "pdfacts": {"a.pdf": {"time": 1.0, "rss_bytes": 4, "count": 1, "low level": False}}
            },
        }
    }
    monkeypatch.setattr(tl, "run_suite", lambda *a, **k: block)
    receipt = tmp_path / "r.json"
    prog = tmp_path / "p.jsonl"
    rc = tl.main(["--receipt", str(receipt), "--progress", str(prog), "--rounds", "1"])
    assert rc == 0
    saved = json.loads(receipt.read_text(encoding="utf-8"))
    scope = saved.get("metadata_scope")
    assert isinstance(scope, str) and "latest invocation" in scope, scope


# --- Round 4 (review task 140: git-free tests, thread build leak, machine bind) ---


def test_r4_git_free_copy_suite_passes(tmp_path):
    """test_time_libraries.py itself must pass where no .git directory is found."""
    import shutil

    repo_root = Path(__file__).resolve().parents[1]
    dst_libs = tmp_path / "bench" / "libraries"
    dst_tests = tmp_path / "tests"
    shutil.copytree(
        repo_root / "bench" / "libraries",
        dst_libs,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    dst_tests.mkdir(parents=True)
    shutil.copyfile(
        repo_root / "tests" / "test_time_libraries.py",
        dst_tests / "test_time_libraries.py",
    )
    shutil.copytree(
        repo_root / "tests" / "synthetic",
        dst_tests / "synthetic",
        ignore=shutil.ignore_patterns("__pycache__", "*.pdf"),
    )
    # No .git anywhere under tmp_path and git must not walk above tmp_path.
    env = dict(os.environ)
    for k in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(k, None)
    env["GIT_CEILING_DIRECTORIES"] = str(tmp_path)
    env["PYTHONPATH"] = str(dst_tests) + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            str(dst_tests / "test_time_libraries.py"),
            "-k",
            "not git_free_copy",
            "--tb=line",
        ],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert proc.returncode == 0, (
        f"git-free copy pytest exited {proc.returncode}:\n"
        f"{proc.stdout[-3000:]}\n{proc.stderr[-1000:]}"
    )


def test_r4_git_commit_stays_strict_outside_git_repo(tmp_path):
    """The real runner's git_commit must still fail loudly outside a git repo."""
    code = (
        "import sys, pathlib\n"
        f"sys.path.insert(0, {str(LIBRARIES)!r})\n"
        "import time_libraries as tl\n"
        f"tl.ROOT = pathlib.Path({str(tmp_path)!r})\n"
        "try:\n"
        "    tl.git_commit()\n"
        "except Exception as e:\n"
        "    print(type(e).__name__)\n"
        "else:\n"
        "    raise SystemExit('git_commit returned a value outside a git repository')\n"
    )
    env = dict(os.environ)
    for k in ("GIT_DIR", "GIT_WORK_TREE"):
        env.pop(k, None)
    env["GIT_CEILING_DIRECTORIES"] = str(tmp_path)
    out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
    assert out.returncode == 0 and "CalledProcessError" in out.stdout, (out.stdout, out.stderr)


def test_r4_thread_constructor_interrupt_kills_child():
    from unittest.mock import patch

    held = []

    def start(*a, **kw):
        held.append(subprocess.Popen(*a, **kw))
        return held[0]

    try:
        with patch.object(tl.threading, "Thread", side_effect=KeyboardInterrupt):
            with pytest.raises(KeyboardInterrupt):
                tl.measure_once(
                    [sys.executable, "-c", "import time; time.sleep(5)"],
                    dict(os.environ),
                    tl.Limits(),
                    popen=start,
                )
        assert held and held[0].poll() is not None, (
            "child still running after Thread() KeyboardInterrupt"
        )
        assert held[0].returncode is not None
    finally:
        for proc in held:
            if proc.poll() is None:
                with contextlib.suppress(OSError):
                    os.killpg(proc.pid, signal.SIGKILL)
                with contextlib.suppress(OSError):
                    proc.kill()
            proc.wait(timeout=5)


def test_r4_thread_setup_line_sweep_no_child_leak():
    """Interrupt on every line of measure_once's setup (spawn to reader.start) leaks no child."""
    code = tl.measure_once.__code__
    lines = sorted({e[2] for e in code.co_lines() if e[2] is not None})
    # Identify source lines between `proc = spawn(` and `reader.start()` inclusive.
    import inspect as _inspect

    src_lines, start_ln = _inspect.getsourcelines(tl.measure_once)
    setup_lines = set()
    in_region = False
    for i, text in enumerate(src_lines):
        stripped = text.strip()
        if stripped.startswith("proc = spawn("):
            in_region = True
        if in_region:
            ln = start_ln + i
            if ln in lines:
                setup_lines.add(ln)
            if stripped == "reader.start()" or stripped.startswith("reader.start()"):
                break
    setup_lines = sorted(setup_lines)
    assert len(setup_lines) >= 3, f"expected >=3 setup lines, got {setup_lines}"

    for target in setup_lines:
        spawned = []
        fired = []

        def trace(fr, event, arg, _t=target, _f=fired):
            if not _f and event == "line" and fr.f_code is code and fr.f_lineno == _t:
                _f.append(1)
                sys.settrace(None)
                raise KeyboardInterrupt
            return trace

        def popen_spy(*a, _sp=spawned, **kw):
            proc = subprocess.Popen(*a, **kw)
            _sp.append(proc)
            return proc

        try:
            sys.settrace(trace)
            with contextlib.suppress(KeyboardInterrupt):
                tl.measure_once(
                    [sys.executable, "-c", "import time; time.sleep(5)"],
                    dict(os.environ),
                    tl.Limits(),
                    popen=popen_spy,
                )
            sys.settrace(None)
            leaked = [p for p in spawned if p.poll() is None]
            assert not leaked, (
                f"line {target}: {len(leaked)} child(ren) left running after interrupt"
            )
        finally:
            sys.settrace(None)
            for p in spawned:
                if p.poll() is None:
                    with contextlib.suppress(OSError):
                        os.killpg(p.pid, signal.SIGKILL)
                    with contextlib.suppress(OSError):
                        p.kill()
                p.wait(timeout=5)


def test_r4_resume_refuses_same_specs_different_machine(tmp_path):
    """Reviewer repro: two Macs same OS/model/core count differing only in node identity."""
    from unittest.mock import patch

    fs = [dict(file="x.pdf", path="x.pdf", password="", sha256="0" * 64)]
    for host, k in [("A", 1), ("B", 2)]:

        def measure(*args, _k=k):
            if _k == 1 and args[0][0] != str(tl.python_of("pdfacts")):
                raise KeyboardInterrupt
            return dict(time=float(_k), count=_k, rss_bytes=4)

        with patch.object(tl.platform, "node", return_value=host):
            if k == 1:
                try:
                    tl.run_suite(
                        fs,
                        tasks=("open-pages",),
                        rounds=1,
                        progress_path=tmp_path / "p",
                        measure_fn=measure,
                        uptime_fn=lambda _h=host: _h,
                        environment={"pdfacts": {"python": "3.13"}},
                    )
                except KeyboardInterrupt:
                    pass
            else:
                b_calls = []

                def measure_b(*args, _bc=b_calls):
                    return measure(*args)

                with pytest.raises(ValueError, match="host"):
                    tl.run_suite(
                        fs,
                        tasks=("open-pages",),
                        rounds=1,
                        progress_path=tmp_path / "p",
                        measure_fn=measure_b,
                        uptime_fn=lambda _h=host: _h,
                        environment={"pdfacts": {"python": "3.13"}},
                    )
                assert b_calls == [], "host B measured cells into host A's progress before refusing"

    # Same node name on two physical machines (different local random id) must also refuse.
    p2 = tmp_path / "p2"
    for local_id in ("a" * 32, "b" * 32):
        if local_id.startswith("a"):
            with (
                patch.object(tl, "_machine_local_id", return_value=local_id, create=True),
                patch.object(tl.platform, "node", return_value="same-node"),
            ):
                tl.run_suite(
                    fs,
                    tasks=("open-pages",),
                    rounds=1,
                    progress_path=p2,
                    measure_fn=lambda *a: dict(time=1.0, count=1, rss_bytes=4),
                    uptime_fn=lambda: "u",
                    environment={"pdfacts": {"python": "3.13"}},
                    commit_fn=lambda: "c" * 40,
                )
        else:
            with patch.object(tl, "_machine_local_id", return_value=local_id, create=True):
                with patch.object(tl.platform, "node", return_value="same-node"):
                    with pytest.raises(ValueError, match="host"):
                        tl.run_suite(
                            fs,
                            tasks=("open-pages",),
                            rounds=1,
                            progress_path=p2,
                            measure_fn=lambda *a: dict(time=2.0, count=2, rss_bytes=4),
                            uptime_fn=lambda: "u",
                            environment={"pdfacts": {"python": "3.13"}},
                            commit_fn=lambda: "c" * 40,
                        )


def test_r4_machine_token_writes_no_raw_node_name(tmp_path):
    secret_node = "constructed-secret-node-name-xyz"
    fs = [dict(file="x.pdf", path="x.pdf", password="", sha256="0" * 64)]
    from unittest.mock import patch

    with patch.object(tl.platform, "node", return_value=secret_node):
        tl.run_suite(
            fs,
            tasks=("open-pages",),
            rounds=1,
            progress_path=tmp_path / "p.jsonl",
            measure_fn=lambda *a: {"time": 1.0, "count": 1, "rss_bytes": 4},
            uptime_fn=lambda: "u",
            environment={"pdfacts": {"python": "3.13"}},
            commit_fn=lambda: "b" * 40,
        )
    sidecar_text = (tmp_path / "p.jsonl.meta.json").read_text(encoding="utf-8")
    progress_text = (tmp_path / "p.jsonl").read_text(encoding="utf-8")
    assert secret_node not in sidecar_text and secret_node not in progress_text
    meta = json.loads(sidecar_text)["meta"]
    tok = meta["host"]["machine_token"]
    assert isinstance(tok, str) and len(tok) == 64 and all(c in "0123456789abcdef" for c in tok)


def test_uptime_without_the_command_reads_the_kernel_load(monkeypatch):
    """A slim container has no `uptime`; the load still comes from the kernel."""
    monkeypatch.setattr(tl.shutil, "which", lambda name: None)
    monkeypatch.setattr(tl.os, "getloadavg", lambda: (0.25, 1.5, 2.0))
    assert tl.uptime() == ("load averages: 0.25 1.50 2.00 (os.getloadavg; uptime is not installed)")
