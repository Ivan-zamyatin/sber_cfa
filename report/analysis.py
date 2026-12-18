"""Event projections supplementing research.ipynb. All rates in basis points."""

from pathlib import Path
import numpy as np
import pandas as pd
import statsmodels.api as sm
from statsmodels.stats.diagnostic import acorr_ljungbox
from statsmodels.stats.multitest import multipletests
from statsmodels.tsa.stattools import adfuller, coint

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data/clean"
OUT = HERE / "build"
Y = ["RUONIA", "RUSFAR", "1Y", "5Y", "10Y"]
H = [0, 1, 2, 5, 10]
BREAKS = ["2022-02-28", "2023-08-15"]


def load(name, col):
    frame = pd.read_parquet(DATA / f"{name}.parquet")
    return frame.set_index(pd.to_datetime(frame[col])).sort_index()


def sample(horizons=H, asset=None):
    on = load("overnight", "trade_date")[["ruonia", "rusfar_on", "key_rate"]]
    on.columns = ["RUONIA", "RUSFAR", "k"]
    gov = load("gov_zero", "date")
    yields = gov.pivot(columns="tenor_years", values="yield")[[1, 5, 10]]
    yields.columns = Y[2:]
    markets = [asset] if asset else Y
    panel = on.join(yields, how="outer")[markets + ["k"]].dropna() * 1e4
    panel["deficit"] = load("liquidity", "value_date").deficit_rub / 1e12
    decisions = load("policy", "meeting_date").dropna(subset=["change_bp"])
    decisions["next"] = decisions.index.to_series().shift(-1)
    rows = []
    for t, r in decisions.iterrows():
        if not r.scheduled or t not in panel.index:
            continue
        i = panel.index.get_loc(t)
        if i < 6 or i + max(horizons) >= len(panel):
            continue
        dates = panel.index[i - 6 : i + max(horizons) + 1]
        if (
            dates[-1] >= r["next"]
            or (t - dates[5]).days > 5
            or (dates[-1] - t).days > 21
        ):
            continue
        prev = panel.iloc[i - 1]
        if pd.isna(prev.deficit):
            continue
        assert np.isclose(panel.iloc[i + 1].k - prev.k, r.change_bp)
        for y in markets:
            row = dict(
                date=t,
                asset=y,
                step=r.change_bp,
                deficit=prev.deficit,
                spread=prev[y] - prev.k,
                trend=prev[y] - panel.iloc[i - 6][y],
            )
            for h in horizons:
                row[f"h{h}"] = panel.iloc[i + h][y] - prev[y]
            rows.append(row)
    events = pd.DataFrame(rows)
    assert not events.isna().any().any()
    assert events.groupby("date").size().eq(len(markets)).all()
    return on * 1e4, panel, events


def estimate(sub, h, break_date=None, controls=True, lag=2, spread=False):
    x = sub[["step", "deficit", "trend"] if controls else ["step"]].copy()
    if spread:
        x["spread"] = sub.spread
    if break_date:
        x["post"] = (sub.date >= break_date).astype(float)
        x["shift"] = x.step * x.post
    return sm.OLS(sub[f"h{h}"], sm.add_constant(x)).fit(
        cov_type="HAC", cov_kwds={"maxlags": lag, "use_correction": True}, use_t=True
    )


def diagnostics(panel, events):
    tests = []
    for y in ["k"] + Y:
        level = panel[y]

        def adf(x):
            return adfuller(x, maxlag=20, autolag="BIC", result_object=False)[1]

        test = dict(asset=y, level=adf(level), diff=adf(level.diff().dropna()))
        if y != "k":
            test["spread"] = adf(level - panel.k)
            test["eg"] = coint(level, panel.k, maxlag=20, autolag="bic")[1]
            sub = events.loc[events.asset == y]
            fit = estimate(sub, 5)
            test["lb3"] = acorr_ljungbox(fit.resid, lags=[3]).lb_pvalue.iloc[0]
            test["p_full"] = float(np.asarray(fit.t_test("step=1").pvalue).item())
            test["simple"] = estimate(sub, 5, controls=False).params.step * 100
            test["no2022"] = (
                estimate(sub[sub.date.dt.year != 2022], 5).params.step * 100
            )
            test["hac4_se"] = estimate(sub, 5, lag=4).bse.step * 100
        tests.append(test)
    return pd.DataFrame(tests)


def results(events):
    coefs, breaks = [], []
    for y in Y:
        sub = events.loc[events.asset == y]
        for h in H:
            fit = estimate(sub, h)
            lower, upper = fit.conf_int().loc["step"] * 100
            coefs.append(
                dict(asset=y, h=h, beta=fit.params.step * 100, lo=lower, hi=upper)
            )
        for cut in BREAKS:
            fit = estimate(sub, 5, cut)
            pre = fit.params.step * 100
            breaks.append(
                dict(
                    asset=y,
                    cut=cut,
                    pre=pre,
                    post=pre + 100 * fit.params["shift"],
                    p=fit.pvalues["shift"],
                    npre=(sub.date < cut).sum(),
                )
            )
    shifts = pd.DataFrame(breaks)
    shifts["holm"] = multipletests(shifts.p, method="holm")[1]
    return pd.DataFrame(coefs), shifts


def sensitivity(events):
    # The same two candidate dates, five series and Holm family in each design.
    wide = sample([5])[2]
    rows = []
    for spec, frame in [
        ("short_window", wide),
        ("no2022", events[events.date.dt.year != 2022]),
        ("spread", events),
        ("hac4", events),
    ]:
        group = []
        for y in Y:
            sub = frame[frame.asset == y]
            for cut in BREAKS:
                fit = estimate(
                    sub, 5, cut, lag=4 if spec == "hac4" else 2, spread=spec == "spread"
                )
                group.append(
                    dict(
                        spec=spec,
                        asset=y,
                        cut=cut,
                        n=len(sub),
                        pre=100 * fit.params.step,
                        post=100 * (fit.params.step + fit.params["shift"]),
                        p=fit.pvalues["shift"],
                    )
                )
        test = pd.DataFrame(group)
        test["holm"] = multipletests(test.p, method="holm")[1]
        rows.append(test)
    return pd.concat(rows, ignore_index=True)


def paired(events):
    # Stack both equations on the same meetings. Use the difference of the
    # slope influence functions so cross-market covariance enters the HAC.
    from scipy.stats import t
    from statsmodels.stats.sandwich_covariance import S_hac_simple

    weights = {}
    beta = {}
    for y in Y:
        sub = events.loc[events.asset == y].set_index("date").sort_index()
        fit = estimate(sub, 1)
        w = fit.model.pinv_wexog[1] * fit.resid
        weights[y] = w
        beta[y] = fit.params.step
    rows = []
    for y in Y[:2]:
        d = (weights[y] - weights["10Y"]).dropna()
        n = len(d)
        assert n == events.date.nunique()
        se = np.sqrt(S_hac_simple(d.to_numpy(), nlags=2)[0, 0] * n / (n - 4))
        delta = beta[y] - beta["10Y"]
        rows.append(
            dict(
                asset=y,
                diff_bp=100 * delta,
                se_bp=100 * se,
                p=2 * t.sf(abs(delta / se), n - 4),
            )
        )
    res = pd.DataFrame(rows)
    res["holm"] = multipletests(res.p, method="holm")[1]
    return res


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    on, panel, events = sample()
    print(panel.index[[0, -1]], len(panel), events.date.nunique())
    print(
        events.iloc[::5]
        .groupby(events.iloc[::5].date.dt.year)
        .step.agg(["min", "max", "size"])
    )
    coef, shifts = results(events)
    for name, tab in dict(
        events=events,
        projections=coef,
        paired=paired(events),
        breaks=shifts,
        sensitivity=sensitivity(events),
        tests=diagnostics(panel, events),
    ).items():
        tab.to_csv(OUT / f"{name}.csv", index=False)
        if name != "events":
            print(tab.to_string(index=False, float_format=lambda x: f"{x:.5g}"))
