"""Ask every library every question of library_cases.py and judge the answers.

    uv run python bench/libraries/ask_libraries.py            # needs uv, and the network once
    uv run python bench/libraries/ask_libraries.py --table    # print the table of the last receipt

Each library is installed with the versions of ENVIRONMENTS into an environment
of its own under bench/out/libraries/, pdfacts from the working tree. Each
question runs in a process of its own. The receipt, bench/out/libraries/receipt.json,
holds what every library answered, the judgements, and for each environment its
Python, the builds of the engines and every installed version. Direct dependencies are pinned
in ENVIRONMENTS; what those bring along is recorded only.

Exit status 0 when every question was put and judged, whatever the judgements
say; 1 when an adapter did not answer in the agreed form.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from library_cases import Refusal, cases

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = ROOT / "bench" / "out" / "libraries"
PYTHON = "3.13"
SECONDS = 60

# The adapter, and what is installed for it.
ENVIRONMENTS = {
    "pdfacts": [str(ROOT)],
    "pypdfium2": ["pypdfium2==5.16.0"],
    "pypdf": ["pypdf==7.4.2", "cryptography==51.0.1"],
    "pdfplumber": ["pdfplumber==0.11.11", "pdfminer.six==20260107", "pypdfium2==5.16.0"],
    "pymupdf": ["pymupdf==2.3"],
}
# Printed in each environment for the receipt: the builds behind a library.
BUILDS = {
    "pdfacts": "import dataclasses, pdfacts as m; build = dataclasses.asdict(m.engine_info())",
    "pypdfium2": "import pypdfium2 as m; build = str(m.PDFIUM_INFO)",
    "pypdf": "import pypdf as m; build = None",
    "pdfplumber": "import pdfplumber as m; build = None",
    "pymupdf": "import pymupdf as m; build = m.mupdf_version",
}
# The columns of the table: a name, the adapter, the text rules where pdfacts has several.
COLUMNS = {
    "pdfacts V1": ("pdfacts", "v1"),
    "pdfacts V2": ("pdfacts", "v2"),
    "pdfacts V3": ("pdfacts", "v3"),
    "pypdfium2": ("pypdfium2", None),
    "pypdf": ("pypdf", None),
    "pdfplumber": ("pdfplumber", None),
    "PyMuPDF": ("pymupdf", None),
}


def python_of(name: str) -> Path:
    return OUT / name / "bin" / "python"


def isolated(name: str, *arguments: str) -> list[str]:
    """Python in the environment of `name`, blind to PYTHONPATH and the user's packages."""
    return [str(python_of(name)), "-E", "-s", *arguments]


def install(name: str) -> dict:
    """A fresh environment for one library; what is in it."""
    subprocess.run(
        ["uv", "venv", "--quiet", "--clear", "--python", PYTHON, str(OUT / name)], check=True
    )
    command = ["uv", "pip", "install", "--quiet", "--python", str(python_of(name))]
    if name == "pdfacts":
        command += ["--reinstall-package", "pdfacts"]
    subprocess.run([*command, *ENVIRONMENTS[name]], check=True)
    listed = subprocess.run(
        ["uv", "pip", "list", "--format", "json", "--python", str(python_of(name))],
        check=True,
        capture_output=True,
        text=True,
    )
    looked = subprocess.run(
        isolated(
            name,
            "-c",
            f"import json, sys; {BUILDS[name]};"
            " print(json.dumps([sys.version.split()[0], m.__file__, build]))",
        ),
        check=True,
        capture_output=True,
        text=True,
    )
    python, file, build = json.loads(looked.stdout.splitlines()[-1])
    if not Path(file).is_relative_to(OUT / name):
        raise SystemExit(f"{name} is imported from {file}, outside its environment")
    return {
        "python": python,
        "build": build,
        "packages": {entry["name"]: entry["version"] for entry in json.loads(listed.stdout)},
    }


def ask(column: str, case: str, file: Path) -> dict:
    """What the adapter printed last, or {"broken": ...} when that is not an answer."""
    name, rules = COLUMNS[column]
    environment = dict(os.environ)
    if rules is not None:
        environment["PDFACTS_RULES"] = rules
    command = isolated(name, str(HERE / "adapters" / f"{name}_.py"), case, str(file))
    try:
        ran = subprocess.run(
            command, capture_output=True, text=True, timeout=SECONDS, env=environment
        )
    except subprocess.TimeoutExpired:
        return {"broken": f"no answer in {SECONDS} s"}
    try:
        said = json.loads(ran.stdout.splitlines()[-1])
    except (IndexError, json.JSONDecodeError):
        said = None
    if ran.returncode != 0 or not well_formed(said):
        return {"broken": f"exit status {ran.returncode}: {ran.stderr[-300:]}"}
    return said


def well_formed(said: object) -> bool:
    """One of the three answers of adapters/asking.py, and only one."""
    if not isinstance(said, dict) or len(said.keys() & {"value", "refused", "no interface"}) != 1:
        return False
    if not isinstance(said.get("low level", True), bool):
        return False
    if "refused" in said:
        why = said.get("why")
        return said["refused"] in ("password", "not known", "error") and isinstance(why, str)
    return "value" in said or said["no interface"] is True


def nothing(value: object) -> bool:
    return value is None or value in ("", []) or (isinstance(value, str) and not value.strip())


def equal(value: object, answer: object, tolerance: float) -> bool:
    if isinstance(answer, list):
        return (
            isinstance(value, list)
            and len(value) == len(answer)
            and all(equal(v, a, tolerance) for v, a in zip(value, answer, strict=True))
        )
    if isinstance(answer, (int, float)):
        return (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and abs(value - answer) <= tolerance
        )
    return type(value) is type(answer) and value == answer


def judge(said: dict, answer: object, tolerance: float) -> str:
    """right, wrong, refused, absent, no interface, or broken for no answer at all.

    Where `answer` is a Refusal, only a refusal for that reason is right.
    """
    if "broken" in said:
        return "broken"
    if "no interface" in said:
        return "no interface"
    if "refused" in said:
        right = isinstance(answer, Refusal) and said["refused"] == answer
        return "right" if right else "refused"
    value = said["value"]
    if not isinstance(answer, Refusal) and equal(value, answer, tolerance):
        return "right"
    return "absent" if nothing(value) else "wrong"


def table(receipt: dict) -> str:
    """The judgements as a table in Markdown; an asterisk for an answer by a low level."""
    lines = [
        "| Case | " + " | ".join(COLUMNS) + " |",
        "| --- |" + " --- |" * len(COLUMNS),
    ]
    for case in receipt["cases"]:
        cells = [
            result["judgement"] + ("*" if result["said"].get("low level") else "")
            for result in (case["results"][column] for column in COLUMNS)
        ]
        lines.append(f"| {case['question']} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--table", action="store_true", help="print the last receipt's table")
    options = parser.parse_args(arguments)
    kept = OUT / "receipt.json"
    if options.table:
        print(table(json.loads(kept.read_text(encoding="utf-8"))))
        return 0

    files = OUT / "files"
    files.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(len(ENVIRONMENTS)) as pool:
        environments = dict(zip(ENVIRONMENTS, pool.map(install, ENVIRONMENTS), strict=True))
    asked = cases()
    for case in asked:
        (files / f"{case.name}.pdf").write_bytes(case.data)
    questions = [
        (column, case.name, files / f"{case.name}.pdf") for case in asked for column in COLUMNS
    ]
    with ThreadPoolExecutor(4) as pool:
        answers = dict(
            zip(
                [(column, name) for column, name, _ in questions],
                pool.map(lambda question: ask(*question), questions),
                strict=True,
            )
        )

    receipt = {
        "commit": subprocess.run(
            ["git", "describe", "--always", "--dirty", "--abbrev=40", "--exclude=*"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip(),
        "platform": platform.platform(),
        "environments": environments,
        "cases": [
            {
                "name": case.name,
                "group": case.group,
                "question": case.question,
                "sha256": hashlib.sha256(case.data).hexdigest(),
                "answer": case.answer,
                "tolerance": case.tolerance,
                "results": {
                    column: {
                        "said": answers[column, case.name],
                        "judgement": judge(answers[column, case.name], case.answer, case.tolerance),
                    }
                    for column in COLUMNS
                },
            }
            for case in asked
        ],
    }
    kept.write_text(json.dumps(receipt, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(table(receipt))
    broken = [
        f"{column}, {case['name']}: {result['said']['broken']}"
        for case in receipt["cases"]
        for column, result in case["results"].items()
        if result["judgement"] == "broken"
    ]
    print("\n".join(broken), file=sys.stderr)
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
