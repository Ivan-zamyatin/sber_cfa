from datetime import date, timedelta
from dataclasses import replace
import pytest
import numpy as np
from echo import (
    Schedule,
    Sessions,
    Quote,
    CurveBuilder,
    ZeroCurve,
    template_legs,
    DataStore,
    pathwise_par,
)
from echo.instruments import year_fraction
from echo.curves import log_discount, par_rate

D = date(2023, 1, 1)


def day(n):
    return D + timedelta(days=n)


cal = Sessions(day(i) for i in range(-10, 1600))


def q(n, rate=0.1):
    fixed = Schedule.build(D, day(n), cal, months=12, floating=False)
    return Quote(str(n), D, "RUONIA", "RUB", rate, fixed, fixed)


def test_conventions():
    assert year_fraction(
        date(2023, 12, 31), date(2024, 1, 2), "Act/Act (ISDA)"
    ) == pytest.approx(1 / 365 + 1 / 366)
    assert log_discount(0.1, 2, "annual_effective") == pytest.approx(-2 * np.log(1.1))
    assert np.exp(log_discount(0.15, 30 / 365, "simple", 30 / 365)) == pytest.approx(
        1 / (1 + 0.15 * 30 / 365)
    )
    with pytest.raises(ValueError):
        log_discount(0.1, 2, None)
    with pytest.raises(ValueError):
        log_discount(0.1, 2, "simple")
    c = ZeroCurve(D, [day(365)], [-0.1])
    assert c.discount(D) == 1 and c.discount(day(365)) == pytest.approx(
        0.904837, abs=1e-6
    )
    assert c.forward(D, day(365), 1) == pytest.approx(0.105171, abs=1e-6)
    assert np.isnan(c.discount(day(366)))
    assert c.zero(day(15)) == pytest.approx(0.1)


def test_bootstrap():
    b = CurveBuilder(D)
    quotes = [q(30, 0.15), q(365, 0.13), q(731, 0.11)]
    c = b.fit_ois(quotes[::-1])
    assert c.method == "bootstrap"
    assert c.discount(day(30)) == pytest.approx(1 / (1 + 0.15 * 30 / 365))
    assert max(abs(x["error_bp"]) for x in b.reprice(quotes, c)) < 1e-7
    report = b.leave_one_out(quotes)
    assert report[-1]["reason"] == "outside_support"
    assert np.isfinite(report[1]["error_bp"])


def test_projection():
    b = CurveBuilder(D)
    c = b.fit_ois([q(365), q(731)])
    a = replace(
        q(365, 0.12),
        index="KEYRATE",
        floating=Schedule.build(D, day(365), cal, months=3),
    )
    projection = b.fit_projection("KEYRATE", [a], c)
    r = b.reprice([a], projection, c)[0]
    assert r["basis_bp"] == pytest.approx(200)
    assert abs(r["error_bp"]) < 1e-7
    with pytest.raises(ValueError):
        b.fit_projection("KEYRATE", [replace(a, collateral="USD")], c)
    with pytest.raises(ValueError):
        b.fit_projection("KEYRATE", [replace(a, snapshot="other")], c)
    with pytest.raises(ValueError):
        b.reprice([a], projection)


def test_filters():
    a = replace(q(90), bid=0.09, ask=0.11, unchanged_run=3)
    quotes = [
        a,
        replace(a, bid=0.2),
        replace(a, age=2),
        replace(a, age=-1),
        replace(a, ask=None),
    ]
    b = CurveBuilder(D)
    c = b.fit_ois(quotes[:-1])
    report = b.reprice(quotes, c)
    assert report[0]["inside_bid_ask"] and report[0]["unchanged"]
    assert report[-1]["inside_bid_ask"] is None
    assert [r["reason"] for r in report[1:-1]] == ["crossed", "stale", "future_quote"]
    with pytest.raises(ValueError):
        b.fit_ois([a, replace(a, family="other")])
    c = b.fit_ois([a, replace(a, market=0.15, variance=4)])
    assert c.method == "weighted_ls" and par_rate(a, c) == pytest.approx(0.11)


def test_calendar():
    weekdays = Sessions(day(i) for i in range(500) if day(i).weekday() < 5)
    assert weekdays.adjust(date(2023, 4, 30), "Modified Following") == date(2023, 4, 28)
    with pytest.raises(ValueError):
        weekdays.shift(day(1), -1)
    initial = Schedule.build(D, date(2023, 5, 20), cal, months=3)
    final = Schedule.build(D, date(2023, 5, 20), cal, months=3, stub="Short Final")
    assert initial[0].end == date(2023, 2, 20) and final[0].end == date(2023, 4, 1)
    assert Schedule.build(day(5), day(8), weekdays)[0].accruals == (3 / 365,)


def test_paths():
    leg = Schedule.build(D, day(2), cal, known={D: 0.1}, payment_lag=1)
    d = {day(3): [0.8, 0.9]}
    r = {day(1): np.array([0.12, 0.15])}
    expected = ((1 + 0.1 / 365) * (1 + r[day(1)] / 365) - 1) @ d[day(3)] / 1.7 * 365 / 2
    assert pathwise_par(leg, leg, r, d)["par"] == pytest.approx(expected)
    assert pathwise_par(leg, leg, r, d, "KEYRATE-AVERAGE")["par"] == pytest.approx(
        (0.22 * 0.8 + 0.25 * 0.9) / 3.4
    )
    assert replace(q(2), floating=leg).reason() == "payment_lag"
    with pytest.raises(KeyError):
        pathwise_par(leg, leg, {}, d)


def test_templates():
    specs = DataStore().config["instruments"]
    for pid, n, m, lag in [("93208", 1, 1, 1), ("93220", 2, 2, 1), ("93232", 1, 4, 0)]:
        fixed, floating = template_legs(specs[pid], D, cal)
        assert len(fixed) == n and len(floating) == m
        assert fixed[0].start == day(1)
        assert (floating[-1].pay - floating[-1].end).days == lag
    with pytest.raises(ValueError):
        template_legs(specs["3971"], D, cal)


def test_snapshot():
    from datetime import datetime, timezone
    from echo.curves import select_snapshot, quote_groups

    stamp = datetime(2023, 1, 2, 12, tzinfo=timezone.utc)
    r = dict(provider_id="a", quote_ts=stamp, available_ts=stamp, bid=0.15, ask=None)
    rows = [r, dict(r, ask=0.16, available_ts=stamp + timedelta(days=1))]
    chosen, issues = select_snapshot(rows, stamp, cal)
    assert chosen["a"]["ask"] is None and issues == [("a", "future_quote")]
    assert not select_snapshot(rows, stamp + timedelta(days=2), cal)[0]
    assert len(quote_groups([q(30), replace(q(60), family="different")])) == 2
