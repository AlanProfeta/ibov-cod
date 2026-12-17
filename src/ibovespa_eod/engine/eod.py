"""Cálculo de uma âncora ou uma transição de fechamento, sem efeitos externos."""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Context, Decimal, Inexact, localcontext

from .corporate_actions import Event, adjustment
from .divisor import Ratio, positive, rounded
from .methodology import Methodology


@dataclass(frozen=True)
class State:
    value: Decimal
    divisor: Ratio
    quantities: Mapping[str, Decimal]
    closes: Mapping[str, Decimal]


@dataclass(frozen=True)
class Result:
    state: State
    references: Mapping[str, Decimal]
    base: Ratio
    points: Decimal
    daily_return: Decimal | None


def calculate_eod(
    previous: State | None,
    closes: Mapping[str, Decimal],
    rules: Methodology,
    *,
    events: Sequence[Event] = (),
    portfolio: Mapping[str, Decimal] | None = None,
    entrants: Mapping[str, Decimal] | None = None,
    anchor: Decimal | None = None,
    official_divisor: Decimal | None = None,
) -> Result:
    """Uma carteira informada substitui as posições. Entrantes usam preços de s."""
    if previous is None:
        if not portfolio or anchor is None:
            raise ValueError("Âncora exige carteira e nível oficial")
    elif anchor is not None or official_divisor is not None:
        raise ValueError("Reancoragem indevida")

    # Um divisor encadeado pode ter milhares de algarismos. Aumentar a precisão
    # somente se uma operação que deveria ser exata descartaria dígitos.
    precision = 100
    while True:
        with localcontext(Context(prec=precision)) as ctx:
            ctx.traps[Inexact] = True
            try:
                return _transition(previous, closes, rules, events, portfolio,
                                   entrants or {}, anchor, official_divisor)
            except Inexact:
                precision *= 2


def _transition(
    previous: State | None, closes: Mapping[str, Decimal], rules: Methodology,
    events: Sequence[Event], portfolio: Mapping[str, Decimal] | None,
    entrants: Mapping[str, Decimal], anchor: Decimal | None, official_divisor: Decimal | None,
) -> Result:
    old = previous.quantities if previous else {}
    target = old if portfolio is None else portfolio
    if not target:
        raise ValueError("Carteira vazia")
    grouped = defaultdict(list)
    for event in events:
        if event.instrument_id in target:
            grouped[event.instrument_id].append(event)
        elif event.instrument_id in old and event.kind not in (
            "delisting", "split", "reverse_split", "dividend", "jcp"
        ):
            raise ValueError(f"Saída sem regra: {event.kind}")

    value = Decimal(0)
    quantities, references, prices = {}, {}, {}
    base = None
    for asset in sorted(target):
        if asset not in closes:
            raise ValueError(f"Fechamento ausente: {asset}")
        price = positive(closes[asset])
        cash, factor = adjustment(grouped[asset], rules)
        quantity = positive(target[asset])
        if portfolio is None or rules.quantities == "pre":
            quantity *= factor
        quantities[asset], prices[asset] = quantity, price
        value += quantity * price
        if previous is None:
            references[asset] = price
            continue

        source = previous.closes if asset in old else entrants
        if asset not in source:
            raise ValueError(f"Referência anterior ausente: {asset}")
        ex = positive(positive(source[asset]) - cash)
        references[asset] = Ratio.of(ex, factor).decimal()
        contribution = Ratio.of(quantity * ex, factor)
        base = contribution if base is None else base.plus(contribution)

    if previous is None:
        positive(anchor)
        divisor = (Ratio.of(value, anchor) if official_divisor is None
                   else Ratio.of(official_divisor, Decimal(1)))
        if rounded(value * divisor.d, divisor.n, 2, half_up=True) != rounded(
            anchor, Decimal(1), 2, half_up=True
        ):
            raise ValueError("Divisor oficial incompatível com a âncora")
        base = Ratio.of(value, Decimal(1))
        daily_return = None
    else:
        if base is None:
            raise ValueError("Carteira sem referência")
        divisor = previous.divisor.transition(previous.value, base)
        daily_return = rounded(value * base.d - base.n, base.n, 12)
    points = positive(rounded(value * divisor.d, divisor.n, 2, half_up=True))
    state = State(value, divisor, quantities, prices)
    return Result(state, references, base, points, daily_return)
