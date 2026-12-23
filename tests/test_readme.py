"""The README's links work on GitHub and on a package index page: every
link is absolute, or an anchor of the page itself, and leads to something
that is there."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
# Without the code blocks, whose brackets are no links.
PROSE = re.sub(r"^```.*?^```$", "", README, flags=re.DOTALL | re.MULTILINE)

LINK = re.compile(r"\]\(([^)\s]+)\)")
OWN = "https://github.com/leoomo/pdfacts/blob/main/"


def test_every_link_is_absolute_or_an_anchor():
    targets = LINK.findall(PROSE)
    assert targets
    for target in targets:
        assert target.startswith(("https://", "#")), target


def test_every_address_of_the_repository_stands_in_a_link_and_exists():
    """An address outside a link is one whose brackets are broken."""
    linked = [target for target in LINK.findall(PROSE) if target.startswith(OWN)]
    assert linked
    assert len(linked) == PROSE.count(OWN)
    for target in linked:
        assert (ROOT / target.removeprefix(OWN)).is_file(), target


def test_every_anchor_names_a_heading():
    headings = re.findall(r"^#+ (.+)$", PROSE, flags=re.MULTILINE)
    anchors = {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in headings}
    for target in LINK.findall(PROSE):
        if target.startswith("#"):
            assert target[1:] in anchors, target
