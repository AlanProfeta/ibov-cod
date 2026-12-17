import csv
import hashlib
import json
import shutil
import sqlite3
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import pytest

from ibovespa_eod.cli import main
from ibovespa_eod.config import parse_args
from ibovespa_eod.pipeline import run
from ibovespa_eod.storage.sqlite import connect

SEEDS = Path(__file__).parents[1] / "fixtures/incremental"
FIRST = "2026-12-16"
LAST = "2027-01-30"
DIRTY = "2026-12-15"
SWITCH = "2027-01-04"
DAYS = tuple(sorted(
    row["trade_date"] for path in (SEEDS / "reference").glob("sessions*.csv")
    for row in csv.DictReader(path.read_text(encoding="utf-8").splitlines())
))


def options(local, command, cutoff=LAST, *args, seeds=SEEDS):
    return [command, "--as-of", cutoff, "--offline", "--seeds", str(seeds),
            "--local", str(local), "--lookback", "2", *args]


def execute(local, command, cutoff=LAST, *args, seeds=SEEDS):
    return run(parse_args(options(local, command, cutoff, *args, seeds=seeds)))


def read(local, sql, *params):
    with closing(connect(local / "ibovespa.sqlite3")) as db:
        return [dict(r) for r in db.execute(sql, params)]


def series(local):
    return read(local, "SELECT * FROM index_eod ORDER BY view,trade_date")


def positions(local):
    return read(local, "SELECT * FROM index_position_eod ORDER BY view,trade_date,instrument_id")


def markers(local):
    return read(local, "SELECT * FROM pipeline_state ORDER BY view")


def test_incremental_only_missing_and_dirty_suffix(tmp_path):
    seeds = shutil.copytree(SEEDS, tmp_path / "seeds")
    first = execute(tmp_path, "bootstrap", FIRST, seeds=seeds)
    assert len(DAYS) == 15 and first.price_dates == DAYS[:4]
    assert first.calculated == {"pit": DAYS[:4], "revised": DAYS[:4]}
    assert len(read(tmp_path, "SELECT * FROM session")) == 4
    assert len(read(tmp_path, "SELECT * FROM index_reference_eod")) == 2
    assert len(read(tmp_path, "SELECT * FROM price_eod_version")) == 16
    assert [r["revision_id"] for r in read(tmp_path, "SELECT * FROM corporate_event_version")] == ["r1"]
    before = series(tmp_path)
    assert len(before) == 8
    assert {r["points"] for r in before if r["trade_date"] == DIRTY} == {"124837.81"}
    # As partições já importadas não precisam estar novamente na origem.
    for day in DAYS[:4]:
        year, month, date = day.split("-")
        (seeds / f"prices/COTAHIST_D{date}{month}{year}.TXT").unlink()

    update = execute(tmp_path, "update", seeds=seeds)
    assert update.price_dates == DAYS[4:]
    assert len(read(tmp_path, "SELECT * FROM session")) == 15
    assert len(read(tmp_path, "SELECT * FROM index_reference_eod")) == 15
    assert update.calculated == {"pit": DAYS[4:], "revised": DAYS[2:]}
    after = series(tmp_path)
    assert [r for r in after if r["view"] == "pit" and r["trade_date"] <= FIRST] == before[:4]
    assert [r["inputs_sha256"] for r in after[15:17]] == [r["inputs_sha256"] for r in before[4:6]]
    corrected = {r["view"]: r for r in after if r["trade_date"] == DIRTY}
    assert corrected["pit"]["points"] == "124837.81"
    assert corrected["revised"]["points"] == "125038.07"
    for view, rev in [("pit", "r1"), ("revised", "r2")]:
        assert json.loads(corrected[view]["versions"])["events"]["DIV01"]["revision_id"] == rev
    states = markers(tmp_path)
    assert len(states) == 2
    assert all(s["last_contiguous_date"] == DAYS[-1] and s["state_revision"] == 2 for s in states)
    again = execute(tmp_path, "update", seeds=seeds)
    assert again.imported == 0 and again.calculated == {"pit": (), "revised": ()}
    assert series(tmp_path) == after and markers(tmp_path) == states


def test_incremental_matches_fresh_rebuild_every_column(tmp_path):
    incremental, fresh = tmp_path / "inc", tmp_path / "fresh"
    assert main(options(incremental, "bootstrap", FIRST)) == 0
    assert main(options(incremental, "update")) == 0
    assert main(options(fresh, "rebuild", LAST, "--from", DAYS[0])) == 0
    actual, expected = series(incremental), series(fresh)
    assert len(actual) == len(expected) == 30
    assert all(Decimal(a["points"]) - Decimal(b["points"]) == 0
               for a, b in zip(actual, expected, strict=True))
    assert actual == expected
    assert positions(incremental) == positions(fresh)
    official = read(fresh, "SELECT * FROM index_reference_eod ORDER BY trade_date")
    assert [Decimal(r["points"]) for r in actual if r["view"] == "revised"] == [
        Decimal(r["official_close"]) for r in official
    ]
    partial = execute(incremental, "rebuild", LAST, "--from", SWITCH)
    assert partial.calculated == {"pit": DAYS[-3:], "revised": DAYS[-3:]}
    assert series(incremental) == expected and positions(incremental) == positions(fresh)


@pytest.mark.parametrize("view", ["pit", "revised"])
def test_exact_continuity_at_rebalance(tmp_path, view):
    execute(tmp_path, "bootstrap", LAST, "--view", view.upper())
    rows = series(tmp_path)
    assert len(rows) == 15 and rows[0]["daily_return"] is None
    old, new = rows[11:13]
    assert new["trade_date"] == SWITCH and new["daily_return"] == "0"
    assert old["points"] == new["points"] and old["divisor"] != new["divisor"]
    holdings = {r["instrument_id"]: (r["theoretical_quantity"], r["reference_price"])
                for r in positions(tmp_path) if r["trade_date"] == SWITCH}
    assert holdings == {"P1": ("2200000", "19.6"), "V1": ("900000", "61.7"),
                        "I1": ("1000000", "32")}
    assert "O1" in json.loads(old["versions"])["prices"]
    base = sum(Decimal(q) * Decimal(p) for q, p in holdings.values())
    assert base == Decimal(new["portfolio_value"])
    # Comparação inteira dos níveis antes do arredondamento, sem tolerância.
    a, b = json.loads(old["versions"]), json.loads(new["versions"])
    assert int(base) * int(b["G"]) * int(a["F"]) == (
        int(old["portfolio_value"]) * int(a["G"]) * int(b["F"])
    )


def test_atomic_failure_in_second_view_and_retry(tmp_path):
    execute(tmp_path, "bootstrap", FIRST)
    before = series(tmp_path), positions(tmp_path), markers(tmp_path)
    with closing(connect(tmp_path / "ibovespa.sqlite3")) as db:
        db.execute("""CREATE TRIGGER fail_publish BEFORE INSERT ON index_position_eod
                      WHEN NEW.view='revised' AND NEW.trade_date='2027-01-04'
                      BEGIN SELECT RAISE(ABORT, 'falha simulada'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="falha simulada"):
        execute(tmp_path, "update")
    assert (series(tmp_path), positions(tmp_path), markers(tmp_path)) == before
    assert len(read(tmp_path, "SELECT * FROM price_eod_version")) == 16
    assert not read(tmp_path, "SELECT * FROM corporate_event_version WHERE revision_id='r2'")
    with closing(connect(tmp_path / "ibovespa.sqlite3")) as db:
        db.execute("DROP TRIGGER fail_publish")
    assert execute(tmp_path, "update").price_dates == DAYS[4:]


def test_missing_quote_stops_publication(tmp_path):
    seeds = shutil.copytree(SEEDS, tmp_path / "seeds")
    path = seeds / "manifest.csv"
    lines = path.read_text().splitlines()
    path.write_text("\n".join(line for line in lines if "D18122026" not in line), encoding="utf-8")
    execute(tmp_path, "bootstrap", FIRST, seeds=seeds)
    with pytest.raises(ValueError, match="2026-12-18: fechamento ausente"):
        execute(tmp_path, "update", seeds=seeds)
    assert all(row["last_contiguous_date"] == FIRST for row in markers(tmp_path))


def test_moved_revision_invalidates_both_dates(tmp_path):
    seeds = shutil.copytree(SEEDS, tmp_path / "seeds")
    execute(tmp_path, "bootstrap", FIRST, seeds=seeds)
    file = seeds / "events/div-r2.csv"
    original = file.read_bytes()
    moved = original.replace(b"2026-12-15", b"2026-12-17")
    file.write_bytes(moved)
    path = seeds / "manifest.csv"
    text = path.read_text().replace(hashlib.sha256(original).hexdigest(),
                                    hashlib.sha256(moved).hexdigest())
    path.write_text(text.replace("div-r2.csv,B3_SIM_2B,2026-12-15,2026-12-15",
                                 "div-r2.csv,B3_SIM_2B,2026-12-17,2026-12-17"), encoding="utf-8")
    change = execute(tmp_path, "update", seeds=seeds)
    assert change.calculated["revised"][0] == DIRTY
    rows = [r for r in series(tmp_path) if r["view"] == "revised"]
    assert not json.loads(rows[2]["versions"])["events"]
    assert json.loads(rows[4]["versions"])["events"]["DIV01"]["revision_id"] == "r2"
    execute(tmp_path / "fresh", "rebuild", seeds=seeds)
    assert series(tmp_path) == series(tmp_path / "fresh")


def test_late_arrival_same_cutoff_detected_by_lookback(tmp_path):
    seeds = shutil.copytree(SEEDS, tmp_path / "seeds")
    path = seeds / "manifest.csv"
    original = path.read_bytes()
    path.write_bytes(b"".join(r for r in original.splitlines(True) if b"div-r2.csv" not in r))
    execute(tmp_path, "bootstrap", LAST, seeds=seeds)
    before = series(tmp_path)
    path.write_bytes(original)
    # Sem avanço do cursor de publicação, só a reconciliação vê a chegada tardia.
    update = execute(tmp_path, "update", LAST, "--lookback", "13", seeds=seeds)
    assert update.imported == 1 and not update.price_dates
    assert update.calculated == {"pit": (), "revised": DAYS[2:]}
    assert before[:15] == series(tmp_path)[:15]
    execute(tmp_path / "fresh", "rebuild", seeds=seeds)
    assert series(tmp_path) == series(tmp_path / "fresh")


def test_partial_rebuild_requires_unaffected_prefix(tmp_path):
    execute(tmp_path, "bootstrap", "2027-01-06")
    before = series(tmp_path)
    with pytest.raises(ValueError, match="rebuild --from 2026-12-15"):
        execute(tmp_path, "rebuild", LAST, "--from", SWITCH)
    assert series(tmp_path) == before
    execute(tmp_path, "rebuild", LAST, "--from", DIRTY)
    execute(tmp_path / "fresh", "rebuild")
    assert series(tmp_path) == series(tmp_path / "fresh")
