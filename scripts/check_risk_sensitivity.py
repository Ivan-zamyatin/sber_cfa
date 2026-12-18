"""Unsynchronised daily price sensitivity only. No as-of calibration."""

from dataclasses import replace
from pathlib import Path
import csv
from scipy.optimize import brentq
from echo import DataStore, ShockTape, Pricer
from run_paths import setup


def main():
    s = DataStore()
    state, grid, engines, contract, meta = setup(s)
    cfg = meta["config"]
    quotes = s.load("swaps", columns=["provider_id", "value_date", "value"]).to_pylist()
    (target,) = [
        r["value"]
        for r in quotes
        if r["provider_id"] == cfg["template"] and r["value_date"] == state.as_of
    ]
    tape = ShockTape.normal(grid, 8192, cfg["seed"])
    independent = ShockTape.normal(grid, 32768, cfg["seed"] + 1)
    rows = []
    for regime, lz in [("shift", 0), ("limited", 0), ("shift", -0.05), ("shift", 0.05)]:

        def price(lk, shocks):
            engine = replace(engines[regime], lambda_k=lk, lambda_z=lz)
            return Pricer().swap(engine.simulate(state, grid, shocks, "Q"), contract)

        lk = brentq(lambda x: price(x, tape)["par"] - target, -8, 8, xtol=1e-6)
        check = price(lk, independent)
        rows.append(
            dict(
                date=state.as_of,
                provider=cfg["template"],
                mode="daily_unsynchronised",
                regime=regime,
                lambda_z=lz,
                lambda_k=lk,
                target=target,
                check_par=check["par"],
                gap_bp=(check["par"] - target) * 1e4,
                se_bp=check["se_bp"],
            )
        )
    with Path("outputs/risk_sensitivity.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
