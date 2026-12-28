"""Structural checks on the page streams of reopened form snapshots."""

import hashlib
import io
import re
from decimal import Decimal
from itertools import product

import pikepdf as qpdf_engine


class VerificationError(Exception):
    """One failed check of a copy or a control; the message says which."""


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fingerprint(
    obj, skip: frozenset[str] = frozenset(), decode: bool = False, *, normalize: bool = False
) -> tuple:
    """A fingerprint of an object graph: sharing by first visit, keys without
    /Length, stream bytes hashed, scalars as written. Keys in `skip` are left
    out of every dictionary. Streams hash their decoded content where
    `decode` holds, their stored bytes otherwise. For an untyped marker,
    `normalize` adds /Subtype /Form at its root only."""
    seen: dict = {}

    def entry(obj):
        prefix = None
        if getattr(obj, "is_indirect", False):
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
            entries = {k: obj[k] for k in obj.keys() if k != "/Length" and k not in skip}
            if normalize and obj is root:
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

    root = obj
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
_MARK = re.compile(rb"/Form << /MCID [0-9]+ >> BDC\n")
_IDENTITY = (1, 0, 0, 1, 0, 0)


def _require(ok, reason):
    if not ok:
        raise VerificationError(f"placement check failed: {reason}")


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


def _page(before, after, index, markers, generated, checked):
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
    _require(
        [fingerprint(s) for s in _contents(before)] == [fingerprint(s) for s in saved],
        "original page content changed",
    )
    if not widgets:
        return
    offset = len(prefix)
    used = set()
    for position, widget in widgets:
        ref = (index, position, *widget.objgen)
        tagged = "/StructParent" in widget
        if tagged:
            mark = _MARK.match(commands, offset)
            _require(mark, "missing structure wrapper")
            offset = mark.end()
        if "/AP" in widget:
            source = widget.AP.N
            if isinstance(source, qpdf_engine.Dictionary):
                source = source.get(widget.AS)
                if source is None:
                    _require(widget.AS == qpdf_engine.Name.Off, "unknown selected state")
                    generated.append(ref)
            call = _CALL.match(commands, offset)
            _require(call, "missing or invalid drawing")
            offset = call.end()
            name = call[5].decode("ascii")
            _require(name not in used, "repeated placement name")
            used.add(name)
            form = after.Resources.XObject.get(name)
            _require(
                isinstance(form, qpdf_engine.Stream)
                and form.get("/Subtype") == qpdf_engine.Name.Form,
                "unresolved page Form",
            )
            if source is not None:
                _require(isinstance(source, qpdf_engine.Stream), "unreadable selected source")
                normalize = "/Subtype" not in source
                if normalize:
                    markers.append(ref)
                # Shared artwork needs one graph comparison per object pair,
                # but its placement still has to fit every rectangle.
                pair = source.objgen, form.objgen
                if pair not in checked:
                    _require(
                        fingerprint(source, normalize=normalize) == fingerprint(form),
                        "selected artwork or its resources changed",
                    )
                    checked.add(pair)
            _check_fit(widget, form, call, source is None)
        if tagged:
            _require(commands.startswith(b"EMC\n", offset), "unclosed structure wrapper")
            offset += len(b"EMC\n")
    _require(offset == len(commands), "extra placement commands")


def verify_placements(data, answer):
    """Account for each widget once, in page and annotation order."""
    markers, generated = [], []
    checked = set()
    with (
        qpdf_engine.open(
            io.BytesIO(data), inherit_page_attributes=False, attempt_recovery=False
        ) as src,
        qpdf_engine.open(
            io.BytesIO(answer.data), inherit_page_attributes=False, attempt_recovery=False
        ) as dst,
    ):
        _require(len(src.pages) == len(dst.pages), "page count changed")
        for index, (before, after) in enumerate(zip(src.pages, dst.pages, strict=True)):
            _page(before.obj, after.obj, index, markers, generated, checked)
        _require(not src.get_warnings() and not dst.get_warnings(), "unreadable page or artwork")

    def identities(items):
        return [(w.page_index, w.annotation_index, w.object_number, w.generation) for w in items]

    expected = answer.static_loss.normalized_markers if answer.static_loss else ()
    _require(markers == identities(expected), "wrong normalized markers")
    _require(generated == identities(answer.generated_appearances), "wrong generated drawings")
