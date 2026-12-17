"""Entrada única dos arquivos locais, com verificação anterior ao parsing."""

import csv
import hashlib
import re
import shutil
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from ..clock import Clock, SAO_PAULO, now_utc, timestamp


def iso_date(value: str) -> str:
    day = date.fromisoformat(value)
    if value != day.isoformat():
        raise ValueError(f"Data fora do padrão AAAA-MM-DD: {value}")
    return value


def instant(value: str) -> str | None:
    return timestamp(datetime.fromisoformat(value)) if value else None


def canonical(value: Decimal) -> str:
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def number(value: str, *, positive: bool = False) -> str:
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        raise ValueError(f"Decimal inválido: {value!r}")
    result = Decimal(value)
    if positive and result <= 0:
        raise ValueError("Esperado valor positivo")
    return canonical(result)


def csv_rows(path: Path, required: str, nullable: str = "") -> Iterator[dict[str, str]]:
    fields = set(required.split())
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        header = reader.fieldnames or []
        if len(header) != len(set(header)) or not fields.union(nullable.split()) <= set(header):
            raise ValueError(f"Cabeçalho CSV inválido em {path}")
        empty = True
        for row in reader:
            empty = False
            if None in row or None in row.values() or any(not row[k].strip() for k in fields):
                raise ValueError(f"Registro CSV inválido em {path}, linha {reader.line_num}")
            yield row
        if empty and path.name != "manifest.csv":
            raise ValueError(f"CSV sem registros: {path}")


@dataclass(frozen=True)
class Artifact:
    dataset: str
    path: Path
    source: str
    sha256: str
    start: str
    end: str
    published_at: str | None

    def provenance(self, row: dict[str, str]) -> dict[str, str | None]:
        publication = instant(row.get("published_at", "")) or self.published_at
        return {"published_at": publication, "source": self.source, "file_sha256": self.sha256}

    def day(self, value: str) -> str:
        if not self.start <= iso_date(value) <= self.end:
            raise ValueError(f"Data {value} fora da cobertura de {self.path.name}")
        return value


def insert_row(db: sqlite3.Connection, table: str, **fields: str | int | None) -> bool:
    """Aceita sobreposição de partições somente para linhas idênticas.

    Tabela e nomes de campos são constantes dos carregadores. Apenas os valores
    vêm do CSV. Em caso de repetição, preservamos o vínculo com o primeiro arquivo.
    """
    columns = ", ".join(fields)
    params = ", ".join(":" + key for key in fields)
    inserted = db.execute(
        f"INSERT INTO {table} ({columns}) VALUES ({params}) ON CONFLICT DO NOTHING", fields
    )
    if not inserted.rowcount:
        match = " AND ".join(f"{key} IS :{key}" for key in fields if key != "file_sha256")
        if not db.execute(f"SELECT 1 FROM {table} WHERE {match}", fields).fetchone():
            raise sqlite3.IntegrityError(f"Dados divergentes para a mesma chave em {table}")
    return bool(inserted.rowcount)


def _verified_copy(root: Path, cache: Path, row: dict[str, str]) -> Artifact:
    relative = Path(row["path"])
    if relative.anchor or ".." in relative.parts:
        raise ValueError(f"Caminho inválido no manifesto: {relative}")
    original = (root / relative).resolve()
    if not original.is_relative_to(root):
        raise ValueError(f"Arquivo fora das seeds: {original}")
    digest = row["sha256"].lower()
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError(f"SHA-256 inválido: {relative}")
    # O parser consome exatamente a cópia validada, inclusive no caso de ZIP.
    target = cache / (digest + original.suffix.lower())
    with TemporaryDirectory(dir=cache) as temp:
        copy = Path(temp) / "input"
        shutil.copyfile(original, copy)
        with copy.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(f"SHA-256 divergente: {relative}")
        copy.replace(target)
    return Artifact(row["dataset"], target, row["source"], digest,
                    iso_date(row["coverage_start"]), iso_date(row["coverage_end"]),
                    instant(row["published_at"]))


def ingest_offline(db: sqlite3.Connection, seeds: Path, local: Path,
                   *, clock: Clock = now_utc) -> int:
    """Importa o manifesto em uma transação e retorna a quantidade de novos arquivos."""
    if db.in_transaction:
        raise RuntimeError("A ingestão requer uma conexão sem transação pendente")
    with db:
        db.execute("BEGIN IMMEDIATE")
        return len(ingest_manifest(db, seeds, local, clock=clock))


def ingest_manifest(db: sqlite3.Connection, seeds: Path, local: Path, *,
                    as_of: datetime | None = None, clock: Clock = now_utc) -> list[Artifact]:
    """Participa da transação do chamador. No pipeline, lê só partições novas disponíveis."""
    from . import events, market_reference, portfolios, prices

    if not db.in_transaction:
        raise RuntimeError("Inicie a transação antes de importar o manifesto")

    loaders = {
        "instruments": market_reference.load_instruments,
        "sessions": market_reference.load_sessions,
        "aliases": market_reference.load_aliases,
        "methodology": market_reference.load_methodology,
        "reference": market_reference.load_reference,
        "portfolios": portfolios.load,
        "events": events.load,
        "prices": prices.load,
    }
    root = seeds.resolve()
    cache = local.resolve() / "raw"
    cache.mkdir(parents=True, exist_ok=True)
    manifest = csv_rows(root / "manifest.csv", "dataset path source coverage_start coverage_end sha256",
                        "published_at")
    order = list(loaders)
    rows = sorted(manifest, key=lambda row: order.index(row["dataset"]))
    imported = []
    ingested_at = timestamp(clock())
    end = as_of.astimezone(SAO_PAULO).date().isoformat() if as_of else ""
    for row in rows:
        if as_of is not None:
            pub = instant(row["published_at"])
            if pub and pub > timestamp(as_of):
                continue
            if row["dataset"] == "prices" and row["coverage_start"] > end:
                continue
            known = db.execute(
                """SELECT 1 FROM source_artifact WHERE source=? AND file_sha256=?
                   AND dataset=? AND coverage_start=? AND coverage_end=? AND published_at IS ?""",
                (row["source"], row["sha256"].lower(), row["dataset"],
                 row["coverage_start"], row["coverage_end"], pub),
            ).fetchone()
            if known:
                continue
        item = _verified_copy(root, cache, row)
        inserted = db.execute(
            """INSERT INTO source_artifact
               (source,file_sha256,source_id,dataset,coverage_start,coverage_end,
                published_at,ingested_at,local_path)
               VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(source,file_sha256) DO NOTHING""",
            (item.source, item.sha256, row["path"], item.dataset, item.start, item.end,
             item.published_at, ingested_at, str(item.path)),
        )
        if not inserted.rowcount:
            existing = db.execute(
                """SELECT dataset,coverage_start,coverage_end,published_at
                   FROM source_artifact WHERE source=? AND file_sha256=?""",
                (item.source, item.sha256),
            ).fetchone()
            if tuple(existing) != (item.dataset, item.start, item.end, item.published_at):
                raise ValueError(f"Metadados divergentes para o mesmo SHA-256: {row['path']}")
            continue
        complete = loaders[item.dataset](db, item)
        db.execute(
            """INSERT INTO ingest_coverage
               (source,dataset,partition_key,coverage_start,coverage_end,is_complete,revision_cursor)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(source,dataset,partition_key) DO UPDATE SET
                 coverage_start=excluded.coverage_start, coverage_end=excluded.coverage_end,
                 is_complete=excluded.is_complete, revision_cursor=excluded.revision_cursor""",
            (item.source, item.dataset, row["path"], item.start, item.end, complete, item.sha256),
        )
        imported.append(item)
    return imported
