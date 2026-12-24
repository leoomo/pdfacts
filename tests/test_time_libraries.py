"""Runner, limits and statistics of time_libraries.py, with constructed results.

The other libraries are not installed in this environment and are never
imported here; child-process tests run small stdlib Python scripts.
"""

from __future__ import annotations

import ast
import json
import sys
import time
from pathlib import Path

import pytest

LIBRARIES = Path(__file__).resolve().parents[1] / "bench" / "libraries"
sys.path.insert(0, str(LIBRARIES))

import time_libraries as tl  # noqa: E402

MIB = 1024 * 1024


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
        "time.sleep(0.2)\n"
        "print(json.dumps({'value': 7, 'rss_bytes': 1234567, 'low level': True}))\n"
    )
    got = run_script(tmp_path, body, lim)
    assert got["count"] == 7 and got["rss_bytes"] == 1234567 and got["low level"] is True
    assert got["time"] > 0.01  # CPU work measured
    assert got["time"] < 0.18  # the 0.2 s sleep is wall time, not CPU time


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
