"""Matched retrospective checks of product composition and training history."""

from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

from echo import DataStore
from echo.ecm import Sample, diagnostics
from echo.product_forecast import backtest, fit_parameters

OUT = Path("outputs/new_data3")
KEYS = ["origin", "target", "series", "method", "h"]
CORP = "nonfinancial_corporations.loan."


def short_sample():
    p = DataStore().load("products", end=pd.Timestamp("2024-04-01").date()).to_pandas()
    p = p[
        p.in_partition & p.maturity_bucket.isin(["short_term", "short_all", "31_90d"])
    ].copy()
    p["tenor"] = np.where(p.maturity_bucket == "31_90d", "2M", "2W")
    z = pd.read_csv("new_data3/roisfix_daily_long.csv")
    if z.duplicated(["date", "tenor"]).any():
        raise ValueError("Duplicate ROISfix")
    z["month"] = z.date.str[:7]
    a = z[z.rate_pct.notna()].groupby(["month", "tenor"]).rate_pct.mean()
    p["f_pp"] = (
        p.assign(month=p.month.astype(str).str[:7])
        .join(a, on=["month", "tenor"])
        .rate_pct
    )
    p["series"] = p.instrument_id
    p["y_pp"] = p.rate * 100
    return Sample.from_panel(p.to_dict("records"))


def composition_samples():
    panel = pd.read_csv("outputs/products/panel.csv")
    panel = panel[panel.series.str.startswith(CORP) & panel.f_pp.notna()]
    rates = pd.read_csv("new_data3/nfc_rub_all_vs_without_subsidization.csv")
    rates = rates[rates.segment == "all_nfc"].copy()
    rates["series"] = CORP + rates.tenor.replace({"gt_3y": "over_3y"})
    panel["month"] = panel.month.str[:7]
    j = panel.merge(rates, on=["month", "series"], validate="one_to_one")
    if not np.allclose(j.y_pp, j.all_loans_pct, atol=0.005001, rtol=0):
        raise ValueError("Corporate rates differ on the same keys")
    j["month"] = pd.to_datetime(j.month).dt.date
    return tuple(
        Sample.from_panel(j.assign(y_pp=j[col]).to_dict("records"))
        for col in ("y_pp", "without_subsidization_pct")
    )


def pair(left, right, start, label, same_target):
    a, b = (pd.DataFrame(backtest(s, start=start)) for s in (left, right))
    j = a.merge(b, on=KEYS, suffixes=("_a", "_b"), validate="one_to_one")
    if not len(j) or (same_target and not np.array_equal(j.actual_pp_a, j.actual_pp_b)):
        raise ValueError("Incompatible forecast comparison")
    j["experiment"] = label
    return j


def routes(sample, label):
    coef, _, fallback = fit_parameters(sample, "ardl")
    return [
        dict(experiment=label, **row, immediate_ardl=coef[i, 3], fallback=fallback[i])
        for i, row in enumerate(diagnostics(sample))
    ]


def main():
    all_rates, without = composition_samples()
    extended = short_sample()
    offset = next(i for i, d in enumerate(extended.months) if d.year == 2019)
    short = replace(
        extended,
        months=extended.months[offset:],
        y=extended.y[offset:],
        f=extended.f[offset:],
    )
    if (
        all_rates.y.shape != (37, 4)
        or short.y.shape != (63, 8)
        or extended.y.shape != (123, 8)
    ):
        raise ValueError("Unexpected sample")
    pairs = pd.concat(
        [
            pair(all_rates, without, 24, "composition_24", False),
            pair(short, extended, 60, "roisfix_60", True),
            pair(short, extended, 24, "roisfix_24", True),
        ],
        ignore_index=True,
    )
    scores = []
    for (experiment, h, method), g in pairs.groupby(["experiment", "h", "method"]):
        a, b = g.error_bp_a.abs(), g.error_bp_b.abs()
        scores.append(
            dict(
                experiment=experiment,
                h=h,
                method=method,
                origins=g.origin.nunique(),
                cells=len(g),
                mae_a=a.mean(),
                mae_b=b.mean(),
                delta_mae=(b - a).mean(),
                fallback_a=g.fallback_a.sum(),
                fallback_b=g.fallback_b.sum(),
            )
        )
    pd.DataFrame(scores).to_csv(
        OUT / "product_experiment_scores.csv", index=False, float_format="%.6f"
    )
    pd.DataFrame(
        [
            r
            for sample, label in zip(
                (all_rates, without, short, extended),
                ("all", "without", "roisfix_short", "roisfix_long"),
                strict=True,
            )
            for r in routes(sample, label)
        ]
    ).to_csv(OUT / "product_experiment_routes.csv", index=False, float_format="%.6f")
    pairs.to_csv(OUT / "product_experiment_pairs.csv", index=False, float_format="%.6f")
    for j, key in enumerate(all_rates.names):
        print(key, np.median((without.y - all_rates.y)[:, j]) * 100)
    print(
        pd.DataFrame(scores).query("method in ['carry','ardl']").to_string(index=False)
    )


if __name__ == "__main__":
    main()
