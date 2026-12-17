"""Auditoria de uma fotografia SQLite. O banco original é aberto só para leitura."""

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from decimal import Context, Decimal as D, localcontext
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from .clock import SAO_PAULO, now_utc, parse_as_of, timestamp
from .config import Config
from .ingest import canonical
from .pipeline import run
from .storage.inputs import load_inputs
from .storage.sqlite import pit_rows


@dataclass
class Check:
    title: str
    summary: str = ""
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    @property
    def status(self) -> str:
        return "FAIL" if self.errors else "WARN" if self.warnings else "PASS"


def _require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def _number(text: str) -> D:
    value = D(text)
    _require(value.is_finite() and value > 0, f"valor não positivo ou inválido {text}")
    return value


def _ranges(days: list[str], missing: set[str]) -> list[list[str]]:
    ranges = []
    previous = None
    for day in days:
        if day in missing:
            if previous is None:
                ranges.append([day, day])
            else:
                ranges[-1][1] = day
            previous = day
        else:
            previous = None
    return ranges


def _continuity(check, view, sessions, rows, marker):
    expected = {r["trade_date"] for r in sessions}
    actual = {r["trade_date"] for r in rows}
    check.metrics[view] = {"expected": len(expected), "recorded": len(actual),
                           "missing": sorted(expected - actual), "extra": sorted(actual - expected)}
    if not expected or expected != actual:
        check.errors.append(f"{view}: calendário vazio ou divergente {check.metrics[view]}")
    if not marker or not actual or marker["last_contiguous_date"] != max(actual):
        check.errors.append(f"{view}: marcador ausente ou incompatível com a série")
    check.summary = " | ".join(f"{k} {v['recorded']}/{v['expected']}" for k, v in check.metrics.items())


def _ratio(versions):
    return Fraction(_number(versions["F"])) / Fraction(_number(versions["G"]))


def _decimal50(value):
    with localcontext(Context(prec=50)):
        return D(value.numerator) / D(value.denominator)


def _published(level: Fraction) -> D:
    """HALF_UP sobre o nível positivo exato, antes de arredondar o divisor."""
    cents = level * 100
    return D((2 * cents.numerator + cents.denominator) // (2 * cents.denominator)) / 100


def _rebalance(previous, row, positions):
    """Prova independente com razões exatas formadas a partir dos decimais persistidos."""
    old = json.loads(previous["versions"])
    new = json.loads(row["versions"])
    _require(new["members"] and set(positions) == set(new["members"]) == set(new["prices"]),
             "composição incompatível")
    base = close = Fraction(0)
    for asset, (q, ref) in positions.items():
        cash, factor = Fraction(0), Fraction(1)
        for event in new["events"].values():
            if event["instrument_id"] != asset or event["status"] == "cancelled":
                continue
            if event["event_type"] in ("dividend", "jcp"):
                cash += Fraction(D(event["amount"]))
            elif event["event_type"] in ("split", "reverse_split"):
                factor *= Fraction(_number(event["ratio"]))
            else:
                raise ValueError("evento sem regra")
        if new["rules"]["cash_unit"] == "post":
            cash *= factor
        qty = Fraction(_number(new["members"][asset]))
        if new["rules"]["quantities"] == "pre":
            qty *= factor
        source = old["prices"] if asset in old["prices"] else new["entrants"]
        x = (Fraction(_number(source[asset]["unit_close"])) - cash) / factor
        _require(qty == _number(q) and _decimal50(x) == _number(ref),
                 f"quantidade ou referência ex incompatível para {asset}")
        base += qty * x
        close += qty * Fraction(_number(new["prices"][asset]["unit_close"]))
    level = Fraction(_number(previous["portfolio_value"])) / _ratio(old)
    _require(_number(previous["divisor"]) == _decimal50(_ratio(old))
             and _number(row["divisor"]) == _decimal50(_ratio(new)), "divisor divergente do par F/G")
    _require(base / _ratio(new) == level, "salto na transição da carteira")
    _require(close == _number(row["portfolio_value"]), "valor da carteira divergente")
    change = close / base - 1
    _require(round(change, 12) == D(row["daily_return"]), "retorno não explicado pelos preços")
    _require(_published(level) == _number(previous["points"]) and
             _published(level * (1 + change)) == _number(row["points"]),
             "variação dos pontos não explicada pelos preços")


def _reconcile(row, positions, metrics):
    versions = json.loads(row["versions"])
    value, divisor, points = map(_number, (row["portfolio_value"], row["divisor"], row["points"]))
    true_divisor = _ratio(versions)
    _require(divisor == _decimal50(true_divisor), "divisor incompatível com F/G")
    _require(positions and positions.keys() == versions["prices"].keys(), "posições incompletas")
    reconstructed = sum(Fraction(_number(q)) * Fraction(_number(versions["prices"][a]["unit_close"]))
                        for a, (q, _) in positions.items())
    _require(reconstructed == value, "soma das posições incompatível")
    tolerance = D("0.000001")
    raw = value / divisor
    delta = abs(raw - points)
    metrics["max_raw_difference"] = max(delta, metrics["max_raw_difference"])
    metrics["raw_above_tolerance"] += int(delta > tolerance)
    _require(abs(raw - _decimal50(Fraction(value) / true_divisor)) <= tolerance,
             "quociente bruto diverge do valor exato")
    published = _published(Fraction(value) / true_divisor)
    error = abs(published - points)
    metrics["max_published_difference"] = max(error, metrics["max_published_difference"])
    _require(error <= tolerance, "pontos incompatíveis com V/D publicado")


def _pit(db, row, session, previous, positions, limit):
    day = row["trade_date"]
    cutoff = parse_as_of(row["as_of"])
    _require(cutoff == min(parse_as_of(day), limit), "corte PIT incompatível")
    versions = json.loads(row["versions"])
    prev_day = previous["trade_date"] if previous else None
    prior = set(json.loads(previous["versions"])["prices"]) if previous else set()
    # Refaz a seleção com o corte real, sem confiar nas datas do JSON gravado.
    inputs = load_inputs(db, session, cutoff, prev_day, prior)
    expected = json.loads(json.dumps(inputs.versions))
    for key, value in expected.items():
        _require(versions[key] == value, f"{key}: revisão ausente, futura ou divergente")
    _require(positions.keys() == inputs.closes.keys(), "ativos PIT divergentes")
    for prices, trade_date in ((versions["prices"], day), (versions["entrants"], prev_day)):
        for asset, price in prices.items():
            match = db.execute(
                """SELECT p.published_at, i.published_at, a.published_at, s.published_at,
                          a.ticker, a.isin, p.raw_close, p.quotation_factor
                   FROM price_eod_version p JOIN instrument i USING(instrument_id)
                   JOIN source_artifact s ON s.source=p.source AND s.file_sha256=p.file_sha256
                   JOIN instrument_alias_version a ON a.instrument_id=p.instrument_id
                   WHERE p.instrument_id=? AND p.trade_date=? AND p.source=? AND p.revision_id=?
                     AND a.market='010' AND a.valid_from<=p.trade_date
                     AND (a.valid_to IS NULL OR a.valid_to>=p.trade_date)
                     AND a.published_at<=p.published_at
                   ORDER BY a.published_at DESC,a.revision_id DESC LIMIT 1""",
                (asset, trade_date, price["source"], price["revision_id"]),
            ).fetchone()
            _require(match is not None and all(t and parse_as_of(t) <= cutoff for t in match[:4]),
                     f"publicação de preço, cadastro ou alias inválida para {asset}")
            # O identificador do COTAHIST vincula a cotação ao alias realmente usado.
            source = f"{match[4]}|{match[5]}|{trade_date}|{match[6]}|{match[7]}|{match[0]}"
            _require(hashlib.sha256(source.encode()).hexdigest() == price["revision_id"],
                     f"identidade ou revisão de preço divergente para {asset}")


def _financial_checks(db, checks, view, sessions, rows, limit):
    calendar = {s["trade_date"]: s for s in sessions}
    rebalance, reconciliation, pit = (checks[k] for k in ("CHK02", "CHK03", "CHK04"))
    metrics = reconciliation.metrics
    transitions = rebalance.metrics[view] = []
    previous = None
    for row in rows:
        day = row["trade_date"]
        pos = {a: (q, p) for a, q, p in db.execute(
            """SELECT instrument_id,theoretical_quantity,reference_price FROM index_position_eod
               WHERE index_id='IBOV' AND view=? AND trade_date=?""", (view, day))}
        def inspect(check, action):
            try:
                action()
            except (ValueError, TypeError, KeyError, IndexError, ArithmeticError) as error:
                check.errors.append(f"{view} {day}: {error}")

        def transition():
            meta = json.loads(row["versions"])
            if meta["portfolio"] != json.loads(previous["versions"])["portfolio"]:
                transitions.append(day)
                _rebalance(previous, row, pos)

        if previous:
            inspect(rebalance, transition)
        metrics["rows"] += 1
        inspect(reconciliation, lambda: _reconcile(row, pos, metrics))
        if view == "pit":
            pit.metrics["rows"] += 1
            inspect(pit, lambda: _pit(db, row, calendar[day], previous, pos, limit))
        previous = row


def _hashes(db):
    result = {}
    for table, order in (("pipeline_state", "index_id,view"), ("index_eod", "index_id,view,trade_date")):
        digest = hashlib.sha256()
        for row in db.execute(f"SELECT * FROM {table} ORDER BY {order}"):
            digest.update(json.dumps(tuple(row), separators=(",", ":")).encode() + b"\n")
        result[table] = digest.hexdigest()
    return result


def _idempotence(db, config, markers, check):
    """Repetir o comando real em um backup, inclusive quando a repetição falhar."""
    before = _hashes(db)
    check.metrics["before"] = before
    with TemporaryDirectory() as temp:
        local = Path(temp)
        copy = local / "audit.sqlite3"
        with closing(sqlite3.connect(copy)) as clone:
            db.backup(clone)
        seeds = config.seeds
        if not (seeds / "manifest.csv").exists() and seeds == Path("data/seeds"):
            seeds = local
            (seeds / "manifest.csv").write_text(
                "dataset,path,source,coverage_start,coverage_end,published_at,sha256\n", encoding="utf-8")
        check.metrics["cutoffs"] = {}
        for view, marker in markers.items():
            _require(marker is not None, f"Sem pipeline_state para {view}")
            check.metrics["cutoffs"][view] = marker["as_of"]
        replays = check.metrics["cutoffs"]
        if len(set(replays.values())) == 1:
            replays = {config.view: next(iter(replays.values()))}
        for view, cutoff in replays.items():
            replay = replace(config, local=local, db_path=copy, seeds=seeds, command="update",
                             offline=True, view=view, as_of=parse_as_of(cutoff))
            run(replay)
        with closing(sqlite3.connect(copy)) as clone:
            after = _hashes(clone)
    check.metrics["after"] = after
    check.summary = "SHA-256 antes/depois"
    for table in before:
        if before[table] != after[table]:
            check.errors.append(f"hash de {table} mudou no update")
    if before == after:
        check.summary += " iguais"


def _tracking(db, check, view, sessions, rows, cutoff):
    days = [s["trade_date"] for s in sessions]
    values = {r["trade_date"]: _number(r["points"]) for r in rows}
    refs = {r["trade_date"]: r for r in pit_rows(db, "index_reference_eod", cutoff)
            if r["index_id"] == "IBOV"}
    missing, late = set(), set()
    differences, bps = [], []
    for day in days:
        if day not in refs or day not in values:
            missing.add(day)
            continue
        ref = refs[day]
        if parse_as_of(ref["published_at"]) > parse_as_of(day):
            late.add(day)
        official = _number(ref["official_close"])
        diff = abs(values[day] - official)
        differences.append(diff)
        bps.append(diff * 10000 / official)
    n = len(differences)
    metrics = check.metrics[view] = {
        "compared": n, "expected": len(days),
        "missing": _ranges(days, missing), "published_after_eod": _ranges(days, late),
        "mean_abs_points": sum(differences) / n if n else None,
        "max_abs_points": max(differences, default=None),
        "mean_abs_bps": sum(bps) / n if n else None,
        "max_abs_bps": max(bps, default=None),
    }
    if missing or not days:
        check.warnings.append(f"{view}: sem cobertura comprovada de referência {metrics['missing']}")
    if late and view == "pit":
        check.warnings.append(f"Referência posterior ao pregão, comparação ex post {metrics['published_after_eod']}")
    if n and max(differences):
        check.warnings.append(f"{view}: há diferença em relação à referência")
    if days:
        end = cutoff.astimezone(SAO_PAULO).date()
        last = date.fromisoformat(days[-1])
        if end > last:
            check.warnings.append(f"{view}: calendário sem cobertura comprovada de {last + timedelta(days=1)} a {end}")


def _audit(db, config):
    checks = {
        "CHK01": Check("Calendário"),
        "CHK02": Check("Rebalanceamento"),
        "CHK03": Check("Patrimônio", metrics={"rows": 0, "tolerance": "0.000001",
                                            "max_published_difference": D(0),
                                            "max_raw_difference": D(0), "raw_above_tolerance": 0}),
        "CHK04": Check("Isolamento PIT", metrics={"rows": 0}),
        "CHK05": Check("Idempotência"),
        "CHK06": Check("Tracking error"),
    }
    calendar, balance, equity, pit, repeat, tracking = checks.values()
    views = ("pit", "revised") if config.view == "both" else (config.view,)
    markers = {}
    cutoffs = {}
    integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok" or db.execute("PRAGMA foreign_key_check").fetchone():
        calendar.errors.append("Falha de integridade SQLite ou chave estrangeira")
    for view in views:
        marker = markers[view] = db.execute(
            "SELECT * FROM pipeline_state WHERE index_id='IBOV' AND view=?", (view,)
        ).fetchone()
        limit = parse_as_of(marker["as_of"]) if marker else config.as_of
        cutoff = config.as_of if config.explicit_as_of else limit
        cutoffs[view] = timestamp(cutoff)
        if cutoff < limit:
            calendar.errors.append(f"{view}: corte anterior à publicação, use banco desse corte")
        sessions = db.execute(
            "SELECT * FROM session WHERE is_trading_day=1 AND closes_at<=? ORDER BY trade_date",
            (timestamp(cutoff),)).fetchall()
        rows = db.execute(
            "SELECT * FROM index_eod WHERE index_id='IBOV' AND view=? ORDER BY trade_date",
            (view,)).fetchall()
        _continuity(calendar, view, sessions, rows, marker)
        _financial_checks(db, checks, view, sessions, rows, limit)
        try:
            _tracking(db, tracking, view, sessions, rows, cutoff)
        except (ValueError, ArithmeticError) as exc:
            tracking.errors.append(f"{view}: {exc}")

    count = sum(map(len, balance.metrics.values()))
    balance.summary = f"{count} transições"
    if not count:
        balance.warnings.append("Nenhum rebalanceamento observável")
    equity.summary = f"{equity.metrics['rows']} fechamentos, tolerância 1e-6"
    if not equity.metrics["rows"]:
        equity.errors.append("Sem fechamentos")
    if equity.metrics["raw_above_tolerance"]:
        equity.warnings.append(
            f"{equity.metrics['raw_above_tolerance']} quocientes brutos fora de 1e-6 antes de "
            f"arredondar a 2 casas. Desvio bruto máximo {equity.metrics['max_raw_difference']:.8f} pt")
    pit.summary = f"{pit.metrics['rows']} fechamentos PIT"
    if not pit.metrics["rows"]:
        pit.warnings.append("Sem visão PIT no escopo")
    try:
        _idempotence(db, config, markers, repeat)
    except (sqlite3.Error, OSError, ValueError, TypeError, ArithmeticError, KeyError, IndexError) as exc:
        repeat.errors.append(f"Não foi possível repetir update: {exc}")
    for item in db.execute("""SELECT a.* FROM source_artifact a LEFT JOIN ingest_coverage c
                            ON c.source=a.source AND c.dataset=a.dataset AND c.partition_key=a.source_id
                            WHERE c.is_complete IS NOT 1 ORDER BY a.source_id"""):
        tracking.warnings.append(f"Sem cobertura comprovada em {item['dataset']} "
                                 f"de {item['coverage_start']} a {item['coverage_end']}")
    if db.execute("SELECT 1 FROM source_artifact WHERE source LIKE 'B3_SIM%' LIMIT 1").fetchone():
        tracking.warnings.append("Fontes sintéticas. Sem cobertura comprovada do IBOV real.")
    tracking.summary = "diferenças absolutas por visão"
    return checks, cutoffs


def validate(config: Config) -> int:
    """Saídas 0 para PASS/WARN, 1 para falha de integridade e 2 para erro operacional."""
    path = config.database.resolve(strict=True)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        with localcontext(Context(prec=50)):
            checks, cutoffs = _audit(db, config)
    result = {
        "database": str(config.database), "generated_at": timestamp(now_utc()), "cutoffs": cutoffs,
        "checks": {key: dict(vars(c), status=c.status) for key, c in checks.items()},
        "status": "FAIL" if any(c.errors for c in checks.values()) else
                  "WARN" if any(c.warnings for c in checks.values()) else "PASS",
    }
    report = Path("reports/validation_report.json")
    report.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=report.parent) as tmp:
        file = Path(tmp) / report.name
        file.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=canonical) + "\n",
                        encoding="utf-8")
        file.replace(report)

    print("Código   | Verificação     | Estado | Resultado")
    print("-" * 78)
    for code, check in checks.items():
        print(f"[{code}] | {check.title:15} | {check.status:6} | {check.summary}")
        for message in check.errors[:5]:
            print("  ERRO", message)
        for message in dict.fromkeys(check.warnings):
            print("  ALERTA", message)
    for view, m in checks["CHK06"].metrics.items():
        if m["compared"]:
            print(f"  {view} {m['compared']}/{m['expected']} média/máx. "
                  f"{m['mean_abs_points']:.6f}/{m['max_abs_points']:.6f} pt, "
                  f"{m['mean_abs_bps']:.6f}/{m['max_abs_bps']:.6f} bps")
    print(f"{result['status']} — {report.as_posix()}")
    return int(result["status"] == "FAIL")
