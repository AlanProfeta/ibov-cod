"""Ingestão e reconstrução local do IBOV."""

from collections.abc import Sequence
from contextlib import closing
import sqlite3
import sys
from zipfile import BadZipFile

from .clock import SAO_PAULO, timestamp
from .config import Config, parse_args
from .ingest import ingest_offline
from .pipeline import run
from .storage.sqlite import connect, migrate, pit_rows


def main(argv: Sequence[str] | None = None) -> int:
    config = parse_args(argv)
    try:
        return _execute(config)
    except (OSError, ValueError, sqlite3.Error, ArithmeticError, BadZipFile) as exc:
        print(f"Erro em {config.command} — {exc}", file=sys.stderr)
        return 2


def _execute(config: Config) -> int:
    if config.command == "collect":
        from .ingest.online import collect
        path, sha, count = collect(config.as_of.astimezone(SAO_PAULO).date(), config.local)
        print(f"{count} cotações verificadas em {path}\nSHA-256 {sha}")
        return 0
    if config.command == "validate":
        from .validation import validate
        return validate(config)
    if config.command != "ingest":
        report = run(config)
        print(f"{report.imported} novos arquivos, {len(report.price_dates)} partições de preços")
        for view, dates in report.calculated.items():
            interval = f" de {dates[0]} a {dates[-1]}" if dates else ""
            print(f"{view} — {len(dates)} pregões calculados{interval}")
        return 0
    config.database.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(config.database)) as db:
        migrate(db)
        imported = ingest_offline(db, config.seeds, config.local)
        visible = sum(1 for _ in pit_rows(db, "price_eod_version", config.as_of))
        print(f"{imported} novos arquivos, {visible} preços PIT em {timestamp(config.as_of)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
