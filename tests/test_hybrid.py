from datetime import datetime, timedelta, timezone
from dataclasses import replace
import pytest
import numpy as np
from echo import SurveyHybrid, Decision, ShockTape
from echo.policy_check import survey
from test_paths import day, engine, state, intervals

cut = datetime.combine(day(0), datetime.min.time(), timezone.utc)


def test_history_and_fallback():
    row = dict(meeting=day(1), cutoff=cut, n_banks=1, hold=0.15, panel=None)
    past = [
        dict(row, meeting=day(-i), available_ts=cut - timedelta(days=i), actual=0.16)
        for i in range(1, 9)
    ]
    assert SurveyHybrid.fit(row, past[:-1]) is None
    h = SurveyHybrid.fit(row, past)
    assert h.mean == 0.15 and h.sd == pytest.approx(0.01)
    assert (
        SurveyHybrid.fit(
            row, past + [dict(past[0], available_ts=cut + timedelta(days=1), actual=1)]
        )
        == h
    )
    assert (
        SurveyHybrid.fit(dict(row, n_banks=2, panel=0.17), past).scale_source
        == "pooled"
    )


def test_publication_cutoff():
    r = dict(meeting=str(day(1)), publication=str(day(-1)), bank_id="a", rate_pct="17")
    rows = [r, dict(r, bank_id="b", publication=str(day(0)))]
    assert survey(day(1), cut, rows, [])["panel"] is None
    rows[1]["publication_msk"] = cut.isoformat()
    assert survey(day(1), cut, rows, [])["panel"] == 0.17


def test_first_only():
    h = SurveyHybrid(cut, day(1), 0.2, 0.02, "panel", 10, "conditional")
    e = engine(
        Decision(day(1), day(1)), Decision(day(4), day(4)), hybrid=h, lambda_k=0.5
    )
    tape = ShockTape(np.zeros((1, 4)), np.zeros((1, 4)))
    p, q = [e.simulate(state, intervals(), tape, m) for m in "PQ"]
    np.testing.assert_allclose(p.k[0], [0.15, 0.20, 0.21, 0.21])
    np.testing.assert_allclose(q.k[0], [0.15, 0.19, 0.196, 0.196])
    np.testing.assert_allclose(q.A[0], [0.06, 0.011, 0, 0])
    with pytest.raises(ValueError):
        replace(e, hybrid=replace(h, meeting=day(4))).simulate(state, intervals(), tape)
