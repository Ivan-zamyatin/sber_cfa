from dataclasses import replace
from datetime import date, timedelta
import numpy as np
import pytest
from echo import (
    State,
    Decision,
    ShockTape,
    PathEngine,
    PressureModel,
    PolicyModel,
    SegmentModel,
    Regime,
    Schedule,
    Sessions,
    Swap,
    Pricer,
    TailError,
)
from echo.paths import log_factor


def day(i):
    return date(2024, 12, 19) + timedelta(days=i)


def intervals(nodes=(0, 1, 4, 5, 6)):
    return [dict(start=day(a), end=day(b), pu_id="p") for a, b in zip(nodes, nodes[1:])]


state = State(day(0), 0.15, 0.15, None, 0.04, "p", (0.14, 0.16), "test")


def engine(*events, sd=0.01, sz=0.05, **kw):
    k = PolicyModel().fit([])
    k.intercept, k.rho, k.variance = 0.03, 0.9, sd**2
    z = PressureModel()
    z.rho, z.beta, z.sigma = 0.5, np.zeros(5), sz
    s = SegmentModel()
    s.alpha, s.beta_A, s.sigma, s.regime = 0.0, 0.5, 0.1, Regime()
    return PathEngine(k, z, s, events, **kw)


def test_common_shocks_and_zero_prices():
    g = intervals()
    t = ShockTape.normal(g, 64, 3)
    bigger = ShockTape.normal(g, 128, 3)
    assert not np.array_equal(t.policy, t.liquidity)
    for name in ("policy", "liquidity"):
        np.testing.assert_array_equal(getattr(t, name), getattr(bigger, name)[:64])
    e = engine(Decision(day(1), day(4)))
    p, q = [e.simulate(state, g, t, measure) for measure in ("P", "Q")]
    for name in ("k", "z", "A", "rate", "log_growth"):
        a = getattr(p, name)
        assert a.dtype == np.float64 and a.shape == (64, len(g))
        np.testing.assert_array_equal(a, getattr(q, name))
    row = Pricer().decompose(p, q, [day(6)])[0]
    assert row["risk_shift"] == 0 and row["convexity"] < 0
    assert row["discount"] == pytest.approx(q.discount(day(6)).mean())
    assert row["OIS"] == pytest.approx(-np.log(q.discount(day(6)).mean()) / (6 / 365))
    assert abs(row["closure"]) < 1e-10


def test_after_fixing_release_and_q_innovations():
    g = intervals()
    t = ShockTape(np.ones((2, 4)), np.zeros((2, 4)))
    e = engine(Decision(day(1), day(4), True), lambda_k=0.25, lambda_z=0.2)
    p, q = [e.simulate(state, g, t, m) for m in "PQ"]
    # Friday before the release still has the physical expectation, even under Q.
    np.testing.assert_allclose(q.A[0], [0.015, 0.015, 0, 0])
    np.testing.assert_allclose(q.k[0], [0.15, 0.15, 0.1725, 0.1725])
    np.testing.assert_allclose(p.k[0], [0.15, 0.15, 0.175, 0.175])
    np.testing.assert_allclose(q.z[0], [0.04, 0.01, -0.005, -0.0125])
    before = replace(e, decisions=(Decision(day(1), day(4)),)).simulate(
        state, g, t, "Q"
    )
    assert before.k[0, 1] == q.k[0, 1]
    assert before.A[0, 1] == pytest.approx(0.0225)
    assert q.log_growth[0, 1] == pytest.approx(np.log1p(q.rate[0, 1] * 3 / 365))


def test_pending_and_same_day():
    g = intervals()
    e = engine(Decision(day(4), day(4)))
    p = e.simulate(
        replace(state, k_announced=0.17, effective_date=day(1)),
        g,
        ShockTape(np.zeros((1, 4)), np.zeros((1, 4))),
    )
    np.testing.assert_allclose(p.k[0], [0.15, 0.17, 0.183, 0.183])
    np.testing.assert_allclose(p.A[0], [0.033, 0.013, 0, 0])
    g[2]["pu_id"] = g[3]["pu_id"] = "new"
    p = e.simulate(state, g, ShockTape(np.zeros((1, 4)), np.zeros((1, 4))))
    assert p.A[0, 0] == 0 and p.z[0, 2] == 0


def test_pu_split_preserves_deal():
    g = intervals((0, 1, 2, 4))
    g[2].update(pu_id="next", fixing_date=day(1))
    p = engine().simulate(state, g, ShockTape.normal(g, 10))
    np.testing.assert_array_equal(p.rate[:, 2], p.rate[:, 1])
    np.testing.assert_allclose(
        p.log_growth[:, 1:].sum(1), np.log1p(p.rate[:, 1] * 3 / 365)
    )


def test_zero_variance_and_swap_identity():
    g = intervals()
    e = engine(Decision(day(1), day(4)), sd=0, sz=0, lambda_k=1, lambda_z=1)
    t = ShockTape.normal(g, 16)
    p, q = [e.simulate(state, g, t, m) for m in "PQ"]
    pricer = Pricer()
    row = pricer.decompose(p, q, [day(6)])[0]
    assert abs(row["term_premium"]) < 1e-12 and row["risk_shift"] == 0
    cal = Sessions([*p.dates, p.end])
    leg = Schedule.build(day(0), day(6), cal)
    assert pricer.swap(q, Swap(leg, leg))["par"] == pytest.approx(row["par"])
    assert pricer.swap(q, Swap(leg, leg, "KEYRATE-AVERAGE"))["par"] == pytest.approx(
        np.average(q.k[0], weights=[1, 3, 1, 1])
    )
    with pytest.raises(ValueError):
        pricer.swap(p, Swap(leg, leg))


def test_tail_continuation_and_stop():
    v, mask = log_factor(np.array([-2.0, -0.500001, -0.5, -0.499999]))
    assert np.isfinite(v).all() and mask.tolist() == [True, True, False, False]
    assert v[0] == pytest.approx(np.log(0.5) - 3)
    np.testing.assert_allclose(np.diff(v[1:]) / 1e-6, [2, 2], rtol=2e-6)
    e = engine()
    e.segment.alpha = -500.0
    with pytest.raises(TailError) as err:
        Pricer().control({"bad": e}, state, intervals(), [day(6)], initial=4)
    assert err.value.frequencies == {"P": 1.0, "Q": 1.0}


def test_adaptive_cap_and_reproducibility():
    scenarios = {"case": engine(Decision(day(1), day(4)))}

    def run():
        return Pricer().control(
            scenarios,
            state,
            intervals(),
            [day(6)],
            initial=8,
            max_paths=32,
            tolerance_bp=1e-9,
        )

    report = run()
    assert report == run() and not report.converged
    assert [r["n_paths"] for r in report.convergence] == [8, 16, 32]
    assert report.curves["case"][0]["se_bp"] > 0


def test_invalid_or_partial_grid():
    g = intervals()
    t = ShockTape.normal(g, 10)
    e = engine(Decision(day(7), day(8)))
    with pytest.raises(ValueError):
        e.simulate(state, g, t, "X")
    with pytest.raises(ValueError):
        e.simulate(state, g[:-1], t)
    with pytest.raises(ValueError):
        e.simulate(state, g, t).discount(day(3))
    with pytest.raises(ValueError):
        e.simulate(state, [*g[:-1], dict(g[-1], last=False)], t)
    g[-1].update(last=False, pu_last_start=day(8))
    np.testing.assert_allclose(e.simulate(state, g, t).A, 0.015)
    with pytest.raises(ValueError):
        e.simulate(state, [g[0], dict(g[1], start=day(2)), *g[2:]], t)
