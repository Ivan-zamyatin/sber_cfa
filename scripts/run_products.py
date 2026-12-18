"""Block VII. Real retrospective panel and conditional OFZ-only scenario."""

import csv
from collections import defaultdict
from datetime import date
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

from echo import DataStore, split_periods
from echo.ecm import Sample, diagnostics
from echo.gov import government_curves
from echo.product_forecast import backtest, fit_parameters
from echo.products import FundingBase, ProductPanel

OUT = Path("outputs/products")
END = date(2022, 7, 1)
SEED = 20261215


def write(name, rows):
    OUT.mkdir(exist_ok=True, parents=True)
    rows = list(rows)
    with (OUT / (name + ".csv")).open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0])
        writer.writeheader()
        writer.writerows(rows)


def inputs():
    store = DataStore()
    _, hold = split_periods(
        store.load("products", columns=["month"])["month"].to_pylist(),
        store.config["holdout"],
    )
    rows = store.load("products", end=min(END, hold[0])).to_pylist()
    curves = government_curves(pq.read_table("outputs/government/nodes.parquet"))
    bases = {
        c.as_of: FundingBase.build(c, scenario="gov_only")
        for c in curves
        if date(2013, 11, 1) <= c.as_of < END
    }
    return rows, bases


def selected(panel):
    return [
        r for r in panel if r["bucket"] in {"91_180d", "181d_1y", "1_3y", "over_3y"}
    ]


def prepare():
    rows, bases = inputs()
    panel = ProductPanel.build(rows, bases)
    sample = Sample.from_panel(selected(panel))
    write("panel", panel)
    write("composition", ProductPanel.composition(rows))
    return sample


def panels(rows, bases):
    variants = [
        ("gov_only", "middle", 0, "bullet"),
        ("gov_only", "lower", 0, "bullet"),
        ("gov_only", "upper", 0, "bullet"),
        ("gov_only", "middle", 5, "bullet"),
        ("gov_only", "middle", 10, "bullet"),
        ("gov_only", "middle", 0, "equal_principal"),
        ("blend", "middle", 0, "bullet"),
    ]
    for scenario, pos, lag, repay in variants:
        b = (
            bases
            if scenario == "gov_only"
            else {d: FundingBase.build(v.gov) for d, v in bases.items()}
        )
        panel = ProductPanel.build(rows, b, position=pos, lag=lag, repayment=repay)
        yield scenario, pos, lag, repay, panel


def checks(rows, bases):
    for scenario, pos, lag, repay, panel in panels(rows, bases):
        series = defaultdict(list)
        for r in panel:
            series[r["series"]].append(r)
        for name, cells in series.items():
            valid = [
                r for r in cells if r["f_pp"] is not None and r["y_pp"] is not None
            ]
            data = dict(
                series=name,
                scenario=scenario,
                position=pos,
                lag=lag,
                repayment=repay,
                months=len(cells),
                complete=len(valid),
                mean_f_pp=None,
                mean_spread_pp=None,
                conditional_mae_bp=None,
                correction=None,
                impact=None,
            )
            if valid:
                data.update(
                    mean_f_pp=np.mean([r["f_pp"] for r in valid]),
                    mean_spread_pp=np.mean([r["y_pp"] - r["f_pp"] for r in valid]),
                )
            if len(valid) == len(cells) and len(valid) > 60:
                s = Sample.from_panel(cells)
                # Retrospective pricing sensitivity uses the contemporaneous market rate.
                diffs = []
                for n in range(60, len(s.y)):
                    params, _, _ = fit_parameters(s.prefix(n), "ardl")
                    c, k, b, u, _, lag_coef = params[0]
                    dy = (
                        c
                        - k * s.y[n - 1, 0]
                        + b * s.f[n - 1, 0]
                        + u * (s.f[n, 0] - s.f[n - 1, 0])
                        + lag_coef * (s.f[n - 1, 0] - s.f[n - 2, 0])
                    )
                    diffs.append(abs(s.y[n - 1, 0] + dy - s.y[n, 0]))
                params, _, _ = fit_parameters(s, "ardl")
                data.update(
                    conditional_mae_bp=np.mean(diffs) * 100,
                    correction=params[0, 1],
                    impact=params[0, 3],
                )
            yield data


def breaks(s):
    """Fixed shifts and year-end indicator. Diagnostic, not unadjusted unit-root p-values."""
    from statsmodels.regression.linear_model import OLS

    for j, key in enumerate(s.names):
        y, f = s.y[:, j], s.f[:, j]
        delta = np.diff(f)
        terms = np.column_stack(
            [np.ones(len(y) - 2), -y[1:-1], f[1:-1], delta[1:], delta[:-1]]
        )
        shifts = np.array(
            [
                [d >= date(2014, 12, 1), d >= date(2022, 3, 1), d.month == 12]
                for d in s.months[2:]
            ]
        )
        for label, x in [("raw", terms), ("shift", np.column_stack([terms, shifts]))]:
            reg = OLS(np.diff(y)[1:], x).fit(cov_type="HAC", cov_kwds={"maxlags": 3})
            yield dict(
                series=key,
                method=label,
                correction=reg.params[1],
                impact=reg.params[3],
                se_impact=reg.bse[3],
                residual_rmse_pp=np.mean(reg.resid**2) ** 0.5,
            )


def scores(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r["h"], r["method"]].append(r)
    for (h, m), g in sorted(groups.items()):
        yield dict(
            h=h,
            method=m,
            n=len(g),
            origins=len({r["origin"] for r in g}),
            mae_bp=np.mean([abs(float(r["error_bp"])) for r in g]),
            coverage90=np.mean([str(r["covered"]) == "True" for r in g]),
            fallback=sum(str(r["fallback"]) == "True" for r in g),
        )


def main():
    sample = prepare()
    write("diagnostics", diagnostics(sample))
    write("pre2022", diagnostics(sample.prefix(96)))
    write("breaks", breaks(sample))
    write("sensitivity", checks(*inputs()))
    forecasts = list(backtest(sample))
    write("predictions", forecasts)
    write("scores", scores(forecasts))


if __name__ == "__main__":
    main()
