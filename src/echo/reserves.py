"""Calendar-day accounting. Opening proxy is a retrospective sensitivity only."""

from datetime import timedelta

DAY = timedelta(days=1)


class ReserveLedger:
    @staticmethod
    def state(total, completed, requirement, credited, drain=0):
        remaining = total - completed
        if (
            not 0 <= completed < total
            or not requirement
            or requirement <= 0
            or credited is None
        ):
            return dict(remaining=remaining, need=None, gap=None, z=None)
        need = total * requirement - credited
        gap = need / (remaining * requirement) - 1
        return dict(
            remaining=remaining, need=need, gap=gap, z=gap + drain / requirement
        )

    @classmethod
    def build(cls, snapshot, grid, *, opening_proxy=False):
        if opening_proxy and hasattr(snapshot, "cutoff"):
            raise ValueError("Opening proxy requires a retrospective full archive")
        periods = (
            snapshot.schedule("reserve_periods")
            if hasattr(snapshot, "schedule")
            else snapshot.load("reserve_periods")
        ).to_pylist()
        days = {}
        for p in periods:
            d = p["start_date"]
            while d < p["end_exclusive"]:
                if d in days:
                    raise ValueError("Overlapping periods")
                days[d] = p
                d += DAY
        liquid = sorted(
            snapshot.load("liquidity").to_pylist(), key=lambda x: x["value_date"]
        )
        by_date = {x["value_date"]: x for x in liquid}
        credits = {}
        previous = None
        for row in liquid:
            morning = row["value_date"]
            if opening_proxy:
                # The morning balance is available only at this opening.
                d = previous or morning
                while d < morning:
                    credits[d] = (morning, row["current_accounts_rub"])
                    d += DAY
            elif row["credited_date"] is not None:
                day = row["credited_date"]
                if day in credits:
                    raise ValueError("Duplicate credit")
                credits[day] = (morning, row["current_accounts_rub"])
            previous = morning
        use_drain = bool(grid) and all(
            by_date.get(i["start"], {}).get("known_drain_rub") is not None for i in grid
        )
        result = []
        for interval in grid:
            d = interval["start"]
            if d not in days:
                raise ValueError(f"Unknown reserve period {d}")
            p = days[d]
            first, end = p["start_date"], p["end_exclusive"]
            if not d < interval["end"] <= end:
                raise ValueError("Split at reserve boundary")
            completed = (d - first).days
            balances = [credits.get(first + i * DAY) for i in range(completed)]
            complete = all(c and c[0] <= d and c[1] is not None for c in balances)
            credited = sum(c[1] for c in balances) if complete else None
            opening = by_date.get(d, {})
            uor = opening.get("required_avg_rub")
            state = cls.state(
                (end - first).days,
                completed,
                uor,
                credited,
                opening["known_drain_rub"] if use_drain else 0,
            )
            result.append(
                dict(
                    **interval,
                    completed_days=completed,
                    credited_sum=credited,
                    uor=uor,
                    **state,
                    first=d == first,
                    last=interval["end"] == end,
                    month_end=d.month != interval["end"].month,
                    long_interval=(interval["end"] - d).days > 1,
                    opening_proxy=opening_proxy,
                    uses_drain=use_drain,
                )
            )
            result[-1]["pu_id"] = p["pu_id"]
        return result
