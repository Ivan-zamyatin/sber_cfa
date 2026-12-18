import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

import pyarrow.parquet as pq

from echo import DataStore


def test_candidate_preserves_history_and_matches_release():
    root = Path("data/rc2")
    path = root / "overnight.parquet"
    manifest = json.loads((root / "manifest.json").read_text())
    assert (
        hashlib.sha256(path.read_bytes()).hexdigest()
        == manifest["tables"][path.name]["sha256"]
    )
    candidate = pq.read_table(path)
    store = DataStore()
    legacy = store.load("overnight")
    rows = {r["trade_date"]: r for r in candidate.to_pylist()}
    assert len(rows) == len(candidate) == 1969
    for old in legacy.to_pylist():
        row = rows[old["trade_date"]]
        for field in legacy.column_names:
            if field in {"vintage", "ingested_ts", "available_ts", "source"}:
                continue
            if field in {"rusfar_on", "rusfar_1m"} and old["trade_date"] >= date(
                2026, 12, 1
            ):
                assert row[field] is not None
            else:
                assert old[field] == row[field]
    assert (
        sum(r["ruonia_calculation_status"] == "fallback" for r in rows.values()) == 17
    )
    last = rows[date(2026, 12, 15)]
    assert (last["ruonia"], last["rusfar_on"], last["rusfar_1m"]) == (
        0.1416,
        0.1410,
        0.1416,
    )
    assert last["ruonia_publication_date"] == date(2026, 12, 16)
    assert last["published_ts"] is None and last["miacr"] is None


def test_closed_reserve_period_spreads():
    store = DataStore()
    fixed = {
        r["trade_date"]: round(r["ruonia"] * 10000) - round(r["key_rate"] * 10000)
        for r in pq.read_table("data/rc2/overnight.parquet").to_pylist()
        if r["ruonia"] is not None
    }
    closed = [
        p for p in store.load("reserve_periods").to_pylist() if p["status"] == "closed"
    ]
    assert len(closed) == 95
    for p in closed:
        vals = []
        for i in range(p["days"]):
            d = p["start_date"] + timedelta(days=i)
            if d in fixed:
                vals.append(fixed[d])
            elif d >= date(2025, 1, 15):
                vals.append(fixed[max(k for k in fixed if k < d)])
        assert abs(sum(vals) / len(vals) - p["ruonia_spread_bp"]) <= 0.5000001
