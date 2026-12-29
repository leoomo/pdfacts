"""Structural checks on the page streams of reopened form snapshots."""

import hashlib
import io
import re
import zlib
from collections import Counter
from copy import copy
from decimal import (
    Context,
    Decimal,
    DecimalException,
    Inexact,
    InvalidOperation,
    Overflow,
    localcontext,
)
from fractions import Fraction
from itertools import chain, product

import pikepdf as qpdf_engine


class VerificationError(Exception):
    """One failed check of a copy or a control; the message says which."""


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fingerprint(
    obj,
    skip: frozenset[str] = frozenset(),
    decode: bool = False,
    *,
    marker_refs: frozenset[tuple[int, int]] = frozenset(),
    anchors: dict | None = None,
) -> tuple:
    """A fingerprint of an object graph: sharing by first visit, keys without
    stream /Length, stream bytes hashed, scalars as written. Keys in `skip` are left
    out of every dictionary. Streams hash their decoded content where
    `decode` holds, their stored bytes otherwise. For an untyped marker,
    `marker_refs` identifies the exact streams gaining /Subtype /Form. A tuple of roots
    shares one traversal. Known page or structure references stop at
    their positions instead of recursing into rewritten page data."""
    seen: dict = {}

    def entry(obj):
        prefix = None
        if getattr(obj, "is_indirect", False):
            if anchors is not None and obj.objgen in anchors:
                return anchors[obj.objgen]
            if obj.objgen in seen:
                return ("ref", seen[obj.objgen])
            seen[obj.objgen] = prefix = len(seen)
        if isinstance(obj, (qpdf_engine.Stream, qpdf_engine.Dictionary)):
            digest = None
            if isinstance(obj, qpdf_engine.Stream):
                try:
                    digest = sha(obj.read_bytes() if decode else obj.read_raw_bytes())
                except Exception:  # noqa: BLE001 - an undecodable stream, on both sides alike
                    digest = sha(obj.read_raw_bytes())
            entries = {
                k: obj[k]
                for k in obj.keys()
                if k not in skip and (k != "/Length" or digest is None)
            }
            if digest is not None and obj.objgen in marker_refs:
                entries["/Subtype"] = qpdf_engine.Name.Form
            return (
                prefix,
                "dict",
                digest,
                tuple((key, entry(entries[key])) for key in sorted(entries)),
            )
        if isinstance(obj, qpdf_engine.Array):
            return (prefix, "array", tuple(entry(child) for child in obj))
        if isinstance(obj, (qpdf_engine.Name, qpdf_engine.String)):
            return (prefix, str(obj._type_code), bytes(obj))
        return (prefix, str(obj))

    if isinstance(obj, tuple):
        return tuple(entry(child) for child in obj)
    return entry(obj)


# Only the writer's unfiltered suffix has this grammar. Never parse an
# original content stream as a list of placement calls.
_NUMBER = rb"(-?[0-9]{1,16}(?:\.[0-9]{1,12})?)"
_CALL = re.compile(
    rb"q "
    + _NUMBER
    + rb" 0 0 "
    + _NUMBER
    + rb" "
    + _NUMBER
    + rb" "
    + _NUMBER
    + rb" cm (/PdfactsW[0-9]+) Do Q\n"
)
_MARK = re.compile(rb"/Form << /MCID ([0-9]+) >> BDC\n")
_IDENTITY = (1, 0, 0, 1, 0, 0)


def _require(ok, reason):
    if not ok:
        raise VerificationError(f"placement check failed: {reason}")


def _refuse(ok, reason):
    """The action scan reports its own role failures without the
    placement prefix: it runs in the structural stage, before any
    rendering control is built."""
    if not ok:
        raise VerificationError(reason)


# The typed definitions a static copy may not hold, by /S. Transitions
# are on the list too: the writer refuses a page transition, so no honest
# copy carries one in any role.
_ACTION_KINDS = frozenset(
    qpdf_engine.Name("/" + kind)
    for kind in (
        "GoTo",
        "GoToR",
        "GoToE",
        "Launch",
        "Thread",
        "URI",
        "Sound",
        "Movie",
        "Hide",
        "Named",
        "SubmitForm",
        "ResetForm",
        "ImportData",
        "JavaScript",
        "SetOCGState",
        "Rendition",
        "Annot",
        "GoTo3DView",
        "Trans",
    )
)


def _check_fit(widget, form, call, generated):
    """Project the actual four corners, independently of the library's fit."""
    sx, sy, dx, dy = (Decimal(x.decode("ascii")) for x in call.groups()[:4])
    _require(sx > 0 and sy > 0, "reflected or degenerate call")
    left, bottom, right, top = map(Decimal, form.BBox)
    a, b, c, d, e, f = map(Decimal, form.get("/Matrix", _IDENTITY))
    if generated:
        _require(
            sx == sy == 1 and left == bottom == 0 and "/Matrix" not in form,
            "unexpected generated coordinate system",
        )
    corners = [
        (sx * (a * x + c * y + e) + dx, sy * (b * x + d * y + f) + dy)
        for x, y in product((left, right), (bottom, top))
    ]
    xs, ys = zip(*corners, strict=True)
    actual = min(xs), min(ys), max(xs), max(ys)
    x, y, r, t = map(Decimal, widget.Rect)
    expected = min(x, r), min(y, t), max(x, r), max(y, t)
    # Generated widths and translations round separately at six decimals.
    limit = Decimal("0.000002" if generated else "0.000001")
    _require(
        all(abs(u - v) <= limit for u, v in zip(actual, expected, strict=True)), "wrong bounds"
    )


def _contents(page):
    streams = page.get("/Contents", [])
    return [streams] if isinstance(streams, qpdf_engine.Stream) else list(streams)


def _kids(elem):
    if "/K" not in elem:
        return ()
    return elem.K if isinstance(elem.K, qpdf_engine.Array) else (elem.K,)


def logical_elements(tree):
    """Yield elements by child positions, including any intervening content slots."""
    pending = [(tree, ())]
    seen = set()
    remaining = 131072
    while pending:
        elem, path = pending.pop()
        _require(elem.objgen not in seen and len(path) <= 24, "ambiguous logical path")
        seen.add(elem.objgen)
        if path:
            yield path, elem
        kids = _kids(elem)
        remaining -= len(kids)
        _require(remaining >= 0, "excessive logical tree")
        for slot, child in enumerate(kids):
            if isinstance(child, qpdf_engine.Dictionary) and "/S" in child:
                pending.append((child, (*path, slot)))


def _edges(root):
    """Indirect children, including through direct containers. Never read a payload."""
    pending = [root]
    while pending:
        obj = pending.pop()
        if isinstance(obj, (qpdf_engine.Dictionary, qpdf_engine.Stream)):
            items = obj.values()
        elif isinstance(obj, qpdf_engine.Array):
            items = obj
        else:
            continue
        for child in items:
            if getattr(child, "is_indirect", False):
                yield child
            else:
                pending.append(child)


def walk_references(pdf) -> Counter:
    """Collect incoming object identities, including from unreachable definitions."""
    return Counter(
        child.objgen for root in chain((pdf.trailer,), pdf.objects) for child in _edges(root)
    )


# The action kinds a dictionary can carry. /Trans is a page transition,
# never an action; structure roles are read through /Type /StructElem.
# The /S kinds of an action dictionary, and the /O owners of inert
# marked-content attributes. One list, shared with the inert control walk.
ACTION_KINDS = tuple(
    qpdf_engine.Name("/" + kind)
    for kind in (
        "GoTo GoToR GoToE GoToDp Launch Thread URI Sound Movie Hide Named SubmitForm "
        "ResetForm ImportData SetOCGState Rendition Trans GoTo3DView JavaScript RichMediaExecute"
    ).split()
)
INERT_ATTRIBUTE_OWNERS = (qpdf_engine.Name.Table, qpdf_engine.Name.Layout)


def _is_null(value):
    """A PDF null, by identity alone. Nothing here inspects a value's
    bytes: a string that spells null is a string, and a stream is never
    read to decide."""
    return value is None


def _outline_items(pdf, work):
    """The outline items of a copy, bounded. Only genuine siblings, reached
    through the catalog's /Outlines and the items' own /First and /Next; a
    repeated item is a cycle and refuses the copy."""
    root = pdf.Root.get("/Outlines")
    items = {}
    if not isinstance(root, qpdf_engine.Dictionary):
        return items
    # Each /Next chain is walked linearly from its /First head; a chain
    # that names one of its own members again is a cycle and refuses the
    # copy. /Last names the tail and adds nothing to walk.
    chains = [root.get("/First")] if not _is_null(root.get("/First")) else []
    while chains:
        item = chains.pop()
        chain_seen = set()
        while not _is_null(item):
            _refuse(
                isinstance(item, qpdf_engine.Dictionary) and item.is_indirect,
                "the static copy holds an unexpected outline entry",
            )
            ref = item.objgen
            work[0] -= 1
            _refuse(work[0] >= 0, "excessive static action scan")
            _refuse(ref not in chain_seen, "cyclic outline siblings in the static copy")
            chain_seen.add(ref)
            if ref not in items:
                items[ref] = item
                first = item.get("/First")
                if not _is_null(first):
                    chains.append(first)
            item = item.get("/Next")
    return items


def _page_links(pdf, work):
    """Every Link annotation with its page listing. A link is listed on
    exactly one page, and that listing is the membership that can authorize
    its action. Nothing is inferred from the /Subtype alone."""
    listing: dict[tuple[int, int], int] = {}
    for page in pdf.pages:
        for annot in page.obj.get("/Annots", ()):
            if annot.get("/Subtype") != qpdf_engine.Name.Link:
                continue
            _refuse(annot.is_indirect, "an indirect link annotation in the static copy")
            work[0] -= 1
            _refuse(work[0] >= 0, "excessive static action scan")
            listing[annot.objgen] = listing.get(annot.objgen, 0) + 1
    _refuse(
        all(count == 1 for count in listing.values()),
        "a link is listed more than once on the pages",
    )
    return listing


def _retained_actions(pdf, items, page_links, work):
    """Every action dictionary a static copy may hold, authorized by its
    role: a page-listed link's GoTo or web-address URI action, an outline
    item's GoTo, the catalog's GoTo opening view. Each role owns the
    action once. The address bytes stay unread; the navigation digest and
    the placement comparison verify them."""
    allowed: dict[tuple[int, int], str] = {}

    def _jump(action, role):
        _refuse(
            isinstance(action, qpdf_engine.Dictionary)
            and action.is_indirect
            and action.objgen not in allowed
            and {key for key, _ in action.items()} <= {"/Type", "/S", "/D"}
            and action.get("/Type", qpdf_engine.Name.Action) == qpdf_engine.Name.Action
            and action.get("/S") == qpdf_engine.Name.GoTo
            and "/D" in action,
            f"an unexpected {role} action in the static copy",
        )
        allowed[action.objgen] = role

    for ref in set(page_links):
        link = pdf.get_object(ref)
        if "/A" not in link:
            continue
        action = link.A
        _refuse(
            isinstance(action, qpdf_engine.Dictionary)
            and action.is_indirect
            and action.objgen not in allowed
            and {key for key, _ in action.items()} <= {"/Type", "/S", "/D", "/URI", "/IsMap"}
            and action.get("/Type", qpdf_engine.Name.Action) == qpdf_engine.Name.Action
            and action.get("/IsMap", False) is False,
            "an unexpected retained link action in the static copy",
        )
        _refuse(
            action.get("/S") == qpdf_engine.Name.GoTo
            and "/D" in action
            and "/URI" not in action
            or action.get("/S") == qpdf_engine.Name.URI
            and isinstance(action.get("/URI"), qpdf_engine.String)
            and "/D" not in action,
            "an unexpected retained link action in the static copy",
        )
        allowed[action.objgen] = "link"
    for item in items.values():
        if "/A" in item:
            _jump(item.A, "outline")
    opening = pdf.Root.get("/OpenAction")
    if not _is_null(opening):
        _jump(opening, "opening")
    return allowed


def _structure_owners(pdf, work):
    """The structure elements of a copy, with their provenance, bounded.

    Reuses the gate's own tree walks: logical_elements follows the /K
    chains, and _parents indexes the parent tree, whose entries are arrays
    that can name elements no /K chain reaches. Returns the set of
    element references the structure graph itself claims."""
    tree = pdf.Root.get("/StructTreeRoot")
    claimed = set()
    if not isinstance(tree, qpdf_engine.Dictionary):
        return claimed, tree
    logical = {element.objgen for _path, element in logical_elements(tree)}
    claimed |= logical
    rows, _containers = _parents(tree)
    for value in rows.values():
        members = value if isinstance(value, qpdf_engine.Array) else [value]
        for member in members:
            if isinstance(member, qpdf_engine.Dictionary) and member.is_indirect:
                claimed.add(member.objgen)
            elif isinstance(member, qpdf_engine.Array):
                for item in member:
                    if isinstance(item, qpdf_engine.Dictionary) and item.is_indirect:
                        claimed.add(item.objgen)
    work[0] -= len(claimed)
    _refuse(work[0] >= 0, "excessive static action scan")
    return claimed, tree


def _proven_parents(pdf, claimed, tree, work):
    """Structure owners reached through verified parent ancestry.

    A claimed element's /P names its owner; the owner proves the child by
    naming it back through its own /K. The seed set grows only through
    such reciprocal pairs, so the ancestry stays bounded by the work
    budget."""
    if tree is None:
        return set()
    proven = set()
    pending = list(claimed)
    while pending:
        ref = pending.pop()
        work[0] -= 1
        _refuse(work[0] >= 0, "excessive static action scan")
        element = pdf.get_object(ref)
        if not isinstance(element, qpdf_engine.Dictionary) or "/P" not in element:
            continue
        owner = element.P
        if _is_null(owner) or not isinstance(owner, qpdf_engine.Dictionary):
            continue
        if not owner.is_indirect or owner.objgen in claimed or owner.objgen in proven:
            continue
        kids = owner.get("/K")
        members = list(kids) if isinstance(kids, qpdf_engine.Array) else [kids]
        reciprocal = any(
            isinstance(member, qpdf_engine.Dictionary)
            and member.is_indirect
            and member.objgen == ref
            for member in members
        )
        _refuse(reciprocal, "the static copy holds an unverified structure owner")
        proven.add(owner.objgen)
        pending.append(owner.objgen)
    return proven


def _entries(pdf, work, incoming):
    """Every dictionary entry of the copy, bounded.

    The trailer, every current definition, arrays and nested direct
    values. Indirect references are roots themselves and are not followed,
    but every one of them is counted where it is named, including inside
    arrays and scalar members, so an alias through any key or container is
    seen. Nothing is expanded before its work and depth are charged and no
    subtree is left unchecked. Nothing reads a stream payload."""
    pending = [(pdf.trailer, 0)] + [(obj, 0) for obj in pdf.objects]
    while pending:
        container, depth = pending.pop()
        if isinstance(container, qpdf_engine.Array):
            # Every member is an edge, scalar or indirect: charge the whole
            # expansion before walking it.
            work[0] -= len(container)
            _refuse(work[0] >= 0, "excessive static action scan")
            _refuse(depth < 32, "excessive static action scan depth")
            for item in container:
                if _is_null(item):
                    continue
                if getattr(item, "is_indirect", False):
                    incoming[item.objgen] += 1
                elif isinstance(
                    item, (qpdf_engine.Dictionary, qpdf_engine.Stream, qpdf_engine.Array)
                ):
                    pending.append((item, depth + 1))
            continue
        if not isinstance(container, (qpdf_engine.Dictionary, qpdf_engine.Stream)):
            continue
        work[0] -= 1
        _refuse(work[0] >= 0, "excessive static action scan")
        for key, value in container.items():
            work[0] -= 1
            _refuse(work[0] >= 0, "excessive static action scan")
            yield container, key, value
            if _is_null(value):
                continue
            if getattr(value, "is_indirect", False):
                incoming[value.objgen] += 1
            elif isinstance(value, (qpdf_engine.Dictionary, qpdf_engine.Stream, qpdf_engine.Array)):
                _refuse(depth < 32, "excessive static action scan depth")
                pending.append((value, depth + 1))


def verify_copy_actions(pdf):
    """Scan every action role of a static copy with QPDF alone (#629).

    The walk covers the trailer, arrays, nested direct values and every
    current definition, including objects outside the reachable page
    graph. It is bounded and role-aware: /A holds an action on a link
    listed on exactly one page, an outline item, the catalog, or a
    structure element whose membership the structure graph itself claims
    through logical_elements, the parent index or verified reciprocal
    parent ancestry; /Next chains bookmark siblings, never actions; no
    /AA, /JavaScript or unexpected typed action definition survives
    anywhere, transitions and /Type /Action dictionaries included; no
    action-kind definition stands detached; each role owns its action once
    and every retained action has exactly one incoming edge, whatever key
    or container also names it. Structure attributes carry an inert
    Layout or Table owner and no /S. No warning is drained silently: the
    scan refuses on the file's own warnings and on any it causes. Fail
    closed on anything the roles do not name. Nothing is executed, no
    attachment is opened and no destination is resolved or visited."""
    _refuse(not pdf.get_warnings(), "the static copy carries QPDF warnings")
    work = [131072]
    items = _outline_items(pdf, work)
    page_links = _page_links(pdf, work)
    allowed = _retained_actions(pdf, items, page_links, work)
    claimed, tree = _structure_owners(pdf, work)
    proven = _proven_parents(pdf, claimed, tree, work)
    incoming: Counter = Counter()
    found: dict[tuple[int, int], str] = {}
    for container, key, value in _entries(pdf, work, incoming):
        ref = getattr(container, "objgen", None)
        if key == "/AA":
            raise VerificationError("the static copy holds an additional-action entry")
        if key == "/JS" or key == "/JavaScript":
            raise VerificationError("the static copy holds JavaScript")
        if key == "/Type" and value == qpdf_engine.Name.Action:
            _refuse(ref in allowed, "the static copy holds an unexpected action dictionary")
            continue
        if key == "/S" and isinstance(value, qpdf_engine.Name) and value in ACTION_KINDS:
            _refuse(
                ref in allowed or ref in claimed or ref in proven,
                "the static copy holds a detached action",
            )
            continue
        if key == "/OpenAction":
            _refuse(
                ref == pdf.Root.objgen
                and not _is_null(value)
                and isinstance(value, qpdf_engine.Dictionary)
                and value.is_indirect
                and found.get(value.objgen) is None
                and allowed.get(value.objgen) == "opening",
                "the static copy holds an unexpected action reference",
            )
            found[value.objgen] = "opening"
            continue
        if key == "/A":
            if isinstance(container, qpdf_engine.Stream):
                raise VerificationError("the static copy holds an unexpected action reference")
            if _is_null(value):
                _refuse(
                    ref in claimed or ref in proven,
                    "the static copy holds an unexpected /A",
                )
                continue
            if container.get("/Subtype") == qpdf_engine.Name.Link:
                _refuse(
                    page_links.get(ref) == 1
                    and isinstance(value, qpdf_engine.Dictionary)
                    and value.is_indirect
                    and found.get(value.objgen) is None
                    and allowed.get(value.objgen) == "link",
                    "the static copy holds an unexpected action reference",
                )
                found[value.objgen] = "link"
                continue
            if ref in items:
                _refuse(
                    isinstance(value, qpdf_engine.Dictionary)
                    and value.is_indirect
                    and found.get(value.objgen) is None
                    and allowed.get(value.objgen) == "outline",
                    "the static copy holds an unexpected action reference",
                )
                found[value.objgen] = "outline"
                continue
            member = ref in claimed or ref in proven
            if member:
                # A structure attribute is never an action: /A holds one
                # inert attribute dictionary or an array of them, one per
                # nesting level, each owned by Layout or Table and carrying
                # no /S. Their layout values belong to the placement
                # comparison.
                attributes = list(value) if isinstance(value, qpdf_engine.Array) else [value]
                for attribute in attributes:
                    _refuse(
                        isinstance(attribute, qpdf_engine.Dictionary)
                        and attribute.get("/O") in INERT_ATTRIBUTE_OWNERS
                        and "/S" not in attribute,
                        "the static copy holds an unexpected action attribute",
                    )
                continue
            raise VerificationError("the static copy holds an unexpected action reference")
        if key == "/Next":
            _refuse(
                ref in items and (_is_null(value) or getattr(value, "objgen", None) in items),
                "the static copy holds an unexpected /Next",
            )
            continue
    _refuse(
        found == allowed,
        "a retained action is not owned by its role in the static copy",
    )
    for ref, role in allowed.items():
        _refuse(
            incoming[ref] == 1,
            f"the {role} action of the static copy has another incoming edge",
        )
    _refuse(
        not pdf.get_warnings(),
        "the static action scan read a damaged object",
    )
    return len(allowed)


def link_click_discards(pdf):
    """Derive the only removable page clicks from the untouched file graph.

    A retained Link can be reached from both a page and an OBJR. Require
    a single occurrence on a page and exactly one edge to its action across
    all active definitions, including those outside the catalog.
    """
    if any(key == "/URI" for key, _ in pdf.Root.items()):
        return []
    links = []
    for page in pdf.pages:
        for annot in page.obj.get("/Annots", ()):
            if annot.get("/Subtype") != qpdf_engine.Name.Link or "/A" not in annot:
                continue
            action = annot.A
            if (
                not isinstance(action, qpdf_engine.Dictionary)
                or action.get("/S") != qpdf_engine.Name.URI
                or not isinstance(action.get("/URI"), qpdf_engine.String)
            ):
                continue
            address = bytes(action.URI)
            if b":" in address:
                continue
            _require(
                annot.is_indirect
                and action.is_indirect
                and not {key for key, _ in annot.items()} & {"/Dest", "/AA"}
                and {key for key, _ in action.items()} == {"/S", "/URI"}
                and not action.S.is_indirect
                and not action.URI.is_indirect
                and 0 < len(address) <= 4096,
                "unverified scheme-less link",
            )
            links.append(annot)
    if links:
        incoming = walk_references(pdf)
        _require(
            len({a.objgen for a in links}) == len(links)
            and all(incoming[a.A.objgen] == 1 for a in links),
            "shared scheme-less link action",
        )
    return links


def project_link_clicks(pdf):
    """Remove only proved clicks in a private source view for graph comparison."""
    links = link_click_discards(pdf)
    for annot in links:
        del annot["/A"]
    return len(links)


def _no_dormant_records(pdf):
    remaining = {
        obj.objgen
        for obj in pdf.objects
        if isinstance(obj, (qpdf_engine.Dictionary, qpdf_engine.Stream, qpdf_engine.Array))
    }
    pending = [pdf.trailer]
    while pending:
        for child in _edges(pending.pop()):
            if child.objgen in remaining:
                remaining.remove(child.objgen)
                pending.append(child)
    _require(not remaining, "unreachable objects after parent record removal")


def _parents(tree):
    """Validate the written order and subtree endpoints before indexing the pairs."""
    containers = set()
    if tree is None:
        return {}, containers
    pairs = []
    remaining = 131072
    seen = set()

    def increasing(key):
        _require(
            type(key) is int and 0 <= key < 2**31 and (not pairs or key > pairs[-1][0]),
            "invalid parent key order",
        )

    def visit(node, depth):
        nonlocal remaining
        _require(
            depth <= 16
            and isinstance(node, qpdf_engine.Dictionary)
            and (not depth or node.is_indirect)
            and node.objgen not in seen
            and len(node) <= 2
            and ("/Nums" in node) != ("/Kids" in node)
            and set(node.keys()) <= {"/Nums", "/Kids", "/Limits"},
            "ambiguous parent tree",
        )
        seen.add(node.objgen)
        values = node.Nums if "/Nums" in node else node.Kids
        _require(isinstance(values, qpdf_engine.Array) and len(values), "invalid parent entries")
        containers.update(o.objgen for o in (node, values) if o.is_indirect)
        remaining -= 1 + len(values)
        _require(remaining >= 0, "excessive parent tree")
        start = len(pairs)
        if "/Nums" in node:
            _require(len(values) % 2 == 0, "odd parent tree entries")
            for i in range(0, len(values), 2):
                key = values[i]
                increasing(key)
                pairs.append((key, values[i + 1]))
        else:
            for child in values:
                visit(child, depth + 1)
        if depth or "/Limits" in node:
            bounds = node.get("/Limits")
            _require(
                isinstance(bounds, qpdf_engine.Array)
                and len(bounds) == 2
                and all(type(n) is int for n in bounds)
                and tuple(bounds) == (pairs[start][0], pairs[-1][0]),
                "inconsistent parent limits",
            )

    visit(tree.get("/ParentTree"), 0)
    if "/ParentTreeNextKey" in tree:
        increasing(tree.ParentTreeNextKey)
    return dict(pairs), containers


def closed_records(pdf, rows, containers):
    """Independently find parent records without page or reading-order owners."""
    claimed = set()
    for page in pdf.pages:
        claimed.add(page.obj.get("/StructParents"))
        claimed.update(a.get("/StructParent") for a in page.obj.get("/Annots", ()))
    extra = rows.keys() - claimed
    if not extra:
        return set(), 0, []
    logical = {node.objgen for _, node in logical_elements(pdf.Root.StructTreeRoot)}
    # A structure-only strikeout is in the logical tree and has its own check.
    extra = {key for key in extra if getattr(rows[key], "objgen", None) not in logical}
    if not extra:
        return set(), 0, []
    error = "unverified closed parent record"
    _require(len(extra) <= 64, error)
    refs = walk_references(pdf)
    private = set()
    titles = 0
    links = []

    def own(obj):
        _require(
            isinstance(obj, (qpdf_engine.Array, qpdf_engine.Dictionary))
            and obj.is_indirect
            and obj.objgen not in logical
            and obj.objgen not in containers
            and obj.objgen not in private
            and refs[obj.objgen] == 1,
            error,
        )
        private.add(obj.objgen)

    def exact(obj, keys):
        _require(
            isinstance(obj, qpdf_engine.Dictionary)
            and set(obj.keys()) == set(keys.split()) == {k for k, _ in obj.items()},
            error,
        )

    _require(all(refs[r] == 1 for r in containers), error)
    for k in extra:
        owner = rows[k]
        own(owner)
        if isinstance(owner, qpdf_engine.Array):
            _require(0 < len(owner) <= 4096, error)
            count = 0
            for title in owner:
                if title is None:
                    continue
                own(title)
                exact(title, "/S /T")
                _require(
                    isinstance(title.S, qpdf_engine.Name)
                    and not title.S.is_indirect
                    and not any(c in b"#%/()<>[]{}" for c in bytes(title.S)[1:])
                    and title.S
                    not in (
                        qpdf_engine.Name.Form,
                        qpdf_engine.Name.Link,
                        qpdf_engine.Name.Annot,
                        qpdf_engine.Name.Artifact,
                    )
                    and isinstance(title.T, qpdf_engine.String)
                    and not title.T.is_indirect
                    and not bytes(title.T),
                    error,
                )
                count += 1
            titles += count
            _require(count and titles <= 4096, error)
            continue
        exact(owner, "/S /Lang /K")
        exact(owner.K, "/Obj /Type")
        _require(
            owner.S == qpdf_engine.Name.Link
            and "/Link" not in pdf.Root.StructTreeRoot.get("/RoleMap", {})
            and not owner.K.is_indirect
            and owner.K.Type == qpdf_engine.Name.OBJR,
            error,
        )
        link = owner.K.Obj
        own(link)
        exact(link, "/A /BS /Border /Contents /H /QuadPoints /Rect /StructParent /Subtype /Type")
        exact(link.BS, "/S /W /Type")
        _require(
            link.Type == qpdf_engine.Name.Annot
            and link.Subtype == qpdf_engine.Name.Link
            and type(link.StructParent) is int
            and link.StructParent == k
            and link.H == qpdf_engine.Name.N
            and not link.BS.is_indirect
            and link.BS.Type == qpdf_engine.Name.Border
            and link.BS.W == 0
            and link.BS.S == qpdf_engine.Name.S,
            error,
        )
        for vector, n in ((link.Rect, 4), (link.QuadPoints, 8), (link.Border, 3)):
            _require(
                isinstance(vector, qpdf_engine.Array)
                and not vector.is_indirect
                and len(vector) == n
                and all(type(v) in (int, Decimal) for v in vector),
                error,
            )
        _require(list(link.Border) == [0, 0, 0], error)
        own(link.A)
        exact(link.A, "/S /IsMap /URI")
        _require(
            all(
                isinstance(v, qpdf_engine.String) and not v.is_indirect and len(bytes(v)) <= 4096
                for v in (owner.Lang, link.Contents, link.A.URI)
            )
            and link.A.S == qpdf_engine.Name.URI
            and link.A.IsMap is False
            and bytes(link.A.URI).startswith((b"http://", b"https://")),
            error,
        )
        links.append(link)
    return extra, titles, links


def _logical_marks(elements, anchors, rows):
    """Join original integer and dictionary children to exact parent row slots."""
    marks = {}
    for path, owner in elements.items():
        _require(isinstance(owner.get("/S"), qpdf_engine.Name), "invalid structure role")
        default = owner.get("/Pg")
        for slot, item in enumerate(_kids(owner)):
            if isinstance(item, qpdf_engine.Dictionary):
                if item.get("/Type") != qpdf_engine.Name.MCR:
                    continue
                _require("/Stm" not in item and "/StmOwn" not in item, "non-page mark")
                explicit = item.get("/Pg")
                page = explicit if explicit is not None else default
                mcid = item.get("/MCID")
                form = "explicit" if explicit is not None else "inherited"
            else:
                page, mcid, form = default, item, "integer"
            where = anchors.get(getattr(page, "objgen", None))
            fallback = anchors.get(getattr(default, "objgen", None))
            _require(where and (default is None or fallback), "unknown logical page")
            key = page.get("/StructParents")
            row = rows.get(key) if type(key) is int else None
            _require(
                isinstance(row, qpdf_engine.Array)
                and type(mcid) is int
                and 0 <= mcid < len(row)
                and getattr(row[mcid], "objgen", None) == owner.objgen,
                "wrong existing mark owner",
            )
            address = where[1], key, mcid
            _require(address not in marks, "repeated logical mark")
            marks[address] = path, slot, bytes(owner.S), fallback, form
    return marks


def _artifact_mark(tree, page, owner, tag, props, mcid):
    """Check the physical mark independently of the retained graph digest."""
    _require(
        tag == qpdf_engine.Name.Artifact
        and isinstance(props, qpdf_engine.Dictionary)
        and set(props.keys()) == {"/MCID"}
        and owner is not None
        and set(owner.keys()) == {"/S", "/Pg", "/K"}
        and owner.S == tag
        and type(owner.K) is int
        and owner.K == mcid
        and owner.Pg.objgen == page.obj.objgen
        and tree.get("/RoleMap", {}).get("/Artifact") == qpdf_engine.Name.P,
        "unverified detached artifact",
    )


def _artifact_paths(pdf, tree, elements, conflicts, containers):
    """Check incoming references on each logical path and the original index."""
    incoming = walk_references(pdf)
    _require(all(incoming[ref] == 1 for ref in containers), "shared artifact parent index")
    _require("/Namespaces" not in {k for k, _ in tree.items()}, "namespaced artifact")
    roles = tree.get("/RoleMap", {})
    _require(not {"/Part", "/Artifact"} & {k for k, _ in roles.items()}, "remapped artifact")
    by_path = {}
    for path, slot in conflicts.values():
        by_path.setdefault(path, []).append(slot)
    nodes = {(): tree, **elements}
    checked = set()
    for path, slots in by_path.items():
        owner = nodes[path]
        # An indirect integer resolves to a Python int. Substituting
        # only these slots in a direct copy must leave the references intact.
        _require("/NS" not in {k for k, _ in owner.items()}, "namespaced artifact owner")
        literal = copy(owner)
        if isinstance(owner.K, qpdf_engine.Array):
            _require(not owner.K.is_indirect, "indirect artifact children")
            children = copy(owner.K)
            for slot in slots:
                children[slot] = owner.K[slot]
            literal.K = children
        else:
            literal.K = owner.K
        _require(literal.unparse() == owner.unparse(resolved=True), "indirect artifact MCID")
        while path not in checked:
            checked.add(path)
            node = nodes[path]
            children = _kids(node)
            _require(
                incoming[node.objgen] == len(children) + 1
                and (not getattr(children, "is_indirect", False) or incoming[children.objgen] == 1)
                and (
                    not path or getattr(node.get("/P"), "objgen", None) == nodes[path[:-1]].objgen
                ),
                "ambiguous logical artifact path",
            )
            path = path[:-1]


_ARTIFACT_TEXT = frozenset("""BT ET Tc Tw Tz TL Tr Ts Tf Td TD Tm T* Tj TJ ' " """.split())


_RESERVED_LAYOUT_ROLES = frozenset(
    """Document DocumentFragment Part Art Sect Div Aside BlockQuote Caption
    TOC TOCI Index NonStruct Private Title P H Sub L LI Lbl LBody Table TR
    TH TD THead TBody TFoot Span Quote Note FENote Reference BibEntry Code
    Link Annot Em Strong Ruby RB RT RP Warichu WT WP Figure Formula Form
    Artifact""".split()
)


def _mapped_layout_role(node, roles, targets, expected):
    """Match the exact name bytes and reject a standard role or a chain."""
    error = "unverified detached layout role"
    name = node.get("/S")
    _require(isinstance(name, qpdf_engine.Name) and not name.is_indirect, error)
    key = str(name)
    target = roles.get(key)
    _require(
        1 < len(bytes(name)) <= 128
        and key.encode("utf-8", "surrogateescape") == bytes(name)
        and key[1:] not in _RESERVED_LAYOUT_ROLES
        and not (key.startswith("/H") and bytes(name)[2:].isdigit())
        and bytes(name) not in targets
        and isinstance(target, qpdf_engine.Name)
        and not target.is_indirect
        and target in expected,
        error,
    )


def _layout_paths(pdf, tree, logical, detached, layouts, containers):
    """Trace each physical slot upwards, independently of the writer's tree walk."""
    error = "unverified detached layout"
    incoming = walk_references(pdf)
    roles = tree.get("/RoleMap", {})
    _require(
        not {"/P", "/Span", "/Sect"} & {k for k, _ in roles.items()}
        and "/Namespaces" not in {k for k, _ in tree.items()}
        and incoming[tree.objgen] == 1 + len(_kids(tree))
        and all(incoming[ref] == 1 for ref in containers),
        error,
    )
    seen = set()
    children = {}
    targets = None
    checked_roles = set()
    for address in layouts:
        index, _, mcid = address
        span = detached[address]
        parent = span.P
        attr = parent.get("/A")
        _require(
            set(span.keys()) <= {"/Type", "/S", "/K", "/Pg", "/P", "/C"}
            and span.get("/S") == qpdf_engine.Name.Span
            and not span.S.is_indirect
            and getattr(span.get("/Pg"), "objgen", None) == pdf.pages[index].obj.objgen
            and type(span.get("/K")) is int
            and span.K == mcid
            and incoming[span.objgen] == 2
            and parent.is_indirect
            and parent.objgen not in logical
            and parent.objgen not in seen
            and all(
                obj.get("/Type", qpdf_engine.Name.StructElem) == qpdf_engine.Name.StructElem
                and {k for k, _ in obj.items()} == set(obj.keys())
                for obj in (span, parent)
            )
            and set(parent.keys()) <= {"/Type", "/S", "/P", "/A", "/K"}
            and isinstance(parent.get("/S"), qpdf_engine.Name)
            and not parent.S.is_indirect
            and getattr(parent.get("/K"), "objgen", None) == span.objgen
            and incoming[parent.objgen] == 1 + int("/P" in parent)
            and isinstance(attr, qpdf_engine.Dictionary)
            and attr.is_indirect
            and incoming[attr.objgen] == 1
            and {k for k, _ in attr.items()} == {"/O", "/LineHeight", "/TextAlign"}
            and attr.get("/O") == qpdf_engine.Name.Layout
            and not attr.O.is_indirect
            and type(attr.get("/LineHeight")) in (int, Decimal)
            and attr.LineHeight > 0
            and isinstance(attr.get("/TextAlign"), qpdf_engine.Name)
            and not attr.TextAlign.is_indirect
            and bytes(attr.TextAlign) in (b"/Start", b"/End", b"/Center", b"/Justify"),
            error,
        )
        if "/C" in span:
            classes = tree.get("/ClassMap")
            _require(
                isinstance(span.C, qpdf_engine.Name)
                and not span.C.is_indirect
                and isinstance(classes, qpdf_engine.Dictionary)
                and isinstance(classes.get(str(span.C)), qpdf_engine.Dictionary)
                and classes[str(span.C)].get("/O") == qpdf_engine.Name.Layout,
                error,
            )
        seen.add(parent.objgen)
        mapped = parent.S != qpdf_engine.Name.P
        if mapped:
            if targets is None:
                _require(
                    not {"/NS", "/RoleMapNS"} & {k for k, _ in tree.items()}
                    and isinstance(roles, qpdf_engine.Dictionary)
                    and roles.is_indirect
                    and incoming[roles.objgen] == 1
                    and len(roles) <= 4096
                    and all(isinstance(v, qpdf_engine.Name) for v in roles.values()),
                    error,
                )
                targets = {bytes(v) for v in roles.values()}
            _mapped_layout_role(parent, roles, targets, (qpdf_engine.Name.P,))
        # In this three-entry dictionary only the height can conceal a
        # reference. Inspect its tokens without re-encoding a decimal, which
        # could round it. The integer slot can be compared by substitution.
        _require(b"R" not in attr.unparse(resolved=True).split(), error)
        literal = copy(span)
        literal.K = mcid
        _require(literal.unparse() == span.unparse(resolved=True), error)
        node = parent
        depth = 1
        while "/P" in node:
            ancestor = node.P
            depth += 1
            _require(
                depth <= 24
                and isinstance(ancestor, qpdf_engine.Dictionary)
                and ancestor.is_indirect
                and ancestor.objgen not in logical,
                error,
            )
            if mapped and ancestor.objgen not in checked_roles:
                checked_roles.add(ancestor.objgen)
                _require(
                    {k for k, _ in ancestor.items()} <= {"/Type", "/S", "/K", "/P", "/C"}
                    and isinstance(ancestor.get("/S"), qpdf_engine.Name)
                    and not ancestor.S.is_indirect,
                    error,
                )
                grouping = (qpdf_engine.Name.Sect, qpdf_engine.Name.P)
                if ancestor.S not in grouping:
                    _mapped_layout_role(ancestor, roles, targets, grouping)
            if ancestor.objgen not in children:
                kids = _kids(ancestor)
                _require(
                    not getattr(kids, "is_indirect", False)
                    and all(
                        isinstance(k, qpdf_engine.Dictionary)
                        and k.is_indirect
                        and getattr(k.get("/P"), "objgen", None) == ancestor.objgen
                        for k in kids
                    )
                    and incoming[ancestor.objgen] == len(kids) + int("/P" in ancestor),
                    error,
                )
                children[ancestor.objgen] = {k.objgen for k in kids}
                _require(len(children[ancestor.objgen]) == len(kids), error)
            _require(node.objgen in children[ancestor.objgen], error)
            node = ancestor


def _page_marks(pdf, rows, loss, containers):
    """Check page operators against parent rows and distinguish isolated spans."""
    tree = pdf.Root.get("/StructTreeRoot")
    if tree is None:
        _require(loss is None or not loss.retained_strikeouts, "unexpected hidden annotation count")
        return {}, {}, {}, (), set(), {}, {}
    elements = dict(logical_elements(tree))
    logical = {e.objgen for e in elements.values()}
    anchors = {page.obj.objgen: ("page", i) for i, page in enumerate(pdf.pages)}
    _require(len(anchors) == len(pdf.pages), "duplicate structure page")
    marks = _logical_marks(elements, anchors, rows)
    detached = {}
    slots = {}
    holes = {}
    artifacts = set()
    conflicts = {}
    layouts = {}
    seen_keys = set()
    for index, page in enumerate(pdf.pages):
        key = page.obj.get("/StructParents")
        _require(type(key) is int and key not in seen_keys, "invalid structure page key")
        seen_keys.add(key)
        row = rows.get(key)
        _require(isinstance(row, qpdf_engine.Array), "invalid page row")
        # Replacements only append non-null owners. Preserve all original
        # gaps, including trailing ones on pages without linked widgets.
        if row.is_indirect:
            containers.add(row.objgen)
        holes[index, key] = gaps = []
        missing = set()
        for mcid, elem in enumerate(row):
            if elem is None:
                gaps.append(mcid)
                continue
            missing.add(mcid)
            address = index, key, mcid
            if address not in marks:
                _require(
                    isinstance(elem, qpdf_engine.Dictionary)
                    and elem.is_indirect
                    and elem.objgen not in logical,
                    "invalid detached page marks",
                )
                detached[address] = elem
        showing = None
        for item in qpdf_engine.parse_content_stream(page):
            op = str(item.operator)
            if showing is not None:
                if op == "EMC":
                    _require(showing, "missing logical artifact text")
                    showing = None
                else:
                    _require(op in _ARTIFACT_TEXT, "unexpected logical artifact operator")
                    if op in ("Tj", "TJ", "'", '"'):
                        strings = item.operands[0] if op == "TJ" else item.operands
                        showing |= any(
                            isinstance(v, qpdf_engine.String) and bytes(v) for v in strings
                        )
            if op != "BDC":
                continue
            tag, properties = item.operands
            if isinstance(properties, qpdf_engine.Name):
                node = page.obj
                seen = set()
                while "/Resources" not in node:
                    _require(node.objgen not in seen and "/Parent" in node, "missing resources")
                    seen.add(node.objgen)
                    node = node.Parent
                properties = node.Resources.Properties[str(properties)]
            if "/MCID" in properties:
                mcid = properties.MCID
                _require(type(mcid) is int and 0 <= mcid < len(row), "unexpected physical mark")
                address = index, key, mcid
                if row[mcid] is None:
                    roles = tree.get("/RoleMap", {})
                    _require(
                        tag == qpdf_engine.Name.Artifact
                        and isinstance(item.operands[1], qpdf_engine.Dictionary)
                        and {k for k, _ in properties.items()} == {"/MCID"}
                        and roles.get("/Artifact") == qpdf_engine.Name.P
                        and not any(k in roles for k in ("/P", "/Span", "/Sect"))
                        and address not in artifacts,
                        "unexpected physical mark at empty artifact position",
                    )
                    artifacts.add(address)
                    continue
                _require(mcid in missing, "unexpected physical mark")
                owner = detached.get(address)
                if (
                    owner is not None
                    and isinstance(owner.get("/P"), qpdf_engine.Dictionary)
                    and "/A" in owner.P
                ):
                    _require(
                        tag in (qpdf_engine.Name.P, qpdf_engine.Name.Span),
                        "wrong detached layout mark",
                    )
                    layouts[address] = bytes(tag)
                if tag == qpdf_engine.Name.Artifact and address in marks:
                    path, slot, role, _, kind = marks[address]
                    _require(
                        loss is not None
                        and isinstance(item.operands[1], qpdf_engine.Dictionary)
                        and {k for k, _ in properties.items()} == {"/MCID"}
                        and role == b"/Part"
                        and kind == "integer",
                        "ambiguous logical artifact owner",
                    )
                    conflicts[address] = path, slot
                    showing = False
                elif tag == qpdf_engine.Name.Artifact or (
                    owner is not None and owner.get("/S") == qpdf_engine.Name.Artifact
                ):
                    _artifact_mark(tree, page, owner, tag, item.operands[1], mcid)
                missing.remove(mcid)
        _require(showing is None, "unfinished logical artifact")
        for mcid in missing:
            elem = row[mcid]
            _require(
                elem.is_indirect
                and elem.objgen not in logical
                and set(elem.keys())
                in (
                    {"/S", "/K", "/Pg", "/C"},
                    {"/S", "/K", "/Pg", "/C", "/Type"},
                )
                and elem.S == qpdf_engine.Name.Span
                and "/Span" not in tree.get("/RoleMap", {})
                and type(elem.K) is int
                and elem.K == mcid
                and elem.Pg.objgen == page.obj.objgen,
                "unverified gap in parent row",
            )
            layout = tree.ClassMap[str(elem.C)]
            _require(
                layout.O == qpdf_engine.Name.Layout
                and set(layout.keys()) <= {"/O", "/LineHeight", "/TextDecorationType"},
                "unverified isolated span layout",
            )
            slots[index, key, mcid] = fingerprint((elem, layout), anchors=anchors)
    links = _annotation_links(pdf, elements, rows, rows.keys() - seen_keys, loss)
    metadata = _reading_metadata(pdf, tree, elements, detached, anchors, links)
    if conflicts:
        _artifact_paths(pdf, tree, elements, conflicts, containers)
    if layouts:
        _layout_paths(pdf, tree, logical, detached, layouts, containers)
    return holes, slots, marks, metadata, artifacts, conflicts, layouts


def _object_references(elements):
    for path, owner in elements:
        for slot, item in enumerate(_kids(owner)):
            if (
                isinstance(item, qpdf_engine.Dictionary)
                and item.get("/Type") == qpdf_engine.Name.OBJR
            ):
                yield path, owner, slot, item


def _annotation_links(pdf, elements, rows, remaining, loss):
    """Match each object reference to its parent entry and retained page slot."""
    locations = {}
    listed = set()
    for index, page in enumerate(pdf.pages):
        slot = 0
        for annot in page.obj.get("/Annots", ()):
            listed.add(annot.objgen)
            widget = annot.get("/Subtype") == qpdf_engine.Name.Widget
            if "/StructParent" in annot:
                _require(
                    annot.is_indirect and annot.objgen not in locations, "ambiguous annotation"
                )
                locations[annot.objgen] = index, slot
            if not widget:
                slot += 1

    hidden = 0
    links = {}
    for path, owner, slot, item in _object_references(elements.items()):
        obj = item.get("/Obj")
        _require(
            isinstance(obj, qpdf_engine.Dictionary) and obj.is_indirect,
            "invalid annotation reference",
        )
        key = obj.get("/StructParent")
        _require(
            type(key) is int
            and key in remaining
            and getattr(rows[key], "objgen", None) == owner.objgen,
            "wrong annotation parent",
        )
        remaining.remove(key)
        location = locations.pop(obj.objgen, None)
        if obj.get("/Subtype") == qpdf_engine.Name.Widget:
            _require(location is not None, "missing widget annotation")
        else:
            if location is None:
                popup = obj.get("/Popup")
                _require(
                    obj.get("/Subtype") == qpdf_engine.Name.StrikeOut
                    and isinstance(popup, qpdf_engine.Dictionary)
                    and popup.is_indirect
                    and popup.get("/Subtype") == qpdf_engine.Name.Popup
                    and popup.get("/Open") is False
                    and getattr(popup.get("/Parent"), "objgen", None) == obj.objgen
                    and obj.objgen not in listed
                    and popup.objgen not in listed,
                    "invalid hidden annotation pair",
                )
                hidden += 1
            links[path, slot, location] = item
    _require(not locations and not remaining, "unmatched annotation entry")
    _require(
        hidden <= 1 and (loss is None or hidden == loss.retained_strikeouts),
        "wrong hidden annotation count",
    )
    return links


def _reading_metadata(pdf, tree, elements, detached, anchors, links):
    """Compare every logical position, including ancestors with no page marks."""
    # Parent links, page targets and identifier mappings must still point to
    # the same positions. Never descend from them into rewritten children.
    nodes = {(): tree, **elements}
    for path, node in nodes.items():
        _require(node.is_indirect and node.objgen not in anchors, "ambiguous reading metadata")
        anchors[node.objgen] = ("structure", path)

    roots = [pdf.Root.get("/Lang"), pdf.Root.get("/MarkInfo")]
    positions = []
    for path, node in nodes.items():
        # The parent tree can be rebuilt and widget OBJRs become MCRs.
        # The existing slot checks cover those changes. Preserve the child
        # count and the distinction between an array and a single child.
        keys = sorted(set(node.keys()) - ({"/K"} if path else {"/K", "/ParentTree"}))
        positions.append(
            (path, isinstance(node.get("/K"), qpdf_engine.Array), len(_kids(node)), keys)
        )
        roots.extend(node[key] for key in keys)
    # Share one traversal with detached owners and the role and class maps.
    # A separate digest per position would lose shared attribute identities.
    roots.extend(detached.values())
    roots.extend(links.values())
    return positions, tuple(detached), tuple(links), fingerprint(tuple(roots), anchors=anchors)


def _placement_marks(src, dst, before, after):
    """Join original widget references to saved marks by logical slot, never by paint order."""
    pages = []
    for index, page in enumerate(src.pages):
        tagged = [
            w
            for w in page.obj.get("/Annots", [])
            if w.get("/Subtype") == qpdf_engine.Name.Widget and "/StructParent" in w
        ]
        if tagged:
            pages.append((index, tagged))
    if not pages:
        return {}
    _require(before and after, "missing widget parent tree")
    original = src.Root.StructTreeRoot
    saved = dst.Root.StructTreeRoot
    retained = dict(logical_elements(saved))
    slots = {}
    for path, owner, position, item in _object_references(logical_elements(original)):
        if owner.S != qpdf_engine.Name.Form or item.Obj.get("/Subtype") != qpdf_engine.Name.Widget:
            continue
        target = retained.get(path)
        _require(target is not None and target.S == owner.S, "missing logical Form")
        children = _kids(target)
        ref = item.Obj.objgen
        _require(ref not in slots and position < len(children), "ambiguous widget slot")
        slots[ref] = owner.objgen, target.objgen, children[position]

    marks = {}
    for index, widgets in pages:
        page = dst.pages[index].obj
        key = src.pages[index].obj.StructParents
        _require(
            type(page.get("/StructParents")) is int
            and page.StructParents == key
            and isinstance(before.get(key), qpdf_engine.Array)
            and isinstance(after.get(key), qpdf_engine.Array),
            "wrong page key",
        )
        start = len(before[key])
        row = after[key]
        _require(len(row) == start + len(widgets), "wrong number of page marks")
        for mcid, widget in enumerate(widgets, start):
            ref = widget.objgen
            _require(ref in slots, "missing widget association")
            old, new, child = slots.pop(ref)
            parent = widget.StructParent
            _require(
                parent in before
                and parent not in after
                and before[parent].objgen == old
                and getattr(row[mcid], "objgen", None) == new,
                "wrong mark owner",
            )
            _require(
                isinstance(child, qpdf_engine.Dictionary)
                and set(child.keys()) == {"/Type", "/Pg", "/MCID"}
                and child.get("/Type") == qpdf_engine.Name.MCR
                and type(child.get("/MCID")) is int
                and child.MCID == mcid
                and getattr(child.get("/Pg"), "objgen", None) == page.objgen,
                "wrong logical mark",
            )
            marks[ref] = mcid
    _require(not slots, "unused widget association")
    return marks


def _screen_layer(src, dst, loss):
    """Match the receipt to raw page slots before checking the drawing calls."""
    slots = []
    for index, page in enumerate(src.pages):
        for pos, annot in enumerate(page.obj.get("/Annots", [])):
            if annot.get("/Subtype") != qpdf_engine.Name.Widget:
                continue
            flags = annot.get("/F", 0)
            _require(type(flags) is int and flags in (0, 4, 68), "unverified visibility flags")
            if not flags:
                _require(
                    isinstance(annot.get("/AP"), qpdf_engine.Dictionary)
                    and isinstance(annot.AP.get("/N"), qpdf_engine.Stream)
                    and annot.AP.N.get("/Subtype") == qpdf_engine.Name.Form,
                    "missing screen artwork",
                )
                slots.append((index, pos, *annot.objgen))
    _require(
        slots
        == [
            (a.page_index, a.annotation_index, a.object_number, a.generation)
            for a in loss.screen_only_widgets
        ],
        "wrong screen-only widgets",
    )
    _require(
        "/OCProperties" not in src.Root and ("/OCProperties" in dst.Root) == bool(slots),
        "unexpected layer catalog",
    )
    if not slots:
        return None
    catalog = dst.Root.OCProperties
    _require(len(catalog.OCGs) == 1, "wrong layer count")
    group = catalog.OCGs[0]
    settings = catalog.D
    _require(
        group.is_indirect
        and group.Type == qpdf_engine.Name.OCG
        and group.Usage.View.ViewState == qpdf_engine.Name.ON
        and group.Usage.Print.PrintState == qpdf_engine.Name.OFF
        and settings.BaseState == qpdf_engine.Name.ON
        and set(settings.keys()) == {"/Order", "/BaseState", "/AS"}
        and len(settings.Order) == 1
        and settings.Order[0].objgen == group.objgen
        and len(settings.AS) == 2,
        "wrong layer visibility",
    )
    for event, item in zip(
        (qpdf_engine.Name.View, qpdf_engine.Name.Print), settings.AS, strict=True
    ):
        _require(
            item.Event == event
            and list(item.Category) == [event]
            and len(item.OCGs) == 1
            and item.OCGs[0].objgen == group.objgen,
            "wrong usage application",
        )
    return group.objgen


def _hairline(widget, commands, offset):
    """Derive the exact stroke from the source decimals, without the writer's fit."""
    field = widget.get("/Parent", widget)
    _require(
        widget.F == 4
        and field.FT == qpdf_engine.Name.Btn
        and field.get("/Ff", 0) == 0
        and field.get("/V", qpdf_engine.Name.Off) == qpdf_engine.Name.Off
        and field.get("/DV", qpdf_engine.Name.Off) == qpdf_engine.Name.Off
        and len(widget.AP.N) == 1
        and all(isinstance(v, qpdf_engine.Stream) for _, v in widget.AP.N.items())
        and "/BS" not in widget
        and "/Border" not in widget
        and set(widget.get("/MK", {}).keys()) <= {"/R", "/CA"},
        "unverified hairline source",
    )
    x, y, right, top = map(Decimal, widget.Rect)
    values = (x, y, right - x, top - y)
    operands = b" ".join(format(n.normalize() if n else 0, "f").encode("ascii") for n in values)
    expected = b"q 0 w 0.666667 G " + operands + b" re S Q\n"
    _require(commands.startswith(expected, offset), "incorrect hairline at input slot")
    return offset + len(expected)


def _resources(page):
    """Read the nearest dictionary without materializing inherited entries."""
    seen = set()
    while "/Resources" not in page and "/Parent" in page:
        page = page.Parent
        _require(page.is_indirect and page.objgen not in seen, "ambiguous resource ancestry")
        seen.add(page.objgen)
    return page.get("/Resources")


def _retained(before, after, additions):
    """Project out only verified new bindings in the two copied namespaces."""
    original, saved = _resources(before), _resources(after)
    if additions:
        _require(
            isinstance(original, qpdf_engine.Dictionary)
            and isinstance(saved, qpdf_engine.Dictionary),
            "missing page resources",
        )
        original = qpdf_engine.Dictionary(dict(original.items()))
        saved = qpdf_engine.Dictionary(dict(saved.items()))
        for key, names in additions.items():
            prior = original.get(key, qpdf_engine.Dictionary())
            current = saved.get(key)
            _require(
                isinstance(prior, qpdf_engine.Dictionary)
                and isinstance(current, qpdf_engine.Dictionary)
                and names.isdisjoint(prior.keys())
                and set(current.keys()) == set(prior.keys()) | names,
                "unexpected page resource bindings",
            )
            # Containers can be private copies. Preserve the identities of
            # their contents across all pages, including unused aliases.
            original[key] = qpdf_engine.Dictionary(dict(prior.items()))
            saved[key] = qpdf_engine.Dictionary({k: current[k] for k in prior.keys()})
    return original, saved


def _outline_program(source, color, base, edge):
    """Independently account for the two finishes in a short saved stream."""
    if source.get("/Length", 0) > 8 * 1024 * 1024:
        return False
    data = source.read_raw_bytes()
    codec = source.get("/Filter")
    if codec is not None and not (isinstance(codec, qpdf_engine.Array) and not len(codec)):
        if isinstance(codec, qpdf_engine.Array) and len(codec) == 1:
            codec = codec[0]
        if codec != qpdf_engine.Name.FlateDecode:
            return False
        inflater = zlib.decompressobj()
        data = inflater.decompress(data, 2049)
        if not inflater.eof:
            return False
    if len(data) > 2048:
        return False
    # Peel off the fill, the line settings and the stroke. Both local gs
    # names, including their order, come from the actual state dictionaries.
    words = data.replace(b"[]0", b"[] 0").split()
    if len(words) != 39 or words[:8] != [color, b"cs", b"1", b"1", b"1", b"scn", base, b"gs"]:
        return False
    if words[12:20] != [b"re", b"f", color, b"CS", b"0", b"0", b"0", b"SCN"]:
        return False
    width, w, limit, *settings = words[20:33]
    if w != b"w" or settings != [b"M", b"0", b"j", b"0", b"J", b"[]", b"0", b"d", edge, b"gs"]:
        return False
    rect = words[8:12]
    if words[33:] != [*rect, b"re", b"S"] or not all(
        re.fullmatch(rb"-?[0-9]{0,8}(?:\.[0-9]{1,12})?", n) and n != b"-"
        for n in [width, limit, *rect]
    ):
        return False
    # The strict centreline comparisons require both sums to be exact.
    line, miter, x, y, dx, dy = (Fraction(Decimal(n.decode())) for n in [width, limit, *rect])
    x0, y0, x1, y1 = source.BBox
    return (
        0 < line < min(dx, dy)
        and miter >= 1
        and min(x0, x1) < x < x + dx < max(x0, x1)
        and min(y0, y1) < y < y + dy < max(y0, y1)
    )


def _overprint(source, widget, group):
    """Derive the report from the input. The joint graph comparison below
    binds these exact streams, including their shared and shadowed resources,
    to the actual reopened placement names.
    """
    local = source.get("/Resources")
    if not isinstance(local, qpdf_engine.Dictionary):
        return False
    states = local.get("/ExtGState")
    if not isinstance(states, qpdf_engine.Dictionary) or not any(
        isinstance(s, qpdf_engine.Dictionary) and (s.get("/OP") is True or s.get("/op") is True)
        for s in states.values()
    ):
        return False
    checked = _checkbox_outline(source, widget, group, local, states)
    _require(group is None or checked, "unverified grouped overprint")
    return checked


def _checkbox_outline(source, widget, group, local, states):
    if (
        widget.get("/AS") != qpdf_engine.Name.Off
        or not isinstance(widget.AP.N, qpdf_engine.Dictionary)
        or widget.AP.N.Off.objgen != source.objgen
        or len(widget.AP.N) != 2
        or not all(isinstance(s, qpdf_engine.Stream) for s in widget.AP.N.values())
        or len({s.objgen for s in widget.AP.N.values()}) != 2
        or tuple(source.get("/Matrix", _IDENTITY)) != _IDENTITY
        or set(local.keys()) != {"/ColorSpace", "/ExtGState"}
        or len(states) != 2
    ):
        return False
    owner = widget
    kind = flags = None
    for _ in range(33):
        if kind is None:
            kind = owner.get("/FT")
        if flags is None:
            flags = owner.get("/Ff")
        if "/Parent" not in owner:
            break
        owner = owner.Parent
    else:
        return False
    if kind != qpdf_engine.Name.Btn or (flags or 0) & ((1 << 15) | (1 << 16)):
        return False
    spaces = local.ColorSpace
    if not isinstance(spaces, qpdf_engine.Dictionary) or len(spaces) != 1:
        return False
    ((name, space),) = spaces.items()
    if (
        not isinstance(space, qpdf_engine.Array)
        or len(space) != 2
        or space[0] != qpdf_engine.Name.ICCBased
        or not isinstance(space[1], qpdf_engine.Stream)
        or type(space[1].get("/N")) is not int
        or space[1].N != 3
        or name in ("/DeviceRGB", "/DeviceGray", "/DeviceCMYK", "/Pattern", "/G", "/RGB", "/CMYK")
    ):
        return False
    if group is not None:
        _require(
            isinstance(group.get("/CS"), qpdf_engine.Array)
            and len(group.CS) == 2
            and group.CS[0] == qpdf_engine.Name.ICCBased
            and group.CS[1].objgen == space[1].objgen,
            "overprint profile differs from group",
        )
    by_mode = {}
    for key, state in states.items():
        if not isinstance(state, qpdf_engine.Dictionary) or len(state) != 10:
            return False
        mode = state.get("/OPM")
        if (
            type(mode) is not int
            or mode not in (0, 1)
            or state.get("/OP") is not (mode == 0)
            or state.get("/op") is not (mode == 0)
            or state.get("/Type") != qpdf_engine.Name.ExtGState
            or state.get("/SMask") != qpdf_engine.Name("/None")
            or state.get("/BM") != qpdf_engine.Name.Normal
            or state.get("/SA") is not True
            or state.get("/AIS") is not False
            or any(state.get(k) != 1 or isinstance(state[k], bool) for k in ("/ca", "/CA"))
        ):
            return False
        by_mode[mode] = key
    if len(by_mode) != 2 or not all(
        re.fullmatch(r"/[A-Za-z0-9_.-]{1,85}", k) for k in [name, *by_mode.values()]
    ):
        return False
    return _outline_program(source, name.encode(), by_mode[1].encode(), by_mode[0].encode())


def _page(before, after, index, markers, generated, bindings, marks, layer, overprint):
    static = overprint is not None
    widgets = [
        (i, w)
        for i, w in enumerate(before.get("/Annots", []))
        if w.get("/Subtype") == qpdf_engine.Name.Widget
    ]
    saved = _contents(after)
    prefix = b"\nn Q\n"
    if widgets:
        _require(
            len(saved) >= 2 and "/Filter" not in saved[0] and saved[0].read_raw_bytes() == b"q\n",
            "missing page wrapper",
        )
        suffix = saved[-1]
        _require("/Filter" not in suffix, "encoded placement stream")
        commands = suffix.read_raw_bytes()
        _require(commands.startswith(prefix), "page graphics not restored")
        saved = saved[1:-1]
    if not widgets:
        return saved, {}
    offset = len(prefix)
    used = set()
    additions = {"/XObject": used}
    for position, widget in widgets:
        ref = (index, position, *widget.objgen)
        tagged = "/StructParent" in widget
        if tagged:
            mark = _MARK.match(commands, offset)
            _require(mark, "missing structure wrapper")
            _require(mark[1] == str(marks[widget.objgen]).encode("ascii"), "wrong page mark")
            offset = mark.end()
        screen = layer is not None and widget.get("/F", 0) == 0
        if screen:
            additions["/Properties"] = {"/PdfactsScreen"}
            opening = b"/OC /PdfactsScreen BDC\n"
            props = after.Resources.get("/Properties")
            _require(
                commands.startswith(opening, offset)
                and isinstance(props, qpdf_engine.Dictionary)
                and isinstance(props.get("/PdfactsScreen"), qpdf_engine.Dictionary)
                and props.PdfactsScreen.objgen == layer,
                "missing screen placement",
            )
            offset += len(opening)
        if "/AP" in widget:
            source = widget.AP.N
            if isinstance(source, qpdf_engine.Dictionary):
                source = source.get(widget.AS)
                if source is None:
                    _require(widget.AS == qpdf_engine.Name.Off, "unknown selected state")
                    generated.append(ref)
            if source is None and static:
                _require(not screen, "nonprinting hairline")
                offset = _hairline(widget, commands, offset)
            else:
                offset = _form_call(
                    after, widget, source, ref, commands, offset, used, markers, bindings
                )
                if static and _overprint(source, widget, before.get("/Group")):
                    overprint.append(ref)
        if screen:
            _require(commands.startswith(b"EMC\n", offset), "unclosed screen placement")
            offset += len(b"EMC\n")
        if tagged:
            _require(commands.startswith(b"EMC\n", offset), "unclosed structure wrapper")
            offset += len(b"EMC\n")
    _require(offset == len(commands), "extra placement commands")
    return saved, additions


def _form_call(after, widget, source, ref, commands, offset, used, markers, bindings):
    call = _CALL.match(commands, offset)
    _require(call, "missing or invalid drawing")
    offset = call.end()
    name = call[5].decode("ascii")
    _require(name not in used, "repeated placement name")
    used.add(name)
    form = after.Resources.XObject.get(name)
    _require(
        isinstance(form, qpdf_engine.Stream) and form.get("/Subtype") == qpdf_engine.Name.Form,
        "unresolved page Form",
    )
    if source is not None:
        _require(isinstance(source, qpdf_engine.Stream), "unreadable selected source")
        if "/Subtype" not in source:
            # Classify the original independently of the normalization receipt.
            markers.append((ref, widget))
        bindings.append((source, form))
    _check_fit(widget, form, call, source is None)
    return offset


def _verify_space(widget, verified):
    """Match the original nonempty value to each show and local font."""
    parent = widget.get("/Parent")
    _require(
        isinstance(parent, qpdf_engine.Dictionary)
        and parent.get("/FT") == qpdf_engine.Name.Tx
        and isinstance(parent.get("/V"), qpdf_engine.String)
        and bytes(parent.V) == b" "
        and "/DV" not in parent
        and "/DR" in widget,
        "missing saved space field",
    )
    if parent.objgen in verified:
        return
    verified.add(parent.objgen)
    font = None
    for child in parent.Kids:
        normal = child.AP.N
        ops = list(qpdf_engine.parse_content_stream(normal))
        shows = [op.operands for op in ops if str(op.operator) == "Tj"]
        faces = [op.operands for op in ops if str(op.operator) == "Tf"]
        _require(
            len(shows) == len(faces) == 1
            and len(shows[0]) == 1
            and isinstance(shows[0][0], qpdf_engine.String)
            and bytes(shows[0][0]) == bytes(parent.V)
            and len(faces[0]) == 2
            and isinstance(faces[0][0], qpdf_engine.Name),
            "mismatched single-space show",
        )
        selected = normal.Resources.Font.get(faces[0][0])
        _require(
            isinstance(selected, qpdf_engine.Dictionary)
            and selected.is_indirect
            and selected.get("/Subtype") == qpdf_engine.Name.TrueType
            and selected.Name == faces[0][0]
            and isinstance(selected.FontDescriptor.FontFile2, qpdf_engine.Stream)
            and (font is None or font == selected.objgen),
            "mismatched single-space font",
        )
        font = selected.objgen


def _intersecting_markers(page, index):
    """Derive intersections from original boxes, independent of the placement plan."""
    annotations = list(page.get("/Annots", ()))
    if not any(a.get("/Subtype") == qpdf_engine.Name.Widget for a in annotations):
        return []
    _require(len(annotations) <= 1024, "excessive annotations on a widget page")
    boxes = []
    hits = set()
    for i, annot in enumerate(annotations):
        x, y, u, v = map(Decimal, annot.Rect)
        left, right = sorted((x, u))
        bottom, top = sorted((y, v))
        widget = annot.get("/Subtype") == qpdf_engine.Name.Widget
        missing = widget and "/AP" not in annot
        for j, (x0, y0, x1, y1, other_widget, absent) in enumerate(boxes):
            if not (widget or other_widget) or missing and absent:
                continue
            if max(x0, left) < min(x1, right) and max(y0, bottom) < min(y1, top):
                hits.update((i, j))
        boxes.append((left, bottom, right, top, widget, missing))
    refs = []
    for i in sorted(hits):
        w = annotations[i]
        _require(
            w.get("/Subtype") == qpdf_engine.Name.Widget
            and w.get("/FT") == qpdf_engine.Name.Tx
            and w.get("/F") == 4
            and not set(w.keys()) & {"/Parent", "/A", "/AA", "/V", "/DV", "/AS"}
            and isinstance(w.get("/AP"), qpdf_engine.Dictionary)
            and not w.AP.is_indirect
            and set(w.AP.keys()) == {"/N"}
            and isinstance(w.AP.N, qpdf_engine.Stream)
            and w.AP.N.get("/Subtype") == qpdf_engine.Name.Form
            and w.AP.N.read_bytes().split() == [b"/Tx", b"BMC", b"EMC"],
            "unverified overlapping marker",
        )
        refs.append((index, i, *w.objgen))
    return refs


# Products in a projected corner combine a call, a matrix and a box.
# Allow headroom for the sums, but never round a displacement into tolerance.
_GEOMETRY = Context(
    prec=128, Emin=-999999, Emax=999999, clamp=0, traps=[Inexact, InvalidOperation, Overflow]
)


def verify_placements(data, answer):
    """Account for each widget once, in page and annotation order."""
    try:
        with localcontext(_GEOMETRY):
            _verify_placements(data, answer)
    except DecimalException:
        raise VerificationError("placement check failed: inexact geometry") from None


def _verify_placements(data, answer):
    untyped, generated, overlapping = [], [], []
    cmyk = []
    overprint = [] if answer.static_loss is not None else None
    bindings = []
    with (
        qpdf_engine.open(
            io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
        ) as src,
        qpdf_engine.open(
            io.BytesIO(answer.data), inherit_page_attributes=False, attempt_recovery=False
        ) as dst,
    ):
        _require(len(src.pages) == len(dst.pages), "page count changed")
        source_rows, source_containers = _parents(src.Root.get("/StructTreeRoot"))
        saved_rows, saved_containers = _parents(dst.Root.get("/StructTreeRoot"))
        _require(len(saved_rows) <= 2048, "excessive saved parent tree")
        loss = answer.static_loss
        if loss is not None:
            extra, titles, unlisted = closed_records(src, source_rows, source_containers)
            for actual, expected in (
                (loss.discarded_parent_entries, len(extra)),
                (loss.discarded_structure_titles, titles),
                (loss.discarded_unlisted_links, len(unlisted)),
            ):
                _require(type(actual) is int and actual == expected, "wrong closed parent count")
            _require(extra.isdisjoint(saved_rows), "retained a discarded parent record")
            if extra:
                _no_dormant_records(dst)
                before = src.Root.StructTreeRoot
                after = dst.Root.StructTreeRoot
                widget_keys = {
                    a.StructParent
                    for p in src.pages
                    for a in p.obj.get("/Annots", ())
                    if a.Subtype == qpdf_engine.Name.Widget and "/StructParent" in a
                }
                _require(
                    before.get("/ParentTreeNextKey") == after.get("/ParentTreeNextKey")
                    and source_rows.keys() - extra - widget_keys == saved_rows.keys(),
                    "changed surviving parent keys",
                )
                source_rows = {k: v for k, v in source_rows.items() if k not in extra}
            # A logical OBJR reaches the same annotation as the page.
            # Compare the complete retained graph on both paths, including
            # any /A on other links and every paragraph attribute.
            count = loss.discarded_link_actions
            _require(
                type(count) is int and count == project_link_clicks(src),
                "wrong discarded link count",
            )
        marks = _placement_marks(src, dst, source_rows, saved_rows)
        layer = _screen_layer(src, dst, answer.static_loss) if answer.static_loss else None
        holes, slots, original, metadata, artifacts, conflicts, layouts = _page_marks(
            src, source_rows, answer.static_loss, source_containers
        )
        (
            saved_holes,
            saved_slots,
            saved,
            saved_metadata,
            saved_artifacts,
            saved_conflicts,
            saved_layouts,
        ) = _page_marks(dst, saved_rows, answer.static_loss, saved_containers)
        _require(layouts == saved_layouts, "changed detached layout positions")
        count = (
            answer.static_loss.detached_layout_paragraphs if answer.static_loss is not None else 0
        )
        _require(
            type(count) is int and count == len(layouts), "wrong detached layout paragraph count"
        )
        _require(conflicts == saved_conflicts, "changed logical artifact positions")
        count = answer.static_loss.logical_artifacts if answer.static_loss is not None else 0
        _require(type(count) is int and count == len(conflicts), "wrong logical artifact count")
        _require(holes == saved_holes, "changed unused parent slots")
        _require(slots == saved_slots, "changed isolated text slots")
        _require(artifacts == saved_artifacts, "changed unowned artifact positions")
        count = answer.static_loss.unowned_artifacts if answer.static_loss is not None else 0
        _require(type(count) is int and count == len(artifacts), "wrong unowned artifact count")
        _require(metadata == saved_metadata, "changed detached page marks or reading metadata")
        # _placement_marks checked each added MCID at its actual logical
        # position. All remaining references must be carried over exactly.
        _require(
            len(saved) == len(original) + len(marks)
            and all(saved.get(key) == value for key, value in original.items()),
            "changed existing logical marks",
        )
        if answer.static_loss is not None:
            _require(
                len(slots) == answer.static_loss.isolated_text_slots, "wrong isolated text count"
            )
        source_graph, saved_graph = [], []
        for index, (before, after) in enumerate(zip(src.pages, dst.pages, strict=True)):
            if answer.static_loss is not None:
                overlapping.extend(_intersecting_markers(before.obj, index))
            start = len(generated)
            streams, additions = _page(
                before.obj,
                after.obj,
                index,
                untyped,
                generated,
                bindings,
                marks,
                layer,
                overprint,
            )
            if answer.static_loss is not None and len(generated) > start and "/Group" in before.obj:
                for page in (before, after):
                    group = page.obj.get("/Group")
                    _require(
                        isinstance(group, qpdf_engine.Dictionary)
                        and group.get("/S") == qpdf_engine.Name.Transparency
                        and group.get("/CS") == qpdf_engine.Name.DeviceCMYK
                        and group.get("/I", False) is False
                        and group.get("/K", False) is False,
                        "unverified process colour group",
                    )
                _require(not additions["/XObject"], "mixed process colour placement")
                cmyk.extend(generated[start:])
            original, retained = _retained(before.obj, after.obj, additions)
            source_graph.extend(
                (original, before.obj.get("/Group"), qpdf_engine.Array(_contents(before.obj)))
            )
            saved_graph.extend((retained, after.obj.get("/Group"), qpdf_engine.Array(streams)))
        markers, spaces, verified = [], [], set()
        for ref, widget in untyped:
            if widget.AP.N.read_bytes().split() == [b"/Tx", b"BMC", b"EMC"]:
                markers.append(ref)
            else:
                _verify_space(widget, verified)
                spaces.append(ref)
        # One traversal preserves sharing between calls, original content
        # and page resources even when all indirect numbers have changed.
        for source, form in bindings:
            source_graph.append(source)
            saved_graph.append(form)
        _require(
            fingerprint(
                tuple(source_graph),
                marker_refs=frozenset(s.objgen for s, _ in bindings if "/Subtype" not in s),
            )
            == fingerprint(tuple(saved_graph)),
            "original page content, resources, group or selected artwork changed",
        )
        _require(not src.get_warnings() and not dst.get_warnings(), "unreadable page or artwork")

    def identities(items):
        return [(w.page_index, w.annotation_index, w.object_number, w.generation) for w in items]

    if answer.static_loss is not None:
        _require(cmyk == identities(answer.static_loss.cmyk_hairlines), "wrong CMYK hairlines")
        _require(
            overprint == identities(answer.static_loss.overprint_widgets), "wrong overprint widgets"
        )
        _require(
            overlapping == identities(answer.static_loss.overlapping_markers),
            "wrong overlapping markers",
        )
    expected_spaces = answer.static_loss.normalized_spaces if answer.static_loss else ()
    _require(spaces == identities(expected_spaces), "wrong normalized spaces")
    expected = answer.static_loss.normalized_markers if answer.static_loss else ()
    _require(markers == identities(expected), "wrong normalized markers")
    _require(generated == identities(answer.generated_appearances), "wrong generated drawings")
