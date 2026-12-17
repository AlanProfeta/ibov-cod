"""Instantes explícitos em UTC e cortes civis no fuso da bolsa."""

from collections.abc import Callable
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo

Clock = Callable[[], datetime]
SAO_PAULO = ZoneInfo("America/Sao_Paulo")


def now_utc() -> datetime:
    return datetime.now(UTC)


def utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError("Informe o fuso do timestamp (Z ou ±HH:MM)")
    return value.astimezone(UTC)


def timestamp(value: datetime) -> str:
    # Largura constante para comparação lexicográfica no SQLite.
    return utc(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def parse_as_of(value: str) -> datetime:
    if len(value) == 10:
        day = date.fromisoformat(value)
        return datetime.combine(day, time.max, SAO_PAULO).astimezone(UTC)
    return utc(datetime.fromisoformat(value))
