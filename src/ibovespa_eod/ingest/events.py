"""Eventos e retificações mantêm a mesma identidade entre revisões."""

from sqlite3 import Connection

from . import Artifact, csv_rows, insert_row, iso_date, number


def load(db: Connection, item: Artifact) -> bool:
    fields = "event_id revision_id instrument_id event_type ex_date effective_date status"
    verified = True
    for row in csv_rows(item.path, fields, "amount ratio"):
        origin = item.provenance(row)
        amount = number(row["amount"]) if row["amount"] else None
        ratio = number(row["ratio"], positive=True) if row["ratio"] else None
        if row["status"] != "cancelled":
            if row["event_type"] in {"dividend", "jcp"} and amount is None:
                raise ValueError("Provento sem valor")
            if row["event_type"] in {"split", "reverse_split"} and ratio is None:
                raise ValueError("Evento sem razão")
        insert_row(
            db, "corporate_event_version", event_id=row["event_id"],
            revision_id=row["revision_id"], instrument_id=row["instrument_id"],
            event_type=row["event_type"], ex_date=iso_date(row["ex_date"]),
            effective_date=item.day(row["effective_date"]), amount=amount, ratio=ratio,
            status=row["status"], **origin,
        )
        verified &= origin["published_at"] is not None
    return verified
