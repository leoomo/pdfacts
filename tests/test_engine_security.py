"""Files that made a former QPDF crash, read in a process of their own.

Each file is built byte by byte. What is checked is that the process ends by
itself and says what it read; a crash would end the tests with it otherwise.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from synthetic.builder import build  # noqa: E402

READ = """
import sys
import pdfacts
data = sys.stdin.buffer.read()
if sys.argv[1] == "recover":
    print(type(pdfacts.recover(data)).__name__)
else:
    with pdfacts.open(data) as document:
        if sys.argv[1] == "inspect":
            print(pdfacts.inspect(document).objects.reason.value)
        else:
            print(pdfacts.glyphs(document, 0, rules=pdfacts.TextRules.V2).reason.value)
"""


def streams_that_name_one_another_as_length(count: int) -> bytes:
    """`count` streams from object 10 on, the /Length of each the next one."""
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 9 9] /Contents 10 0 R >>",
        10 + count: b"3",
    }
    for number in range(10, 10 + count):
        objects[number] = b"<< /Length %d 0 R >>\nstream\nq Q\nendstream" % (number + 1)
    return build(objects, 1)


@pytest.mark.parametrize(
    ("reader", "said"),
    [("glyphs", "unreadable"), ("inspect", "unreadable"), ("recover", "Recovery")],
)
def test_streams_that_name_one_another_as_length(reader, said):
    """GHSA-3v42-h8mj-8q3h: QPDF up to 12.4.3 overflowed its stack."""
    done = subprocess.run(
        [sys.executable, "-c", READ, reader],
        input=streams_that_name_one_another_as_length(20000),
        capture_output=True,
        timeout=60,
    )
    assert (done.returncode, done.stdout.decode().strip()) == (0, said), done.stderr[-500:]
