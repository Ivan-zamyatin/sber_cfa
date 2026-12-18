"""ALM-style product results and paired rolling validation from saved files."""

import csv
from collections import defaultdict
from datetime import date

import numpy as np
from run_products import END, OUT, SEED, write

from echo import DataStore
from echo.ecm import ProductECM
from echo.products import month_id


def read(name):
    with (OUT / (name + ".csv")).open() as f:
        return list(csv.DictReader(f))


def export():
    monthly = {r["series"]: r for r in read("panel") if r["month"] == "2022-06-01"}
    for check in read("chains"):
        case = check["case"]
        if check["passed"] != "True":
            raise ValueError("Unconverged posterior")
        with np.load(OUT / (case + ".npz")) as stored:
            data = {k: stored[k] for k in ("beta", "theta0", "theta1", "kappa")}
            names = stored["series"].tolist()
        path = ProductECM.response(data)
        beta = data["beta"]
        step = ProductECM.half_time(path, beta, beta)
        gap = ProductECM.half_time(ProductECM.response(data, gap=True), 0, 1.0)
        version = DataStore().version
        for j, key in enumerate(names):
            sector, instrument, maturity = key.split(".")
            for h in (0, 1, 2, 3, 6, 12, 24):
                for label, q in [
                    ("mean", None),
                    ("q05", 0.05),
                    ("median", 0.50),
                    ("q95", 0.95),
                ]:

                    def stat(x):
                        return (
                            x.mean()
                            if q is None
                            else np.quantile(x, q, method="inverted_cdf")
                        )

                    def months(x):
                        values = x[np.isfinite(x)]
                        return stat(values) if len(values) else None

                    yield dict(
                        run_id=f"products-{SEED}",
                        as_of="2022-06-30",
                        model_version="ecm-1",
                        data_version=version,
                        scenario=case,
                        horizon=h,
                        unit="bp",
                        estimate_type=label,
                        series=key,
                        sector=sector,
                        instrument=instrument,
                        maturity=maturity,
                        base="gov_only",
                        base_pp=monthly[key]["f_pp"],
                        shock_pp=1,
                        impact=stat(path[:, j, 0] * 100),
                        response=stat(path[:, j, h] * 100),
                        long_run=stat(beta[:, j] * 100),
                        gap_half=months(gap[:, j]),
                        step_half=months(step[:, j]),
                        censored=np.isinf(step[:, j]).mean(),
                        gap_censored=np.isinf(gap[:, j]).mean(),
                        excluded=np.isnan(step[:, j]).mean(),
                    )


def contrasts():
    """Resample whole origin months, preserving product dependence and target overlap."""
    errors = defaultdict(dict)
    for r in read("rolling_predictions"):
        h = int(r["h"])
        d = date.fromisoformat(r["target"])
        if d >= END or month_id(d) - month_id(date.fromisoformat(r["origin"])) != h:
            raise ValueError("Forecast dates")
        key = (r["origin"], r["series"])
        loss = errors[h, r["method"]]
        if key in loss:
            raise ValueError("Repeated forecast")
        loss[key] = abs(float(r["error_bp"]))
    for h in (1, 3, 6, 12):
        post = errors[h, "posterior"]
        origins = sorted({d for d, k in post})
        n = len(origins)
        block = max(3, h)
        rng = np.random.default_rng([SEED, h])
        i = rng.integers(0, n - block + 1, (10000, (n + block - 1) // block))
        ix = (i[:, :, None] + np.arange(block)).reshape(len(i), -1)[:, :n]
        for name in ("carry", "differences", "common", "ardl", "asymmetric"):
            base = errors[h, name]
            if base.keys() != post.keys():
                raise ValueError("Different cells")
            delta = np.array(
                [sum(post[k] - base[k] for k in post if k[0] == d) for d in origins]
            )
            counts = np.array([sum(k[0] == d for k in post) for d in origins])
            lo, hi = np.quantile(delta[ix].sum(1) / counts[ix].sum(1), [0.05, 0.95])
            yield dict(
                h=h,
                benchmark=name,
                origins=n,
                cells=len(post),
                block=block,
                delta_bp=delta.sum() / counts.sum(),
                lo=lo,
                hi=hi,
                month_wins=int((delta < 0).sum()),
            )


if __name__ == "__main__":
    write("alm_products", export())
    write("contrasts", contrasts())
