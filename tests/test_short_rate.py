from datetime import date, timedelta
import numpy as np
from scipy.special import ndtr, ndtri
import pytest
from echo import (
    BankPanel,
    DataStore,
    ReserveLedger,
    PolicyModel,
    PressureModel,
    Regime,
    SegmentModel,
)
from echo.short_rate import prepare, paths


def test_ledger():
    r = ReserveLedger.state(30, 10, 100, 900)
    assert r["need"] / 20 == 105 and r["gap"] == pytest.approx(0.05)
    assert ReserveLedger.state(30, 10, 110, 900, 11)["z"] == pytest.approx(
        2400 / 2200 - 1 + 0.1
    )
    for args in [(30, 30, 1, 1), (30, 1, 0, 1), (30, 1, 10, None)]:
        assert ReserveLedger.state(*args)["gap"] is None


def test_prices():
    f = SegmentModel.evaluate
    assert f(ndtri(0.35), 0.14, 0.16, Regime(), 1)["mixed_rate"] == pytest.approx(0.147)
    a = f(0.04, 0.14, 0.16, Regime(), 0.1)
    assert a["x"] == pytest.approx(0.02)
    assert a["m_L"] == pytest.approx(a["m_S"])
    b = f(0.04, 0.14, 0.16, Regime(forward=0.005), 0.1)
    assert b["p_L"] == pytest.approx(ndtr(0.7))
    assert b["p_S"] == pytest.approx(ndtr(0.1))
    assert b["mixed_rate"] == pytest.approx(0.15167, abs=1e-5)
    assert b["slack"] == 0 and b["shadow_limit"] > 0
    assert f(-0.1, 0.14, 0.16, Regime(forward=0), 0.1)["x"] == 0


def test_policy():
    events = [
        dict(announced_rate=k, scheduled=i != 1, available_ts=i)
        for i, k in enumerate([0.05, 0.2, 0.1, 0.07])
    ]
    model = PolicyModel(2).fit(events[::-1])
    assert model.n == 2 and model.rho == pytest.approx(0.3)
    d = date(2020, 1, 1)
    s = dict(
        as_of=d,
        level=0.1,
        pending=(d.replace(day=2), 0.2),
        future=[d.replace(day=3)],
        calendar_end=d.replace(day=4),
    )
    assert model.expected_level(s, d) == 0.1
    assert model.expected_level(s, d.replace(day=2)) == 0.2
    assert model.expected_level(s, d.replace(day=3)) == pytest.approx(0.1)
    assert (
        model.scenario(s, d + timedelta(days=50), -14)["level"]
        != model.scenario(s, d + timedelta(days=50), 14)["level"]
    )
    assert not PolicyModel().fit(events).risk_price_free


def test_pressure():
    rows = [
        dict(
            start=i,
            end=i + 1,
            first=i % 5 == 0,
            last=i % 5 == 4,
            long_interval=False,
            month_end=False,
            pu_id=i // 5,
            z=float(2 ** (i % 5)),
        )
        for i in range(10)
    ]
    rows[2]["z"] = None
    m = PressureModel().fit(rows)
    assert m.n == 8 and abs(m.rho) < 1
    assert m.predict(20, rows[5]) == m.predict(0, rows[5])
    assert PressureModel().fit(rows, ar0=True).rho == 0


def test_fit_recovery():
    frame = []
    for i, z in enumerate(np.linspace(-0.2, 0.2, 80)):
        A = 0.01 * (i % 2)
        frame.append(
            dict(
                z=z,
                low=0.14,
                high=0.16,
                A=A,
                ruonia=0.14 + 0.02 * ndtr(z / 0.1) + 0.001 + 0.4 * A,
            )
        )
    m = SegmentModel().fit(frame)
    assert m.sigma == pytest.approx(0.1, abs=1e-6) and not m.boundary
    assert m.beta_A == pytest.approx(0.4, abs=1e-5)


def test_archive():
    store = DataStore()
    pu, audit = prepare(store)
    assert len(pu) == 95 and sum(r["within_100m"] for r in audit) == 25
    assert all(r["strict_gap"] is None for rows in pu.values() for r in rows[1:])
    first, second = list(pu.values())[:2]
    m = PressureModel().fit(first)
    fit = SegmentModel().fit(first)
    tape = np.zeros((len(second), 3))
    actual, forecast = paths(second, m, tape)
    assert actual[-1] == pytest.approx(1e4 * second[-1]["spread"])
    pred = forecast(fit)[0]
    second[-1].update(z=999, spread=999, high=999)
    assert paths(second, m, tape)[1](fit)[0] == pred
    b = BankPanel(store)
    assert b.compare(b.annual("fixed_ria", 10), balanced=True)["changes"] == 2
    assert not b.compare(b.annual())["statistics"]


def test_banking_interaction():
    panel = BankPanel.__new__(BankPanel)
    panel.panel = {}
    groups = {}
    drains = {}
    d = date(2020, 1, 1)
    for i in range(25):
        groups[d] = set(range(10))
        panel.panel[d] = {
            j: dict(
                cbr_share=0.2 + 0.0001 * i * i * (j < 10) + 0.0001 * j,
                cbr_rub=0,
                borrowed_rub=0,
                placed_rub=0,
                assets_gross_rub=0,
            )
            for j in range(24)
        }
        drains[d] = 2 * i + 1
        d = (d + timedelta(days=32)).replace(day=1)
    report = panel.compare(groups, drains)
    assert report["statistics"][0]["share"] is None
    assert report["coefficient"] == pytest.approx(0.0001)
    assert panel.compare(groups, drains, min_clusters=25)["status"] == "few_clusters"
