"""Physical transition over announced policy levels."""

from datetime import timedelta
import numpy as np


class PolicyModel:
    def __init__(self, min_decisions=20):
        self.min_decisions = min_decisions

    def fit(self, decisions):
        if hasattr(decisions, "to_pylist"):
            decisions = decisions.to_pylist()
        events = sorted(
            (r for r in decisions if r["announced_rate"] is not None),
            key=lambda r: r.get("release_ts") or r["available_ts"],
        )
        pairs = [
            (a["announced_rate"], b["announced_rate"])
            for a, b in zip(events, events[1:])
            if b["scheduled"]
        ]
        self.n = len(pairs)
        self.rho, self.intercept, self.variance = 1.0, 0.0, 0.0
        self.risk_price_free = False
        if self.n >= self.min_decisions:
            x, y = np.array(pairs).T
            if np.ptp(x) > 0 and np.ptp(y) > 0:
                self.rho = float(
                    np.clip(
                        np.dot(x - x.mean(), y - y.mean())
                        / np.dot(x - x.mean(), x - x.mean()),
                        0,
                        0.999,
                    )
                )
                self.intercept = float(np.mean(y - self.rho * x))
                self.variance = float(np.mean((y - self.intercept - self.rho * x) ** 2))
                self.risk_price_free = self.variance > 0
        return self

    def expected_level(self, state, date):
        if date < state["as_of"]:
            raise ValueError("Past forecast")
        value = state["level"]
        pending = state.get("pending")
        events = {
            d: None for d in state.get("future", ()) if state["as_of"] < d <= date
        }
        if pending and state["as_of"] < pending[0] <= date:
            events[pending[0]] = pending[1]
        for d in sorted(events):
            value = (
                events[d]
                if events[d] is not None
                else self.intercept + self.rho * value
            )
        return value

    def scenario(self, state, date, shift_days=0):
        anchor = state["calendar_end"]
        if anchor < state["as_of"]:
            raise ValueError("Calendar ends before origin")
        future = list(state.get("future", ()))
        i = 1
        while anchor + timedelta(days=round(i * 365.25 / 8) + shift_days) <= date:
            future.append(anchor + timedelta(days=round(i * 365.25 / 8) + shift_days))
            i += 1
        return dict(
            level=self.expected_level(dict(state, future=future), date),
            scenario=date > anchor,
        )
