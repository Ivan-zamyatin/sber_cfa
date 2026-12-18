"""Reproduce the single-issue OFZ scenarios. Monetary inputs are per bond."""

import csv
import hashlib
import io
import zipfile
from datetime import date, datetime
from decimal import Decimal as D, ROUND_CEILING, ROUND_HALF_UP
from itertools import product
from pathlib import Path
from zoneinfo import ZoneInfo
import pyarrow as pa
import pyarrow.parquet as pq
from check_collateral_stress import verify

root = Path(__file__).resolve().parents[1]
data = root / "data"
meta = data / "metadata"
archive = data / "raw/collateral/ofz_collateral_csv.zip"
base = data / "clean/collateral.parquet"
out = data / "clean/collateral_stress.parquet"
tz = ZoneInfo("Europe/Moscow")
sha = hashlib.sha256(archive.read_bytes()).hexdigest()
assert sha == (meta / "collateral_inputs.sha256").read_text().split()[0]
base_sha = hashlib.sha256(base.read_bytes()).hexdigest()
stamp = datetime.fromtimestamp(archive.stat().st_mtime, tz)
day = date(2024, 12, 13)
prices = pq.read_table(
    base, filters=[("status", "=", "close"), ("value_date", "=", day)]
).to_pylist()
assert len(prices) == 2
by_id = {x["instrument_id"]: x for x in prices}
with zipfile.ZipFile(archive) as z:
    assert z.testzip() is None
    raw = z.read("stress.csv")
source = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
expected = set(
    product(by_id, [D(0), D("-.05"), D("-.10")], [D(".1"), D(".2"), D(".3")])
)
assert len(source) == len(expected) == 18


def cash(v):
    return v.quantize(D("0.01"), rounding=ROUND_HALF_UP)


def minimum(amount, unit):
    return int((amount / unit).to_integral_value(rounding=ROUND_CEILING))


rows = []
for r in source:
    sid = r["secid"]
    b = by_id[sid]
    assert (
        b["isin"] == r["isin"]
        and b["price_source"] == "MOEX_ISS"
        and b["accrual_method"] == "ACCINT"
    )
    assert date.fromisoformat(r["trade_date"]) == day
    shock, h = D(r["clean_shock"]), D(r["haircut_assumption"])
    expected.remove((sid, shock, h))
    amount = D(r["funding_rub"])
    assert amount == 10**9
    clean = b["face_value_rub"] * b["clean_pct"] / 100
    acc = b["accrued_rub"]
    dirty = clean + acc
    assert dirty == b["dirty_rub"] == b["value"]
    stressed = clean * (1 + shock) + acc
    capacity = stressed * (1 - h)
    initial = minimum(amount, dirty * (1 - h))
    qty = minimum(amount, capacity)
    gap = max(D(0), amount - initial * capacity)
    fields = dict(
        base_dirty_rub=cash(dirty),
        stress_dirty_rub=cash(stressed),
        capacity_per_bond_rub=cash(capacity),
        funding_rub=cash(amount),
        min_stress_market_value_rub=cash(amount / (1 - h)),
        required_qty=qty,
        required_base_market_value_rub=cash(qty * dirty),
        unshocked_min_qty=initial,
        stress_shortfall_rub=cash(gap),
    )
    for k, v in fields.items():
        assert D(r[k]) == v, (sid, shock, h, k, r[k], v)
    rows.append(
        dict(
            series_id="ofz.stress_shortfall",
            instrument_id=sid,
            isin=r["isin"],
            value_date=day,
            value=cash(gap),
            unit="RUB",
            status="scenario",
            snapshot_only=True,
            source=str(archive.relative_to(data)) + "!stress.csv",
            vintage=sha,
            base_sha256=base_sha,
            price_source=b["source"],
            ingested_ts=stamp,
            available_ts=max(stamp, b["available_ts"]),
            clean_shock=shock,
            haircut_assumption=h,
            base_clean_pct=b["clean_pct"],
            base_accrued_rub=acc,
            **fields,
            stress_dirty_exact_rub=stressed,
            capacity_exact_rub=capacity,
            additional_qty=qty - initial,
            headroom_after_topup_rub=cash(qty * capacity - amount),
        )
    )
assert not expected
table = pa.Table.from_pylist(rows)
for k in ("published_ts", "event_ts"):
    table = table.append_column(k, pa.nulls(len(rows), pa.timestamp("us", tz=tz.key)))
table = table.sort_by(
    [
        ("instrument_id", "ascending"),
        ("clean_shock", "descending"),
        ("haircut_assumption", "ascending"),
    ]
)
tmp = out.with_suffix(".tmp")
pq.write_table(table, tmp, compression="zstd")
assert pq.read_table(tmp).equals(table)
verify(tmp)
with (meta / "collateral_stress_check.csv").open("w", newline="") as f:
    fields = "instrument_id clean_shock haircut_assumption unshocked_min_qty required_qty additional_qty stress_shortfall_rub capacity_exact_rub headroom_after_topup_rub".split()
    writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    writer.writerows(table.to_pylist())
tmp.replace(out)
