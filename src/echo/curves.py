"""Log-linear discount and projection curves with explicit support."""

from dataclasses import dataclass
from datetime import date
import numpy as np
from scipy.optimize import brentq, least_squares


def log_discount(y, h, compounding, delta=None):
    if not np.isfinite([y, h]).all() or h <= 0:
        raise ValueError("Invalid yield or tenor")
    if compounding == "continuous":
        return -y * h
    if compounding == "annual_effective" and y > -1:
        return -h * np.log1p(y)
    if compounding == "simple" and delta is not None and delta > 0 and y * delta > -1:
        return -np.log1p(y * delta)
    raise ValueError("Missing or invalid compounding convention")


class ZeroCurve:
    def __init__(
        self,
        as_of,
        dates,
        log_discounts,
        *,
        index=None,
        collateral=None,
        method="input",
    ):
        self.as_of, self.index, self.collateral, self.method = (
            as_of,
            index,
            collateral,
            method,
        )
        self.dates = tuple(dates)
        self.times = np.array([0.0, *(self.time(d) for d in self.dates)])
        self.logs = np.array([0.0, *log_discounts])
        if (
            len(self.times) != len(self.logs)
            or not np.isfinite(self.logs).all()
            or not np.isfinite(self.times).all()
            or not np.all(np.diff(self.times) > 0)
        ):
            raise ValueError("Invalid curve nodes")

    def time(self, d):
        return (d - self.as_of).days / 365 if isinstance(d, date) else float(d)

    def log_df(self, d):
        return np.interp(self.time(d), self.times, self.logs, left=np.nan, right=np.nan)

    def discount(self, d):
        return np.exp(self.log_df(d))

    def zero(self, d):
        h = self.time(d)
        return -self.log_df(d) / h if h > 0 else np.nan

    def forward(self, start, end, delta):
        if not np.isfinite(delta) or delta <= 0 or self.time(end) <= self.time(start):
            raise ValueError("Forward period")
        return np.expm1(self.log_df(start) - self.log_df(end)) / delta

    @classmethod
    def from_zeros(cls, as_of, rows, **kwargs):
        # Numeric pillars preserve quoted years without rounding to dates.
        data = sorted(rows, key=lambda r: r["tenor_years"])
        if not data or any(r.get("date", as_of) != as_of for r in data):
            raise ValueError("Missing or mixed snapshot")
        return cls(
            as_of,
            [r["tenor_years"] for r in data],
            [
                log_discount(
                    r["yield"], r["tenor_years"], r.get("compounding"), r.get("delta")
                )
                for r in data
            ],
            **kwargs,
        )


@dataclass(frozen=True)
class Quote:
    name: str
    as_of: date
    index: str
    collateral: str
    market: float
    fixed: tuple
    floating: tuple
    bid: float | None = None
    ask: float | None = None
    variance: float = 1.0
    age: int = 0
    unchanged_run: int = 1
    family: str = "standard"
    snapshot: str = "close"

    @property
    def maturity(self):
        return self.floating[-1].end

    def reason(self, max_age=1):
        if (
            not self.collateral
            or not self.index
            or not self.family
            or not self.snapshot
        ):
            return "missing_metadata"
        if self.age < 0:
            return "future_quote"
        if self.age > max_age:
            return "stale"
        if not np.isfinite([self.market, self.variance]).all() or self.variance <= 0:
            return "invalid_quote"
        if any(x is not None and not np.isfinite(x) for x in (self.bid, self.ask)):
            return "invalid_side"
        if self.bid is not None and self.ask is not None and self.bid > self.ask:
            return "crossed"
        for leg in (self.fixed, self.floating):
            if not leg or any(x.end != y.start for x, y in zip(leg, leg[1:])):
                return "broken_leg"
            if any(c.pay != c.end for c in leg):
                return "payment_lag"
        if (self.fixed[0].start, self.fixed[-1].end) != (
            self.floating[0].start,
            self.maturity,
        ):
            return "leg_dates"
        if self.fixed[0].start < self.as_of or any(
            c.shifted or any(v is not None for v in c.already_fixed)
            for c in self.floating
        ):
            return "explicit_coupon_required"
        return None


def par_rate(q, curve, discount=None):
    d = discount if discount is not None else curve
    annuity = sum(c.alpha * d.discount(c.pay) for c in q.fixed)
    if discount is None:
        pv = d.discount(q.floating[0].start) - d.discount(q.maturity)
    else:
        pv = sum(
            d.discount(c.pay) * c.alpha * curve.forward(c.start, c.end, c.alpha)
            for c in q.floating
        )
    return pv / annuity


class CurveBuilder:
    def __init__(self, as_of, index="RUONIA", collateral="RUB", max_age=1):
        self.as_of, self.index, self.collateral, self.max_age = (
            as_of,
            index,
            collateral,
            max_age,
        )

    def _reason(self, q, index, discount):
        issue = q.reason(self.max_age)
        if issue:
            return issue
        if q.as_of != self.as_of or q.index != index or q.collateral != self.collateral:
            return "incompatible_slice"
        if discount is not None and not np.isfinite(discount.discount(q.maturity)):
            return "discount_support"
        return None

    def fit_ois(self, quotes):
        return self._fit(self.index, quotes, None)

    def fit_projection(self, index, quotes, discount):
        if (
            discount is None
            or discount.collateral != self.collateral
            or discount.as_of != self.as_of
            or discount.index != self.index
        ):
            raise ValueError("Incompatible OIS discounting")
        return self._fit(index, quotes, discount)

    def _fit(self, index, quotes, discount):
        quotes = list(quotes)
        self.excluded = [
            (q.name, reason)
            for q in quotes
            if (reason := self._reason(q, index, discount))
        ]
        valid = sorted(
            [q for q in quotes if not self._reason(q, index, discount)],
            key=lambda q: q.maturity,
        )
        if not valid:
            raise ValueError(f"No usable quotes: {self.excluded}")
        if len({(q.family, q.snapshot) for q in valid}) != 1:
            raise ValueError("Separate families or snapshots")
        pillars = sorted({q.maturity for q in valid})

        def build(logs, method="bootstrap"):
            c = ZeroCurve(
                self.as_of,
                pillars[: len(logs)],
                logs,
                index=index,
                collateral=self.collateral,
                method=method,
            )
            c.family, c.snapshot = valid[0].family, valid[0].snapshot
            c.projection = discount is not None
            return c

        if (
            discount is not None
            and getattr(discount, "snapshot", valid[0].snapshot) != valid[0].snapshot
        ):
            raise ValueError("Different snapshot")
        if len(pillars) == len(valid):
            logs = []
            for q in valid:

                def error(x):
                    return par_rate(q, build([*logs, x]), discount) - q.market

                if error(-40) * error(40) > 0:
                    break
                logs.append(brentq(error, -40, 40, xtol=1e-14))
            if len(logs) == len(valid):
                return build(logs)

        def residuals(x):
            curve = build(x)
            return [
                (par_rate(q, curve, discount) - q.market) / np.sqrt(q.variance)
                for q in valid
            ]

        fit = least_squares(
            residuals,
            np.zeros(len(pillars)),
            bounds=(-40, 40),
            gtol=1e-13,
            ftol=1e-13,
            xtol=1e-13,
        )
        if not fit.success or np.any(fit.active_mask):
            raise ValueError("Curve fit failed")
        return build(fit.x, "weighted_ls")

    def reprice(self, quotes, curve, discount=None):
        if (
            curve.as_of != self.as_of
            or curve.collateral != self.collateral
            or getattr(curve, "projection", False) != (discount is not None)
        ):
            raise ValueError("Curve mismatch")
        if discount is not None and (
            discount.as_of != self.as_of
            or discount.collateral != self.collateral
            or discount.index != self.index
            or getattr(discount, "snapshot", curve.snapshot) != curve.snapshot
        ):
            raise ValueError("Discount mismatch")
        rows = []
        for q in quotes:
            reason = self._reason(q, curve.index, discount)
            if not reason and (q.family, q.snapshot) != (curve.family, curve.snapshot):
                reason = "incompatible_slice"
            if not reason and not np.isfinite(curve.discount(q.maturity)):
                reason = "outside_support"
            model = None if reason else par_rate(q, curve, discount)
            both = q.bid is not None and q.ask is not None
            synthetic = None if reason or discount is None else par_rate(q, discount)
            rows.append(
                dict(
                    name=q.name,
                    market=q.market,
                    model=model,
                    error_bp=None if reason else (model - q.market) * 1e4,
                    inside_bid_ask=None
                    if reason or not both
                    else bool(q.bid <= model <= q.ask),
                    reason=reason,
                    unchanged=q.unchanged_run > 1,
                    synthetic_ois=synthetic,
                    basis_bp=None
                    if synthetic is None
                    else (q.market - synthetic) * 1e4,
                )
            )
        return rows

    def leave_one_out(self, quotes, discount=None):
        quotes = list(quotes)
        rows = []
        for q in quotes:
            rest = [r for r in quotes if r.maturity != q.maturity]
            if not rest:
                rows.append(
                    dict(
                        name=q.name,
                        market=q.market,
                        model=None,
                        error_bp=None,
                        inside_bid_ask=None,
                        reason="no_nodes",
                        unchanged=q.unchanged_run > 1,
                        synthetic_ois=None,
                        basis_bp=None,
                    )
                )
                continue
            c = (
                self.fit_ois(rest)
                if discount is None
                else self.fit_projection(q.index, rest, discount)
            )
            rows.extend(self.reprice([q], c, discount))
        return rows


def quote_groups(quotes):
    """Keep family, date, snapshot, index and collateral together."""
    groups = {}
    for q in quotes:
        key = (q.family, q.as_of, q.snapshot, q.index, q.collateral)
        groups.setdefault(key, []).append(q)
    return groups


def select_snapshot(records, cutoff, sessions, max_age=1):
    """Select whole timestamped rows. A missing side stays missing.

    Records must carry quote_ts and available_ts in aware time. Return selected
    rows keyed by provider_id plus rejection reasons. No schedules are rolled.
    """
    if cutoff.tzinfo is None:
        raise ValueError("Naive cutoff")
    today = sessions.index(cutoff.date())
    latest = {}
    excluded = []
    for r in records:
        name = r["provider_id"]
        stamp, release = r.get("quote_ts"), r.get("available_ts")
        if any(t is None or t.tzinfo is None for t in (stamp, release)):
            excluded.append((name, "missing_timestamp"))
            continue
        if max(stamp, release) > cutoff:
            excluded.append((name, "future_quote"))
            continue
        age = today - sessions.index(stamp.astimezone(cutoff.tzinfo).date())
        if age > max_age:
            excluded.append((name, "stale"))
            continue
        if name not in latest or (stamp, release) > (
            latest[name]["quote_ts"],
            latest[name]["available_ts"],
        ):
            latest[name] = dict(r, age=age)
    for name, r in list(latest.items()):
        if (
            r.get("bid") is not None
            and r.get("ask") is not None
            and r["bid"] > r["ask"]
        ):
            excluded.append((name, "crossed"))
            del latest[name]
    return latest, excluded
