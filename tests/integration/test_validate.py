"""Ensaios de caixa-preta em cópias descartáveis, sem dependência de rede."""

import hashlib
import io
import json
import sqlite3
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import pytest

from ibovespa_eod.cli import main

SEEDS = Path(__file__).resolve().parents[1] / "fixtures/incremental"


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory):
    folder = tmp_path_factory.mktemp("snapshot")
    path = folder / "subdir" / "series.sqlite3"
    args = ["--db-path", str(path), "--seeds", str(SEEDS), "--local", str(folder), "--offline"]
    assert main(["bootstrap", "--as-of", "2026-12-16", *args]) == 0
    assert main(["update", "--as-of", "2027-01-30", *args]) == 0
    assert main(["rebuild", "--from", "2027-01-04", "--as-of", "2027-01-30", *args]) == 0
    return path.read_bytes()


@pytest.fixture
def database(tmp_path, monkeypatch, snapshot):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "série local.sqlite3"
    path.write_bytes(snapshot)
    return path


def audit(path, expected, *args):
    before = hashlib.sha256(path.read_bytes()).digest()
    code = main(["validate", "--offline", "--db-path", str(path), *args])
    assert code == expected
    assert hashlib.sha256(path.read_bytes()).digest() == before
    return json.loads(Path("reports/validation_report.json").read_text(encoding="utf-8"))


def change(path, sql, *params):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(sql, params)


def test_black_box(database, capsys):
    report = audit(database, 0, "--seeds", str(SEEDS))
    assert report["status"] == "WARN"
    checks = report["checks"]
    assert list(checks) == [f"CHK0{i}" for i in range(1, 7)]
    output = capsys.readouterr().out
    assert all(f"[{code}]" in output for code in checks)
    assert "ALERTA" in output and "bps" in output
    assert checks["CHK01"]["metrics"]["pit"]["recorded"] == 15
    assert checks["CHK02"]["metrics"]["revised"] == ["2027-01-04"]
    assert checks["CHK03"]["metrics"]["raw_above_tolerance"] == 28
    assert checks["CHK04"]["status"] == "PASS"
    hashes = checks["CHK05"]["metrics"]
    assert hashes["before"] == hashes["after"]
    assert set(hashes["before"]) == {"index_eod", "pipeline_state"}
    errors = checks["CHK06"]["metrics"]
    assert errors["revised"]["max_abs_points"] == "0"
    assert errors["pit"]["max_abs_points"] == "204.32"
    assert Decimal(errors["pit"]["mean_abs_bps"]).quantize(Decimal(".000001")) == Decimal("13.880591")


@pytest.mark.parametrize(("check", "sql"), [
    ("CHK01", "DELETE FROM index_eod WHERE trade_date='2026-12-16'"),
    ("CHK02", "UPDATE index_position_eod SET reference_price='20' WHERE trade_date='2027-01-04'"),
    ("CHK02", "UPDATE index_eod SET divisor='1' WHERE trade_date='2027-01-04'"),
    ("CHK02", "UPDATE index_eod SET daily_return='0.1' WHERE trade_date='2027-01-04'"),
    ("CHK03", "UPDATE index_eod SET points='125000.01' WHERE trade_date='2026-12-11'"),
    ("CHK03", "UPDATE index_eod SET divisor='0' WHERE trade_date='2026-12-14'"),
    ("CHK04", "UPDATE corporate_event_version SET published_at='2027-01-03T00:00:00Z' WHERE revision_id='r1'"),
    ("CHK04", "UPDATE price_eod_version SET published_at=NULL WHERE trade_date='2026-12-14'"),
    ("CHK04", "UPDATE portfolio_version SET published_at='2027-01-05T03:00:00.000000Z' WHERE revision_id='jan'"),
    ("CHK04", "UPDATE instrument_alias_version SET published_at=NULL WHERE instrument_id='I1'"),
    ("CHK04", "UPDATE methodology_version SET published_at=NULL"),
    ("CHK04", "UPDATE index_reference_eod SET published_at=NULL WHERE trade_date='2026-12-11'"),
    ("CHK04", "UPDATE index_eod SET as_of='2028-01-01T00:00:00Z' WHERE view='pit'"),
    ("CHK05", "UPDATE pipeline_state SET last_contiguous_date='2027-01-05'"),
])
def test_detect_corruption(database, check, sql):
    change(database, sql)
    result = audit(database, 1, "--as-of", "2027-01-30")
    assert result["checks"][check]["status"] == "FAIL"


def test_replay_detects_dirty_snapshot_without_repairing_original(database):
    change(database, """UPDATE index_eod SET versions=replace(versions,'"snapshot_sha256":"',
                        '"snapshot_sha256":"bad') WHERE trade_date='2027-01-06' AND view='revised'""")
    result = audit(database, 1)
    assert result["checks"]["CHK05"]["status"] == "FAIL"
    hashes = result["checks"]["CHK05"]["metrics"]
    assert hashes["before"]["index_eod"] != hashes["after"]["index_eod"]


def test_pit_cutoff_includes_last_local_microsecond(database):
    change(database, """UPDATE portfolio_version SET published_at='2027-01-05T02:59:59.999999Z'
                        WHERE revision_id='jan'""")
    assert audit(database, 0)["checks"]["CHK04"]["status"] == "PASS"


def test_missing_references_and_incomplete_coverage(database):
    change(database, "DELETE FROM index_reference_eod WHERE trade_date BETWEEN '2026-12-30' AND '2027-01-05'")
    change(database, "UPDATE ingest_coverage SET is_complete=0 WHERE dataset='methodology'")
    check = audit(database, 0)["checks"]["CHK06"]
    assert check["status"] == "WARN"
    assert check["metrics"]["pit"]["compared"] == 12
    assert check["metrics"]["pit"]["missing"] == [["2026-12-30", "2027-01-05"]]
    assert any("methodology" in warning for warning in check["warnings"])


def test_missing_database_is_not_created(tmp_path):
    path = tmp_path / "absent.sqlite3"
    assert main(["validate", "--db-path", str(path)]) == 2
    assert not path.exists()


def test_collect_requires_network_permission_and_validates_zip(monkeypatch, tmp_path):
    original = (SEEDS.parent / "reference/COTAHIST_D03062024.ZIP").read_bytes()
    urls = []

    def download(url, timeout):
        urls.append(url)
        return io.BytesIO(original)

    monkeypatch.setattr("ibovespa_eod.ingest.online.urlopen", download)
    args = ["collect", "--as-of", "2024-06-03", "--local", str(tmp_path)]
    with pytest.raises(SystemExit):
        main([*args, "--offline"])
    assert not urls
    assert main(args) == 0
    assert urls[0].endswith("COTAHIST_D03062024.ZIP")
    assert next(tmp_path.rglob("*.ZIP")).read_bytes() == original
    assert main(["collect", "--as-of", "2024-06-04", "--local", str(tmp_path)]) == 2
    assert len(list(tmp_path.rglob("*.ZIP"))) == 1
