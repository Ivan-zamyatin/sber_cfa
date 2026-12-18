import numpy as np
import pytest
from echo.risk import implied, paired


def test_inverse():
    assert implied(lambda k: 0.15 - 0.01 * k, 0.17)["lambda_k"] == pytest.approx(-2)
    assert implied(lambda k: 0.15, 0.17)["status"] == "weak"
    assert implied(lambda k: 0.15 - 0.01 * k, 0.28)["status"] == "outside"


def test_antithetic():
    t = paired(range(6), 64, 42)
    for x in (t.policy, t.liquidity):
        np.testing.assert_array_equal(x[:64], -x[64:])
