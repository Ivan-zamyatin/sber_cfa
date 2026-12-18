"""Read-only inventory of ECHO rc1. Run from repository root, no model refitting."""

import csv
import hashlib
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from echo import DataStore, split_periods


def read(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def raw_inventory():
    root = Path("data/raw")
    if not root.is_dir():
        return {"status": "not supplied"}
    metadata = Path("data/metadata")
    initial = json.loads((metadata / "manifest.json").read_text())["files"]
    expected = {Path("data") / r["path"]: r["sha256"] for r in initial}
    first = len(expected)
    for name, folder in (
        ("bank_panel_inputs", "bank_reports/supplement"),
        ("bank_panel_issues", "bank_reports/issues"),
        ("bank_assets_inputs", ""),
        ("swaps_20261215", ""),
        ("collateral_inputs", ""),
        ("repo_backtest_inputs", ""),
    ):
        for line in (metadata / (name + ".sha256")).read_text().splitlines():
            digest, file = line.split(maxsplit=1)
            path = root / folder / file if folder else Path(file)
            if (
                path.is_relative_to(root)
                and expected.setdefault(path, digest) != digest
            ):
                raise ValueError(f"Conflicting hashes for {path}")
    files = {p for p in root.rglob("*") if p.is_file() and p.name != ".DS_Store"}
    mismatched = [
        str(p)
        for p in sorted(files & expected.keys())
        if hashlib.sha256(p.read_bytes()).hexdigest() != expected[p]
    ]
    return dict(
        initial=first,
        expected=len(expected),
        found=len(files),
        missing=sorted(map(str, expected.keys() - files)),
        extra=sorted(map(str, files - expected.keys())),
        mismatched=mismatched,
    )


def audit():
    store = DataStore()
    fraction = store.config["holdout"]
    snap = store.asof(datetime.fromisoformat("2024-12-13T13:00:00+03:00"))
    tables = {}
    for entry in store.validate().to_pylist():
        name = entry["table"]
        t = store.load(name)
        tables[name] = dict(
            rows=len(t),
            strict_rows=len(snap.load(name)),
            all_null=[c for c in t.column_names if t[c].null_count == len(t)],
        )
    pu = store.load("reserve_periods", columns=["status", "start_date"]).to_pylist()
    _, locked = split_periods(
        [p["start_date"] for p in pu if p["status"] == "closed"], fraction
    )
    _, products = split_periods(
        store.load("products", columns=["month"])["month"].to_pylist(), fraction
    )
    limit = locked[0].isoformat()
    swaps = read("outputs/curves/realised_scenarios.csv")
    dates = store.load(
        "overnight", columns=["trade_date", "ruonia", "rusfar_on", "key_rate"]
    ).to_pylist()
    common = [r["trade_date"] for r in dates if None not in r.values()]
    pillars = {1, 2, 5, 7, 10}
    nodes = Counter(
        r["date"]
        for r in store.load(
            "gov_zero", columns=["date", "tenor_years", "yield_cc"]
        ).to_pylist()
        if r["tenor_years"] in pillars and r["yield_cc"] is not None
    )
    last = read("outputs/government/sample.csv")[0]["last"]
    shared = [
        d
        for d in common
        if nodes[d] == len(pillars) and f"{d.year}Q{(d.month - 1) // 3 + 1}" <= last
    ]
    policy = store.load(
        "policy", columns=["time_basis", "meeting_date", "scheduled", "change_bp"]
    ).to_pylist()
    decisions = [r for r in policy if min(shared) <= r["meeting_date"] <= max(shared)]
    ledger = read("outputs/short_rate/ledger.csv")
    return dict(
        version=store.version,
        raw=raw_inventory(),
        tables=tables,
        as_of=snap.cutoff,
        ruonia_by_update=len(snap.ruonia()),
        scheduled_policy=len(snap.schedule("policy")),
        scheduled_periods=len(snap.schedule("reserve_periods")),
        development_overlap=dict(
            days=len(shared),
            first=min(shared),
            last=max(shared),
            scheduled=sum(r["scheduled"] for r in decisions),
            scheduled_changes=sum(
                r["scheduled"] and r["change_bp"] != 0 for r in decisions
            ),
            unscheduled=sum(not r["scheduled"] for r in decisions),
        ),
        policy_time=Counter(r["time_basis"] for r in policy),
        common_on=dict(days=len(common), first=min(common), last=max(common)),
        pu_holdout=dict(start=limit, n=len(locked)),
        product_holdout=dict(start=products[0], n=len(products)),
        curve_scenarios=len(swaps),
        accrual_ends_after_pu_cutoff=Counter(
            r["provider_id"] for r in swaps if r["end"] > limit
        ),
        origins_in_pu_holdout=sum(r["date"] >= limit for r in swaps),
        last_joint_payment=max(r["pay"] for r in read("outputs/joint/validation.csv")),
        last_short_forecast=max(
            r["date"] for r in read("outputs/short_rate/forecast_bp.csv")
        ),
        ledger_rows=len(ledger),
        strict_gap_missing=sum(not r["strict_gap"] for r in ledger),
        flows=Counter(
            r["flag"] for r in read("data/metadata/liquidity_factors_258.csv")
        ),
        product_routes=Counter(
            r["route"] for r in read("outputs/products/diagnostics.csv")
        ),
    )


if __name__ == "__main__":
    print(json.dumps(audit(), default=str, indent=2, sort_keys=True))
