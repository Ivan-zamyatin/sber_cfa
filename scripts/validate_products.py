"""Expanding-window posterior forecasts, evaluated against identical market simulations."""

from concurrent.futures import ProcessPoolExecutor, as_completed
from multiprocessing import get_context

from run_products import SEED, inputs, scores, selected, write

from echo.ecm import ProductECM, Sample
from echo.product_forecast import forecast, posterior_forecast, shocks
from echo.products import ProductPanel


def at_origin(sample, n):
    train = sample.prefix(n)
    rows = []
    for draws, accept in [(1000, 0.99), (2000, 0.995)]:
        try:
            model = ProductECM(seed=SEED + n).fit(
                train, target_accept=accept, draws=draws, cores=1
            )
        except ValueError as exc:
            if str(exc) != "No supported error correction relationship":
                raise
            return dict(
                origin=train.months[-1],
                count=0,
                draws=0,
                rhat=None,
                ess_bulk=None,
                ess_tail=None,
                divergences=None,
                passed=False,
            ), []
        check = dict(
            origin=train.months[-1],
            count=len(model.names),
            draws=draws,
            **model.diagnostics,
        )
        if check["passed"]:
            break
        print("Rejected", check, flush=True)
    if not check["passed"]:
        return check, []
    idx, market = shocks(
        train, min(12, len(sample.months) - n), len(model.draws["beta"]), [SEED, n]
    )
    for method in ("posterior", "carry", "differences", "common", "ardl", "asymmetric"):
        if method == "posterior":
            pred = posterior_forecast(train, model, market, [SEED, n, 1])
        else:
            pred = forecast(train, method, idx, market)
        for i, name in enumerate(model.names):
            j = sample.names.index(name)
            for h in (1, 3, 6, 12):
                if h > market.shape[1]:
                    continue
                a = i if method == "posterior" else j
                y = sample.y[n + h - 1, j]
                med, lo, hi = [
                    arr[h - 1, a] for arr in (pred.median, pred.low, pred.high)
                ]
                rows.append(
                    dict(
                        origin=train.months[-1],
                        target=sample.months[n + h - 1],
                        series=name,
                        method=method,
                        h=h,
                        actual_pp=y,
                        forecast_pp=med,
                        lo=lo,
                        hi=hi,
                        error_bp=(med - y) * 100,
                        covered=lo <= y <= hi,
                        fallback=pred.fallback[a],
                    )
                )

    return check, rows


def validate(sample, workers=6):
    checks = []
    rows = []
    with ProcessPoolExecutor(
        max_workers=workers, mp_context=get_context("spawn")
    ) as pool:
        running = [
            pool.submit(at_origin, sample, n) for n in range(60, len(sample.months))
        ]
        for task in as_completed(running):
            check, records = task.result()
            print(check, flush=True)
            checks.append(check)
            rows.extend(records)
            checks.sort(key=lambda r: r["origin"])
            rows.sort(key=lambda r: (r["origin"], r["series"], r["method"], r["h"]))
            write("rolling_chains", checks)
            if rows:
                write("rolling_predictions", rows)
    write("rolling_scores", scores(rows))
    return rows


if __name__ == "__main__":
    validate(Sample.from_panel(selected(ProductPanel.build(*inputs()))))
