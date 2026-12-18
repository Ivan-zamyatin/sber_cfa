"""Independent daily expansion and exact rational arithmetic."""

import csv, io, zipfile
from datetime import date, timedelta
from fractions import Fraction as F
from pathlib import Path
import pyarrow.parquet as pq

D = Path(__file__).resolve().parents[1] / "data"
a = pq.read_table(D / "clean/repo_backtest.parquet").to_pylist()
start = date(2024, 12, 13)
days = [start + timedelta(days=i) for i in range(31)]
assert len(a) == 15 and len(set((x["strategy"], x["leg_no"]) for x in a)) == 15
assert all(
    x["fee_rub"] is None and x["fixed_quote"] is None and x["borrowed_rub"] == 10**9
    for x in a
)
rates = {
    x["trade_date"]: x for x in pq.read_table(D / "clean/overnight.parquet").to_pylist()
}
with zipfile.ZipFile(D / "raw/repo/repo_dec2024_csv.zip") as z:
    trades = list(
        csv.DictReader(io.StringIO(z.read("holiday_trades.csv").decode("utf-8-sig")))
    )
weights = [int(x["reported_amount_rub"]) for x in trades]
h = sum(w * F(t["repo_rate"]) for w, t in zip(weights, trades)) / sum(weights)
assert (
    min(F(t["repo_rate"]) for t in trades)
    <= h
    <= max(F(t["repo_rate"]) for t in trades)
)
totals = {}
for strategy, count in [("fixed", 1), ("roll", 14)]:
    legs = [x for x in a if x["strategy"] == strategy]
    assert len(legs) == count and sum(x["calendar_days"] for x in legs) == 31
    cost = F(0)
    for d in days:
        (x,) = [x for x in legs if x["leg_start"] <= d < x["leg_end"]]
        if strategy == "fixed":
            v = F(str(rates[start]["rusfar_1m"]))
        elif date(2024, 12, 28) <= d < date(2025, 1, 9):
            assert x["rate_type"] == "fund_sample" and x["holiday_trade_count"] == 20
            v = h
        else:
            v = F(str(rates[x["leg_start"]]["rusfar_on"]))
        assert abs(v - F(x["rate_used"])) < F(1, 10**16)
        cost += v * 10**9 / 365
    assert abs(cost - sum(F(x["interest_rub"]) for x in legs)) < F(1, 10**8)
    totals[strategy] = cost
with (D / "metadata/repo_backtest_summary.csv").open() as f:
    (s,) = csv.DictReader(f)
for k, v in [
    ("roll_cost_rub", totals["roll"]),
    ("fixed_cost_rub", totals["fixed"]),
    ("fixed_minus_roll_rub", totals["fixed"] - totals["roll"]),
]:
    assert round(v, 2) == F(s[k])
assert abs(totals["roll"] * 365 / (31 * 10**9) - F(s["break_even_rate"])) < F(1, 10**16)
print(
    "62 strategy-days verified. Difference in kopecks:",
    round(100 * (totals["fixed"] - totals["roll"])),
)
