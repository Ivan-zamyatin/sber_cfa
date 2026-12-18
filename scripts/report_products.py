"""Summarize posterior responses and paired timing comparisons from accepted draws."""

import csv
import json

import numpy as np
from fit_products import CASES
from run_products import OUT, write

from echo.ecm import ProductECM


def quantiles(x):
    lo, med, hi = np.quantile(x, [0.05, 0.5, 0.95], method="inverted_cdf")
    return dict(lo=lo, median=med, hi=hi)


def support(name):
    with (OUT / name).open() as f:
        return {r["series"]: r["route"] for r in csv.DictReader(f)}


def summarize():
    responses = []
    metrics = []
    pairs = []
    contrasts = []
    short = support("pre2022.csv")
    full = support("diagnostics.csv")
    for case in CASES:
        if not json.loads((OUT / (case + ".json")).read_text())["passed"]:
            raise ValueError(f"{case} did not converge")
        with np.load(OUT / (case + ".npz")) as stored:
            names = stored["series"].tolist()
            draws = {k: stored[k] for k in ("beta", "kappa", "theta0", "theta1")}
        if set(names) != {k for k in full if full[k] == "ecm"}:
            raise ValueError("Inconsistent estimation sample")
        times = {}
        for gap in (False, True):
            paths = ProductECM.response(draws, gap=gap)
            target = 0.0 if gap else draws["beta"]
            amplitude = np.ones_like(draws["beta"]) if gap else draws["beta"]
            half = ProductECM.half_time(paths, target, amplitude)
            times[gap] = half
            for j, name in enumerate(names):
                key = dict(
                    case=case,
                    series=name,
                    experiment="gap" if gap else "shock",
                    pre2022=short[name],
                )
                for month in (0, 1, 2, 3, 6, 12, 24):
                    responses.append(
                        dict(**key, h=month, **quantiles(paths[:, j, month] * 100))
                    )
                a = half[:, j]
                use = ~np.isnan(a)
                metrics.append(
                    dict(
                        **key,
                        excluded=float(np.mean(~use)),
                        censored=np.isinf(a[use]).mean() if use.any() else None,
                        **(
                            quantiles(a[use])
                            if use.any()
                            else dict(lo=None, median=None, hi=None)
                        ),
                        beta=np.median(draws["beta"][:, j]),
                        kappa=np.median(draws["kappa"][:, j]),
                        prob_incomplete=np.mean(draws["beta"][:, j] < 1),
                    )
                )
        for j, key in enumerate(names):
            other = key.replace(".deposit.", ".loan.")
            if other == key or other not in names:
                continue
            for gap, half in times.items():
                a, b = half[:, j], half[:, names.index(other)]
                ok = np.isfinite(a) & np.isfinite(b)
                pairs.append(
                    dict(
                        case=case,
                        deposit=key,
                        loan=other,
                        experiment="gap" if gap else "shock",
                        fraction_used=np.mean(ok),
                        deposit_first=np.mean(a[ok] < b[ok]),
                        tie=np.mean(a[ok] == b[ok]),
                        loan_first=np.mean(a[ok] > b[ok]),
                    )
                )
        for i, left in enumerate(names):
            for j, right in enumerate(names):
                if i >= j:
                    continue
                a, b = left.split("."), right.split(".")
                if a[1] != b[1] or (a[0] != b[0] and a[2] != b[2]):
                    continue
                # Put the shorter maturity first for within-client comparisons.
                ii, jj = (j, i) if b[2] == "91_180d" and a[2] == "1_3y" else (i, j)
                h1, h2 = times[False][:, ii], times[False][:, jj]
                ok = np.isfinite(h1) & np.isfinite(h2)
                contrasts.append(
                    dict(
                        case=case,
                        axis="client" if a[0] != b[0] else "term",
                        left=names[ii],
                        right=names[jj],
                        left_first=np.mean(h1[ok] < h2[ok]),
                        tie=np.mean(h1[ok] == h2[ok]),
                        right_first=np.mean(h1[ok] > h2[ok]),
                        fraction_used=np.mean(ok),
                        **quantiles(h1[ok] - h2[ok]),
                    )
                )
    write("h3", contrasts)
    write("responses", responses)
    write("half_times", metrics)
    write("comparisons", pairs)


if __name__ == "__main__":
    summarize()
