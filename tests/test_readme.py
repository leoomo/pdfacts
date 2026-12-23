"""The README's links work on GitHub and on a package index page: every
link is absolute, or an anchor of the page itself."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")

LINK = re.compile(r"\]\(([^)\s]+)\)")


def test_every_link_of_the_readme_is_absolute_or_an_anchor():
    targets = LINK.findall(README)
    assert len(targets) >= 30  # the badges and the documents alone are more
    for target in targets:
        assert target.startswith(("https://", "#", "mailto:")), target
