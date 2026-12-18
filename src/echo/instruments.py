"""Contract schedules and cash flows. Rates in annual decimals."""

from bisect import bisect_left
from calendar import isleap, monthrange
from dataclasses import dataclass
from datetime import date
import numpy as np


def year_fraction(a, b, basis="ACT/365F"):
    if b <= a:
        raise ValueError("Nonpositive period")
    if basis in ("ACT/365F", "ACT/360"):
        return (b - a).days / (365 if basis == "ACT/365F" else 360)
    if basis != "Act/Act (ISDA)":
        raise ValueError("Unknown day count")
    result = 0.0
    while a < b:
        end = min(date(a.year + 1, 1, 1), b)
        result += (end - a).days / (366 if isleap(a.year) else 365)
        a = end
    return result


def add_months(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(y, m + 1, min(d.day, monthrange(y, m + 1)[1]))


class Sessions:
    """Explicit working dates, never extrapolated."""

    def __init__(self, days):
        self.days = tuple(sorted(set(days)))
        if not self.days:
            raise ValueError("Empty calendar")

    def index(self, d):
        i = bisect_left(self.days, d)
        if i == len(self.days) or self.days[i] != d:
            raise ValueError(f"Not a session: {d}")
        return i

    def shift(self, d, n):
        i = self.index(d) + n
        if not 0 <= i < len(self.days):
            raise ValueError("Calendar coverage")
        return self.days[i]

    def adjust(self, d, rule):
        if not self.days[0] <= d <= self.days[-1]:
            raise ValueError("Calendar coverage")
        i = bisect_left(self.days, d)
        if rule not in ("Modified Following", "Following", "Preceding"):
            raise ValueError("Unknown business day rule")
        if self.days[i] != d and (
            rule == "Preceding"
            or (rule == "Modified Following" and self.days[i].month != d.month)
        ):
            i -= 1
        return self.days[i]


@dataclass(frozen=True)
class Schedule:
    start: date
    end: date
    pay: date
    fixing_dates: tuple
    accruals: tuple
    already_fixed: tuple
    alpha: float
    shifted: bool = False

    def __post_init__(self):
        if (
            not self.start < self.end <= self.pay
            or not np.isfinite(self.alpha)
            or self.alpha <= 0
        ):
            raise ValueError("Invalid coupon")
        if not len(self.fixing_dates) == len(self.accruals) == len(self.already_fixed):
            raise ValueError("Fixing shape")
        if any(x <= 0 or not np.isfinite(x) for x in self.accruals):
            raise ValueError("Accrual")
        if any(x is not None and not np.isfinite(x) for x in self.already_fixed):
            raise ValueError("Fixing")

    @classmethod
    def build(
        cls,
        start,
        end,
        calendar,
        *,
        months=None,
        stub="Short Initial",
        rule="Modified Following",
        basis="ACT/365F",
        payment_lag=0,
        fixing_lag=0,
        known=None,
        floating=True,
    ):
        if (
            end <= start
            or (months is not None and months <= 0)
            or min(payment_lag, fixing_lag) < 0
        ):
            raise ValueError("Schedule parameters")
        if stub not in ("Short Initial", "Short Final"):
            raise ValueError("Stub")
        boundaries = [start, end]
        if months:
            backward = stub == "Short Initial"
            n = 1
            while True:
                x = add_months(
                    end if backward else start, (-1 if backward else 1) * months * n
                )
                if not start < x < end:
                    break
                boundaries.append(x)
                n += 1
        dates = [calendar.adjust(x, rule) for x in sorted(boundaries)]
        coupons = []
        for a, b in zip(dates, dates[1:]):
            days = (
                calendar.days[calendar.index(a) : calendar.index(b) + 1]
                if floating
                else ()
            )
            fixes = tuple(calendar.shift(d, -fixing_lag) for d in days[:-1])
            amounts = tuple(year_fraction(x, y, basis) for x, y in zip(days, days[1:]))
            coupons.append(
                cls(
                    a,
                    b,
                    calendar.shift(b, payment_lag),
                    fixes,
                    amounts,
                    tuple((known or {}).get(d) for d in fixes),
                    year_fraction(a, b, basis),
                    bool(fixing_lag),
                )
            )
        return tuple(coupons)


def template_legs(spec, trade, calendar, known=None):
    if spec["pdf_scope"] != "explicit_model_template":
        raise ValueError("Missing contract template")
    start = calendar.shift(trade, int(spec["model_start_lag_bd"]))
    tenor = spec["tenor"]
    end = add_months(start, int(tenor[:-1]) * {"M": 1, "Y": 12}[tenor[-1]])

    def leg(side):
        return Schedule.build(
            start,
            end,
            calendar,
            months={"maturity": None, "annual": 12, "quarterly": 3}[
                spec[side + "_payments"]
            ],
            basis=spec["model_day_count"],
            rule=spec["model_business_day_rule"],
            stub=spec["model_stub"],
            payment_lag=int(spec["model_payment_lag_bd"]),
            fixing_lag=int(spec["model_fixing_lag_bd"]),
            known=known,
            floating=side == "floating",
        )

    return leg("fixed"), leg("floating")


def pathwise_par(fixed, floating, rates, discounts, method="RUONIA-OIS-COMPOUND"):
    """Mappings from fixing/payment date to a vector sharing the same path order."""
    if not fixed or not floating:
        raise ValueError("Missing leg")
    n = len(discounts[fixed[0].pay])

    def vector(v):
        v = np.asarray(v, dtype=float)
        if not n or v.shape != (n,) or not np.isfinite(v).all():
            raise ValueError("Path shape or value")
        return v

    def df(d):
        v = vector(discounts[d])
        if np.any(v <= 0):
            raise ValueError("Invalid discount")
        return v

    annuity = sum(c.alpha * df(c.pay) for c in fixed)
    pv = np.zeros(n)
    for c in floating:
        if not c.fixing_dates:
            raise ValueError("Missing observations")
        growth = np.zeros(n)
        for d, delta, known in zip(
            c.fixing_dates, c.accruals, c.already_fixed, strict=True
        ):
            x = delta * (vector(rates[d]) if known is None else known)
            if method == "RUONIA-OIS-COMPOUND":
                if np.any(x <= -1):
                    raise ValueError("Nonpositive factor")
                growth += np.log1p(x)
            elif method == "KEYRATE-AVERAGE":
                growth += x
            else:
                raise ValueError("Unknown floating method")
        pv += df(c.pay) * (
            np.expm1(growth) if method == "RUONIA-OIS-COMPOUND" else growth
        )
    par = pv.mean() / annuity.mean()
    se = (
        (pv - par * annuity).std(ddof=1) / np.sqrt(n) / annuity.mean()
        if n > 1
        else None
    )
    return dict(par=par, se_bp=None if se is None else se * 1e4, n_paths=n)
