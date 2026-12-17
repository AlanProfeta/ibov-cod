"""Cadastro, calendário, identificadores históricos e série de referência."""

from sqlite3 import Connection

from . import Artifact, csv_rows, insert_row, instant, iso_date, number


def load_methodology(db: Connection, item: Artifact) -> bool:
    verified = True
    fields = "index_id effective_from revision_id rules document"
    for row in csv_rows(item.path, fields, "effective_to"):
        origin = item.provenance(row)
        insert_row(
            db, "methodology_version", index_id=row["index_id"],
            effective_from=iso_date(row["effective_from"]), revision_id=row["revision_id"],
            effective_to=iso_date(row["effective_to"]) if row["effective_to"] else None,
            rules=row["rules"], document=row["document"], **origin,
        )
        verified &= origin["published_at"] is not None
    return verified


def load_instruments(db: Connection, item: Artifact) -> bool:
    verified = True
    for row in csv_rows(item.path, "instrument_id asset_type issuer"):
        origin = item.provenance(row)
        insert_row(
            db, "instrument", instrument_id=row["instrument_id"],
            asset_type=row["asset_type"], issuer=row["issuer"], **origin,
        )
        verified &= origin["published_at"] is not None
    return verified


def load_sessions(db: Connection, item: Artifact) -> bool:
    verified = True
    for row in csv_rows(item.path, "trade_date is_trading_day calendar_version", "opens_at closes_at"):
        origin = item.provenance(row)
        insert_row(
            db, "session", trade_date=item.day(row["trade_date"]),
            is_trading_day=int(row["is_trading_day"]), opens_at=instant(row["opens_at"]),
            closes_at=instant(row["closes_at"]), calendar_version=row["calendar_version"],
            **origin,
        )
        verified &= origin["published_at"] is not None
    return verified


def load_aliases(db: Connection, item: Artifact) -> bool:
    verified = True
    fields = "instrument_id valid_from revision_id ticker isin market"
    for row in csv_rows(item.path, fields, "valid_to"):
        origin = item.provenance(row)
        insert_row(
            db, "instrument_alias_version", instrument_id=row["instrument_id"],
            valid_from=iso_date(row["valid_from"]), revision_id=row["revision_id"],
            ticker=row["ticker"], isin=row["isin"], market=row["market"],
            valid_to=iso_date(row["valid_to"]) if row["valid_to"] else None,
            **origin,
        )
        verified &= origin["published_at"] is not None
    return verified


def load_reference(db: Connection, item: Artifact) -> bool:
    verified = True
    for row in csv_rows(item.path, "index_id trade_date revision_id official_close"):
        origin = item.provenance(row)
        insert_row(
            db, "index_reference_eod", index_id=row["index_id"],
            trade_date=item.day(row["trade_date"]), revision_id=row["revision_id"],
            official_close=number(row["official_close"], positive=True), **origin,
        )
        verified &= origin["published_at"] is not None
    return verified
