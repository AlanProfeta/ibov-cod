from argparse import ArgumentParser
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from .clock import Clock, now_utc, parse_as_of, utc


@dataclass(frozen=True)
class Config:
    as_of: datetime
    offline: bool
    seeds: Path
    local: Path
    command: str = "ingest"
    view: str = "both"
    lookback: int = 5
    from_date: date | None = None
    db_path: Path | None = None
    explicit_as_of: bool = True

    @property
    def database(self) -> Path:
        return self.db_path or self.local / "ibovespa.sqlite3"


def parse_args(argv: Sequence[str] | None = None, *, clock: Clock = now_utc) -> Config:
    parser = ArgumentParser(prog="ibovespa-eod", description="Reconstrução e auditoria do IBOV")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, description in {
        "bootstrap": "Iniciar a série a partir da âncora",
        "update": "Incorporar pregões e revisões",
        "rebuild": "Reconstruir toda a série ou um intervalo",
        "validate": "Auditar o banco e gravar reports/validation_report.json",
        "ingest": "Importar todo o manifesto local",
        "collect": "Baixar e verificar um COTAHIST diário da B3",
    }.items():
        sub = commands.add_parser(name, help=description, description=description)
        sub.add_argument("--as-of", type=parse_as_of, metavar="AAAA-MM-DD",
                         required=name == "collect",
                         help="Data em São Paulo ou instante ISO com fuso")
        sub.add_argument("--offline", action="store_true", help="Proibir acesso à rede")
        sub.add_argument("--local", default="data/local", help="Pasta local de cache e banco")
        if name != "collect":
            sub.add_argument("--db-path", help="Arquivo SQLite (padrão: <local>/ibovespa.sqlite3)")
            sub.add_argument("--seeds", default="data/seeds", help="Pasta com manifest.csv")
        if name not in ("collect", "ingest"):
            sub.add_argument("--view", type=str.lower, choices=["pit", "revised", "both"],
                             default="both", help="Visões a processar (padrão: both)")
            sub.add_argument("--lookback", type=int, default=5, help="Pregões a conferir (padrão: 5)")
        if name == "rebuild":
            sub.add_argument("--from", dest="from_date", type=date.fromisoformat, metavar="AAAA-MM-DD")
    parser.set_defaults(db_path=None, seeds="data/seeds", view="both", lookback=5, from_date=None)
    args = parser.parse_args(argv)
    if args.lookback < 1:
        parser.error("--lookback deve ser positivo")
    if args.offline:
        if args.command == "collect":
            parser.error("collect requer rede e é incompatível com --offline")
        for path in (args.seeds, args.local, args.db_path or ""):
            if path.startswith(("//", "\\\\")) or "://" in path:
                parser.error("--offline exige caminhos locais")
    return Config(args.as_of or utc(clock()), args.offline, Path(args.seeds), Path(args.local),
                  args.command, args.view, args.lookback, args.from_date,
                  Path(args.db_path) if args.db_path else None, args.as_of is not None)
