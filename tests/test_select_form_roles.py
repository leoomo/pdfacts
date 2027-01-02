"""Synthetic selection graphs. Paths below follow the slots built by this file."""

from itertools import combinations

import pytest

import pdfacts as p
from pdfacts.backends.qpdf import QpdfDocument
from synthetic.builder import stream
from test_select_forms import form, paired_buttons, split, widget
from test_select_pages import document, edit

ROOT = "trailer/Root"
FORM = ROOT + "/AcroForm"
ANNOTS = ROOT + "/Pages/Kids[0]/Annots"
CARRIER = ANNOTS + "[0]"


def conflict(data, first, second):
    with pytest.raises(p.PageEditFailedError) as caught:
        edit(data, 0)
    # Either discovery order is valid. Both exact paths are required.
    assert caught.value.detail in {
        f"qpdf failed: conflicting uses at {first} and {second}",
        f"qpdf failed: conflicting uses at {second} and {first}",
    }


@pytest.mark.parametrize("subtype", [b"/Widget", b"(Widget)", b"/Other"])
@pytest.mark.parametrize("substitute", [False, True])
def test_nonterminal_is_never_an_annotation(monkeypatch, subtype, substitute):
    objects = {
        12: b"<< /FT /Tx /T (stay) /Kids [13 0 R] /Rect [20 20 40 40] /Subtype " + subtype + b" >>",
        13: widget(0, b"/Parent 12 0 R /T (c)", 70),
    }
    if substitute:
        data = split()
        changed = document(
            1,
            inherited=(),
            catalog=b"/AcroForm << /Fields [12 0 R] >>",
            annotations={0: b"/Annots [12 0 R 13 0 R]"},
            extra=objects,
        )
        monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: changed)
    else:
        data = form(
            b"9 0 R 12 0 R",
            {1: b"9 0 R", 0: b"12 0 R 13 0 R"},
            {9: widget(1, b"/FT /Tx /T (gone)"), **objects},
        )
    conflict(data, ANNOTS + "[0]", FORM + ("/Fields[0]" if substitute else "/Fields[1]"))


@pytest.mark.parametrize("indirect", [False, True])
def test_merged_widget_cannot_have_a_second_page_even_via_shared_array(indirect):
    annots = b"/Annots 14 0 R" if indirect else b"/Annots [12 0 R]"
    data = document(
        catalog=b"/AcroForm << /Fields [9 0 R 12 0 R] >>",
        annotations={0: annots, 1: b"/Annots [9 0 R]", 2: annots},
        extra={
            9: widget(1, b"/FT /Tx /T (gone)"),
            12: b"<< /FT /Tx /T (stay) /Subtype /Widget /Rect [20 20 40 40] >>",
            14: b"[12 0 R]",
        },
    )
    with pytest.raises(p.PageEditFailedError) as caught:
        edit(data, 0, 2)
    assert caught.value.detail == (
        "qpdf failed: conflicting uses at " + CARRIER + " and " + ROOT + "/Pages/Kids[2]/Annots[0]"
    )


@pytest.mark.parametrize("indirect", [False, True])
@pytest.mark.parametrize("declared", [b"", b"/Type /Action"])
def test_action_is_not_a_calculation_field(indirect, declared):
    data = split(
        kept=b"/A 12 0 R",
        acro=b"/CO 13 0 R" if indirect else b"/CO [12 0 R]",
        extra={12: b"<< " + declared + b" /S /Named /N /Print >>", 13: b"[12 0 R]"},
    )
    conflict(data, CARRIER + "/A", FORM + "/CO[0]")


@pytest.mark.parametrize("array", [False, True])
@pytest.mark.parametrize("whole", [False, True])
def test_action_is_not_a_hide_target(array, whole):
    target = b"[12 0 R]" if array else b"12 0 R"
    extra = {12: b"<< /S /Named /N /Print >>", 13: b"<< /S /Hide /T " + target + b" >>"}
    attrs = b"/A 12 0 R /AA << /U 13 0 R >>"
    if whole:
        data = form(
            b"9 0 R 11 0 R",
            {1: b"9 0 R", 0: b"11 0 R"},
            {
                9: widget(1, b"/FT /Tx /T (gone)"),
                11: widget(0, b"/FT /Tx /T (stay) " + attrs),
                **extra,
            },
        )
    else:
        data = split(kept=attrs, extra=extra)
    conflict(data, CARRIER + "/A", CARRIER + "/AA/U/T" + ("[0]" if array else ""))


@pytest.mark.parametrize("slot", ["hide", "calculation"])
@pytest.mark.parametrize("substitute", [False, True])
def test_unlisted_operand_cannot_supply_its_own_role(monkeypatch, slot, substitute):
    hide = slot == "hide"
    data = split(
        kept=b"/A << /S /Hide /T 21 0 R >>" if hide else b"",
        acro=b"" if hide else b"/CO [21 0 R]",
        extra={21: b"<< /FT /Tx /T (stay) /Subtype /Text /Rect [10 10 30 30] >>"},
    )
    if substitute:
        saved = document(
            1,
            inherited=(),
            catalog=b"/AcroForm << /Fields [9 0 R] " + (b"" if hide else b"/CO [21 0 R]") + b" >>",
            annotations={0: b"/Annots [11 0 R]"},
            extra={
                9: b"<< /FT /Tx /T (shared) /Kids [11 0 R] >>",
                11: widget(
                    0, b"/Parent 9 0 R " + (b"/A << /S /Hide /T 21 0 R >>" if hide else b"")
                ),
                21: b"<< /FT /Tx /T (stay) /Subtype /Text /Rect [10 10 30 30] >>",
            },
        )
        monkeypatch.setattr(QpdfDocument, "write_selection", lambda *args: saved)
        data = split()
    with pytest.raises(p.PageEditFailedError) as caught:
        edit(data, 0)
    assert caught.value.detail == (
        f"qpdf failed: {CARRIER}/A/T is not a retained annotation"
        if hide
        else f"qpdf failed: {FORM}/CO[0] is not a listed field"
    )


@pytest.mark.parametrize("name", [b"T", b"AA", b"AP", b"DR", b"Resources", b"Kids", b"Type", b"S"])
@pytest.mark.parametrize("kind", ["state", "font", "legacy", "tree"])
def test_map_keys_are_names(kind, name):
    if kind == "state":
        data = paired_buttons(first=b"Off", second=name, other=name, value=b"/V /" + name)
    elif kind == "font":
        data = split(acro=b"/DR << /Font << /" + name + b" 8 0 R >> >>")
    elif kind == "legacy":
        data = split(catalog=b"/Dests << /" + name + b" [3 0 R /Fit] >>")
    else:
        data = split(catalog=b"/Names << /Dests << /Names [(" + name + b") [3 0 R /Fit]] >> >>")
    assert edit(data, 0).carried.reduced_fields == ((("r" if kind == "state" else "shared"), 1),)


# One independently chosen incoming slot per role. The shared object is
# always 21. The only other widget on page 0 is the carrier at slot 0.
SLOTS = {
    "field": FORM + "/Fields[1]",
    "widget": ANNOTS + "[1]",
    "annotation": ANNOTS + "[1]",
    "action": CARRIER + "/A",
    "calculation": FORM + "/CO[0]",
    "hide": CARRIER + "/AA/U/T",
    "appearance": CARRIER + "/AP",
    "resource": FORM + "/DR/Font/Probe",
    "map": FORM + "/DR/XObject",
}


def alias_document(left, right, claim=b""):
    roles = {left, right}
    fields = b"9 0 R" + (b" 21 0 R" if "field" in roles else b"")
    page = b"11 0 R" + b" 21 0 R" * len(roles & {"annotation", "widget"})
    uses = []
    if "action" in roles:
        uses.append(b"/A 21 0 R")
    if "hide" in roles:
        uses.append(b"/AA << /U << /S /Hide /T 21 0 R >> >>")
    if "appearance" in roles:
        uses.append(b"/AP 21 0 R")
    resources = []
    if "resource" in roles:
        resources.append(b"/Font << /Probe 21 0 R >>")
    if "map" in roles:
        resources.append(b"/XObject 21 0 R")
    acro = b"/DR << " + b" ".join(resources) + b" >>" if resources else b""
    if "calculation" in roles:
        acro += b" /CO [21 0 R]"
    attrs = [claim]
    if "field" in roles:
        attrs.append(b"/FT /Tx /T (retained)")
    if roles & {"widget", "annotation"}:
        attrs.append(b"/Rect [70 20 90 40]")
        if b"/Subtype" not in claim:
            attrs.append(b"/Subtype /Widget" if "widget" in roles else b"/Subtype /Text")
    if "action" in roles and b"/S " not in claim:
        attrs.append(b"/S /Named /N /Print")
    return form(
        fields,
        {0: page, 1: b"10 0 R"},
        {
            9: b"<< /FT /Tx /T (shared) /Kids [10 0 R 11 0 R] >>",
            10: widget(1, b"/Parent 9 0 R", 60),
            11: widget(0, b"/Parent 9 0 R " + b" ".join(uses)),
            21: b"<< " + b" ".join(attrs) + b" >>",
        },
        acro=acro,
    )


@pytest.mark.parametrize("left,right", list(combinations(SLOTS, 2)))
def test_every_role_pair(left, right):
    data = alias_document(left, right)
    if (left, right) in {
        ("field", "widget"),  # merged terminal
        ("field", "calculation"),  # field identity required
        ("widget", "hide"),
        ("annotation", "hide"),  # page identity required
    }:
        assert edit(data, 0).carried.reduced_fields == (("shared", 1),)
        return
    second = ANNOTS + "[2]" if (left, right) == ("widget", "annotation") else SLOTS[right]
    conflict(data, SLOTS[left], second)


CLAIMS = [
    b"/Type /Action",
    b"/Type (Action)",
    b"/Type /Annot",
    b"/Type (Annot)",
    b"/Subtype /Widget",
    b"/Subtype (Widget)",
    b"/Subtype /Odd",
    b"/S /Hide",
    b"/S (Hide)",
    b"/S /JavaScript",
    b"/S (JavaScript)",
]


@pytest.mark.parametrize("role", SLOTS)
@pytest.mark.parametrize("claim", CLAIMS)
def test_declarations_cannot_turn_an_alias_into_a_valid_use(role, claim):
    other = "field" if role == "action" else "action"
    conflict(alias_document(role, other, claim), SLOTS[role], SLOTS[other])


# Exercise the other paths to the same roles independently of the pairs above.
# 21 is the shared object, declared in a different way in each column.
OTHER_SLOTS = {
    "event": CARRIER + "/AA",
    "acroform": FORM,
    "resources": FORM + "/DR",
    "states": CARRIER + "/AP/N",
    "appearance-value": CARRIER + "/AP/N/Probe",
    "target": CARRIER + "/AA/U/Fields[0]",
    "kid": FORM + "/Fields[1]/Kids[0]",
    "opening": ROOT + "/OpenAction",
    "next": CARRIER + "/A/Next[0]",
}


@pytest.mark.parametrize("role", OTHER_SLOTS)
@pytest.mark.parametrize("claim", CLAIMS)
def test_declarations_in_other_slots(role, claim):
    fields = b"9 0 R"
    primary = CARRIER + "/A"
    catalog = b""
    use = b"/A 21 0 R"
    attrs = claim
    if role in ("opening", "next"):
        primary = FORM + "/Fields[1]"
        fields += b" 21 0 R"
        attrs += b" /FT /Tx /T (retained)"
        if role == "opening":
            catalog = b"/OpenAction 21 0 R"
            use = b""
        else:
            use = b"/A << /S /Named /N /Print /Next [21 0 R] >>"
    elif role == "kid":
        fields += b" 22 0 R"
        attrs += b" /FT /Tx /T (retained) /Parent 22 0 R"
    elif role == "acroform":
        attrs += b" /Fields [9 0 R]"
    elif role == "target":
        attrs += b" /FT /Tx /T (retained)"
        use += b" /AA << /U << /S /ResetForm /Fields [21 0 R] >> >>"
    elif role == "event":
        use += b" /AA 21 0 R"
    elif role == "states":
        use += b" /AP << /N 21 0 R >>"
    elif role == "appearance-value":
        use += b" /AP << /N << /Probe 21 0 R >> >>"
    if b"/S " not in claim:
        attrs += b" /S /Named /N /Print"
    dr = b" /DR 21 0 R" if role == "resources" else b""
    acro = b"21 0 R" if role == "acroform" else b"<< /Fields [" + fields + b"]" + dr + b" >>"
    data = document(
        catalog=b"/AcroForm " + acro + b" " + catalog,
        annotations={0: b"/Annots [11 0 R]", 1: b"/Annots [10 0 R]"},
        extra={
            9: b"<< /FT /Tx /T (shared) /Kids [10 0 R 11 0 R] >>",
            10: widget(1, b"/Parent 9 0 R", 60),
            11: widget(0, b"/Parent 9 0 R " + use),
            21: b"<< " + attrs + b" >>",
            22: b"<< /T (parent) /Kids [21 0 R] >>",
        },
    )
    if role == "opening" and claim.startswith(b"/S ("):
        # The navigation reader requires a name before planning an edit.
        with pytest.raises(p.PageEditFailedError) as caught:
            edit(data, 0)
        assert caught.value.detail == "/OpenAction: invalid action /S"
    else:
        conflict(data, primary, OTHER_SLOTS[role])


@pytest.mark.parametrize("subtype", [b"/Widget", b"(Widget)", b"(/Widget)"])
@pytest.mark.parametrize("kid", [False, True])
def test_only_a_name_can_prove_a_merged_terminal(subtype, kid):
    parent = b"/Parent 22 0 R" if kid else b""
    data = form(
        b"9 0 R 22 0 R" if kid else b"9 0 R 21 0 R",
        {0: b"21 0 R", 1: b"9 0 R"},
        {
            9: widget(1, b"/FT /Tx /T (gone)"),
            21: b"<< /FT /Tx /T (stay) /Rect [20 20 40 40] /Subtype "
            + subtype
            + b" "
            + parent
            + b" >>",
            22: b"<< /T (parent) /Kids [21 0 R] >>",
        },
    )
    if subtype == b"/Widget":
        assert edit(data, 0).carried.removed_fields == ("gone",)
    else:
        conflict(data, CARRIER, FORM + "/Fields[1]" + ("/Kids[0]" if kid else ""))


def test_a_third_role_cannot_hide_behind_a_proved_merged_widget():
    # Use a real terminal as both the second field and second annotation.
    data = form(
        b"9 0 R 21 0 R",
        {0: b"11 0 R 21 0 R", 1: b"10 0 R"},
        {
            9: b"<< /FT /Tx /T (shared) /Kids [10 0 R 11 0 R] >>",
            10: widget(1, b"/Parent 9 0 R", 60),
            11: widget(0, b"/Parent 9 0 R"),
            21: widget(0, b"/FT /Tx /T (retained) /S /Named /N /Print", 80),
        },
        catalog=b"/OpenAction 21 0 R",
    )
    conflict(data, FORM + "/Fields[1]", ROOT + "/OpenAction")


@pytest.mark.parametrize("key", [b"N", b"D", b"R"])
def test_a_state_name_in_any_appearance_is_data(key):
    data = split(kept=b"/AP << /" + key + b" << /T 21 0 R >> >>", extra={21: stream(b"")})
    assert edit(data, 0).carried.reduced_fields == (("shared", 1),)


@pytest.mark.parametrize("tree", [False, True])
def test_the_value_under_a_destination_name_still_has_a_role(tree):
    catalog = (
        b"/Names << /Dests << /Names [(AA) 21 0 R] >> >>" if tree else b"/Dests << /AA 21 0 R >>"
    )
    data = split(
        kept=b"/A 21 0 R",
        catalog=catalog,
        extra={21: b"<< /D [3 0 R /Fit] /S /Named /N /Print >>"},
    )
    conflict(data, CARRIER + "/A", ROOT + ("/Names/Dests/Names[1]" if tree else "/Dests/AA"))


def test_a_character_procedure_name_is_data():
    data = split(
        acro=b"/DR << /Font << /F 21 0 R >> >>",
        extra={
            21: b"<< /Type /Font /Subtype /Type3 /CharProcs << /T 22 0 R >> >>",
            22: stream(b"500 0 d0"),
        },
    )
    assert edit(data, 0).carried.reduced_fields == (("shared", 1),)
