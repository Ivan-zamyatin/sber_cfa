"""Pricing proxies for new RUB business. Inputs in fractions, monthly outputs in pp."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np

from .curves import ZeroCurve


def month_id(d):
    return 12 * d.year + d.month


@dataclass(frozen=True)
class FundingBase:
    gov: ZeroCurve | None = None
    ois: ZeroCurve | None = None
    scenario: str = "blend"

    @classmethod
    def build(cls, gov=None, ois=None, *, scenario="blend"):
        """Caller supplies simultaneous curves in the same zero-rate convention."""
        if scenario not in ("blend", "gov_only"):
            raise ValueError("Unknown funding scenario")
        if gov is not None and ois is not None and gov.as_of != ois.as_of:
            raise ValueError("Different valuation dates")
        return cls(gov, ois, scenario)

    def point(self, t):
        if not np.isfinite(t) or t <= 0:
            raise ValueError("Nonpositive tenor")
        g, o = self.gov, self.ois

        def value(curve):
            if curve is None or t < curve.times[1] or t > curve.times[-1]:
                return np.nan
            return curve.zero(t)

        if self.scenario == "gov_only":
            v = value(g)
            return v, 1.0, "gov_only" if np.isfinite(v) else "missing"
        start = max(0.25, g.times[1] if g is not None else 0.25)
        end = min(3.0, o.times[-1] if o is not None else 3.0)
        overlap = (
            g is not None
            and o is not None
            and max(start, o.times[1]) < min(end, g.times[-1])
        )
        if t <= 0.25:
            w = 0.0
        elif t >= 3.0:
            w = 1.0
        elif overlap:
            left = max(start, o.times[1])
            right = min(end, g.times[-1])
            w = float(np.clip(np.log(t / left) / np.log(right / left), 0, 1))
        else:
            return np.nan, np.nan, "no_overlap"
        v = (
            value(o)
            if w == 0
            else value(g)
            if w == 1
            else (1 - w) * value(o) + w * value(g)
        )
        flag = "ois" if w == 0 else "ofz" if w == 1 else "blend"
        return v, w, flag if np.isfinite(v) else "missing"

    def discount(self, t):
        return np.exp(-self.point(t)[0] * t)

    def rate(self, t, repayment="bullet"):
        if repayment == "bullet":
            return np.expm1(self.point(t)[0] * t) / t
        if repayment != "equal_principal":
            raise ValueError("Unknown repayment")
        times = np.r_[np.arange(0.25, t, 0.25), t]
        return par_rate(
            [self.discount(s) for s in times],
            np.diff(np.r_[0.0, times]),
            np.full(len(times), 1 / len(times)),
        )


def par_rate(discounts, accruals, principal):
    """Unit initial balance. Principal is the amount repaid on each payment date."""
    d, a, p = map(lambda x: np.asarray(x, float), (discounts, accruals, principal))
    if (
        d.ndim != 1
        or d.shape != a.shape
        or d.shape != p.shape
        or not len(d)
        or np.any(d <= 0)
        or np.any(p < 0)
        or np.any(a <= 0)
        or not np.isfinite([a, p]).all()
        or abs(p.sum() - 1) > 1e-10
    ):
        raise ValueError("Invalid cashflows")
    balance = 1 - np.r_[0, np.cumsum(p[:-1])]
    return (1 - d @ p) / (d @ (a * balance))


def terms(row):
    """Quoted ISO durations, ACT/365 proxy. Do not assign a rate to demand."""
    if row["maturity_bucket"] == "demand":
        return {}
    if row["instrument"] == "mortgage":
        return (
            {"average": row["avg_term_months"] / 12} if row["avg_term_months"] else {}
        )
    if row["maturity_bucket"] == "over_3y":
        return {"lower": 5.0, "middle": 7.0, "upper": 10.0}

    def years(s):
        return int(s[1:-1]) * {"D": 1 / 365, "Y": 1}[s[-1]]

    a, b = map(years, [row["maturity_from"], row["maturity_to"]])
    return {"lower": a, "middle": (a + b) / 2, "upper": b}


class ProductPanel:
    """Aggregate only on the supplied session calendar. No imputation of missing days."""

    @staticmethod
    def build(
        products, bases, *, position="middle", lag=0, repayment="bullet", weights=None
    ):
        if (
            lag < 0
            or not isinstance(lag, int)
            or position not in ("lower", "middle", "upper")
        ):
            raise ValueError("Invalid price lag or tenor")
        if hasattr(products, "to_pylist"):
            products = products.to_pylist()
        days = sorted(bases)
        if weights and any(
            d not in bases and amount for (_, d), amount in weights.items()
        ):
            raise ValueError("Transaction outside calendar")
        if len({b.scenario for b in bases.values()}) != 1:
            raise ValueError("Require one funding scenario")
        by_month = defaultdict(list)
        for i, d in enumerate(days):
            if any(
                c is not None and c.as_of != d for c in (bases[d].gov, bases[d].ois)
            ):
                raise ValueError("Calendar mismatch")
            by_month[d.replace(day=1)].append(i)
        cache = {}
        result = []
        for r in products:
            if not r["in_partition"] and r["instrument"] != "mortgage":
                continue
            horizons = terms(r)
            if not horizons:
                continue
            t = horizons.get("average", horizons.get(position))
            month = r["month"]
            idx = by_month[month]
            method = repayment if r["instrument"] != "deposit" else "bullet"
            key = r["instrument_id"]
            w = np.array(
                [
                    1.0 if weights is None else weights.get((key, days[i]), 0.0)
                    for i in idx
                ],
                float,
            )
            if np.any(w < 0) or not np.isfinite(w).all():
                raise ValueError("Invalid transaction weights")
            used = [i for i, weight in zip(idx, w) if weight > 0]
            rates = []
            for i in used:
                if i < lag or t <= 0:
                    rates.append(np.nan)
                    continue
                d = days[i - lag]
                if (d, t, method) not in cache:
                    cache[d, t, method] = bases[d].rate(t, method)
                rates.append(cache[d, t, method])
            valid = int(np.isfinite(rates).sum())
            f = (
                float(np.average(rates, weights=w[w > 0]))
                if valid and valid == len(used)
                else None
            )
            result.append(
                dict(
                    month=month,
                    series=key,
                    family=key.rsplit(".", 1)[0],
                    bucket=r["maturity_bucket"],
                    term=t,
                    position="average" if "average" in horizons else position,
                    lag=lag,
                    repayment=method,
                    scenario=bases[days[0]].scenario,
                    n_days=len(used),
                    valid_days=valid,
                    y_pp=None if r["rate"] is None else 100 * r["rate"],
                    f_pp=None if f is None else 100 * f,
                    share=r["turnover_share"],
                )
            )
        return sorted(result, key=lambda r: (r["series"], r["month"]))

    @staticmethod
    def deals(trades, bases):
        """Actual fixed-rate deals; optional custom principal and coupon schedule."""
        grouped = defaultdict(list)
        for t in trades:
            d = t["price_date"]
            if (
                d not in bases
                or t["amount"] <= 0
                or not np.isfinite([t["amount"], t["rate"]]).all()
            ):
                raise ValueError("Invalid deal or price date")
            base = bases[d]
            if any(c is not None and c.as_of != d for c in (base.gov, base.ois)):
                raise ValueError("Mismatch in deal pricing date")
            if "payment_times" in t:
                times = t["payment_times"]
                if np.any(np.diff(times) <= 0):
                    raise ValueError("Unordered payment schedule")
                rate = par_rate(
                    [base.discount(x) for x in times], t["accruals"], t["principal"]
                )
            else:
                rate = base.rate(t["term"])
            grouped[t["series"], t.get("month", d.replace(day=1))].append(
                (t["amount"], t["rate"], rate)
            )
        result = []
        for (name, m), obs in sorted(grouped.items()):
            w, y, f = np.array(obs).T
            result.append(
                dict(
                    series=name,
                    month=m,
                    amount=w.sum(),
                    y_pp=100 * np.average(y, weights=w),
                    f_pp=100 * np.average(f, weights=w)
                    if np.isfinite(f).all()
                    else None,
                )
            )
        return result

    @staticmethod
    def composition(products):
        if hasattr(products, "to_pylist"):
            products = products.to_pylist()
        by_group = defaultdict(dict)
        for r in products:
            if not r["in_partition"] or r["maturity_bucket"] == "demand":
                continue
            family = r["instrument_id"].rsplit(".", 1)[0]
            if r["maturity_bucket"] in by_group[family, r["month"]]:
                raise ValueError("Duplicate bucket")
            by_group[family, r["month"]][r["maturity_bucket"]] = r
        previous = {}
        out = []
        for (family, m), sample in sorted(by_group.items()):
            if len(sample) != 6 or any(
                r["rate"] is None or r["turnover_share"] is None
                for r in sample.values()
            ):
                continue
            y, w = np.array(
                [
                    (sample[k]["rate"] * 100, sample[k]["turnover_share"])
                    for k in sorted(sample)
                ]
            ).T
            if w.sum() <= 0 or np.any(w < 0):
                raise ValueError("Invalid turnover shares")
            w = w / w.sum()
            if family in previous:
                last, old_y, old_w, keys = previous[family]
                if month_id(m) == month_id(last) + 1 and keys == set(sample):
                    out.append(
                        dict(
                            family=family,
                            month=m,
                            rate_pp=y @ w,
                            change_pp=y @ w - old_y @ old_w,
                            price_pp=old_w @ (y - old_y),
                            mix_pp=y @ (w - old_w),
                        )
                    )
            previous[family] = (m, y, w, set(sample))
        return out
