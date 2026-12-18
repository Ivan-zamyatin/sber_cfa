"""Expanding-window comparators and paired monthly shocks, without future market inputs."""

from dataclasses import dataclass

import numpy as np


def _ols(x, y):
    return np.linalg.lstsq(x, y, rcond=None)[0]


@dataclass
class Forecast:
    median: np.ndarray
    low: np.ndarray
    high: np.ndarray
    fallback: np.ndarray


def fit_parameters(sample, method):
    """Δy = c − k y[-1] + b f[-1] + u Δf+ + d Δf− + t Δf[-1]."""
    y, f = sample.y, sample.f
    dy, df = np.diff(y, axis=0), np.diff(f, axis=0)
    target = dy[1:]
    design = np.stack(
        [
            np.ones_like(target),
            -y[1:-1],
            f[1:-1],
            np.maximum(df[1:], 0),
            np.minimum(df[1:], 0),
            df[:-1],
        ],
        axis=-1,
    )
    groups = np.array([name.rsplit(".", 1)[0] for name in sample.names])
    coef = np.zeros((len(groups), 6))
    fallback = np.zeros(len(groups), dtype=bool)
    if method == "carry":
        return coef, target - target.mean(0), fallback
    if method not in ("differences", "ardl", "asymmetric", "common"):
        raise ValueError("Unknown model")
    symmetric = design[:, :, [0, 1, 2, 3, 5]].copy()
    symmetric[:, :, 3] += design[:, :, 4]
    if method == "common":
        for family in np.unique(groups):
            js = np.flatnonzero(groups == family)
            # Partial out separate intercepts, lagged market levels and changes.
            residual = []
            for j in js:
                x = symmetric[:, j]
                w = x[:, [0, 2, 3, 4]]
                v = np.column_stack([x[:, 1], target[:, j]])
                residual.append(v - w @ _ols(w, v))
            u, v = np.vstack(residual).T
            kappa = np.clip(u @ v / max(u @ u, 1e-14), 0.001, 0.999)
            for j in js:
                x = symmetric[:, j]
                c, b, t, lag_coef = _ols(
                    x[:, [0, 2, 3, 4]], target[:, j] - kappa * x[:, 1]
                )
                coef[j] = [c, kappa, b, t, t, lag_coef]
    else:
        for j in range(len(groups)):
            x = symmetric[:, j]
            if method == "asymmetric":
                coef[j] = _ols(design[:, j], target[:, j])
            elif method == "ardl":
                c, k, b, t, lag_coef = _ols(x, target[:, j])
                coef[j] = [c, k, b, t, t, lag_coef]
            if method == "differences" or not 0 < coef[j, 1] < 2:
                fallback[j] = method != "differences"
                c, t, lag_coef = _ols(x[:, [0, 3, 4]], target[:, j])
                coef[j] = [c, 0, 0, t, t, lag_coef]
    errors = target - np.einsum("njk,jk->nj", design, coef)
    return coef, errors - errors.mean(0), fallback


def shocks(sample, horizon, paths, seed, block=3):
    """Resample aligned, centered market increments and product residuals by date."""
    df = np.diff(sample.f, axis=0)[1:]
    rng = np.random.default_rng(seed)
    starts = rng.integers(
        len(df) - block + 1, size=(paths, (horizon + block - 1) // block)
    )
    idx = (starts[:, :, None] + np.arange(block)).reshape(paths, -1)[:, :horizon]
    return idx, (df - df.mean(0))[idx]


def forecast(sample, method, indices, market):
    coef, errors, fallback = fit_parameters(sample, method)
    c, k, b, up, down, lag = coef.T
    y = sample.y[-1]
    f = sample.f[-1]
    prior = f - sample.f[-2]
    out = []
    for i, df in enumerate(market.transpose(1, 0, 2)):
        y = (
            y
            + c
            - k * y
            + b * f
            + up * np.maximum(df, 0)
            + down * np.minimum(df, 0)
            + lag * prior
            + errors[indices[:, i]]
        )
        f = f + df
        prior = df
        out.append(y)
    low, median, high = np.quantile(out, [0.05, 0.5, 0.95], axis=1)
    if method == "carry":
        median[:] = sample.y[-1]
    return Forecast(median, low, high, fallback)


def backtest(sample, start=60, paths=1000, seed=20261215):
    for n in range(start, len(sample.months)):
        train = sample.prefix(n)
        horizon = min(12, len(sample.months) - n)
        idx, f = shocks(train, horizon, paths, [seed, n])
        for method in ("carry", "differences", "common", "ardl", "asymmetric"):
            pred = forecast(train, method, idx, f)
            for h in (1, 3, 6, 12):
                if h > horizon:
                    continue
                for j, name in enumerate(sample.names):
                    y = sample.y[n + h - 1, j]
                    med, lo, hi = [
                        a[h - 1, j] for a in (pred.median, pred.low, pred.high)
                    ]
                    yield dict(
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
                        fallback=pred.fallback[j],
                    )


def posterior_forecast(sample, model, market, seed):
    """Exogenous market paths and correlated t(6) residuals calibrated only on training."""
    if (
        not model.diagnostics["passed"]
        or model.feedback
        or model.lag_y
        or model.control_stats is not None
    ):
        raise ValueError("Require converged conditional draws")
    js = [sample.names.index(n) for n in model.names]
    y, f = [v[:, js] - mean for v, mean in zip([sample.y, sample.f], model.means)]
    dy, df = np.diff(y, axis=0), np.diff(f, axis=0)
    k, b, u, lag_coef, a, sigma = [
        model.draws[key] for key in ("kappa", "beta", "theta0", "theta1", "a", "sigma")
    ]
    if len(market) != len(k):
        raise ValueError("One market path per posterior draw")
    residual = (
        dy[1:]
        + np.median(k, 0) * (y[1:-1] - np.median(a, 0) - np.median(b, 0) * f[1:-1])
        - np.median(u, 0) * df[1:]
        - np.median(lag_coef, 0) * df[:-1]
    )
    corr = np.atleast_2d(np.corrcoef(residual, rowvar=False))
    rng = np.random.default_rng(seed)
    series = []
    prev = df[-1]
    yp, fp = y[-1], f[-1]
    for delta in market[:, :, js].transpose(1, 0, 2):
        shock = rng.multivariate_normal(np.zeros(len(js)), corr, size=len(k)) / np.sqrt(
            rng.chisquare(6, (len(k), 1)) / 6
        )
        yp = yp - k * (yp - a - b * fp) + u * delta + lag_coef * prev + sigma * shock
        fp = fp + delta
        series.append(yp + model.means[0])
        prev = delta
    lo, med, hi = np.quantile(series, [0.05, 0.5, 0.95], axis=1)
    return Forecast(med, lo, hi, np.zeros(len(js), bool))
