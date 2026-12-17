"""Vetores independentes do banco, inclusive os exemplos da MATH_SPEC."""

import ast
from decimal import Decimal as D, localcontext
from pathlib import Path

import pytest

from ibovespa_eod.engine.corporate_actions import Event
from ibovespa_eod.engine.divisor import Ratio, rounded
from ibovespa_eod.engine.eod import calculate_eod
from ibovespa_eod.engine.methodology import Methodology

RULES = Methodology("ibov-total-v1", "net", "pre", "post")


def test_engine_boundaries():
    folder = Path(__file__).parents[2] / "src/ibovespa_eod/engine"
    allowed = {"collections", "dataclasses", "datetime", "decimal", "enum", "math"}
    for file in folder.glob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                assert all(name.name.split(".")[0] in allowed for name in node.names)
            if isinstance(node, ast.ImportFrom):
                assert node.level == 1 or (not node.level and node.module.split(".")[0] in allowed)
            if isinstance(node, ast.Name):
                assert node.id not in {"float", "open", "__import__"}
            if isinstance(node, ast.Constant):
                assert not isinstance(node.value, float)


def anchor():
    return calculate_eod(None, {"A": D(60), "B": D(80)}, RULES,
                         portfolio={"A": D(100), "B": D(50)}, anchor=D(1000)).state


def test_spec_cash_split_and_rebalance():
    cash = [Event("d", "A", "dividend", D("1.15")), Event("j", "A", "jcp", D("0.85"))]
    events = [Event("s", "A", "split", ratio=D(2)), *cash]
    before = anchor()
    money = calculate_eod(before, {"A": D(58), "B": D(80)}, RULES, events=cash)
    split = calculate_eod(before, {"A": D(29), "B": D(80)}, RULES, events=events)
    assert money.state.divisor == split.state.divisor == Ratio(D(49), D(5))
    assert money.points == split.points == 1000
    assert split.state.quantities["A"] == 200
    traded = calculate_eod(before, {"A": D(30), "C": D(20)}, RULES,
                           events=events, portfolio={"C": D(39), "A": D(180)},
                           entrants={"C": D(20)})
    assert traded.state.divisor == Ratio(D(6), D(1))
    assert traded.points == 1030 and traded.daily_return == D("0.03")
    assert traded.references == {"A": D(29), "C": D(20)}


def test_pure_split_and_reverse_split_preserve_exact_pair():
    state = calculate_eod(None, {"A": D(10), "B": D(80)}, RULES,
                          portfolio={"A": D(1), "B": D(50)}, anchor=D("967.45")).state
    with localcontext() as ctx:
        ctx.prec = 4
        result = calculate_eod(
            state, {"A": D("3.34"), "B": D(800)}, RULES, events=[
                Event("s", "A", "split", ratio=D(3)),
                Event("g", "B", "reverse_split", ratio=D("0.1")),
            ],
        )
    assert result.base == Ratio(D(4010), D(1))
    assert result.references["A"] == D("3." + "3" * 49)
    assert result.state.quantities == {"A": D(3), "B": D(5)}
    assert result.state.divisor is state.divisor
    assert result.daily_return == D("0.000004987531")
    assert result.points == D("967.45")


def test_round_once_and_resume_large_coefficients():
    assert rounded(D("1000.005"), D(1), 2, half_up=True) == D("1000.01")
    assert rounded(D("-0.0000000000005"), D(1), 12) == 0
    assert rounded(D("-0.0000000000015"), D(1), 12) == D("-0.000000000002")
    # Arredondar antes a 50 dígitos deslocaria este valor para o meio centavo.
    price = D("1000.004" + "9" * 180)
    s = calculate_eod(None, {"A": D(1)}, RULES, portfolio={"A": D(1)}, anchor=price)
    assert s.points == 1000
    t = calculate_eod(s.state, {"A": D(1)}, RULES)
    assert t.points == s.points and t.daily_return == 0
    assert t.state.divisor == s.state.divisor


def test_units_can_be_converted_once():
    rules = Methodology("ibov-total-v1", "net", "post", "pre")
    result = calculate_eod(anchor(), {"A": D(29)}, rules, portfolio={"A": D(100)},
                           events=[Event("s", "A", "split", ratio=D(2)),
                                   Event("j", "A", "jcp", D(1))])
    assert result.state.quantities == {"A": D(200)}
    assert result.references == {"A": D(29)}
    assert result.daily_return == 0


@pytest.mark.parametrize("event", [
    Event("s", "A", "split", ratio=D(0)),
    Event("d", "A", "dividend", D(60)),
    Event("d", "A", "dividend", D("NaN")),
    Event("u", "A", "unknown"),
])
def test_reject_invalid_events(event):
    with pytest.raises(ValueError):
        calculate_eod(anchor(), {"A": D(60), "B": D(80)}, RULES, events=[event])


def test_ambiguous_jcp_or_entrant_without_reference_blocks_calculation():
    with pytest.raises(ValueError, match="JCP"):
        Methodology("ibov-total-v1", "gross", "pre", "post")
    with pytest.raises(ValueError, match="Referência"):
        calculate_eod(anchor(), {"C": D(21)}, RULES, portfolio={"C": D(3)})
