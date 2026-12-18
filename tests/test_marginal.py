import numpy as np
import pytest
from scipy.special import ndtr, ndtri

from echo.marginal import balance_loadings, reserve_paths, roll_rate


def test_echo_last_day():
    # ECHO I.04, 35% probability of shortage.
    r = reserve_paths(100 + ndtri(.35), [1], 100, [[1]], [[0], [4]], .15, .14, .16)
    np.testing.assert_allclose(r["rate"], .147)
    np.testing.assert_allclose(r["spread"], -.003)


def test_calendar_exposure_and_timing():
    d = [3, 1]
    L = balance_loadings(d, 1, [2, 3])
    eps = [[0, 1], [1, 1], [1, -15]]
    r = reserve_paths(400, d, 100, L, eps, .15, .14, .16)
    np.testing.assert_allclose(r["weights"], [8, 3])
    np.testing.assert_allclose(r["variance"], [73, 9])
    np.testing.assert_allclose(r["p"][:, 0], .5)
    np.testing.assert_allclose(r["p"][:, 1], [.5, ndtr(-8 / 3), ndtr(-8 / 3)])
    np.testing.assert_allclose(d @ L @ L.T @ d, r["variance"][0])


def test_bindseil_martingale_and_policy_step():
    x, w = np.polynomial.hermite.hermgauss(64)
    eps = np.column_stack((x * np.sqrt(2), np.zeros(len(x))))
    r = reserve_paths(201, [1, 1], 100, np.eye(2), eps,
                      [.14, .16], [.13, .15], [.15, .17])
    np.testing.assert_allclose(w @ r["rate"][:, 1] / np.sqrt(np.pi), r["rate"][0, 0])
    np.testing.assert_allclose(r["spread"][0, 0], .02 + .01 * (2 * ndtr(1 / np.sqrt(2)) - 1))
    assert r["outside"][:, 0].all()


def test_roll_and_limits():
    delta = np.array([3, 1]) / 365
    expected = ((1 + .14 * 3 / 365) * (1 + .15 / 365) - 1) / delta.sum()
    assert roll_rate([.14, .15], delta) == pytest.approx(expected)
    with pytest.raises(ValueError):
        reserve_paths(200, [1, 1], 100, [[1, 1], [0, 1]], [[0, 0]], .15, .14, .16)
    with pytest.raises(ValueError):
        reserve_paths(100, [1], 100, [[0]], [[1]], .15, .14, .16)
    with pytest.raises(ValueError):
        roll_rate([.15], delta)
