"""First refusals from synthetic forms with deliberately competing obstacles (#375)."""

import pytest

import pdfacts as p
from synthetic.builder import build
from test_flatten_blank import paper
from test_flatten_destination import opening
from test_flatten_explicit_off import buttons
from test_flatten_forms import _flat, _objects
from test_flatten_tagged import tagged


def refusal(o):
    data = build(o, 1)
    with pytest.raises(p.FlattenFailedError) as error:
        _flat(data)
    detail = error.value.detail
    assert "private" not in str(error.value)
    return detail


def test_known_off_state_locates_original_annotation_and_precedes_other_checks():
    o = paper()
    o[6] = (
        o[6]
        .replace(b"/V /Done /AS /Done", b"/V /Off /AS /Off")
        .replace(b"/Off 8 0 R", b"")
        .replace(b"/Done", b"/private")
    )
    o[1] = o[1].replace(b"/Pages", b"/AA << >> /Pages")
    assert refusal(o) == (
        "no verified normal appearance at input page 0, annotation 2"
        " (checkbox /AS /Off has no matching normal state)"
    )


@pytest.mark.parametrize(
    "selection,normal",
    [
        (b"/AS /Off", b""),
        (b"/AS /Off", b"/AP << /N 4 >>"),
        (b"/AS /Off", b"/AP << /N << /Off 1 >> >>"),
        (b"/AS (Off)", b"/AP << /N << /private 7 0 R >> >>"),
        (b"/AS /private", b"/AP << /N << /Off 8 0 R >> >>"),
        (b"", b"/AP << /N << /private 7 0 R >> >>"),
    ],
)
def test_unproven_reason_stays_generic(selection, normal):
    o = paper()
    o[6] = o[6].split(b"/V /Done")[0] + b"/V /Off " + selection + b" " + normal + b" >>"
    assert refusal(o) == "no verified normal appearance at input page 0, annotation 2"


def test_second_page_text_is_not_a_checkbox():
    o = _objects()
    o[10] = o[10].replace(b"/T (", b"/V (private) /T (")
    o[12] = o[12].replace(b"/AP", b"/Other")
    assert refusal(o) == "no verified normal appearance at input page 1, annotation 0"


def test_unreadable_selected_artwork_has_a_position_without_a_state_guess():
    o = paper()
    o[7] = o[7].replace(b"/Subtype", b"/Filter /Bogus /Subtype")
    assert refusal(o) == "unverifiable selected normal appearance at input page 0, annotation 2"


@pytest.mark.parametrize(
    "entry,reason",
    [
        (b"/AA << >>", "/AA entry"),
        (b"/AA << >> /JS (private)", "/AA entry"),
        (b"/JS (private)", "/JS script indicator"),
        (b"/JavaScript << /Names [(private)] >>", "/JavaScript script indicator"),
        (b"/S /JavaScript", "/S script indicator"),
    ],
)
def test_opening_view_observes_keys_without_claiming_execution(entry, reason):
    o = opening()
    o[13] = o[13].replace(b"/Rect", entry + b" /Rect")
    assert refusal(o) == f"additional action or script with opening view ({reason})"


@pytest.mark.parametrize(
    "idx,extra,detail",
    [
        (1, b"/AA << >>", "unsupported document actions (catalog /AA entry)"),
        (
            1,
            b"/Names << /JavaScript << >> >>",
            "unsupported document actions (script indicator in /Names)",
        ),
        (
            1,
            b"/AA << >> /Names << /JavaScript << >> >>",
            "unsupported document actions (catalog /AA entry)",
        ),
        (10, b"/AA << /K (private) >>", "unsupported form field or action (field /AA entry)"),
        (4, b"/AA << >>", "unsupported page actions (/AA entry at input page 1)"),
        (
            11,
            b"/AA << >>",
            "unsupported widget action, rotation or visibility"
            " (/AA entry at input page 0, annotation 1)",
        ),
        (
            12,
            b"/A << /S /URI /URI (https://private.invalid) >>",
            "unsupported widget action, rotation or visibility"
            " (/A entry at input page 1, annotation 0)",
        ),
    ],
)
def test_action_location_without_opening_view(idx, extra, detail):
    o = _objects()
    o[idx] = o[idx][:-2] + extra + b" >>"
    assert refusal(o) == detail


def test_repeated_button_declarations_still_check_for_action_entries():
    o = buttons()
    o[12] = o[12].replace(b"/Ff 0", b"/Ff 0 /AA << /K (private) >>")
    assert refusal(o) == "inconsistent field widget ownership (widget /AA entry)"


def test_unsupported_opening_action_and_destination_are_distinct():
    o = opening()
    o[55] = b"<< /S /private /URI (https://private.invalid) >>"
    assert refusal(o) == "unverified local opening destination (unsupported /OpenAction dictionary)"
    assert (
        refusal(opening(b"[4 0 R /private]"))
        == "unverified local opening destination (unsupported destination array)"
    )


def test_singular_selection_has_a_location():
    o = _objects()
    o[15] = o[15].replace(b"[0 1 -1 0 30 -10]", b"[0 0 0 0 0 0]")
    assert refusal(o) == "singular or unusable appearance matrix at input page 0, annotation 1"


@pytest.mark.parametrize(
    "idx,old,new,detail",
    [
        (11, b"/StructParent 8", b"", "unlinked tagged widget at page 0, annotation 1"),
        (12, b"/StructParent 7", b"", "unlinked tagged widget at page 1, annotation 0"),
        (
            30,
            b"9 26 0 R",
            b"9 26 0 R 10 24 0 R 11 25 0 R",
            "unclaimed structure parent entry at parent key 10",
        ),
        (
            31,
            b"null 22",
            b"22 0 R 22",
            "missing structure child or object reference"
            " (missing logical child at page 0, MCID 0, parent key 2)",
        ),
        (
            21,
            b"23 0 R",
            b"",
            "missing structure child or object reference"
            " (missing logical child at page 1, MCID 1, parent key 4)",
        ),
        (
            21,
            b"24 0 R",
            b"",
            "missing structure child or object reference"
            " (unmatched annotation /OBJR at page 1, annotation 0, parent key 7)",
        ),
        (
            21,
            b"26 0 R",
            b"",
            "missing structure child or object reference"
            " (unmatched annotation /OBJR at page 0, annotation 0, parent key 9)",
        ),
    ],
)
def test_tag_positions_come_from_physical_slots(idx, old, new, detail):
    o = tagged()
    o[21] = o[21].replace(b"/K", b"/Alt (private) /K")
    assert old in o[idx]
    o[idx] = o[idx].replace(old, new)
    assert refusal(o) == detail


def test_first_unmatched_page_slot_precedes_other_leftovers():
    o = tagged()
    o[21] = o[21].replace(b"25 0 R", b"")
    o[31] = b"[22 0 R 22 0 R 22 0 R]"
    o[32] = b"[23 0 R 23 0 R null]"
    for _ in range(2):
        assert refusal(o) == (
            "missing structure child or object reference"
            " (missing logical child at page 0, MCID 0, parent key 2)"
        )
    o[11] = o[11].replace(b"/StructParent 8", b"")
    assert refusal(o) == "unlinked tagged widget at page 0, annotation 1"


def test_misdirected_reference_does_not_guess_an_unmatched_slot():
    o = tagged()
    o[24] = o[24].replace(b"/Obj 12", b"/Obj 11")
    assert refusal(o) == "dangling, repeated or misdirected object reference"
