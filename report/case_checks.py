"""Supplementary calculations executed from research.ipynb."""

import numpy as np
import pandas as pd
import statsmodels.api as sm
from statsmodels.stats.multitest import multipletests
from statsmodels.tsa.stattools import zivot_andrews
from analysis import Y, sample, estimate, results, diagnostics, sensitivity, paired


def partition(x, limit=4):
    """Global least squares for intercept shifts. Return first index of each regime."""
    x = np.asarray(x, float)
    n = len(x)
    h = int(np.ceil(0.15 * n))
    sums = np.r_[0, x.cumsum()]
    squares = np.r_[0, (x * x).cumsum()]
    cost = np.full((limit + 2, n + 1), np.inf)
    cost[0, 0] = 0
    prev = np.zeros_like(cost, int)
    scores = []
    for k in range(1, limit + 2):
        for j in range(k * h, n + 1):
            i = np.arange((k - 1) * h, j - h + 1)
            ss = squares[j] - squares[i] - (sums[j] - sums[i]) ** 2 / (j - i)
            total = cost[k - 1, i] + ss
            idx = total.argmin()
            cost[k, j] = total[idx]
            prev[k, j] = i[idx]
        scores.append(n * np.log(max(cost[k, n] / n, 1e-12)) + (2 * k - 1) * np.log(n))
    j = n
    cuts = []
    for k in range(np.argmin(scores) + 1, 1, -1):
        j = prev[k, j]
        cuts.append(j)
    return cuts[::-1], scores


def scan(d, B=1999):
    """Sup-Wald for a slope break under common intercept, block wild null."""
    X = sm.add_constant(d[["step", "trend", "deficit"]]).to_numpy(float)
    y = d.h5.to_numpy()
    n = len(d)
    m = int(np.ceil(n * 0.2))
    fit = X @ np.linalg.lstsq(X, y, rcond=None)[0]
    rng = np.random.default_rng(202612)
    signs = rng.choice([-1, 1], ((n + 2) // 3, B)).repeat(3, axis=0)[:n]
    samples = np.column_stack([y, fit[:, None] + (y - fit)[:, None] * signs])
    grid = []
    for j in range(m, n - m + 1):
        z = np.column_stack([X, X[:, 1] * (np.arange(n) >= j)])
        if np.linalg.matrix_rank(z) < 5:
            continue
        pinv = np.linalg.pinv(z)
        coef = pinv @ samples
        u = pinv[-1, :, None] * (samples - z @ coef)
        v = (u * u).sum(0)
        for lag in (1, 2):
            v += 2 * (1 - lag / 3) * (u[lag:] * u[:-lag]).sum(0)
        grid.append((d.date.iloc[j], coef[-1] ** 2 / (v * n / (n - 5))))
    stats = np.stack([g[1] for g in grid])
    top = stats.max(0)
    return (
        grid[stats[:, 0].argmax()][0],
        top[0],
        (1 + (top[1:] >= top[0]).sum()) / (1 + B),
    )


def transmission(b):
    _, p, e = sample()
    lp, fixed = results(e)
    out = dict(
        paired=paired(e),
        lp=lp,
        fixed=fixed,
        diagnostics=diagnostics(p, e),
        sensitivity=sensitivity(e),
    )
    rows = []
    rolling = []
    regimes = []
    frequency = []
    breaks = []
    surprises = []
    q = b.rois["1M"].dropna()
    for a in Y:
        d = e[e.asset == a].copy()
        own = sample(asset=a)[2]
        s = p[a] - p.k
        frequency.append(
            [
                a,
                len(own),
                100 * estimate(own, 5).params.step,
                s.mean(),
                s.resample("W-FRI").mean().mean(),
                100 * estimate(d, 5, lag=4).bse.step,
            ]
        )
        rows.append([a, *scan(d)])
        prev = pd.DatetimeIndex(d.date - pd.Timedelta(days=1))
        proxy = (
            q.reindex(prev, method="ffill", tolerance=pd.Timedelta(days=5)) * 1e4
            - b.published_fixings(prev).ruonia * 1e4
        )
        d["anticipated"] = proxy.to_numpy()
        d = d.dropna()
        d["surprise"] = d.step - d.anticipated
        f = sm.OLS(
            d.h5, sm.add_constant(d[["anticipated", "surprise", "deficit", "trend"]])
        ).fit(
            cov_type="HAC", cov_kwds={"maxlags": 2, "use_correction": True}, use_t=True
        )
        surprises.append(
            [
                a,
                len(d),
                100 * estimate(d, 5).params.step,
                100 * f.params.anticipated,
                100 * f.params.surprise,
                *list(100 * f.conf_int().loc["surprise"]),
            ]
        )
        if a not in Y[:2]:
            continue
        d = e[e.asset == a]
        for j in range(24, len(d) + 1):
            f = estimate(d.iloc[j - 24 : j], 5)
            rolling.append(
                [
                    a,
                    d.date.iloc[j - 1],
                    100 * f.params.step,
                    *list(100 * f.conf_int().loc["step"]),
                ]
            )
        cuts, bic = partition(s)
        for k, score in enumerate(bic):
            breaks.append([a, k, score, k == len(cuts)])
        for i, j in zip([0] + cuts, cuts + [len(s)]):
            date = s.index[i]
            n = (d.date < date).sum()
            pre = post = np.nan
            if min(n, len(d) - n) >= 6:
                f = estimate(d, 5, date)
                pre = f.params.step * 100
                post = pre + 100 * f.params["shift"]
            regimes.append([a, date, j - i, s.iloc[i:j].mean(), n, pre, post])
    za = []
    for name, x in [*p[["k", *Y]].items(), ("TP3", b.tp3)]:
        stat, pval, _, lag, i = zivot_andrews(
            x.to_numpy(),
            regression="c",
            autolag="BIC",
            maxlag=6 if name == "TP3" else 20,
        )
        za.append([name, stat, pval, lag, x.index[i]])
    for key, data, cols in [
        ("za", za, "asset statistic p lag break_date"),
        ("rolling", rolling, "asset end beta lo hi"),
        ("regimes", regimes, "asset start days spread npre pre post"),
        ("bic", breaks, "asset cuts bic chosen"),
        ("wald", rows, "asset date statistic p"),
        ("proxy", surprises, "asset n base anticipated residual lo hi"),
        ("calendar", frequency, "asset n own daily weekly se_hac4"),
    ]:
        out[key] = pd.DataFrame(data, columns=cols.split())
    out["wald"]["holm"] = multipletests(out["wald"].p, method="holm")[1]
    return out


def forecasts(b):
    scores = []
    for h, d in b.cd.groupby("h"):
        errors = []
        for r in d.itertuples():
            tr = d[(d.end < r.date) & (d.date < r.date)]
            if len(tr) < 24:
                continue
            X = tr[b.curve_cols]
            scale = X.std(ddof=0).replace(0, 1)
            z = ((X - X.mean()) / scale).to_numpy()
            y = tr.actual - tr.key
            beta = np.linalg.solve(
                z.T @ z + 10 * np.eye(z.shape[1]), z.T @ (y - y.mean())
            )
            x = (np.array([getattr(r, c) for c in b.curve_cols]) - X.mean()) / scale
            ridge = r.key + y.mean() + x @ beta
            direct = b.rois.loc[r.date, {3: "3M", 6: "6M", 12: "1Y"}[h]]
            errors.append([direct - r.actual, ridge - r.actual])
        base = (
            b.cp[b.cp.h == h].groupby("model").error_bp.apply(lambda x: x.abs().mean())
        )
        assert len(errors) == len(b.cp[(b.cp.h == h) & (b.cp.model == "OIS")])
        scores.append(
            [
                h,
                len(errors),
                base["Без кривой"],
                base["OIS"],
                *list(np.abs(errors).mean(0) * 1e4),
            ]
        )
    reg = sm.OLS(b.p26.ruonia_spread_bp, sm.add_constant(b.p26[["deficit_trn"]])).fit(
        cov_type="HAC", cov_kwds={"maxlags": 2}
    )
    return dict(
        mae=pd.DataFrame(scores, columns="months n base ols direct ridge".split()),
        deficit=pd.DataFrame(
            [
                [name, f.params.deficit_trn, f.bse.deficit_trn, f.pvalues.deficit_trn]
                for name, f in [("simple", reg), ("conditional", b.fit26)]
            ],
            columns=["model", "slope", "se", "p"],
        ),
    )


def monthly(b, mode):
    """Monthly ACM. Fixed maturities in months, log prices and monthly short rate."""
    from echo.acm import _estimate, _radius, TENORS

    curves = b.government_curves(b.gov, closed_only=True)
    bymonth = {}
    grid = np.arange(1, 121) / 12
    for c in curves:
        if c.times[1] > 0.25 or 0.25 not in c.times or c.times[-1] < 10:
            continue
        date = pd.Timestamp(c.as_of)
        log = np.interp(grid, c.times, c.logs)
        log[grid < 0.25] = grid[grid < 0.25] * log[2] * 4
        bymonth.setdefault(date.to_period("M"), []).append(
            (date, log, np.isin(grid, c.times[1:]))
        )
    logs = []
    masks = []
    for group in bymonth.values():
        if mode == "weekly":
            group = list(
                {
                    d.to_period("W-FRI"): (d, log_values, m)
                    for d, log_values, m in group
                }.values()
            )
        elif mode == "last":
            group = group[-1:]
        logs.append(np.mean([log_values for d, log_values, m in group], 0))
        masks.append(np.all([m for d, log_values, m in group], 0))
    log = np.stack(logs)
    ids = pd.PeriodIndex(list(bymonth), freq="M")
    adjacent = np.diff(ids.asi8) == 1
    ten = TENORS * 3
    rx = log[1:, ten - 2] - log[:-1, ten - 1] + log[:-1, :1]
    path = []
    for n in range(120, len(ids) + 1):
        pairs = adjacent[: n - 1]
        par, x, _ = _estimate(
            -log[:n] / grid,
            np.all(masks[:n], 0),
            pairs,
            rx[: n - 1][pairs],
            2,
            periods_per_year=12,
        )
        # 36 monthly steps. Price recursion is in log units, divide by three years.
        a, v = par.recursion()
        fitted = -(a[35] + x[-1] @ v[35]) / 3
        eh = par.physical_average(x[-1])[35] * 3
        radius = max(_radius(par.phi), _radius(par.phi - par.lambda1))
        path.append([ids[n - 1], 100 * eh, 100 * (fitted - eh), radius])
    return path


def contrasts(b, path, spec):
    state = pd.DataFrame(path, columns=["period", "EH", "TP", "radius"])
    state.index = state.period.dt.end_time.dt.normalize() + pd.Timedelta(days=2)
    left = pd.DataFrame(index=b.prod.index + pd.offsets.MonthEnd(0))
    m = pd.merge_asof(
        left,
        state[["EH", "TP", "radius"]]
        .astype(float)
        .rename_axis(None)
        .set_axis(state.index.astype("datetime64[ns]")),
        left_index=True,
        right_index=True,
        tolerance=pd.Timedelta(days=110 if spec.startswith("Q") else 40),
    )
    assert m.index.equals(left.index)
    m.index = b.prod.index
    m = m[m.radius < 1]
    rows = []
    for col in b.prod:
        d = b.product_design(b.prod.loc[m.index, col], m)
        x = sm.add_constant(d[["ylag", "dy_lag", "EHlag", "TPlag", "dEH", "dTP"]])
        if len(d) < 12 or np.linalg.matrix_rank(x) < x.shape[1]:
            rows.append([spec, col, len(d), *([np.nan] * 6)])
            continue
        f = sm.OLS(d.dy, x).fit(cov_type="HAC", cov_kwds={"maxlags": 6})
        test = f.t_test("dEH=dTP")
        rows.append(
            [
                spec,
                col,
                len(d),
                f.params.dEH,
                f.params.dTP,
                f.params.dEH - f.params.dTP,
                *test.conf_int().ravel(),
                np.asarray(test.pvalue).item(),
            ]
        )
    frame = pd.DataFrame(rows, columns="model product n EH TP diff lo hi p".split())
    frame["holm"] = multipletests(frame.p.fillna(1), method="holm")[1]
    return frame


def retail(fits):
    rows = []
    for shock in ["EH", "TP"]:
        paths = {}
        for side in ["loan", "deposit"]:
            f = fits["households." + side + ".1_3y"][0].params
            y = dy = 0.0
            path = []
            for j in range(12):
                dy = (
                    f.ylag * y
                    + f.dy_lag * dy
                    + (f["d" + shock] if j == 0 else f[shock + "lag"])
                )
                y += dy
                path.append(y * 100)
            paths[side] = np.array(path)
        for mode in ["monthly", "cohort"]:
            loan, deposit = [
                v if mode == "monthly" else v.cumsum() / 12 for v in paths.values()
            ]
            for i, (loan_rate, d) in enumerate(zip(loan, deposit)):
                rows.append([shock, mode, i + 1, loan_rate, d, (loan_rate - d) / 120])
    return pd.DataFrame(
        rows, columns="shock mode month loan_bp deposit_bp nii_mln".split()
    )


def products(b):
    frames = []
    for k in (1, 2, 3):
        path = []
        for n in range(40, len(b.curves) + 1):
            model = b.ACM().fit(b.curves[:n], n_factors=k)
            assert model.diagnostics["factors"] == k
            h = model.history
            path.append(
                [
                    pd.Period(model.dates[-1], freq="Q"),
                    100 * h["physical_average"][-1, 11],
                    100 * h["premium_eh"][-1, 11],
                    max(model.diagnostics["radius_p"], model.diagnostics["radius_q"]),
                ]
            )
        frames.append(contrasts(b, path, "Q" + str(k)))
    np.testing.assert_allclose(
        frames[1]["diff"], b.h3_table.difference_pp_per_pp, atol=1e-8
    )
    for mode in ("last", "daily", "weekly"):
        frames.append(contrasts(b, monthly(b, mode), "M2_" + mode))
    paths = retail(b.product_fits)
    totals = (
        paths.groupby(["shock", "mode"])[["loan_bp", "deposit_bp", "nii_mln"]]
        .sum()
        .reset_index()
    )
    totals[["loan_bp", "deposit_bp"]] /= 120
    totals.columns = ["shock", "mode", "income_mln", "expense_mln", "nii_mln"]
    np.testing.assert_allclose(totals.income_mln - totals.expense_mln, totals.nii_mln)
    return dict(h3=pd.concat(frames, ignore_index=True), retail=paths, nii=totals)
