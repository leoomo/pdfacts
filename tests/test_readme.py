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
OWN = "https://github.com/leoomo/pdfacts/blob/"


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
        # A development snapshot must still resolve after its topic branches
        # disappear. Check its document and heading against the checkout.
        revision, _, path = target.removeprefix(OWN).partition("/")
        assert revision == "main" or re.fullmatch(r"[a-f0-9]{40}", revision), target
        name, _, anchor = path.partition("#")
        assert (ROOT / name).is_file(), target
        if anchor:
            assert anchor in anchors((ROOT / name).read_text(encoding="utf-8")), target


def anchors(text: str) -> set[str]:
    """The names GitHub gives the headings."""
    headings = re.findall(r"^#+ (.+)$", text, flags=re.MULTILINE)
    return {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in headings}


def test_every_anchor_names_a_heading():
    for target in LINK.findall(PROSE):
        if target.startswith("#"):
            assert target[1:] in anchors(PROSE), target
