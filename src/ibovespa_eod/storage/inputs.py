"""Seleção temporal dos insumos IBOV. Nenhuma conta financeira é feita em SQL."""

import json
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from sqlite3 import Connection, Row

from ..clock import timestamp
from ..engine.corporate_actions import Event
from ..engine.methodology import Methodology, NUMERIC_POLICY
from .sqlite import pit_rows


def _active(db: Connection, table: str, day: str, cutoff: datetime) -> Row:
    # pit_rows resolve primeiro a última revisão de cada início de vigência.
    candidates = [r for r in pit_rows(db, table, cutoff)
                  if r["index_id"] == "IBOV" and r["effective_from"] <= day]
    current = max(candidates, key=lambda r: r["effective_from"], default=None)
    if current is None or (current["effective_to"] and current["effective_to"] < day):
        raise ValueError(f"{day}: sem versão vigente de {table}")
    return current


def _prices(db: Connection, day: str, cutoff: datetime, assets: set[str]) -> dict:
    if not assets:
        return {}
    rows = db.execute(
        """SELECT instrument_id, source, revision_id, unit_close, status
           FROM price_eod_version WHERE trade_date=? AND published_at<=?
           ORDER BY published_at DESC, revision_id DESC""",
        (day, timestamp(cutoff)),
    )
    prices = {}
    for r in rows:
        asset = r["instrument_id"]
        if asset not in assets:
            continue
        if asset in prices and prices[asset]["source"] != r["source"]:
            raise ValueError(f"{day}: fonte de preço ambígua para {asset}")
        prices.setdefault(asset, dict(r))
    for asset, r in prices.items():
        if r["status"] not in ("traded", "suspended"):
            raise ValueError(f"{day}: situação de negociação desconhecida para {asset}")
    missing = assets - prices.keys()
    if missing:
        raise ValueError(f"{day}: fechamento ausente para {sorted(missing)}")
    return prices


@dataclass(frozen=True)
class Inputs:
    rules: Methodology
    portfolio: dict[str, Decimal] | None
    closes: dict[str, Decimal]
    entrants: dict[str, Decimal]
    events: list[Event]
    anchor: Decimal | None
    versions: dict


def load_inputs(db: Connection, session: Row, cutoff: datetime, previous_day: str | None,
                previous_assets: set[str]) -> Inputs:
    day = session["trade_date"]
    if not session["published_at"] or session["published_at"] > timestamp(cutoff):
        raise ValueError(f"{day}: calendário sem publicação elegível")
    method = _active(db, "methodology_version", day, cutoff)
    rules = Methodology(**json.loads(method["rules"]))
    portfolio = _active(db, "portfolio_version", day, cutoff)
    if portfolio["portfolio_type"] == "preview":
        raise ValueError(f"{day}: somente prévia disponível")
    key = (portfolio["effective_from"], portfolio["revision_id"])
    target = None
    if previous_day is None or key[0] == day:
        members = db.execute(
            """SELECT instrument_id, theoretical_quantity FROM portfolio_member
               WHERE index_id='IBOV' AND effective_from=? AND revision_id=?""", key)
        target = {r["instrument_id"]: Decimal(r["theoretical_quantity"]) for r in members}
        if not target:
            raise ValueError(f"{day}: carteira vazia")
    assets = set(target) if target is not None else previous_assets
    prices = _prices(db, day, cutoff, assets)
    entries = (_prices(db, previous_day, cutoff, assets - previous_assets)
               if previous_day else {})

    events, revisions = [], {}
    relevant = assets | previous_assets
    # Uma data retificada pode deixar de ser a data efetiva. Só filtrar após o ranking.
    rows = db.execute(
        """SELECT e.* FROM corporate_event_version e
           WHERE e.effective_date=:day AND e.revision_id=(
              SELECT r.revision_id FROM corporate_event_version r
              WHERE r.event_id=e.event_id AND r.published_at<=:cutoff
              ORDER BY r.published_at DESC, r.revision_id DESC LIMIT 1)""",
        {"day": day, "cutoff": timestamp(cutoff)},
    )
    for r in rows:
        if r["instrument_id"] not in relevant:
            continue
        revisions[r["event_id"]] = dict(r)
        if r["status"] == "cancelled":
            continue
        if r["status"] != "confirmed" or r["ex_date"] != day:
            raise ValueError(f"{day}: evento sem regra aplicável: {r['event_id']}")
        events.append(Event(r["event_id"], r["instrument_id"], r["event_type"],
                            Decimal(r["amount"]) if r["amount"] else None,
                            Decimal(r["ratio"]) if r["ratio"] else None))
    if any(prices.get(e.instrument_id, {}).get("status") == "suspended" for e in events):
        raise ValueError(f"{day}: suspensão com direitos exige referência oficial específica")
    for r in db.execute(
        """SELECT instrument_id FROM corporate_event_version
           WHERE published_at IS NULL AND effective_date=?""", (day,)
    ):
        if r[0] in relevant:
            raise ValueError(f"{day}: evento sem publicação comprovada")

    anchor = None
    reference = None
    if previous_day is None:
        reference = next((dict(r) for r in pit_rows(db, "index_reference_eod", cutoff)
                          if r["index_id"] == "IBOV" and r["trade_date"] == day), None)
        if reference is None:
            raise ValueError(f"{day}: âncora oficial indisponível")
        anchor = Decimal(reference["official_close"])

    versions = {
        "calendar": session["calendar_version"], "day": day,
        "methodology": [method["effective_from"], method["revision_id"]],
        "rules": asdict(rules), "numeric": NUMERIC_POLICY, "portfolio": key,
        "members": {k: str(v) for k, v in target.items()} if target else None,
        "prices": prices, "entrants": entries, "events": revisions, "anchor": reference,
    }
    return Inputs(rules, target, {k: Decimal(r["unit_close"]) for k, r in prices.items()},
                  {k: Decimal(r["unit_close"]) for k, r in entries.items()},
                  events, anchor, versions)
