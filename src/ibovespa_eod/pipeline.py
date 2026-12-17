"""Publicação atômica do IBOV. O calendário local define a sequência de pregões."""

import hashlib
import json
from bisect import bisect_left, bisect_right
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal
from sqlite3 import Connection, Row

from .clock import parse_as_of, timestamp
from .config import Config
from .engine.divisor import Ratio
from .engine.eod import Result, State, calculate_eod
from .engine.methodology import View
from .ingest import canonical, ingest_manifest
from .storage.inputs import load_inputs
from .storage.sqlite import connect, migrate


@dataclass(frozen=True)
class Report:
    imported: int
    price_dates: tuple[str, ...]
    calculated: dict[View, tuple[str, ...]]


def _json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value: object) -> str:
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _restore(db: Connection, view: View, day: str) -> tuple[State, str]:
    row = db.execute(
        "SELECT * FROM index_eod WHERE index_id='IBOV' AND view=? AND trade_date=?",
        (view, day),
    ).fetchone()
    if not row:
        raise ValueError(f"Estado anterior ausente em {day}. Execute rebuild completo")
    versions = json.loads(row["versions"])
    quantities = {asset: Decimal(q) for asset, q in db.execute(
        """SELECT instrument_id,theoretical_quantity FROM index_position_eod
           WHERE index_id='IBOV' AND view=? AND trade_date=?""", (view, day))}
    # O preço de referência da posição é ex. Retomar pelo fechamento da revisão
    # efetivamente usada em s, inclusive quando surgiram cotações retificadas.
    closes = {asset: Decimal(r["unit_close"]) for asset, r in versions["prices"].items()}
    if not quantities or quantities.keys() != closes.keys():
        raise ValueError(f"Posições incompletas em {day}")
    divisor = Ratio.of(Decimal(versions["F"]), Decimal(versions["G"]))
    return State(Decimal(row["portfolio_value"]), divisor, quantities, closes), row["inputs_sha256"]


def _publish(db: Connection, view: View, day: str, cutoff: str, result: Result,
             versions: dict, previous_hash: str) -> str:
    state = result.state
    provenance = dict(versions, F=canonical(state.divisor.n), G=canonical(state.divisor.d),
                      snapshot_sha256=_digest(versions))
    digest = _digest([view, previous_hash, provenance])
    db.execute(
        """INSERT INTO index_eod
           (index_id,view,trade_date,points,daily_return,portfolio_value,divisor,
            versions,inputs_sha256,as_of) VALUES ('IBOV',?,?,?,?,?,?,?,?,?)""",
        (view, day, canonical(result.points),
         canonical(result.daily_return) if result.daily_return is not None else None,
         canonical(state.value), canonical(state.divisor.decimal()), _json(provenance),
         digest, cutoff),
    )
    db.executemany(
        """INSERT INTO index_position_eod
           (index_id,view,trade_date,instrument_id,theoretical_quantity,reference_price)
           VALUES ('IBOV',?,?,?,?,?)""",
        ((view, day, asset, canonical(q), canonical(result.references[asset]))
         for asset, q in state.quantities.items()),
    )
    return digest


def _revision_dates(db: Connection, since: str, until: str) -> set[str]:
    """A mudança da data de um evento também invalida a data da versão anterior."""
    rows = db.execute(
        """SELECT DISTINCT effective_date FROM corporate_event_version
           WHERE event_id IN (SELECT event_id FROM corporate_event_version
                              WHERE published_at > :since AND published_at <= :until)
           UNION SELECT effective_from FROM portfolio_version
                 WHERE published_at > :since AND published_at <= :until
           UNION SELECT effective_from FROM methodology_version
                 WHERE published_at > :since AND published_at <= :until
           UNION SELECT trade_date FROM price_eod_version
                 WHERE published_at > :since AND published_at <= :until
           UNION SELECT trade_date FROM index_reference_eod
                 WHERE published_at > :since AND published_at <= :until""",
        {"since": since, "until": until},
    )
    return {r[0] for r in rows}


def _start(db: Connection, config: Config, view: View, sessions: list[Row],
           marker: Row | None) -> int:
    days = [r["trade_date"] for r in sessions]
    if config.command == "bootstrap":
        return 0
    limit = len(days)
    if config.command == "rebuild":
        limit = bisect_left(days, config.from_date.isoformat()) if config.from_date else 0
        if not limit:
            return 0
        if limit == len(days):
            raise ValueError("Nenhum pregão no intervalo solicitado")
    if not marker:
        raise ValueError(f"Estado anterior ausente em {view}. Execute bootstrap ou rebuild completo")
    end = bisect_right(days, marker["last_contiguous_date"])
    saved = {r[0] for r in db.execute(
        "SELECT trade_date FROM index_eod WHERE index_id='IBOV' AND view=?", (view,))}
    start = min(limit, next((i for i in range(end) if days[i] not in saved), end))
    checked = set(range(max(0, end - config.lookback), end))
    # O cursor de publicação permite incluir correções explícitas mais antigas
    # sem reler a série inteira. A janela cobre também chegadas tardias.
    if view is View.REVISED:
        for day in _revision_dates(db, marker["as_of"], timestamp(config.as_of)):
            i = bisect_left(days, day)
            if i < end:
                checked.add(i)
            # Uma revisão da cotação de um entrante pode alterar apenas a
            # referência da carteira no pregão seguinte.
            if i + 1 < end:
                checked.add(i + 1)
    for i in sorted(checked):
        if i >= start:
            break
        prev = days[i-1] if i else None
        assets = set(_restore(db, view, prev)[0].quantities) if prev else set()
        cutoff = view.cutoff(config.as_of, parse_as_of(days[i]))
        current = load_inputs(db, sessions[i], cutoff, prev, assets)
        row = db.execute(
            "SELECT versions FROM index_eod WHERE index_id='IBOV' AND view=? AND trade_date=?",
            (view, days[i]),
        ).fetchone()
        if json.loads(row[0])["snapshot_sha256"] != _digest(current.versions):
            start = i
            break
    if config.command == "rebuild" and start < limit:
        raise ValueError(f"Prefixo ausente ou retificado. Use rebuild --from {days[start]}")
    return start


def _process(db: Connection, config: Config, view: View, sessions: list[Row]) -> tuple[str, ...]:
    marker = db.execute(
        "SELECT * FROM pipeline_state WHERE index_id='IBOV' AND view=?", (view,)
    ).fetchone()
    as_of = timestamp(config.as_of)
    if marker and as_of < marker["as_of"]:
        raise ValueError("Corte anterior ao estado publicado. Use outro banco para a simulação")
    start = _start(db, config, view, sessions, marker)
    days = [r["trade_date"] for r in sessions]
    if marker and start == len(days) and as_of == marker["as_of"]:
        return ()
    prev_day = days[start-1] if start else None
    state, chain = _restore(db, view, prev_day) if prev_day else (None, "")
    if start < len(days):
        for table in ("index_position_eod", "index_eod"):
            db.execute(f"DELETE FROM {table} WHERE index_id='IBOV' AND view=? AND trade_date>=?",
                       (view, days[start]))
    for session in sessions[start:]:
        day = session["trade_date"]
        cutoff = view.cutoff(config.as_of, parse_as_of(day))
        data = load_inputs(db, session, cutoff, prev_day, set(state.quantities) if state else set())
        result = calculate_eod(state, data.closes, data.rules, events=data.events,
                               portfolio=data.portfolio, entrants=data.entrants, anchor=data.anchor)
        chain = _publish(db, view, day, timestamp(cutoff), result, data.versions, chain)
        state, prev_day = result.state, day

    if view is View.REVISED and start:
        # O prefixo conservado foi conciliado com o cursor. Só seu corte muda.
        db.execute("""UPDATE index_eod SET as_of=? WHERE index_id='IBOV' AND view=?
                      AND trade_date<=? AND as_of<>?""", (as_of, view, days[start-1], as_of))
    db.execute(
        """INSERT INTO pipeline_state
           (index_id,view,last_contiguous_date,as_of,state_revision) VALUES ('IBOV',?,?,?,1)
           ON CONFLICT(index_id,view) DO UPDATE SET
           last_contiguous_date=excluded.last_contiguous_date, as_of=excluded.as_of,
           state_revision=pipeline_state.state_revision+1""", (view, days[-1], as_of))
    return tuple(days[start:])


def run(config: Config) -> Report:
    if config.command not in ("bootstrap", "update", "rebuild") or config.lookback < 1:
        raise ValueError("Comando ou lookback inválido")
    views = tuple(View) if config.view == "both" else (View(config.view),)
    config.database.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect(config.database)) as db:
        migrate(db)
        with db:
            # A reserva de escrita precede a leitura do marcador e do manifesto.
            db.execute("BEGIN IMMEDIATE")
            imported = ingest_manifest(db, config.seeds, config.local, as_of=config.as_of)
            sessions = db.execute(
                """SELECT * FROM session WHERE is_trading_day=1 AND closes_at<=?
                   ORDER BY trade_date""", (timestamp(config.as_of),)
            ).fetchall()
            if not sessions:
                raise ValueError("Nenhum pregão encerrado no corte")
            calculated = {view: _process(db, config, view, sessions) for view in views}
            prices = tuple(item.start for item in imported if item.dataset == "prices")
            return Report(len(imported), prices, calculated)
