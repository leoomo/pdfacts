"""Run a gate on three platforms and write one receipt per platform.

The gate is one compare.py knows, m1, m4a, m4b, m5a, m5b or damage:
bench/gates/<gate>.py. The dependency group "bench" is installed for each, the
libraries a gate compares with; the library's own tests run without it
(tools/checks.py). The host (macOS) runs in a fresh copy of the working tree,
Linux arm64 and Linux x86_64 in the containers of tools/checks.py, over the
same snapshot of the tree. The corpus is not part of the snapshot: each run
places it with bench/corpus/fetch.py --from, from a read-only source, checking
every hash. The receipts name the commit and go to bench/out/. Standard library
only.

    python3 bench/gates/run.py GATE [--jpeg-scalar]

--jpeg-scalar is the damage gate's option: every process the gate starts to
read a damaged file, on the host and in the containers alike, then starts with
JSIMD_FORCENONE=1 in its environment, and libjpeg-turbo decodes scalar. The
receipts go to bench/out/jpeg-scalar/, named like the default ones, and record
the mode; the default command and its receipts are unchanged.

Exit status 0 when the host and both containers returned 0, 1 otherwise, 2
when the run was refused (uncommitted changes, an incomplete corpus, an
environment that sets JSIMD_FORCENONE on a default damage run).
run.py does not compare the receipts; compare.py does.
"""

from __future__ import annotations

import argparse
import io
import os
import platform
import subprocess
import sys
import tarfile
import tempfile
import time
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from compare import GATES  # noqa: E402

from checks import (  # noqa: E402
    CONTAINER_IMAGES,
    LINUX_ARCHITECTURES,
    UV_VERSION,
    clean_environment,
    tree_archive,
    tree_state,
)

OUT = ROOT / "bench" / "out"
CORPUS = ROOT / "bench" / "corpus" / "files"
# The variable behind the damage gate's --jpeg-scalar; set in the environment
# the gate's children start with, never in this process or the caller's (#345).
JPEG_FORCENONE = "JSIMD_FORCENONE"


def host_receipt(gate: str) -> str:
    return f"{gate}-{platform.system().lower()}-{platform.machine().lower()}.json"


def container_receipt(gate: str, architecture: str) -> str:
    return f"{gate}-linux-{architecture}.json"


def verify_corpus() -> bool:
    result = subprocess.run(
        [sys.executable, str(ROOT / "bench" / "corpus" / "fetch.py"), "--verify-only"],
        cwd=ROOT,
    )
    return result.returncode == 0


def container_command(
    gate: str,
    architecture: str,
    *,
    commit: str,
    corpus: Path,
    out: Path,
    jpeg_scalar: bool = False,
) -> list[str]:
    gate_step = (
        f"uv run --locked --group bench python bench/gates/{gate}.py --commit "
        f"{commit} --out /out/{container_receipt(gate, architecture)}"
    )
    if jpeg_scalar:
        gate_step += " --jpeg-scalar"
    inside = "; ".join(
        [
            "set -e",
            "mkdir /work",
            "tar -x -C /work",
            "pip install --quiet --disable-pip-version-check --root-user-action=ignore "
            f"uv=={UV_VERSION}",
            "cd /work",
            "uv sync --locked --group bench",
            "uv run --locked python bench/corpus/fetch.py --verify-only --from /corpus",
            gate_step,
        ]
    )
    return [
        "docker",
        "run",
        "--rm",
        "--interactive",
        "--platform",
        f"linux/{architecture}",
        # A named volume keeps downloads between runs; it holds nothing else.
        "--volume",
        f"pdfacts-uv-cache-{architecture}:/root/.cache/uv",
        # The corpus is given read-only; the run writes only its receipt.
        "--volume",
        f"{corpus}:/corpus:ro",
        "--volume",
        f"{out}:/out",
        CONTAINER_IMAGES[architecture],
        "sh",
        "-c",
        inside,
    ]


def run_container(
    snapshot: bytes,
    gate: str,
    architecture: str,
    *,
    commit: str,
    corpus: Path,
    out: Path,
    jpeg_scalar: bool = False,
) -> int:
    command = container_command(
        gate, architecture, commit=commit, corpus=corpus, out=out, jpeg_scalar=jpeg_scalar
    )
    try:
        return subprocess.run(command, input=snapshot, cwd=ROOT).returncode
    except OSError as error:
        print(f"the container for {architecture} could not be started: {error}", file=sys.stderr)
        return 1


def run_host(
    snapshot: bytes, gate: str, *, commit: str, corpus: Path, out: Path, jpeg_scalar: bool = False
) -> int:
    with tempfile.TemporaryDirectory(prefix="pdfacts-gate-") as folder:
        with tarfile.open(fileobj=io.BytesIO(snapshot)) as archive:
            archive.extractall(folder, filter="data")
        gate_step = [
            "uv",
            "run",
            "--locked",
            "--group",
            "bench",
            "python",
            f"bench/gates/{gate}.py",
            "--commit",
            commit,
            "--out",
            str(out / host_receipt(gate)),
        ]
        if jpeg_scalar:
            gate_step.append("--jpeg-scalar")
        steps = [
            ["uv", "sync", "--locked", "--group", "bench"],
            [
                "uv",
                "run",
                "--locked",
                "python",
                "bench/corpus/fetch.py",
                "--verify-only",
                "--from",
                str(corpus),
            ],
            gate_step,
        ]
        for step in steps:
            status = subprocess.run(step, cwd=folder, env=clean_environment(os.environ)).returncode
            if status != 0:
                return status
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    # The gate and nothing else: the parser answers --help and refuses the
    # rest, so a stray argument cannot start a full run.
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("gate", choices=sorted(GATES))
    parser.add_argument(
        "--jpeg-scalar",
        action="store_true",
        help="the damage gate only: start every process that reads a damaged"
        " file with JSIMD_FORCENONE=1; the receipts go to bench/out/jpeg-scalar/",
    )
    arguments = parser.parse_args(argv)
    gate = arguments.gate
    if arguments.jpeg_scalar and gate != "damage":
        parser.error("--jpeg-scalar is the damage gate's option")
    if gate == "damage" and not arguments.jpeg_scalar and JPEG_FORCENONE in os.environ:
        print(
            f"refused: {JPEG_FORCENONE} is set in the environment; the default"
            " damage run needs it unset, or ask for the scalar run with --jpeg-scalar",
            file=sys.stderr,
            flush=True,
        )
        return 2
    state = tree_state(ROOT)
    print(f"gate on {state.describe()}", flush=True)
    if state.changes:
        for change in state.changes:
            print(change, flush=True)
        return 2
    if not verify_corpus():
        print(
            "the corpus is incomplete; run bench/corpus/fetch.py first",
            file=sys.stderr,
            flush=True,
        )
        return 2
    snapshot = tree_archive(ROOT)
    out = OUT / "jpeg-scalar" if arguments.jpeg_scalar else OUT
    out.mkdir(parents=True, exist_ok=True)
    commit = state.commit
    runs: list[tuple[str, Path, Callable[[], int]]] = [
        (
            "the host",
            out / host_receipt(gate),
            partial(
                run_host,
                snapshot,
                gate,
                commit=commit,
                corpus=CORPUS,
                out=out,
                jpeg_scalar=arguments.jpeg_scalar,
            ),
        ),
        *[
            (
                architecture,
                out / container_receipt(gate, architecture),
                partial(
                    run_container,
                    snapshot,
                    gate,
                    architecture,
                    commit=commit,
                    corpus=CORPUS,
                    out=out,
                    jpeg_scalar=arguments.jpeg_scalar,
                ),
            )
            for architecture in LINUX_ARCHITECTURES
        ],
    ]
    failures = 0
    for name, receipt, platform_run in runs:
        receipt.unlink(missing_ok=True)
        started = time.perf_counter()
        status = platform_run()
        seconds = round(time.perf_counter() - started, 1)
        failures += status != 0
        print(
            f"{'passed' if status == 0 else 'FAILED'} {name} in {seconds} s; receipt {receipt}",
            flush=True,
        )
    print(state.describe(), flush=True)
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
