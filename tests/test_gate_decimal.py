"""Synthetic placements checked under deliberately unusual caller arithmetic (#572)."""

from dataclasses import replace
from decimal import ROUND_FLOOR, Inexact, getcontext, localcontext

import pytest

import pdfacts as p
from synthetic.builder import build
from test_flatten_compatible import missing
from test_flatten_forms import _objects
from test_flatten_static import form
from test_flatten_static_blank import snapshot
from test_gate_static_acceptance import gate


@pytest.mark.parametrize("mode", [None, "strict", "compatible", "static"])
@pytest.mark.parametrize("trapped", [False, True])
def test_one_unit_cannot_disappear_in_the_callers_rounding(mode, trapped):
    data = build(_objects(), 1)
    operation = p.FlattenForms() if mode is None else p.FlattenForms(mode=mode)
    answer = p.EditSession(data).add(operation).apply()
    old, new = b"4 0 0 3 20 10 cm", b"4 0 0 3 21 10 cm"
    assert answer.data.count(old) == 1
    shifted = replace(answer, data=answer.data.replace(old, new))
    with localcontext(prec=1, rounding=ROUND_FLOOR) as caller:
        caller.traps[Inexact] = trapped
        caller.clear_flags()
        before = repr(caller)
        gate.verify_placements(data, answer)
        with pytest.raises(gate.VerificationError, match="wrong bounds"):
            gate.verify_placements(data, shifted)
        assert getcontext() is caller and repr(caller) == before


def test_fractional_hairline_operands_survive_tight_exponent_limits():
    objects = missing()
    objects[6] = objects[6].replace(b"80 10 100 30", b"80.125 10.25 100.125 30.25")
    data = build(objects, 1)
    answer = snapshot(data)
    old, new = b"80.125 10.25 20 20 re", b"80.126 10.25 20 20 re"
    assert answer.data.count(old) == 1
    shifted = replace(answer, data=answer.data.replace(old, new))
    with localcontext(prec=2, Emax=0, Emin=0) as caller:
        caller.traps[Inexact] = True
        caller.clear_flags()
        gate.verify_placements(data, answer)
        with pytest.raises(gate.VerificationError, match="incorrect hairline"):
            gate.verify_placements(data, shifted)
        assert getcontext() is caller and not any(caller.flags.values())


@pytest.mark.parametrize("digit,within", [(4, False), (5, True), (7, True), (8, False)])
def test_saved_translation_still_allows_exactly_one_millionth(digit, within):
    objects = form(actions=False)
    objects[5] = objects[5].replace(b"10 10 30 30", b"10.123456 10 30.123456 30")
    data = build(objects, 1)
    answer = snapshot(data)
    original = b"10.123456 10 cm"
    assert answer.data.count(original) == 1
    shifted = replace(answer, data=answer.data.replace(original, b"10.12345%d 10 cm" % digit))
    with localcontext(prec=3):
        if within:
            gate.verify_placements(data, shifted)
        else:
            with pytest.raises(gate.VerificationError, match="wrong bounds"):
                gate.verify_placements(data, shifted)


def test_excess_precision_cannot_round_a_displacement_down_to_the_limit():
    objects = _objects()
    answer = snapshot(build(objects, 1))
    # One millionth plus a nonzero digit beyond the arithmetic budget.
    left = b"20.000001" + b"0" * 130 + b"1"
    objects[11] = objects[11].replace(b"[20 10", b"[" + left + b" 10")
    with pytest.raises(gate.VerificationError, match="inexact geometry"):
        gate.verify_placements(build(objects, 1), answer)
