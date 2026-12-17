"""Uma linha por posição, com metadados constantes por versão da carteira."""

from sqlite3 import Connection

from . import Artifact, csv_rows, insert_row, iso_date, number


def load(db: Connection, item: Artifact) -> bool:
    fields = "index_id effective_from revision_id portfolio_type instrument_id theoretical_quantity"
    new_versions = set()
    verified = True
    for row in csv_rows(item.path, fields, "effective_to official_weight"):
        key = {
            "index_id": row["index_id"],
            "effective_from": iso_date(row["effective_from"]),
            "revision_id": row["revision_id"],
        }
        origin = item.provenance(row)
        new_version = insert_row(
            db, "portfolio_version", **key,
            effective_to=iso_date(row["effective_to"]) if row["effective_to"] else None,
            portfolio_type=row["portfolio_type"], **origin,
        )
        version = tuple(key.values())
        if new_version:
            new_versions.add(version)
        new_member = insert_row(
            db, "portfolio_member", **key, instrument_id=row["instrument_id"],
            theoretical_quantity=number(row["theoretical_quantity"], positive=True),
            official_weight=number(row["official_weight"]) if row["official_weight"] else None,
        )
        if new_member and version not in new_versions:
            raise ValueError(f"Alteração de composição exige nova revisão: {version}")
        verified &= origin["published_at"] is not None
    return verified
