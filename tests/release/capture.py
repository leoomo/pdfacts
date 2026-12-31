"""Print a review candidate from a separately installed distribution."""

import json
import sys
from pathlib import Path

import pdfacts

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from release_contract import surface  # noqa: E402

if __name__ == "__main__":
    print(pdfacts.__file__, pdfacts.__version__, file=sys.stderr)
    rows = surface({k: getattr(pdfacts, k) for k in pdfacts.__all__})
    print("{")
    print(
        ",\n".join(
            f"  {json.dumps(k)}: {json.dumps(v, sort_keys=True)}" for k, v in sorted(rows.items())
        )
    )
    print("}")
