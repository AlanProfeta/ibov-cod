"""Regras temporais e convenções de unidade da metodologia IBOV."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class View(StrEnum):
    PIT = "pit"
    REVISED = "revised"

    def cutoff(self, as_of: datetime, day_end: datetime) -> datetime:
        return min(as_of, day_end) if self is View.PIT else as_of


@dataclass(frozen=True)
class Methodology:
    """Contrato do conjunto de dados, declarado pela versão vigente."""

    model: str
    jcp: str
    cash_unit: str
    quantities: str

    def __post_init__(self) -> None:
        if self.model != "ibov-total-v1" or self.jcp != "net":
            raise ValueError("Metodologia incompatível ou JCP sem base líquida")
        if self.cash_unit not in ("pre", "post") or self.quantities not in ("pre", "post"):
            raise ValueError("Base das unidades desconhecida")


NUMERIC_POLICY = "decimal50-even/points2-half-up/return12-even/v1"
