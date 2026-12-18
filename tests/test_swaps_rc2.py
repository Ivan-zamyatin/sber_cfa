import hashlib
import json
from collections import Counter
from datetime import date
from pathlib import Path

import pyarrow.parquet as pq

from echo import DataStore


def test_swaps_extension_preserves_rc1_and_has_unique_fixings():
    root = Path("data/rc2")
    path = root / "swaps.parquet"
    manifest = json.loads((root / "manifest.json").read_text())
    assert (
        hashlib.sha256(path.read_bytes()).hexdigest()
        == manifest["tables"][path.name]["sha256"]
    )
    t = pq.read_table(path)
    old = DataStore().load("swaps")
    rows = t.to_pylist()
    keys = {(r["provider_id"], r["value_date"]): r for r in rows}
    assert len(keys) == len(t) == 81162
    for r in old.to_pylist():
        row = keys.pop((r["provider_id"], r["value_date"]))
        assert all(row[field] == r[field] for field in old.column_names)
    assert len(keys) == 12181
    for r in keys.values():
        assert r["family"] == "ROISfix" and r["quote_type"] == "fixing"
        assert all(
            r[k] is None
            for k in (
                "published_ts",
                "available_ts",
                "quote_ts",
                "bid",
                "ask",
                "mid",
                "collateral",
            )
        )
    rois = {
        (r["value_date"], r["tenor"]): r["value"]
        for r in rows
        if r["family"] == "ROISfix"
    }
    assert len(rois) == 27051
    assert Counter(t for _, t in rois) == dict.fromkeys(
        ("1W", "2W", "1M", "2M", "3M", "6M"), 3872
    ) | {"1Y": 2661, "2Y": 1158}
    assert rois[date(2026, 12, 15), "1M"] == 0.1403
    for tenor in ("2W", "2M"):
        months = {
            d.strftime("%Y-%m")
            for d, term in rois
            if term == tenor and date(2014, 1, 1) <= d < date(2024, 4, 1)
        }
        assert len(months) == 123
