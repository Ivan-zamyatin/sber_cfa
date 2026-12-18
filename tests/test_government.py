from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from echo import DataStore, ZeroCurve
from echo.acm import ACM, TENORS, excess_returns
from echo.gov import BasisSlice, GovernmentBasis, grid_values, quarterly_curves

T = np.array([0.25, 0.5, 0.75, 1, 2, 3, 5, 7, 10])


def curves(n=47, flat=False):
    rng = np.random.default_rng(42)
    result = []
    for i in range(n):
        d = date(2000 + i // 4, 3 * (1 + i % 4), 25)
        y = (
            0.10
            if flat
            else 0.08 + rng.normal(0, 0.01) + rng.normal(0, 0.02) * np.exp(-T / 3)
        )
        result.append(ZeroCurve(d, T, -T * y, index="OFZ"))
    return result


def test_flat_degeneracy_and_roll():
    data = curves(flat=True)
    y, observed = grid_values(data[0])
    assert observed.sum() == 9
    p = np.repeat([-(np.arange(1, 41) / 4) * y], 4, axis=0)
    np.testing.assert_allclose(excess_returns(p), 0, atol=1e-14)
    with pytest.raises(ValueError, match="Degenerate"):
        ACM().fit(data)
    p[1, 38] += 0.02
    assert excess_returns(p)[0, -1] == pytest.approx(0.02)


def test_pca_rank_sign_gap_and_repricing():
    data = curves()
    del data[12]
    m = ACM().fit(data, 3)
    assert m.diagnostics["rank_reduced"] and m.diagnostics["factors"] == 2
    assert m.diagnostics["exploratory"] and m.diagnostics["longest_run"] == 34
    assert m.returns.shape == (44, len(TENORS)) and not m.pairs[11]
    assert m.days[11] > 150
    np.testing.assert_allclose(m.returns, excess_returns(m.log_prices)[m.pairs])
    p = m.params
    assert p.loadings.shape == (2, 9)
    for row in p.loadings:
        assert row[np.argmax(abs(row))] > 0
    h = m.history
    np.testing.assert_allclose(h["fitted_yield"][:, 0], h["physical_average"][:, 0])
    np.testing.assert_allclose(h["premium_repricing"][:, 0], 0, atol=1e-14)
    np.testing.assert_allclose(
        h["actual_yield"], h["physical_average"] + h["premium_eh"] + h["fit_error"]
    )
    np.testing.assert_allclose(
        h["actual_yield"],
        h["zero_risk_yield"] + h["premium_repricing"] + h["fit_error"],
    )
    np.testing.assert_allclose(
        h["fitted_no_noise"][:, 1] - h["fitted_yield"][:, 1], p.residual_var, atol=1e-14
    )
    x = m.factors[-1]
    expected = 2 * (2 * p.delta0 + p.delta1 @ (x + p.mu + p.phi @ x))
    assert h["physical_average"][-1, 1] == pytest.approx(expected)
    assert m.predict()["support"] == "model_only"


def test_filter_and_interpolation():
    data = curves()
    c = data[0]
    later = ZeroCurve(c.as_of + timedelta(days=1), [0.25, 1, 10], [-0.01, -0.08, -1.0])
    y, obs = grid_values(later)
    assert y[1] == pytest.approx((0.01 + 0.07 / 3) / 0.5)
    assert not obs[1]
    assert quarterly_curves([later, c]) == [later]
    assert quarterly_curves([later, c], lambda v: v is not later) == [c]
    m = ACM().fit([later, *data[1:]], 2)
    assert m.pillars.sum() == 3


def test_release_cutoff_and_future_perturbations():
    store = DataStore()
    # DataStore.end is exclusive. A truncated closed quarter must not enter the fit.
    partial = store.load("gov_zero", end=date(2022, 6, 30))
    m = ACM().fit(partial)
    assert m.dates[-1] == date(2022, 3, 31)
    full = ACM().fit(store.load("gov_zero", end=date(2022, 7, 1)))
    assert full.dates[-1] == date(2022, 6, 30)
    assert full.diagnostics["pairs"] == 66
    assert full.observed.sum() == 67 * 9
    np.testing.assert_allclose(m.log_prices, full.log_prices[:-1])


def snapshots(n=15):
    gov, ois = [], []
    t = np.array([1.0, 2.0, 3.0])
    for i in range(n):
        d = date(2020, 1, 1) + timedelta(days=i)
        ts = datetime.combine(d, datetime.min.time(), timezone.utc)
        pay = {str(k): d + timedelta(days=k * 365) for k in (1, 2, 3)}
        b = 0.005 + 0.001 * np.sin(i) + 0.002 * np.cos(i) * np.exp(-t / 2)
        gov.append(BasisSlice(ZeroCurve(d, t, -t * (0.1 + b), index="OFZ"), ts, pay))
        ois.append(
            BasisSlice(
                ZeroCurve(d, t, -t * 0.1, index="RUONIA", collateral="RUB"), ts, pay
            )
        )
    return gov, ois


def test_basis_matching_and_forecasts():
    g, o = snapshots()
    m = GovernmentBasis().fit(g, o)
    assert m.history[0]["support"] == "observed"
    assert m.history[0]["basis"] == pytest.approx(0.005 + 0.002 * np.exp(-0.5))
    assert m.ar["1"]["n"] == 14
    assert m.predict("1")["support"] == "model_only"
    assert m.predict("3", "var")["basis"] == pytest.approx(
        0.005 + 0.001 * np.sin(15) + 0.002 * np.cos(15) * np.exp(-1.5)
    )
    o[4] = replace(o[4], timestamp=None)
    m.fit(g, o)
    assert m.ar["1"]["n"] == 12 and m.var["n"] == 12


def test_no_extrapolation_or_unmatched_subtraction():
    g, o = snapshots(1)
    s = o[0]
    for bad in [
        replace(s, timestamp=s.timestamp + timedelta(seconds=1)),
        replace(s, convention="annual_effective"),
        replace(s, payments={}),
    ]:
        m = GovernmentBasis().fit(g, [bad])
        assert all(r["support"] == "missing" and r["basis"] is None for r in m.history)
    c = ZeroCurve(
        s.curve.as_of, [0.5, 2], [-0.05, -0.2], index="RUONIA", collateral="RUB"
    )
    m = GovernmentBasis().fit(g, [replace(s, curve=c)])
    assert [r["support"] for r in m.history] == ["interpolated", "observed", "missing"]
    assert m.predict("3", "var")["basis"] is None


def test_expanding_forecast_does_not_read_next_curve():
    from scripts.run_government import expanding

    data = curves(41)
    before = list(expanding(data))
    data[-1] = ZeroCurve(data[-1].as_of, T, -T * 0.35, index="OFZ")
    after = list(expanding(data))
    assert len(before) == len(after) == 4 * len(T)
    assert before[0]["actual"] != after[0]["actual"]
    np.testing.assert_array_equal(
        [r["forecast"] for r in before], [r["forecast"] for r in after]
    )


def test_no_risk_or_noise_premia():
    m = ACM().fit(curves())
    p = m.params
    neutral = replace(
        p,
        lambda0=np.zeros_like(p.lambda0),
        lambda1=np.zeros_like(p.lambda1),
        sigma=np.zeros_like(p.sigma),
        residual_var=0.0,
    )
    y = neutral.yields(m.factors)
    np.testing.assert_allclose(y, neutral.yields(m.factors, risk=False), atol=1e-14)
    np.testing.assert_allclose(y, neutral.physical_average(m.factors), atol=1e-14)
