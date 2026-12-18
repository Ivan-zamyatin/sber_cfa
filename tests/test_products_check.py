from datetime import date

import numpy as np

from echo import DataStore
from echo.ecm import Sample
from scripts.check_products import short_panel


def test_short_window_and_units():
    rows = short_panel(DataStore())
    s = Sample.from_panel(rows)
    assert s.y.shape == (63, 8)
    assert s.months[0] == date(2019, 1, 1)
    assert s.months[-1] == date(2024, 3, 1)
    assert sum(r["days"] for r in rows) == 1286 * 8
    for r in rows:
        assert r["tenor"] == ("2M" if r["series"].endswith("31_90d") else "2W")
    assert np.isclose(s.f[0, s.names.index("households.deposit.31_90d")], 7.7288235294)
