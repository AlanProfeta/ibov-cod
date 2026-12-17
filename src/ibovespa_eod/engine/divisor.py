"""Pares decimais exatos para referências e redutores (MATH_SPEC, seção 6)."""

from dataclasses import dataclass
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from math import gcd


def positive(value: Decimal) -> Decimal:
    if not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
        raise ValueError(f"Decimal positivo necessário: {value!r}")
    return value


@dataclass(frozen=True)
class Ratio:
    n: Decimal
    d: Decimal

    @classmethod
    def of(cls, numerator: Decimal, denominator: Decimal) -> "Ratio":
        # Inteiros apenas para reduzir coeficientes sem perda de escala.
        a, b = positive(numerator).as_integer_ratio()
        c, e = positive(denominator).as_integer_ratio()
        n, d = a * e, b * c
        common = gcd(n, d)
        return cls(Decimal(n // common), Decimal(d // common))

    def decimal(self) -> Decimal:
        with localcontext(Context(prec=50, rounding=ROUND_HALF_EVEN)):
            return self.n / self.d

    def plus(self, other: "Ratio") -> "Ratio":
        return Ratio.of(self.n * other.d + other.n * self.d, self.d * other.d)

    def transition(self, previous_value: Decimal, base: "Ratio") -> "Ratio":
        if previous_value * base.d == base.n:
            return self
        result = Ratio.of(base.n * self.n, base.d * previous_value * self.d)
        if base.n * result.d * self.n != base.d * result.n * previous_value * self.d:
            raise ArithmeticError("Falha na continuidade do divisor")
        return result


def rounded(n: Decimal, d: Decimal, places: int, *, half_up: bool = False) -> Decimal:
    """Arredonda a razão diretamente pelo resto, inclusive nos empates negativos."""
    whole, remainder = divmod(n.copy_abs().scaleb(places), positive(d))
    if 2 * remainder > d or (2 * remainder == d and (half_up or whole % 2)):
        whole += 1
    return whole.copy_sign(n).scaleb(-places) if whole else Decimal(0)
