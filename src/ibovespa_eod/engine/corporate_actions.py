"""Direitos monetários e mudanças de unidade na fronteira entre pregões."""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from .methodology import Methodology


@dataclass(frozen=True)
class Event:
    event_id: str
    instrument_id: str
    kind: str
    amount: Decimal | None = None
    ratio: Decimal | None = None


def adjustment(events: Iterable[Event], rules: Methodology) -> tuple[Decimal, Decimal]:
    """Retorna dinheiro por ação antiga e novas unidades por unidade antiga."""
    cash, factor = Decimal(0), Decimal(1)
    seen = set()
    for event in sorted(events, key=lambda e: e.event_id):
        if event.event_id in seen:
            raise ValueError(f"Evento duplicado: {event.event_id}")
        seen.add(event.event_id)
        if event.kind in ("dividend", "jcp"):
            if event.amount is None or not event.amount.is_finite() or event.amount < 0:
                raise ValueError(f"Provento inválido: {event.event_id}")
            cash += event.amount
        elif event.kind in ("split", "reverse_split"):
            if event.ratio is None or not event.ratio.is_finite() or event.ratio <= 0:
                raise ValueError(f"Razão inválida: {event.event_id}")
            factor *= event.ratio
        else:
            raise ValueError(f"Evento sem regra: {event.kind}")
    if rules.cash_unit == "post":
        cash *= factor
    return cash, factor
