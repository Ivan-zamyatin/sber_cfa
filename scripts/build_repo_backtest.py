"""Reconstruct the December 2024 proxy comparison from checked local inputs."""

import csv, hashlib, io, zipfile
from datetime import datetime, date, timedelta
from decimal import Decimal as D, ROUND_HALF_UP
from pathlib import Path
from zoneinfo import ZoneInfo
import pyarrow as pa
import pyarrow.parquet as pq

root = Path(__file__).resolve().parents[1]
C = root / "data/clean"
M = root / "data/metadata"
archive = root / "data/raw/repo/repo_dec2024_csv.zip"
calendar = root / "data/raw/collateral/ofz_collateral_csv.zip"
tz = ZoneInfo("Europe/Moscow")
hashes = {}
for line in (M / "repo_backtest_inputs.sha256").read_text().splitlines():
    sha, name = line.split("  ", 1)
    p = root / name
    assert hashlib.sha256(p.read_bytes()).hexdigest() == sha
    hashes[p] = sha
assert set(hashes) == {
    archive,
    calendar,
    C / "overnight.parquet",
    C / "collateral.parquet",
    C / "collateral_stress.parquet",
}


def load(path):
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None
        return {
            n[:-4]: list(csv.DictReader(io.StringIO(z.read(n).decode("utf-8-sig"))))
            for n in z.namelist()
            if n.endswith(".csv")
        }


files = load(archive)


def save(name, rows):
    with (M / f"repo_backtest_{name}.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)


def check(x, y, tol="0.000001"):
    assert abs(D(str(x)) - D(str(y))) < D(tol), (x, y)


def cents(x):
    return x.quantize(D("0.01"), rounding=ROUND_HALF_UP)


def index(rows, k):
    a = {x[k]: x for x in rows}
    assert len(a) == len(rows)
    return a


dt = date.fromisoformat
start, end = dt("2024-12-13"), dt("2025-01-13")
hs, he = dt("2024-12-28"), dt("2025-01-09")
n = (end - start).days
nom = D(10**9)
(cal,) = [
    r
    for r in load(calendar)["repo_legs"]
    if r["Режим"] == "КСУ безадресное, 1 день" and dt(r["leg_1"]) == hs
]
assert dt(cal["leg_2"]) == he and int(cal["calendar_days"]) == (he - hs).days == 12
trades = files["holiday_trades"]
assert len(index(trades, "deal_id")) == 20 and {r["fund"] for r in trades} == {
    "TMON",
    "TPAY",
}
for r in trades:
    assert (
        dt(r["leg_start"]),
        dt(r["leg_end"]),
        int(r["calendar_days"]),
        r["isin"],
    ) == (hs, he, 12, "RU000A0JW4Z1")
    assert D(r["reported_amount_rub"]) > 0
weight = sum(D(r["reported_amount_rub"]) for r in trades)
holiday = sum(D(r["reported_amount_rub"]) * D(r["repo_rate"]) for r in trades) / weight
overnight = index(pq.read_table(C / "overnight.parquet").to_pylist(), "trade_date")
rates = index(files["market_rates"], "date")
for i in range(12):
    d = hs + timedelta(days=i)
    assert (
        not rates.get(str(d), {}).get("rusfar_on_rate")
        and overnight.get(d, {}).get("rusfar_on") is None
    )
fixed = D(rates[str(start)]["rusfar_1m_rate"])
check(fixed, overnight[start]["rusfar_1m"], "1e-12")
stamp = datetime.fromtimestamp(archive.stat().st_mtime, tz)
available = max(
    stamp,
    datetime.fromtimestamp(calendar.stat().st_mtime, tz),
    max(x["available_ts"] for d, x in overnight.items() if start <= d < end),
)
rows = []


def leg(strategy, no, a, b, rate, kind, member, link):
    days = (b - a).days
    interest = nom * rate * days / 365
    rows.append(
        dict(
            series_id="repo." + strategy + ".interest",
            instrument_id="RUB_KSU",
            strategy=strategy,
            leg_no=no,
            leg_start=a,
            leg_end=b,
            calendar_days=days,
            value_date=a,
            rate_used=rate.quantize(D("1e-18")),
            rate_type=kind,
            day_count="ACT/365F",
            borrowed_rub=int(nom),
            interest_rub=interest.quantize(D("1e-10")),
            value=cents(interest),
            unit="RUB",
            status="ex_post_proxy" if strategy == "roll" else "fixed_proxy",
            source=str(archive.relative_to(root / "data")) + "!" + member + ".csv",
            reference_url=link,
            vintage=hashes[archive],
            ingested_ts=stamp,
            available_ts=available,
            snapshot_only=True,
            holiday_trade_count=len(trades) if a == hs else None,
        )
    )
    return interest


cursor = start
weighted = D(0)
for i, r in enumerate(files["repo_legs"], 1):
    a, b = dt(r["leg_start"]), dt(r["leg_end"])
    assert (
        int(r["leg_no"]) == i
        and a == cursor < b
        and (b - a).days == int(r["calendar_days"])
    )
    if a == hs:
        assert b == he
        rate, kind, member = holiday, "fund_sample", "holiday_trades"
    else:
        rate = D(rates[str(a)]["rusfar_on_rate"])
        check(rate, overnight[a]["rusfar_on"], "1e-12")
        kind, member = "rusfar_on", "market_rates"
    check(rate, r["rate_used"], "1e-14")
    check(leg("roll", i, a, b, rate, kind, member, r["Источник"]), r["interest_rub"])
    weighted += rate * (b - a).days
    cursor = b
assert (
    cursor == end and len(rows) == 14 and sum(x["leg_start"] == hs for x in rows) == 1
)
fixed_cost = leg(
    "fixed",
    1,
    start,
    end,
    fixed,
    "rusfar_1m",
    "market_rates",
    rates[str(start)]["Источник"],
)


def compare(w, r):
    cost = nom * w / 365
    result = dict(
        break_even_rate=w / n,
        roll_cost_rub=cost,
        fixed_cost_rub=fixed_cost,
        fixed_minus_roll_rub=fixed_cost - cost,
    )
    for k, v in result.items():
        check(v, r[k], "1e-14" if k.endswith("rate") else "0.000001")
    return {k: cents(v) if k.endswith("_rub") else v for k, v in result.items()}


(comp,) = files["comparison"]
assert (
    dt(comp["start_date"]),
    dt(comp["end_date"]),
    int(comp["days"]),
    D(comp["borrowed_rub"]),
) == (start, end, n, nom)
check(holiday, comp["holiday_sample_rate"], "1e-14")
check(fixed, comp["fixed_quote_proxy_rate"], "1e-14")
summary = dict(
    start=start,
    end=end,
    days=n,
    principal_rub=nom,
    holiday_sample_rate=holiday,
    fixed_proxy_rate=fixed,
    **compare(weighted, comp),
)
sensitivity = []
for r in files["holiday_sensitivity"]:
    h = D(r["holiday_rate"])
    sensitivity.append(
        dict(type="holiday_rate", input=h, **compare(weighted + 12 * (h - holiday), r))
    )
for r in files["asof_scenarios"]:
    bp = int(r["delta_key_bp"])
    pre = D(rates[str(start)]["rusfar_on_rate"])
    post = pre + D(bp) / 10000
    assert (int(r["pre_days"]), int(r["post_days"])) == (10, 21)
    check(pre, r["pre_overnight_rate"], "1e-14")
    check(post, r["post_overnight_rate"], "1e-14")
    sensitivity.append(
        dict(type="key_change_bp", input=bp, **compare(pre * 10 + post * 21, r))
    )
assert len(sensitivity) == 8
closes = {
    (x["instrument_id"], x["value_date"]): x["dirty_rub"]
    for x in pq.read_table(C / "collateral.parquet").to_pylist()
    if x["status"] == "close"
}
qty = {
    x["instrument_id"]: x["required_qty"]
    for x in pq.read_table(C / "collateral_stress.parquet").to_pylist()
    if not x["clean_shock"] and x["haircut_assumption"] == D(".2")
}
coverage = []
for r in files["collateral_proxy"]:
    sid, d = r["secid"], dt(r["date"])
    v = closes[sid, d]
    assert (
        start <= d <= end
        and qty[sid] == int(r["initial_qty"])
        and D(r["haircut_assumption"]) == D(".2")
    )
    check(v, r["dirty_model_rub"])
    capacity = v * qty[sid] * D(".8")
    gap = max(0, nom - capacity)
    check(capacity, r["capacity_proxy_rub"])
    check(capacity - nom, r["headroom_rub"])
    check(gap, r["principal_shortfall_rub"])
    coverage.append(
        dict(
            date=d,
            secid=sid,
            quantity=qty[sid],
            haircut="0.2",
            capacity_rub=cents(capacity),
            shortfall_rub=cents(D(gap)),
        )
    )
assert len({(x["date"], x["secid"]) for x in coverage}) == len(coverage) == 38
table = pa.Table.from_pylist(
    rows, schema=pa.schema([(k, pa.array([r[k] for r in rows]).type) for k in rows[0]])
)
for k in ("event_ts", "published_ts"):
    table = table.append_column(k, pa.nulls(len(rows), pa.timestamp("us", tz=tz.key)))
for k in ("fee_rub", "bank_spread", "fixed_quote"):
    table = table.append_column(k, pa.nulls(len(rows), pa.float64()))
out = C / "repo_backtest.parquet"
tmp = out.with_suffix(".tmp")
pq.write_table(table, tmp, compression="zstd")
assert pq.read_table(tmp).equals(table)
save("summary", [summary])
save("sensitivity", sensitivity)
save("collateral", coverage)
tmp.replace(out)
print(summary)
