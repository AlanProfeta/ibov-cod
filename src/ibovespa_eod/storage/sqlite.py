"""SQLite local. O corte PIT é aplicado antes da seleção da última revisão."""

import sqlite3
from datetime import datetime
from pathlib import Path

from ..clock import timestamp


def connect(path: Path | str = ":memory:") -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def migrate(db: sqlite3.Connection) -> None:
    if db.in_transaction:
        raise RuntimeError("Migre o banco antes de iniciar a carga")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version > 1:
        raise ValueError(f"Versão de schema incompatível: {version}")
    if version == 0:
        script = Path(__file__).with_name("migrations") / "001_init.sql"
        with db:
            db.executescript(script.read_text(encoding="utf-8"))
    db.execute("CREATE INDEX IF NOT EXISTS price_by_day ON price_eod_version(trade_date, published_at)")
    db.execute("CREATE INDEX IF NOT EXISTS price_updates ON price_eod_version(published_at, trade_date)")
    db.execute("CREATE INDEX IF NOT EXISTS event_by_day ON corporate_event_version(effective_date)")


# Apenas identificadores internos entram no SQL. Eventos retificados podem
# mudar de data, portanto a partição inclui apenas sua identidade estável.
_PIT_KEYS = {
    "instrument_alias_version": "instrument_id, valid_from",
    "price_eod_version": "instrument_id, trade_date, source",
    "corporate_event_version": "event_id",
    "portfolio_version": "index_id, effective_from",
    "methodology_version": "index_id, effective_from",
    "index_reference_eod": "index_id, trade_date",
}


def pit_rows(db: sqlite3.Connection, table: str, as_of: datetime) -> sqlite3.Cursor:
    """Versões conhecidas até o instante (inclusive), sem inferir publicação ausente."""
    cutoff = timestamp(as_of)
    if table in ("session", "instrument", "source_artifact"):
        return db.execute(f"SELECT * FROM {table} WHERE published_at <= ?", (cutoff,))
    versions = "portfolio_version" if table == "portfolio_member" else table
    if versions not in _PIT_KEYS:
        raise ValueError(f"Tabela PIT inválida: {table}")
    join = ""
    if table == "portfolio_member":
        join = "JOIN portfolio_version USING (index_id, effective_from, revision_id)"
    return db.execute(
        f"""WITH ranked AS (
            SELECT rowid AS id, row_number() OVER (
                PARTITION BY {_PIT_KEYS[versions]}
                ORDER BY published_at DESC, revision_id DESC
            ) AS priority
            FROM {versions} WHERE published_at <= ?
        )
        SELECT {table}.* FROM {table} {join}
        JOIN ranked ON {versions}.rowid = ranked.id WHERE priority = 1""",
        (cutoff,),
    )
