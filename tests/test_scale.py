from dataclasses import replace
import numpy as np
import pytest
from echo import ShockTape, Regime, SegmentModel
from test_paths import day, engine, intervals, state


def test_units():
    z = np.array([-0.05, 0.01, 0.05, 0.2])
    for scale in [1, 0.5, 1 / 35]:
        for omega in (0.1, 1):
            regime = Regime(omega=omega, forward=0.005, reverse=0.003)
            a = SegmentModel.evaluate(z, 0.14, 0.16, regime, 0.1)
            b = SegmentModel.evaluate(
                z * scale,
                0.14,
                0.16,
                replace(regime, forward=0.005 * scale, reverse=0.003 * scale),
                0.1 * scale,
            )
            for k in ("m_L", "m_S", "mixed_rate", "p_L", "p_S"):
                np.testing.assert_allclose(a[k], b[k])
            np.testing.assert_allclose(a["x"] * scale, b["x"], atol=1e-14)


def test_engine_units():
    g = intervals()
    t = ShockTape.normal(g, 8)
    e = replace(engine(), pressure_mode="comparable", regime=Regime(forward=0.005))
    with pytest.raises(ValueError):
        e.simulate(state, g, t)
    for r in g:
        r.update(pu_start=day(-6), pu_end=day(6))
    p = e.simulate(state, g, t)
    assert np.allclose(p.z[:, 0], state.z / 2)
    for i, r in enumerate(g):
        scale = (day(6) - r["start"]) / (day(6) - day(-6))
        expected = SegmentModel.evaluate(p.z[:, i] / scale, 0.14, 0.16, e.regime, 0.1)
        np.testing.assert_allclose(p.rate[:, i], expected["mixed_rate"])
