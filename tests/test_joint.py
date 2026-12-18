from dataclasses import replace
from datetime import timedelta

import numpy as np
import pytest

from echo import DataStore, JointModel, Regime
from echo.joint import Physical, quote_scale, rank_check, standard_prices
from echo.joint_pricing import BatchOIS
from echo.risk import paired
from scripts.run_joint import prepare_joint


@pytest.fixture(scope="module")
def sample():
    return prepare_joint(DataStore())


def test_held_out_scales_and_rank():
    assert quote_scale(0.12, 0.12001) == 0.0001
    assert quote_scale(0.12, 0.121) == pytest.approx(0.0005)
    assert quote_scale(held_out=[-0.002, 0.001, 0.005]) == 0.002
    assert quote_scale(fallback_bp=10) == 0.001
    with pytest.raises(ValueError):
        quote_scale()
    with pytest.raises(ValueError):
        quote_scale(0.12, 0.11)
    assert rank_check([[1, 0], [0, 2]], [1, 2]) == 1
    assert rank_check([[1, 2], [2, 4]], [1, 1]) < 1e-6
    assert rank_check([[1, 2]], [1]) == 0


def test_cutoffs_and_weekly_split(sample):
    tr, valid, archive = sample
    tr.validate()
    assert len({q.state.as_of.isocalendar()[:2] for q in tr.quotes}) == len(tr.quotes)
    assert (
        max(q.contract.fixed[-1].pay for q in tr.quotes)
        < tr.cutoff.date()
        <= valid[0].state.as_of
    )
    assert max(q.contract.fixed[-1].pay for q in valid) < archive[max(archive)]["end"]
    future = tr.cutoff + timedelta(days=1)
    for bad in [
        replace(tr, quotes=valid),
        replace(tr, quotes=[replace(tr.quotes[0], known=future)]),
        replace(tr, days=[dict(tr.days[-1], update=future)]),
        replace(tr, events=[dict(tr.events[0], available_ts=future)]),
    ]:
        with pytest.raises(ValueError):
            bad.validate()


def test_batch_and_gradients(sample):
    tr = sample[0]
    q = tr.quotes[::5]
    tape = paired(range(max(len(r.grid) for r in q)), 8, 7)
    p = Physical(tr, Regime())
    x = p.start.copy()
    x[14:] = [-0.6, 0.15]
    batch = BatchOIS(q, tape)
    par, jac = batch.prices(x)
    np.testing.assert_allclose(
        par, standard_prices(x, Regime(), q, tape), atol=1e-13, rtol=0
    )
    _, g = p.loss(x)
    for i, dx in enumerate(np.eye(len(x)) * 1e-6):
        numeric = (batch.prices(x + dx)[0] - batch.prices(x - dx)[0]) / 2e-6
        np.testing.assert_allclose(numeric, jac[:, i], atol=1e-9, rtol=2e-5)
        approx = (sum(p.loss(x + dx)[0]) - sum(p.loss(x - dx)[0])) / 2e-6
        assert approx == pytest.approx(g[i], abs=2e-5, rel=1e-5)


def test_joint_and_conditional_refits(sample):
    tr = sample[0]
    tr = replace(tr, quotes=tr.quotes[::4])
    tape = paired(range(max(len(q.grid) for q in tr.quotes)), 8, 10)
    m = JointModel(starts=1).fit(tr, Regime(), tape)
    assert not m.second and m.params[15] == 0
    assert sum(m.components["joint"]) <= sum(m.components["two_step"])
    assert m.components["two_step"][-1] <= m.components["physical"][-1]
    original = m.objective(m.params)[0]
    a = next(m.bootstrap(1, 2))
    b = next(m.bootstrap(1, 2))
    assert a == b and a["success"] and a["lambda_z"] == 0
    np.testing.assert_array_equal(original, m.objective(m.params)[0])


def test_second_risk_price_requires_supported_tenors(sample):
    """Add artificial short coupons only to test the rank gate."""
    from echo import Schedule, Swap

    tr = sample[0]
    quotes = tr.quotes[::5]
    tape = paired(range(max(len(q.grid) for q in quotes)), 8, 19)
    extra = []
    for q in quotes:
        grid = q.grid[:6]
        end = grid[-1]["end"]
        start = grid[0]["start"]
        alpha = (end - start).days / 365
        leg = Schedule(
            start,
            end,
            end,
            tuple(g["start"] for g in grid),
            tuple((g["end"] - g["start"]).days / 365 for g in grid),
            (None,) * len(grid),
            alpha,
        )
        extra.append(
            replace(
                q,
                contract=Swap((leg,), (leg,)),
                grid=grid,
                tenor="synthetic-short",
                market=q.state.k_active,
            )
        )
    tr = replace(tr, quotes=quotes + extra)
    model = JointModel(starts=1).fit(tr, Regime(), tape)
    assert model.second and model.rank_ratio > 1e-6 and 15 in model.free
    np.testing.assert_allclose(
        model.prices(model.params)[0],
        standard_prices(model.params, Regime(), tr.quotes, tape),
        atol=1e-12,
        rtol=0,
    )
