"""Read the words of a PDF from a stranger in a process of its own.

    python examples/read_untrusted.py FILE

The engines are native code, which a crafted file can crash or keep busy. So a
child reads the file, with a time and a memory it cannot go beyond, and the
parent takes nothing from a child that did not end well. The child runs as the
same user: this guards against a crash and against a flood, not against a file
that takes the child over (SECURITY.md).
"""

import json
import subprocess
import sys

SECONDS = 60
MEMORY = 2 * 2**30


def child() -> None:
    """Read a PDF from the standard input; write its words, or why there are none."""
    if sys.platform == "linux":
        import resource

        # macOS takes this limit and does not hold it.
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY, MEMORY))
    import pdfacts

    limits = pdfacts.Limits(
        max_bytes=20 * 2**20,
        max_pages=500,
        max_objects=100_000,
        max_items_per_page=50_000,
        max_forms_per_page=5_000,
        deadline_seconds=SECONDS / 2,
    )
    pages = []
    try:
        with pdfacts.open(sys.stdin.buffer.read(), limits=limits) as document:
            for page in document.pages:
                words = pdfacts.words(document, page.index, rules=pdfacts.TextRules.V3)
                if isinstance(words, pdfacts.Unknown):
                    pages.append({"unknown": words.reason.value})
                else:
                    known = [word for word in words if not isinstance(word.text, pdfacts.Unknown)]
                    pages.append(
                        {"words": [w.text for w in known], "unreadable": len(words) - len(known)}
                    )
    except pdfacts.PdfactsError as error:
        print(json.dumps({"error": type(error).__name__}))
    else:
        print(json.dumps({"pages": pages}))


def words_of(data: bytes) -> dict:
    """What the child says of the file; {"error": ...} where it did not end well."""
    try:
        ended = subprocess.run(
            [sys.executable, __file__, "--child"], input=data, capture_output=True, timeout=SECONDS
        )
    except subprocess.TimeoutExpired:
        return {"error": f"took longer than {SECONDS} seconds"}
    if ended.returncode != 0:
        return {"error": f"ended with status {ended.returncode}"}
    return json.loads(ended.stdout)


if __name__ == "__main__":
    if sys.argv[1:] == ["--child"]:
        child()
    elif len(sys.argv) == 2:
        with open(sys.argv[1], "rb") as file:
            print(json.dumps(words_of(file.read()), ensure_ascii=False, indent=2))
    else:
        sys.exit(__doc__)
