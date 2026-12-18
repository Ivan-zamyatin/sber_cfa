"""Validate the saved scenarios independently using integer arithmetic."""

from datetime import date
from pathlib import Path
from itertools import product
import pyarrow.parquet as pq


def verify(path):
    records = pq.read_table(path).to_pylist()
    prices = {"SU26238RMFS4": (49950, 175), "SU26243RMFS4": (63453, 242)}
    expected = set(product(prices, [0, 5, 10], [10, 20, 30]))
    rounded_errors = 0
    for x in records:
        assert x["status"] == "scenario" and x["value_date"] == date(2024, 12, 13)
        s = -x["clean_shock"] * 100
        h = x["haircut_assumption"] * 100
        expected.remove((x["instrument_id"], s, h))
        s, h = int(s), int(h)
        clean, acc = prices[x["instrument_id"]]
        # Kopecks times 10,000 retain both percentage factors.
        amount = 10**9 * 100 * 10000
        before = (clean + acc) * 100 * (100 - h)
        after = (clean * (100 - s) + acc * 100) * (100 - h)
        n = x["unshocked_min_qty"]
        q = x["required_qty"]
        assert (n - 1) * before < amount <= n * before
        assert (q - 1) * after < amount <= q * after
        assert q - n == x["additional_qty"] and (q == n) == (s == 0)
        assert x["capacity_exact_rub"] * 10**6 == after
        assert x["value"] == x["stress_shortfall_rub"]
        assert x["value"] * 100 == (max(0, amount - n * after) + 5000) // 10000
        assert (
            x["headroom_after_topup_rub"] * 100 == (q * after - amount + 5000) // 10000
        )
        rounded = int(x["capacity_per_bond_rub"] * 100)
        rounded_errors += int((10**11 + rounded - 1) // rounded != q)
    assert not expected and len(records) == 18
    print("Verified 18 scenarios. Early rounding changes quantity in", rounded_errors)


if __name__ == "__main__":
    verify(Path(__file__).resolve().parents[1] / "data/clean/collateral_stress.parquet")
