import csv
import hashlib
import shutil
import sqlite3
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from pathlib import Path
from zipfile import ZipFile

import pytest

from ibovespa_eod.cli import main
from ibovespa_eod.clock import parse_as_of, timestamp
from ibovespa_eod.config import parse_args
from ibovespa_eod.ingest import ingest_offline
from ibovespa_eod.ingest.prices import parse_cotahist
from ibovespa_eod.storage.sqlite import connect, migrate, pit_rows

FIXTURES = Path(__file__).parents[1] / "fixtures"
FIRST = FIXTURES / "reference/COTAHIST_D03062024.ZIP"
LAST = Path("reference/COTAHIST_D14062024.TXT")
KEYS = {
    "source_artifact": "source file_sha256",
    "session": "trade_date",
    "instrument": "instrument_id",
    "instrument_alias_version": "instrument_id valid_from revision_id",
    "price_eod_version": "instrument_id trade_date source revision_id",
    "portfolio_version": "index_id effective_from revision_id",
    "portfolio_member": "index_id effective_from revision_id instrument_id",
    "corporate_event_version": "event_id revision_id",
    "methodology_version": "index_id effective_from revision_id",
    "index_reference_eod": "index_id trade_date revision_id",
    "index_eod": "index_id view trade_date",
    "index_position_eod": "index_id view trade_date instrument_id",
    "ingest_coverage": "source dataset partition_key",
    "pipeline_state": "index_id view",
}


@pytest.fixture
def db(tmp_path):
    conn = connect(tmp_path / "test.db")
    try:
        migrate(conn)
        yield conn
    finally:
        conn.close()


def snapshot(db):
    return {t: db.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in KEYS}


def test_schema_and_keys(db):
    migrate(db)
    assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    tables = db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    assert {row[0] for row in tables} == set(KEYS)
    for table, key in KEYS.items():
        cols = db.execute(f"PRAGMA table_info({table})")
        pk = sorted((c["pk"], c["name"]) for c in cols if c["pk"] and c["notnull"])
        assert [name for _, name in pk] == key.split()


@pytest.mark.parametrize("file", [
    "reference/ibov.csv", "portfolios/ibov.csv", "events/actions.csv", LAST,
])
def test_hash_failure_rolls_back_and_allows_retry(db, tmp_path, file):
    seeds = shutil.copytree(FIXTURES, tmp_path / "seeds")
    with (seeds / file).open("ab") as stream:
        stream.write(b"!")
    with pytest.raises(ValueError, match="SHA-256"):
        ingest_offline(db, seeds, tmp_path)
    assert not any(snapshot(db).values())
    shutil.copyfile(FIXTURES / file, seeds / file)
    assert ingest_offline(db, seeds, tmp_path) == 16
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_reimport_preserves_every_row_and_checks_hash_again(db, tmp_path):
    seeds = shutil.copytree(FIXTURES, tmp_path / "seeds")
    first = datetime(2025, 1, 3, tzinfo=UTC)
    assert ingest_offline(db, seeds, tmp_path, clock=lambda: first) == 16
    before = snapshot(db)
    assert ingest_offline(db, seeds, tmp_path) == 0
    assert snapshot(db) == before
    for artifact in before["source_artifact"]:
        assert artifact["ingested_at"] == timestamp(first)
        original = (seeds / artifact["source_id"]).read_bytes()
        assert Path(artifact["local_path"]).read_bytes() == original
        assert artifact["file_sha256"] == hashlib.sha256(original).hexdigest()
    assert len(before["ingest_coverage"]) == 16
    assert len(before["session"]) == len(before["index_reference_eod"]) == 10
    assert len(before["instrument"]) == len(before["instrument_alias_version"]) == 4
    assert len(before["portfolio_version"]) == 3
    assert len(before["portfolio_member"]) == 10
    assert len(before["corporate_event_version"]) == 6
    assert len(before["price_eod_version"]) == 35
    assert "Petróleo" in before["instrument"][0]["issuer"]
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO portfolio_member SELECT * FROM portfolio_member LIMIT 1")
    db.rollback()
    (seeds / "events/actions.csv").write_bytes(b"")
    with pytest.raises(ValueError, match="SHA-256"):
        ingest_offline(db, seeds, tmp_path)
    assert snapshot(db) == before


def replace_seed(seeds, relative, data):
    path = seeds / relative
    path.write_bytes(data)
    manifest = seeds / "manifest.csv"
    with manifest.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    entry = next(row for row in rows if row["path"] == relative)
    entry["sha256"] = hashlib.sha256(data).hexdigest()
    with manifest.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def test_overlapping_files_require_new_revision_for_corrections(db, tmp_path):
    seeds = shutil.copytree(FIXTURES, tmp_path / "seeds")
    ingest_offline(db, seeds, tmp_path)
    file = "events/actions.csv"
    actions = (seeds / file).read_bytes()
    extra = b"DIV01,r3,P1,dividend,2024-06-06,2024-06-07,0.63,,confirmed,2024-06-13T11:00:00Z\n"
    replace_seed(seeds, file, actions + extra)
    assert ingest_offline(db, seeds, tmp_path) == 1
    state = snapshot(db)
    assert len(state["corporate_event_version"]) == 7
    visible = pit_rows(db, "corporate_event_version", parse_as_of("2024-06-14"))
    assert [r["effective_date"] for r in visible if r["event_id"] == "DIV01"] == ["2024-06-07"]
    replace_seed(seeds, file, actions + extra.replace(b"0.63", b"0.65"))
    with pytest.raises(sqlite3.IntegrityError, match="mesma chave"):
        ingest_offline(db, seeds, tmp_path)
    assert snapshot(db) == state


def test_expired_alias_rejected_even_with_valid_hash(db, tmp_path):
    seeds = shutil.copytree(FIXTURES, tmp_path / "seeds")
    file = "reference/aliases.csv"
    data = (seeds / file).read_bytes().replace(b"2024-06-07", b"2024-06-06")
    replace_seed(seeds, file, data)
    with pytest.raises(ValueError, match="OLDV3"):
        ingest_offline(db, seeds, tmp_path)
    assert not any(snapshot(db).values())


def test_pit_cutoff_versions_and_unknown_publication(db, tmp_path):
    ingest_offline(db, FIXTURES, tmp_path)
    config = parse_args(["ingest", "--offline", "--as-of", "2024-06-12T18:59:59.999999-03:00"])
    assert config.offline
    before = config.as_of
    after = parse_as_of("2024-06-12T22:00:00Z")

    def events_at(cutoff):
        return {r["event_id"]: r["amount"] for r in pit_rows(db, "corporate_event_version", cutoff)}

    assert events_at(before)["DIV01"] == "0.62"
    assert events_at(after)["DIV01"] == "0.625"
    assert "JCP02" not in events_at(parse_as_of("2025-01-01"))
    assert db.execute("SELECT is_complete FROM ingest_coverage WHERE dataset='events'").fetchone()[0] == 0
    assert len(list(pit_rows(db, "price_eod_version", before))) == 29
    assert len(list(pit_rows(db, "index_reference_eod", before))) == 8
    for cutoff, rev in [("2024-06-06", "r1"), ("2024-06-07", "r2")]:
        members = pit_rows(db, "portfolio_member", parse_as_of(cutoff))
        assert [m["revision_id"] for m in members if m["effective_from"] == "2024-06-10"] == [rev] * 3


def test_prices_and_delisting(db, tmp_path):
    ingest_offline(db, FIXTURES, tmp_path)
    old = db.execute(
        "SELECT * FROM price_eod_version WHERE instrument_id='O1' ORDER BY trade_date"
    ).fetchall()
    assert len(old) == 5 and old[-1]["trade_date"] == "2024-06-07"
    assert old[0]["unit_close"] == "7.8325"
    assert old[0]["raw_close"] == "7832.5" and old[0]["quotation_factor"] == 1000
    assert len(list(pit_rows(db, "price_eod_version", parse_as_of("2024-06-03T20:59:59Z")))) == 0
    assert len(list(pit_rows(db, "price_eod_version", parse_as_of("2024-06-03T21:00:00Z")))) == 4


def test_cotahist_zip_matches_txt_and_filters_both_fields(tmp_path):
    with ZipFile(FIRST) as archive:
        content = archive.read(archive.namelist()[0])
    txt = tmp_path / "original.txt"
    txt.write_bytes(content)
    with localcontext() as ctx:
        ctx.prec = 3
        quotes = list(parse_cotahist(FIRST))
    assert quotes == list(parse_cotahist(txt))
    assert [q.ticker for q in quotes] == ["PETR4", "VALE3", "ITUB4", "OLDV3"]
    assert quotes[-1].unit_close == Decimal("7.8325")
    assert isinstance(quotes[0].raw_close, Decimal)
    for start, new in [(10, b"96"), (24, b"020")]:
        lines = content.splitlines()
        lines[1] = lines[1][:start] + new + lines[1][start + len(new):]
        txt.write_bytes(b"\n".join(lines))
        assert list(parse_cotahist(txt)) == quotes[1:]


@pytest.mark.parametrize("field", ["length", "factor", "trailer", "count"])
def test_invalid_cotahist(tmp_path, field):
    lines = (FIXTURES / LAST).read_bytes().splitlines()
    if field == "length":
        lines[1] = lines[1][:-1]
    elif field == "factor":
        lines[1] = lines[1][:210] + b"0000000" + lines[1][217:]
    elif field == "trailer":
        lines.pop()
    else:
        lines.pop(1)
    path = tmp_path / "bad.txt"
    path.write_bytes(b"\n".join(lines))
    with pytest.raises(ValueError):
        list(parse_cotahist(path))


def test_clock_injection_and_local_cutoff():
    fixed = datetime(2024, 6, 10, 12, tzinfo=UTC)
    assert parse_args(["ingest"], clock=lambda: fixed).as_of == fixed
    assert timestamp(parse_as_of("2024-06-07")) == "2024-06-08T02:59:59.999999Z"
    with pytest.raises(ValueError):
        parse_as_of("2024-06-07T17:00:00")


def test_offline_rejects_remote_sources():
    with pytest.raises(SystemExit):
        parse_args(["ingest", "--offline", "--seeds", "https://example.org/data"])


def test_cli_offline(tmp_path, capsys):
    args = ["ingest", "--offline", "--seeds", str(FIXTURES), "--local", str(tmp_path)]
    assert main([*args, "--as-of", "2024-06-07"]) == 0
    assert "16 novos arquivos, 20 preços PIT" in capsys.readouterr().out
    assert main([*args, "--as-of", "2024-06-14"]) == 0
    assert "0 novos arquivos, 35 preços PIT" in capsys.readouterr().out
