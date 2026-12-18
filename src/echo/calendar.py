"""Observed settlement intervals, preserving original fixing dates."""

from bisect import bisect_right
from datetime import datetime, time, timedelta

from .data import MSK, Snapshot


class MarketCalendar:
    def __init__(self, snapshot):
        self.data = snapshot
        self.config = snapshot.config
        periods = (
            snapshot.schedule("reserve_periods")
            if isinstance(snapshot, Snapshot)
            else snapshot.load(
                "reserve_periods", columns=["pu_id", "start_date", "end_exclusive"]
            )
        )
        self.periods = sorted(periods.to_pylist(), key=lambda x: x["start_date"])
        self.boundaries = sorted(
            {p[k] for p in self.periods for k in ("start_date", "end_exclusive")}
        )

    def dates(self, market):
        if market == "ruonia" and isinstance(self.data, Snapshot):
            return sorted(
                r["trade_date"]
                for r in self.data.ruonia().to_pylist()
                if r["ruonia"] is not None
            )
        if market == "meeting" and isinstance(self.data, Snapshot):
            return sorted(
                set(self.data.schedule("policy")["meeting_date"].to_pylist())
                | set(
                    self.data.load("policy", columns=["meeting_date"])[
                        "meeting_date"
                    ].to_pylist()
                )
            )
        fields = {
            "ruonia": ("overnight", "trade_date", "ruonia"),
            "rusfar": ("overnight", "trade_date", "rusfar_on"),
            "bank": ("liquidity", "value_date", None),
            "credited": ("liquidity", "credited_date", None),
            "cbr_operations": ("liquidity_factors", "value_date", None),
            "meeting": ("policy", "meeting_date", None),
            "effective": ("policy", "effective_date", None),
            "gov": ("gov_zero", "date", None),
        }
        if market in ("ofz", "coupon"):
            rows = self.data.load(
                "collateral", columns=["value_date", "status"]
            ).to_pylist()
            status = "close" if market == "ofz" else "scheduled"
            return sorted({r["value_date"] for r in rows if r["status"] == status})
        name, key, required = fields[market]
        rows = self.data.load(
            name, columns=[key, required] if required else [key]
        ).to_pylist()
        return sorted(
            {
                r[key]
                for r in rows
                if r[key] and (not required or r[required] is not None)
            }
        )

    def decision(self, release, market="bank"):
        target = release - timedelta(days=self.config["decision_days"])
        dates = self.dates(market)
        idx = bisect_right(dates, target)
        if not idx or target > dates[-1]:
            raise ValueError("Decision outside observed calendar")
        day = dates[idx - 1]
        return datetime.combine(day, time(self.config["decision_hour"]), MSK), (
            release - day
        ).days

    def intervals(self, start, end, market="ruonia"):
        """Half-open grid. Supply a dated settlement schedule for a specific contract."""
        dates = self.dates(market) if isinstance(market, str) else sorted(set(market))
        if not dates or not dates[0] <= start < end <= dates[-1]:
            raise ValueError("Require observed boundaries covering the entire interval")
        grid = []
        cursor = start
        while cursor < end:
            i = bisect_right(dates, cursor)
            j = bisect_right(self.boundaries, cursor)
            stop = min(
                end, dates[i], self.boundaries[j] if j < len(self.boundaries) else end
            )
            pu = next(
                (
                    p["pu_id"]
                    for p in self.periods
                    if p["start_date"] <= cursor < p["end_exclusive"]
                ),
                None,
            )
            days = (stop - cursor).days
            grid.append(
                dict(
                    start=cursor,
                    end=stop,
                    fixing_date=dates[i - 1],
                    days=days,
                    h=days / 365,
                    pu_id=pu,
                )
            )
            cursor = stop
        return grid
