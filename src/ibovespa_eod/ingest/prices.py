"""COTAHIST de 245 bytes. As posições no leiaute da B3 começam em 1."""

import hashlib
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, localcontext
from pathlib import Path
from sqlite3 import Connection
from typing import BinaryIO
from zipfile import ZipFile

from ..storage.sqlite import pit_rows
from . import Artifact, canonical


@dataclass(frozen=True)
class Quote:
    trade_date: date
    ticker: str
    isin: str
    raw_close: Decimal
    quotation_factor: int
    unit_close: Decimal


def _records(stream: BinaryIO) -> Iterator[Quote]:
    trailer = False
    for n, line in enumerate(stream, 1):
        record = line.rstrip(b"\r\n")
        if len(record) != 245 or trailer:
            raise ValueError(f"COTAHIST inválido na linha {n}")
        if n == 1:
            if not record.startswith(b"00COTAHIST"):
                raise ValueError("Header COTAHIST inválido")
            continue
        if record[:2] == b"99":
            if not record[31:42].isdigit() or int(record[31:42]) != n:
                raise ValueError("Contagem incorreta no trailer COTAHIST")
            trailer = True
            continue
        if record[:2] != b"01":
            raise ValueError(f"Tipo de registro inválido na linha {n}")
        if record[10:12] != b"02" or record[24:27] != b"010":
            continue
        cents, factor = record[108:121], record[210:217]
        if not cents.isdigit() or not factor.isdigit() or not int(factor):
            raise ValueError(f"PREULT ou FATCOT inválido na linha {n}")
        ticker = record[12:24].decode("ascii").strip()
        isin = record[230:242].decode("ascii").strip()
        if not ticker or not isin:
            raise ValueError(f"Identificador ausente na linha {n}")
        with localcontext() as ctx:
            ctx.prec = 28
            raw = Decimal(int(cents)).scaleb(-2)
            unit = raw / Decimal(int(factor))
        yield Quote(date.fromisoformat(record[2:10].decode("ascii")), ticker,
                    isin, raw, int(factor), unit)
    if not trailer:
        raise ValueError("Trailer COTAHIST ausente")


def parse_cotahist(path: Path) -> Iterator[Quote]:
    """Lê sequencialmente TXT ou os TXT de um ZIP, sem extrair para disco."""
    if path.suffix.lower() == ".zip":
        with ZipFile(path) as archive:
            members = [m for m in archive.infolist() if m.filename.lower().endswith(".txt")]
            if not members:
                raise ValueError("ZIP sem TXT COTAHIST")
            for member in members:
                with archive.open(member) as stream:
                    yield from _records(stream)
    else:
        with path.open("rb") as stream:
            yield from _records(stream)


def load(db: Connection, item: Artifact) -> bool:
    # Uma partição inteira compartilha o instante de publicação da fonte.
    if item.published_at:
        aliases = pit_rows(db, "instrument_alias_version", datetime.fromisoformat(item.published_at))
    else:
        aliases = db.execute("SELECT * FROM instrument_alias_version")
    identities = defaultdict(list)
    for alias in aliases:
        if alias["market"] == "010":
            identities[alias["ticker"], alias["isin"]].append(alias)
    sessions = {r[0] for r in db.execute(
        "SELECT trade_date FROM session WHERE is_trading_day=1 AND trade_date BETWEEN ? AND ?",
        (item.start, item.end),
    )}
    seen_days = set()
    for quote in parse_cotahist(item.path):
        day = item.day(quote.trade_date.isoformat())
        if day not in sessions:
            raise ValueError(f"Data sem pregão: {day}")
        ids = {
            a["instrument_id"] for a in identities[quote.ticker, quote.isin]
            if a["valid_from"] <= day and (a["valid_to"] is None or day <= a["valid_to"])
        }
        if len(ids) != 1:
            raise ValueError(f"Identidade ausente ou ambígua: {quote.ticker} {quote.isin} {day}")
        raw, unit = canonical(quote.raw_close), canonical(quote.unit_close)
        factor = quote.quotation_factor
        content = f"{quote.ticker}|{quote.isin}|{day}|{raw}|{factor}|{item.published_at}"
        revision = hashlib.sha256(content.encode("ascii")).hexdigest()
        db.execute(
            """INSERT INTO price_eod_version
               (instrument_id,trade_date,source,revision_id,raw_close,quotation_factor,
                unit_close,status,published_at,file_sha256)
               VALUES (?,?,?,?,?,?,?,'traded',?,?)
               ON CONFLICT(instrument_id,trade_date,source,revision_id) DO NOTHING""",
            (ids.pop(), day, item.source, revision, raw, factor, unit, item.published_at, item.sha256),
        )
        seen_days.add(day)
    return item.published_at is not None and bool(seen_days) and seen_days == sessions
