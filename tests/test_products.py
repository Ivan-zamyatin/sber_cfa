from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest

from echo import ZeroCurve
from echo.ecm import ProductECM, Sample
from echo.product_forecast import backtest, fit_parameters, forecast, shocks
from echo.products import FundingBase, ProductPanel, par_rate


def curve(day, r, ts):
    return ZeroCurve(day, ts, -np.array(ts) * r)


D = date(2020, 1, 1)


def test_weight_ends_at_observed_overlap():
    gov = curve(D, 0.12, [0.25, 1, 3, 7])
    ois = curve(D, 0.08, [0.01, 0.25, 1])
    b = FundingBase.build(gov, ois)
    assert b.point(0.25) == pytest.approx((0.08, 0, "ois"))
    assert b.point(0.5)[:2] == pytest.approx((0.1, 0.5))
    assert b.point(1)[:2] == pytest.approx((0.12, 1))
    assert b.point(2)[2] == "ofz"
    assert np.isnan(b.rate(8)) and np.isnan(b.rate(0.001))
    assert FundingBase.build(gov).point(0.75)[2] == "no_overlap"
    assert np.isnan(FundingBase.build(gov, scenario="gov_only").rate(0.2))
    with pytest.raises(ValueError):
        FundingBase.build(gov, curve(D + timedelta(days=1), 0.1, [0.1, 1]))


def test_pricing_schedule():
    base = FundingBase.build(curve(D, 0.1, [0.25, 0.5, 1, 5]), scenario="gov_only")
    assert base.rate(1) == pytest.approx(np.expm1(0.1))
    assert base.rate(1, "equal_principal") == pytest.approx(4 * np.expm1(0.1 / 4))
    assert par_rate([0.95, 0.89], [0.5, 0.5], [0.5, 0.5]) == pytest.approx(
        (1 - 0.5 * (0.95 + 0.89)) / (0.5 * 0.95 + 0.25 * 0.89)
    )
    with pytest.raises(ValueError):
        par_rate([1], [1], [0])


def test_monthly_calendar_weights_and_lag():
    ds = [D - timedelta(days=1), D, D + timedelta(days=1)]
    bases = {
        d: FundingBase.build(curve(d, r, [0.25, 1, 3]), scenario="gov_only")
        for d, r in zip(ds, [0.05, 0.08, 0.12])
    }
    name = "a.deposit.1_3y"
    row = dict(
        month=D,
        instrument_id=name,
        rate=0.07,
        instrument="deposit",
        in_partition=True,
        maturity_bucket="1_3y",
        maturity_from="P1Y",
        maturity_to="P3Y",
        turnover_share=0.2,
    )
    weights = {(name, D): 3, (name, ds[-1]): 1}
    r = ProductPanel.build([row], bases, weights=weights, lag=1)[0]
    assert r["f_pp"] == pytest.approx(
        50 * (0.75 * np.expm1(0.1) + 0.25 * np.expm1(0.16))
    )
    assert r["y_pp"] == pytest.approx(7)
    assert ProductPanel.build([row], bases, lag=2)[0]["f_pp"] is None
    trades = [
        dict(price_date=d, series=name, rate=0.07, amount=w, term=2.0)
        for d, w in zip(ds[1:], [3, 1])
    ]
    actual = ProductPanel.deals(trades, bases)[0]
    assert actual["f_pp"] == pytest.approx(
        ProductPanel.build([row], bases, weights=weights)[0]["f_pp"]
    )


def test_mix_identity_excludes_demand_and_skips_missing_months():
    rows = [
        dict(
            month=date(2020, m, 1),
            instrument_id=f"a.deposit.{k}",
            maturity_bucket=str(k),
            rate=0.02 * m + 0.001 * k,
            in_partition=True,
            turnover_share=k + m,
        )
        for m in (1, 2, 4)
        for k in range(6)
    ]
    rows.append(dict(in_partition=True, maturity_bucket="demand"))
    parts = ProductPanel.composition(rows)
    assert len(parts) == 1 and parts[0]["price_pp"] == pytest.approx(2)
    assert parts[0]["price_pp"] + parts[0]["mix_pp"] == pytest.approx(
        parts[0]["change_pp"]
    )


def test_two_half_times():
    p = dict(beta=0.8, kappa=0.25, theta0=0.3)
    path = ProductECM.response(p)
    np.testing.assert_allclose(path[:3] * 100, [30, 42.5, 51.875])
    assert ProductECM.half_time(path, 0.8, 0.8) == 1
    gap = ProductECM.response(p, gap=True)
    assert ProductECM.half_time(gap, 0, 1) == 3
    assert (
        ProductECM.half_time(ProductECM.response(dict(p, kappa=1), gap=True), 0, 1) == 1
    )
    assert np.isnan(ProductECM.half_time(path, 0.049, 0.049))
    assert np.isinf(ProductECM.half_time(path[:1], 0.8, 0.8))
    assert ProductECM.half_time(np.array([0.6, 0.1, 0.7, 0.9]), 1, 1) == 2
    with pytest.raises(ValueError):
        ProductECM.response(dict(p, phi=-0.95))


def test_sample_no_bridge_and_duplicates():
    row = dict(month=D, series="a.loan.t", y_pp=10, f_pp=7)
    for extra in [row, dict(row, month=date(2020, 3, 1)), dict(row, f_pp=None)]:
        with pytest.raises(ValueError):
            Sample.from_panel([row, extra])


def test_expanding_forecasts_do_not_read_future_market():
    rng = np.random.default_rng(411)
    months = tuple(date(2014 + i // 12, 1 + i % 12, 1) for i in range(63))
    f = rng.normal(size=(63, 2)).cumsum(0)
    y = 0.9 * f + rng.normal(size=f.shape)
    s = Sample(months, ("a.loan.x", "a.loan.y"), y, f)
    p = fit_parameters(s, "common")[0]
    assert p[0, 1] == p[1, 1]
    sub = s.prefix(60)
    idx, market = shocks(sub, 3, 100, 10)
    r = forecast(sub, "carry", idx, market)
    assert np.all(r.median == y[59])
    before = list(backtest(s, paths=100))
    modified = replace(s, y=y.copy(), f=f.copy())
    modified.y[60:] += 20
    modified.f[60:] -= 20
    after = list(backtest(modified, paths=100))
    comparable = [(a, b) for a, b in zip(before, after) if a["origin"] == months[59]]
    assert len(comparable) == 20
    for a, b in comparable:
        assert a["forecast_pp"] == b["forecast_pp"] and a["actual_pp"] != b["actual_pp"]


def test_development_partition_and_output_units():
    from scripts.run_products import END, inputs, selected

    rows, bases = inputs()
    panel = ProductPanel.build(rows, bases)
    s = Sample.from_panel(selected(panel))
    assert s.y.shape == s.f.shape == (102, 16)
    assert max(bases) < END and s.months[-1] == date(2022, 6, 1)
    assert len([r for r in panel if r["f_pp"] is None]) == 8 * 102
    assert len([r for r in panel if r["family"] == "households.mortgage"]) == 55
    assert s.y[0, s.names.index("households.deposit.181d_1y")] == pytest.approx(7.17)
    assert np.isfinite(s.f).all()
    comp = ProductPanel.composition(rows)
    assert len(comp) == 4 * 101
    assert max(abs(r["change_pp"] - r["price_pp"] - r["mix_pp"]) for r in comp) < 1e-10


def test_posterior_gate_and_shape():
    from types import SimpleNamespace

    from echo.product_forecast import posterior_forecast

    rng = np.random.default_rng(16)
    s = Sample(
        tuple(range(20)),
        ("a.loan.x", "a.deposit.x"),
        rng.normal(size=(20, 2)),
        rng.normal(size=(20, 2)),
    )
    draws = {
        k: np.full((50, 2), v)
        for k, v in dict(
            kappa=0.25, beta=0.8, theta0=0.3, theta1=0.1, a=0, sigma=0.5
        ).items()
    }
    m = SimpleNamespace(
        feedback=False,
        lag_y=False,
        control_stats=None,
        draws=draws,
        means=np.zeros((2, 2)),
        names=s.names,
        diagnostics={"passed": False},
    )
    _, market = shocks(s, 6, 50, 45)
    with pytest.raises(ValueError):
        posterior_forecast(s, m, market, 31)
    m.diagnostics["passed"] = True
    pred = posterior_forecast(s, m, market, 31)
    assert pred.median.shape == (6, 2)
    assert np.all((pred.low <= pred.median) & (pred.median <= pred.high))


def test_saved_validation_has_paired_cells_and_consistent_units():
    import csv
    from collections import defaultdict

    from scripts.run_products import END, OUT
    from echo.products import month_id

    def read(name):
        with (OUT / f"{name}.csv").open() as f:
            return list(csv.DictReader(f))

    checks = read("rolling_chains")
    assert len({r["origin"] for r in checks}) == len(checks) == 42
    for r in checks + read("chains") + read("lag_chains") + read("feedback"):
        assert r["passed"] == "True" and int(r["divergences"]) == 0
        assert float(r["rhat"]) < 1.01
        assert min(float(r[key]) for key in ("ess_bulk", "ess_tail")) > 400
    cells = defaultdict(dict)
    for r in read("rolling_predictions"):
        d, target = map(date.fromisoformat, (r["origin"], r["target"]))
        assert month_id(target) - month_id(d) == int(r["h"]) and target < END
        k = r["origin"], r["target"], r["series"]
        assert r["method"] not in cells[k]
        y = float(r["actual_pp"])
        cells[k][r["method"]] = y
        assert float(r["error_bp"]) == pytest.approx(
            (float(r["forecast_pp"]) - y) * 100
        )
        assert (r["covered"] == "True") == (float(r["lo"]) <= y <= float(r["hi"]))
    assert len(cells) == 994
    for row in cells.values():
        assert set(row) == {
            "posterior",
            "ardl",
            "asymmetric",
            "differences",
            "carry",
            "common",
        }
        assert len(set(row.values())) == 1
    attribution = read("ardl_attribution")
    assert len(attribution) == 3 * len(cells)
    for r in attribution:
        if r["supported"] == "True":
            parts = sum(float(r[k]) for k in ("market_bp", "term_bp", "remaining_bp"))
            assert parts == pytest.approx(float(r["error_bp"]), abs=1e-9)
        else:
            assert r["position"] == "lower" and r["series"].endswith(".91_180d")
            assert not r["term_bp"] and not r["remaining_bp"]
