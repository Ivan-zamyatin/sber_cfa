"""Run from the project root after pip install -e ."""

import csv
import json
from pathlib import Path
import numpy as np
from echo import DataStore, BankPanel
from echo.short_rate import prepare, experiment
from short_rate_report import charts, flow_summary


def main():
    out = Path("outputs/short_rate")
    out.mkdir(parents=True, exist_ok=True)

    def write(name, rows):
        with (out / (name + ".csv")).open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)

    store = DataStore()
    pu, audit = prepare(store)
    write("audit", audit)
    write(
        "ledger",
        [
            {k: v for k, v in r.items() if k != "expected_A"}
            for rows in pu.values()
            for r in rows
        ],
    )
    scores, losses, forecasts, profiles, test = experiment(pu, store.config)
    write("scores", scores)
    write("mae_by_period", losses)
    write("forecast_bp", forecasts)
    panel = BankPanel(store)
    banks = {}
    for method in ("fixed_ria", "dynamic_806"):
        for size in (5, 10):
            groups = panel.annual(method, size)
            for balanced in (True, False):
                banks[f"{method}_{size}_{balanced}"] = panel.compare(
                    groups, balanced=balanced
                )
    flows = {
        r["value_date"]: r["net_flow_rub"]
        for r in store.load("liquidity_factors").to_pylist()
    }
    shocks = []
    for pid, rows in pu.items():
        if pid in test:
            continue
        for a, b in zip(rows, rows[1:]):
            flow = flows.get(a["start"])
            if flow is None:
                continue

            def change(k, scale):
                return None if None in (a[k], b[k]) else (b[k] - a[k]) * scale

            shocks.append(
                dict(
                    pu_id=pid,
                    date=a["start"],
                    flow_rub=flow,
                    next_spread_bp=change("spread", 1e4),
                    next_iqr_bp=change("iqr", 1e4),
                    next_claims_bn=change("claims", 1e-9),
                )
            )
    write("flows", shocks)
    write("flow_summary", list(flow_summary(shocks, store.config["short_rate"])))
    (out / "diagnostics.svg").write_text(charts(pu, losses), encoding="utf-8")
    for name, obj in [
        ("banks", banks),
        ("profiles", profiles),
        (
            "run",
            dict(
                mode="retrospective_opening_proxy",
                holdout=test,
                validation=len(losses),
                seed=store.config["short_rate"]["seed"],
            ),
        ),
    ]:
        (out / (name + ".json")).write_text(
            json.dumps(
                obj,
                default=lambda x: x.item() if isinstance(x, np.generic) else str(x),
                allow_nan=False,
                indent=2,
            )
        )
    print(len(audit), len(losses), len(test), scores[:5])


if __name__ == "__main__":
    main()
