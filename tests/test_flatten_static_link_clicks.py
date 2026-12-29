"""Static copies discard scheme-less link click actions (#612).

Files are built with the byte-level builder; the values expected follow from
the construction (AGENTS.md, rule 2). No action runs and no target is
resolved or visited.
"""

import io
import sys
from dataclasses import replace

import pikepdf as q
import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument

ROOT = __import__("pathlib").Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "bench" / "gates"))

import static_acceptance as gate  # noqa: E402

from synthetic.builder import build  # noqa: E402
from test_flatten_static import form  # noqa: E402
from test_flatten_tagged import tagged  # noqa: E402

ACTION = b"<< /S /JavaScript /JS (opaque-sentinel) >>"
# A scheme-less address: direct bytes, no colon, any byte values allowed.
ADDRESS = b"../local/notes page#7\x80\xa1"
URI_ACTION = b"<< /S /URI /URI (" + ADDRESS + b") >>"
LINK = b"<< /Type /Annot /Subtype /Link /P 3 0 R /Rect [80 10 95 25]"
LINK += b" /Border [0 0 0]"


def link_form(*, scheme_less=True, two_keys=True, indirect_action=True):
    """The navigation() fixture's link, retargeted to the address under test."""
    o = form()
    o[3] = o[3].replace(b"/Annots [5 0 R 6 0 R]", b"/Annots [5 0 R 18 0 R 6 0 R]")
    extra = b"" if two_keys else b" /Type /Annot"
    if indirect_action:
        o[18] = LINK + b" /A 19 0 R" + extra + b" >>"
    else:
        payload = b"(" + ADDRESS + b")" if scheme_less else b"(https://example.invalid/sentinel)"
        o[18] = LINK + extra + b" /A << /S /URI /URI " + payload + b" >> >>"
    address = ADDRESS if scheme_less else b"https://example.invalid/sentinel"
    if indirect_action:
        o[19] = b"<< /S /URI /URI (" + address + b") >>"
    else:
        o[19] = b"<</S/URI>>\nstream\n" + address + b"\nendstream"
    return o


def snapshot(data):
    return p.EditSession(data).add(p.FlattenForms(mode="static")).apply()


def test_a_scheme_less_link_stays_and_loses_its_click():
    data = build(link_form(), 1)
    result = snapshot(data)
    assert result == snapshot(data) and data == build(link_form(), 1)
    loss = result.static_loss
    assert loss.discarded_link_actions == 1
    # The existing count of all page links is retained: the form's one
    # link stays on the page, now without a click target.
    assert loss.retained_links == 1
    # The form's own widget JavaScript triggers are removed as ever; the
    # link contributes none.
    assert [(a.widget.annotation_index, a.event) for a in result.removed_actions] == [
        (0, "K"),
        (0, "F"),
        (2, "F"),
    ]
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        front = copy.pages[0].obj
        link = front.Annots[0]
        assert link.Subtype == q.Name.Link and "/A" not in link
        assert [int(v) for v in link.Rect] == [80, 10, 95, 25]
        assert link.P.objgen == front.objgen and "/StructParent" not in link
        assert not copy.get_warnings()
    # The reopened annotations read identically through the public reader.
    with p.open(result.data) as doc:
        annotations = p.annotations(doc, 0)
        assert [a.ref.kind for a in annotations] == ["Link"]
        assert annotations[0].rect == p.Rect(80, 10, 95, 25)
    # The gate's independent survival check passes on the real copy.
    with q.open(
        io.BytesIO(result.data), inherit_page_attributes=False, attempt_recovery=False
    ) as raw:
        gate.assert_no_discarded_survivor(raw)


def test_a_web_address_link_keeps_its_click():
    data = build(link_form(scheme_less=False), 1)
    result = snapshot(data)
    assert result.static_loss.discarded_link_actions == 0
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        link = copy.pages[0].obj.get("/Annots", [])[0]
        assert bytes(link.A.URI) == b"https://example.invalid/sentinel"


def test_a_direct_payload_action_is_refused():
    """The action must be an exclusive indirect object; a direct payload
    dictionary shares the annotation and is not a discard candidate."""
    o = link_form(indirect_action=False)
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_an_extra_key_is_refused():
    """/Type beside /S and /URI, /IsMap, /Next and a /D destination all
    leave the two-key discard profile and remain refusals."""
    for extra in (
        b" /Type /Annot",
        b" /IsMap false",
        b" /Next 20 0 R",
    ):
        o = link_form()
        o[18] = o[18].replace(b"/A 19 0 R >>", b"/A 19 0 R" + extra + b" >>")
        if extra == b" /Next 20 0 R":
            o[20] = b"<< /S /URI /URI (" + ADDRESS + b") >>"
        with pytest.raises(p.FlattenFailedError):
            snapshot(build(o, 1))


def test_a_colon_or_an_empty_or_an_oversized_address_is_refused():
    for address in (b"mailto:notes", b"", b"x" * 4097):
        o = link_form()
        o[19] = b"<< /S /URI /URI (" + address + b") >>"
        with pytest.raises(p.FlattenFailedError):
            snapshot(build(o, 1))


def test_a_shared_action_is_refused():
    """Two links referencing one action object share it; the discard is
    limited to exclusive actions."""
    o = link_form()
    o[3] = o[3].replace(b"/Annots [5 0 R 18 0 R 6 0 R]", b"/Annots [5 0 R 18 0 R 6 0 R 20 0 R]")
    o[20] = LINK + b" /A 19 0 R >>"
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


@pytest.mark.parametrize(
    "route",
    [
        b"<< /Meta 19 0 R >>",
        b"<< /Value [ << /Ref 19 0 R >> ] >>",
    ],
)
def test_a_dormant_route_to_the_action_is_refused(route):
    """An unreachable definition that still names the action object keeps
    the discarded click reachable; the copy must refuse the discard."""
    o = link_form()
    o[70] = route
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_a_loss_count_above_the_retained_links_is_refused():
    """The receipt field is validated like every other count."""
    from dataclasses import replace

    result = snapshot(build(link_form(), 1))
    loss = result.static_loss
    assert loss.retained_links == 1 and loss.discarded_link_actions == 1
    for bad, error in ((True, TypeError), (-1, ValueError), (2, ValueError)):
        with pytest.raises(error):
            replace(loss, discarded_link_actions=bad)


def test_a_catalog_base_is_refused():
    o = link_form()
    o[1] = o[1].replace(b"/Pages", b"/URI << /Base (https://x.invalid/) >> /Pages")
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_an_explicit_null_catalog_base_is_refused_at_the_navigation():
    """A null value hides the key from a plain membership test; the base
    check must still refuse the discard at the navigation check."""
    o = link_form()
    o[1] = o[1].replace(b"/Pages", b"/URI null /Pages")
    with pytest.raises(p.FlattenFailedError, match="link address"):
        snapshot(build(o, 1))


def test_a_retained_click_alongside_the_removed_one():
    """One scheme-less link and one web link: the removal is bound to its
    precise edge while the web address survives untouched."""
    o = link_form()
    o[3] = o[3].replace(b"/Annots [5 0 R 18 0 R 6 0 R]", b"/Annots [5 0 R 18 0 R 6 0 R 20 0 R]")
    o[20] = LINK + b" /A 21 0 R >>"
    o[21] = b"<< /S /URI /URI (https://example.invalid/kept) >>"
    data = build(o, 1)
    result = snapshot(data)
    loss = result.static_loss
    assert loss.retained_links == 2 and loss.discarded_link_actions == 1
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        inert, kept = copy.pages[0].obj.get("/Annots", [])[:2]
        assert bytes(kept.A.URI) == b"https://example.invalid/kept"
        assert "/A" not in inert
        assert not copy.get_warnings()
    gate.verify_placements(data, result)


def test_swapped_click_receipts_cannot_pass_on_counts(monkeypatch):
    """Equal counts cannot hide a swapped receipt: the copy digest binds
    each removal to its precise input edge."""
    write = QpdfDocument.write_flattened

    def change(*args):
        written = write(*args)
        nav = written.static.navigation
        assert len(nav.bindings) == len(nav.discarded_link_actions) == 1
        swap = nav._replace(
            bindings=nav.discarded_link_actions, discarded_link_actions=nav.bindings
        )
        return replace(written, static=replace(written.static, navigation=swap))

    monkeypatch.setattr(QpdfDocument, "write_flattened", change)
    o = link_form()
    o[3] = o[3].replace(b"/Annots [5 0 R 18 0 R 6 0 R]", b"/Annots [5 0 R 18 0 R 6 0 R 20 0 R]")
    o[20] = LINK + b" /A 21 0 R >>"
    o[21] = b"<< /S /URI /URI (https://example.invalid/kept) >>"
    with pytest.raises(p.FlattenFailedError):
        snapshot(build(o, 1))


def test_a_tagged_link_keeps_its_objr_and_loses_only_the_click():
    """A retained link claimed by a structure OBJR loses just its click
    action; the logical owner, the sibling link and the count stay."""
    o = tagged()
    o[13] = o[13].replace(b"/Rect", b"/A 61 0 R /Rect")
    o[61] = b"<< /S /URI /URI (private-click\\200) >>"
    data = build(o, 1)
    result = snapshot(data)
    loss = result.static_loss
    assert loss.retained_links == 2 and loss.discarded_link_actions == 1
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        tree = copy.Root.StructTreeRoot
        link = copy.pages[0].obj.Annots[0]
        assert link.Subtype == q.Name.Link and "/A" not in link
        assert link.StructParent == 9 and bytes(link.Contents) == b"First"
        assert tree.K.K[3].K.Obj.objgen == link.objgen
        assert bytes(copy.pages[0].obj.Annots[1].Contents) == b"Second"
        assert not copy.get_warnings()
    gate.verify_placements(data, result)
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as raw:
        gate.assert_no_discarded_survivor(raw)
    assert b"private-click" not in result.data


def test_the_gate_refuses_a_near_miss_instead_of_skipping_it():
    """A scheme-less action that misses the profile is a refusal on the
    gate's own read, never a silent skip."""
    o = link_form()
    o[19] = b"<< /S /URI /IsMap false /URI (" + ADDRESS + b") >>"
    data = build(o, 1)
    with q.open(io.BytesIO(data), attempt_recovery=False) as pdf:
        with pytest.raises(gate.VerificationError, match="unverified scheme-less link"):
            gate.link_click_discards(pdf)


def test_a_tampered_action_survives_check():
    """A copy whose discarded click action came back is caught by the gate's
    independent survival check."""
    data = build(link_form(), 1)
    result = snapshot(data)
    tampered = io.BytesIO()
    with q.open(io.BytesIO(result.data), attempt_recovery=False) as copy:
        front = copy.pages[0].obj
        front.Annots[0].A = copy.make_indirect(
            q.Dictionary({"/S": q.Name.URI, "/URI": q.String(ADDRESS)})
        )
        copy.save(
            tampered,
            object_stream_mode=q.ObjectStreamMode.disable,
            deterministic_id=True,
            fix_metadata_version=False,
            compress_streams=False,
            stream_decode_level=q.StreamDecodeLevel.none,
        )
    with q.open(
        io.BytesIO(tampered.getvalue()), inherit_page_attributes=False, attempt_recovery=False
    ) as raw:
        assert raw.pages[0].obj.get("/Annots", [])[0].get("/Subtype") == q.Name.Link
        with pytest.raises(gate.VerificationError, match="survives"):
            gate.assert_no_discarded_survivor(raw)
