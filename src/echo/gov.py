"""RUB government zero curves and matched, continuously compounded OIS bases."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime

import numpy as np

from .curves import ZeroCurve

GRID = np.arange(1, 41) / 4


def quarter(d):
    return d.year * 4 + (d.month - 1) // 3


def label(d):
    return f"{d.year}Q{(d.month - 1) // 3 + 1}"


def government_curves(rows, *, closed_only=False):
    """Build original pillars, retaining quoted year fractions (no rounding to days)."""
    if hasattr(rows, "to_pylist"):
        rows = rows.select(
            [
                "date",
                "tenor_years",
                "yield",
                "yield_cc",
                "compounding",
                "quarter_closed",
                "quarter_last",
                "support",
            ]
        ).to_pylist()
    if closed_only:
        # quarter_closed describes the release, while a caller may have truncated it.
        rows = list(rows)
        closed = {
            quarter(r["date"])
            for r in rows
            if r["quarter_closed"] and r["quarter_last"]
        }
    groups = defaultdict(list)
    for r in rows:
        if closed_only and quarter(r["date"]) not in closed:
            continue
        if r["yield_cc"] is None or r["support"] != "observed":
            continue
        groups[r["date"]].append(r)
    curves = []
    for d, group in sorted(groups.items()):
        group.sort(key=lambda r: r["tenor_years"])
        c = ZeroCurve.from_zeros(d, group, index="OFZ", method="KBD")
        if not np.allclose(
            -c.logs[1:] / c.times[1:],
            [r["yield_cc"] for r in group],
            atol=1e-12,
            rtol=0,
        ):
            raise ValueError("Inconsistent compounding")
        curves.append(c)
    return curves


def grid_values(curve):
    """Interpolate log D only between observed nodes. Return yields and source mask."""
    y = (
        -np.interp(GRID, curve.times[1:], curve.logs[1:], left=np.nan, right=np.nan)
        / GRID
    )
    return y, np.isin(GRID, curve.times[1:])


def quarterly_curves(curves, eligible=None):
    """Last supported curve per supplied closed quarter, optionally filtered for liquidity."""
    out = {}
    for c in sorted(curves, key=lambda v: v.as_of):
        if eligible is not None and not eligible(c):
            continue
        if c.times[1] > 0.25 or c.times[-1] < 10 or 0.25 not in c.times:
            continue
        q = quarter(c.as_of)
        if q in out and out[q].as_of == c.as_of:
            raise ValueError("Duplicate curve date")
        out[q] = c
    return list(out.values())


@dataclass(frozen=True)
class BasisSlice:
    """ZeroCurve with observed pillars, confirmed fixing time and common payment targets.

    Curves carry log discounts. Each nominal tenor maps to an actual adjusted payment
    date. The normalized zero convention is continuous ACT/365F for both legs.
    """

    curve: ZeroCurve
    timestamp: datetime | None
    payments: dict[str, date]
    convention: str = "continuous_ACT365F"

    def __post_init__(self):
        if self.timestamp is not None and (
            self.timestamp.utcoffset() is None
            or self.timestamp.date() != self.curve.as_of
        ):
            raise ValueError("Expected aware local valuation timestamp")
        if any(pay <= self.curve.as_of for pay in self.payments.values()):
            raise ValueError("Nonpositive maturity")

    def value(self, tenor):
        pay = self.payments[tenor]
        t = self.curve.time(pay)
        if t < self.curve.times[1] or t > self.curve.times[-1]:
            return None, "missing"
        return self.curve.zero(
            t
        ), "observed" if t in self.curve.times else "interpolated"


def _transition(values):
    """OLS using adjacent input slices only, with missing slices retained."""
    y = np.asarray(values, dtype=float)
    ok = np.isfinite(y).all(1)
    pairs = ok[:-1] & ok[1:]
    x = np.column_stack([np.ones(pairs.sum()), y[:-1][pairs]])
    if len(x) <= x.shape[1] or np.linalg.matrix_rank(x) < x.shape[1]:
        return None
    coef = np.linalg.lstsq(x, y[1:][pairs], rcond=None)[0]
    return dict(
        n=len(x),
        intercept=coef[0],
        matrix=coef[1:].T,
        radius=float(max(abs(np.linalg.eigvals(coef[1:])))),
    )


class GovernmentBasis:
    """Match only simultaneous OFZ and RUONIA OIS zeros. No extrapolation."""

    @staticmethod
    def _match(g, o, tenor):
        gov, gs = g.value(tenor)
        row = dict(
            date=g.curve.as_of,
            timestamp=g.timestamp,
            tenor=tenor,
            pay=g.payments[tenor],
            years=g.curve.time(g.payments[tenor]),
            gov=gov,
            ois=None,
            basis=None,
            support="missing",
        )
        if (
            g.timestamp is None
            or o is None
            or o.timestamp != g.timestamp
            or o.curve.as_of != g.curve.as_of
        ):
            return dict(row, reason="unmatched_time")
        if g.convention != o.convention or g.convention != "continuous_ACT365F":
            return dict(row, reason="convention")
        if o.payments.get(tenor) != row["pay"]:
            return dict(row, reason="payment")
        if o.curve.index != "RUONIA" or not o.curve.collateral:
            return dict(row, reason="ois_terms")
        ois, os = o.value(tenor)
        if gov is None or ois is None:
            return dict(row, reason="outside_support")
        support = "observed" if gs == os == "observed" else "interpolated"
        return dict(row, ois=ois, basis=gov - ois, support=support, reason=None)

    def fit(self, gov, ois):
        gov = sorted(gov, key=lambda g: g.curve.as_of)
        ois = list(ois)
        if not gov or len({g.curve.as_of for g in gov}) != len(gov):
            raise ValueError("Provide one government curve per session")
        if any(g.curve.index != "OFZ" for g in gov):
            raise ValueError("Expected OFZ curves")
        if len({(o.curve.index, o.curve.collateral, o.curve.method) for o in ois}) > 1:
            raise ValueError("Mixed OIS families")
        lookup = {}
        for o in ois:
            if o.timestamp is not None:
                if o.timestamp in lookup:
                    raise ValueError("Duplicate OIS timestamp")
                lookup[o.timestamp] = o
        self.history = []
        names = sorted({k for g in gov for k in g.payments})
        panel = np.full((len(gov), len(names)), np.nan)
        self.factors = np.full((len(gov), 2), np.nan)
        for i, g in enumerate(gov):
            rows = [self._match(g, lookup.get(g.timestamp), k) for k in g.payments]
            self.history.extend(rows)
            valid = [r for r in rows if r["basis"] is not None]
            for r in valid:
                panel[i, names.index(r["tenor"])] = r["basis"]
            if len(valid) >= 2:
                X = np.array([[1, np.exp(-r["years"] / 2)] for r in valid])
                if np.linalg.matrix_rank(X) == 2:
                    self.factors[i] = np.linalg.lstsq(
                        X, [r["basis"] for r in valid], rcond=None
                    )[0]
        self.ar = {k: _transition(panel[:, j : j + 1]) for j, k in enumerate(names)}
        self.var = _transition(self.factors)
        self.last = {
            r["tenor"]: r for r in self.history if r["date"] == gov[-1].curve.as_of
        }
        return self

    def predict(self, tenor, method="ar"):
        if method not in ("ar", "var"):
            raise ValueError("Unknown basis forecast")
        row = self.last.get(tenor)
        params = self.ar.get(tenor) if method == "ar" else self.var
        if (
            not row
            or row["basis"] is None
            or params is None
            or (method == "var" and not np.isfinite(self.factors[-1]).all())
        ):
            return dict(basis=None, support="missing")
        state = [row["basis"]] if method == "ar" else self.factors[-1]
        y = params["intercept"] + params["matrix"] @ state
        value = y[0] if method == "ar" else y[0] + y[1] * np.exp(-row["years"] / 2)
        return dict(basis=value, support="model_only", stable=params["radius"] < 1)
