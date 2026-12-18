import pytest
import numpy as np
from echo.pressure_check import signal, Flat
from echo import ReserveLedger


def test_normalization():
    for done in (10, 29):
        r = ReserveLedger.state(30, done, 100, done * 100 - 100)
        r.update(completed_days=done, uor=100)
        assert signal(r, "scaled") == pytest.approx(1 / 30)
        assert signal(r, "raw") == pytest.approx(1 / (30 - done))
        assert signal(r, "opening", 90) == pytest.approx(0.1)
        with pytest.raises(ValueError):
            signal(r, "opening")


def test_flat_limit():
    sample = [
        dict(ruonia=0.15 + 0.5 * a, low=0.14, high=0.16, A=a) for a in [0, 0.01, -0.01]
    ]
    flat = Flat().fit(sample)
    assert flat.predict(np.array([1.0, 2.0]), 0.14, 0.16, 0.02) == pytest.approx(0.16)
