"""Read back the final Parquet. Check daily accrued interest in integer kopecks."""

from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
import pyarrow.parquet as pq

D = Path(__file__).resolve().parents[1] / "data"
a = pq.read_table(D / "clean/collateral.parquet").to_pylist()
assert Counter(x["status"] for x in a) == dict(
    scheduled=70, close=2280, intraday_last=2
)
assert len({(x["instrument_id"], x["value_date"], x["series_id"]) for x in a}) == len(a)
assert all(
    x["haircut"] is None and x["quantity_units"] is None and x["snapshot_only"]
    for x in a
)
for sid, n, cutoff in [
    ("SU26238RMFS4", 1385, "501.25"),
    ("SU26243RMFS4", 895, "636.95"),
]:
    rows = [x for x in a if x["instrument_id"] == sid]
    flows = {x["value_date"]: x for x in rows if x["status"] == "scheduled"}
    closes = {x["value_date"]: x for x in rows if x["status"] == "close"}
    assert len(closes) == n and closes[date(2024, 12, 13)]["value"] == Decimal(cutoff)
    assert sum(x["principal_rub"] for x in flows.values()) == 1000

    def remaining(day):
        return sum(x["value"] for d, x in flows.items() if d > day)

    for day, f in flows.items():
        assert (
            remaining(day - timedelta(days=1)) - remaining(day)
            == f["coupon_rub"] + f["principal_rub"]
        )
        if day <= max(closes):
            assert closes[day]["accrued_rub"] == 0
    assert remaining(max(flows)) == 0
    for x in rows:
        if x["status"] == "scheduled":
            continue
        assert (
            x["dirty_rub"]
            == x["value"]
            == x["face_value_rub"] * x["clean_pct"] / 100 + x["accrued_rub"]
        )
        if x["status"] == "intraday_last":
            assert x["value_date"] in closes and x["settlement_date"] >= x["value_date"]
            continue
        day = x["value_date"]
        start = x["coupon_start"]
        end = min(d for d in flows if d > day)
        days = (end - start).days
        kopecks = int(flows[end]["coupon_rub"] * 100)
        assert (2 * kopecks * (day - start).days + days) // (2 * days) == 100 * x[
            "accrued_rub"
        ]
        assert x["available_ts"] >= x["vendor_fetched_ts"]
    assert sum(x["accrual_method"] == "ACCINT" for x in closes.values()) == 2
    print(sid, n, "OK")
