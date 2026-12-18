from datetime import date, timedelta

import numpy as np
import pytest

from echo import HWCheck, ZeroCurve


def flat(i=0, index="RUONIA", r=0.1):
    t = np.array([0.1, 0.25, 0.5, 1.0, 2.0])
    return ZeroCurve(
        date(2024, 1, 1) + timedelta(days=7 * i),
        t,
        -r * t,
        index=index,
        collateral="test",
    )


def test_flat_curve_moments_and_premium():
    a, s, lambda0, h = 0.6, 0.02, -0.25, 1.0
    m = HWCheck(a=a, sigma=s, lambda0=lambda0)
    c = flat()
    dt = 7 / 365
    mu, cov = m.forecast(c, flat(1).as_of, [0.25, 1.0])

    def b(x):
        return (1 - np.exp(-a * x)) / a

    v = s**2 * b(2 * dt) / 2
    loading = np.array([b(0.25) / 0.25, b(1)])
    np.testing.assert_allclose(cov, v * np.outer(loading, loading) + np.eye(2) * 4e-8)
    np.testing.assert_allclose(
        mu,
        0.1
        + loading * (0.5 * s * s * b(dt) ** 2 + s * lambda0 * b(dt))
        + 0.5 * v * loading**2 * np.array([0.25, 1.0]),
    )
    expected = (
        -(s * lambda0 / a) * (h - b(h)) / h
        - 0.5 * (s / a) ** 2 * (h - 2 * b(h) + b(2 * h) / 2) / h
    )
    assert m.premium(c, h) == pytest.approx(expected, abs=1e-12)


def test_support_family_and_order():
    m = HWCheck()
    with pytest.raises(ValueError):
        m.premium(flat(), 2.01)
    with pytest.raises(ValueError):
        m.forecast(flat(), flat(1).as_of, [2.0])
    for curves in [
        [flat(), flat(1), flat(2, "other")],
        [flat(), flat(), flat(1)],
        [flat(1), flat(), flat(2)],
    ]:
        with pytest.raises(ValueError):
            m.fit(curves)
    with pytest.raises(ValueError):
        HWCheck(noise_bp=0)


def test_transitions_exclude_last_maturity_and_initial_fit():
    m = HWCheck().fit([flat(i, r=0.1 + 0.0005 * np.sin(i)) for i in range(12)])
    assert m.n_transitions == 11
    assert m.n_observations == 44
    assert m.a > 0 and m.sigma > 0 and np.isfinite(m.nll)
