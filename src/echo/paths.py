"""Common physical and pricing paths on a dated accrual grid."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import date
import numpy as np
from .policy import PolicyModel
from .policy_check import SurveyHybrid
from .pressure import PressureModel
from .segments import SegmentModel, Regime


@dataclass(frozen=True)
class State:
    as_of: date
    k_active: float
    k_announced: float | None
    effective_date: date | None
    z: float
    pu_id: str
    corridor: tuple[float, float]  # absolute lower and upper rates at origin
    calendar_version: str

    def __post_init__(self):
        lo, hi = self.corridor
        if (
            not self.calendar_version
            or not self.pu_id
            or not lo <= self.k_active <= hi
            or not np.isfinite([lo, hi, self.z, self.k_active]).all()
        ):
            raise ValueError("Invalid origin state")
        if self.k_announced is not None and not np.isfinite(self.k_announced):
            raise ValueError("Invalid policy rate")
        if self.effective_date is not None and self.effective_date > self.as_of:
            if self.k_announced is None:
                raise ValueError("Missing pending level")
        elif self.k_announced is not None and self.k_announced != self.k_active:
            raise ValueError("Apply effective decisions to the initial state")


@dataclass(frozen=True)
class Decision:
    """An unobserved scheduled release. The released rate is never an input."""

    release: date
    effective: date
    after_fixing: bool = False

    def __post_init__(self):
        if self.effective < self.release:
            raise ValueError("Effective before release")


@dataclass(frozen=True)
class ShockTape:
    policy: np.ndarray
    liquidity: np.ndarray

    @classmethod
    def normal(cls, grid, n_paths=2048, seed=20261213):
        if n_paths < 1 or not len(grid):
            raise ValueError("Empty tape")
        # Independent streams keep both prefixes identical when doubling N.
        streams = np.random.SeedSequence(seed).spawn(2)
        return cls(
            *(
                np.random.default_rng(s).standard_normal((n_paths, len(grid)))
                for s in streams
            )
        )


def log_factor(x):
    """C1 extension for extreme simple returns, with an explicit audit mask."""
    x = np.asarray(x, dtype=float)
    if not np.isfinite(x).all():
        raise ValueError("Nonfinite return")
    tail = x < -0.5
    return np.where(
        tail, np.log(0.5) + 2 * (x + 0.5), np.log1p(np.maximum(x, -0.5))
    ), tail


@dataclass(frozen=True)
class Paths:
    dates: tuple[date, ...]  # interval starts
    end: date
    k: np.ndarray
    z: np.ndarray
    rate: np.ndarray
    log_growth: np.ndarray
    A: np.ndarray
    tail: np.ndarray
    measure: str
    calendar_version: str
    deltas: tuple[float, ...]
    fixing_dates: tuple[date, ...]

    def position(self, d):
        if d == self.end:
            return len(self.dates)
        i = bisect_left(self.dates, d)
        if i == len(self.dates) or self.dates[i] != d:
            raise ValueError(f"Outside grid nodes: {d}")
        return i

    def accumulated(self, d):
        return self.log_growth[:, : self.position(d)].sum(axis=1)

    def discount(self, d):
        return np.exp(-self.accumulated(d))

    @property
    def tail_frequency(self):
        return float(self.tail.any(axis=1).mean())


@dataclass(frozen=True)
class PathEngine:
    policy: PolicyModel
    pressure: PressureModel
    segment: SegmentModel
    decisions: tuple[Decision, ...] = ()
    lambda_k: float = 0.0
    lambda_z: float = 0.0
    regime: Regime | None = None
    hybrid: SurveyHybrid | None = None
    pressure_mode: str = "raw"

    def simulate(self, state, grid, tape, measure="P"):
        if measure not in ("P", "Q"):
            raise ValueError("Unknown measure")
        if (
            not grid
            or grid[0]["start"] != state.as_of
            or grid[0]["pu_id"] != state.pu_id
        ):
            raise ValueError("Grid does not start at state")
        if self.pressure_mode not in ("raw", "scaled", "comparable"):
            raise ValueError("Invalid pressure mode")
        scales = np.ones(len(grid))
        if self.pressure_mode != "raw":
            for j, r in enumerate(grid):
                if (
                    not r.get("pu_start")
                    or not r.get("pu_end")
                    or not r["pu_start"] <= r["start"] < r["end"] <= r["pu_end"]
                ):
                    raise ValueError("Full reserve period bounds required")
                scales[j] = (r["pu_end"] - r["start"]) / (r["pu_end"] - r["pu_start"])
        shocks = (tape.policy, tape.liquidity)
        if any(
            a.ndim != 2 or a.shape != tape.policy.shape or not np.isfinite(a).all()
            for a in shocks
        ):
            raise ValueError("Invalid tape")
        n, m = tape.policy.shape
        if not n or m != len(grid):
            raise ValueError("Tape size")
        dates = tuple(r["start"] for r in grid)
        ends = tuple(r["end"] for r in grid)
        fixes = tuple(r.get("fixing_date", r["start"]) for r in grid)
        periods = tuple(r["pu_id"] for r in grid)
        last = {}
        deltas = []
        for i, (a, b, p, f) in enumerate(zip(dates, ends, periods, fixes)):
            if (
                not p
                or b <= a
                or (i and a != ends[i - 1])
                or (p in last and periods[i - 1] != p)
            ):
                raise ValueError("Broken grid or reserve periods")
            if f != a and (not i or f != fixes[i - 1]):
                raise ValueError("Missing original fixing")
            last[p] = a
            delta = grid[i].get("delta", (b - a).days / 365)
            if not np.isfinite(delta) or delta <= 0:
                raise ValueError("Invalid accrual")
            deltas.append(delta)
        # A truncated final PU requires its actual last calculation date.
        if grid[-1].get("last") is False and "pu_last_start" not in grid[-1]:
            raise ValueError("Missing terminal date of partial reserve period")
        last[periods[-1]] = grid[-1].get("pu_last_start", dates[-1])
        if last[periods[-1]] < dates[-1]:
            raise ValueError("Invalid terminal date")

        pending = (
            state.effective_date
            if state.effective_date and state.effective_date > state.as_of
            else None
        )
        events = []
        prior = pending
        for event in sorted(self.decisions, key=lambda e: e.release):
            # A post-fixing release is processed at the next information step,
            # without adding a second coupon for the release day.
            j = (bisect_right if event.after_fixing else bisect_left)(
                dates, event.release
            )
            if (
                not j
                or (prior and event.release < prior)
                or (events and events[-1][0] == j and j < m)
            ):
                raise ValueError("Decision already known or overlapping decision nodes")
            events.append((j, event))
            prior = event.effective
        releases = {j: e for j, e in events}
        lk, lz = (self.lambda_k, self.lambda_z) if measure == "Q" else (0.0, 0.0)
        if not np.isfinite([lk, lz]).all():
            raise ValueError("Invalid risk prices")
        k, z, rate, growth, A = (
            np.empty((n, m), dtype=np.float64, order="F") for _ in range(5)
        )
        tail = np.empty((n, m), dtype=bool, order="F")
        low, high = np.asarray(state.corridor) - state.k_active
        active = np.full(n, state.k_active, dtype=float)
        announced = (
            active if pending is None else np.full(n, state.k_announced, dtype=float)
        )
        policy = self.policy
        hybrid = self.hybrid
        if hybrid and (
            not events
            or hybrid.meeting != events[0][1].release
            or hybrid.cutoff.date() != state.as_of
        ):
            raise ValueError(
                "Hybrid must target the first decision at the forecast origin"
            )

        def transition(event, level):
            if hybrid and event.release == hybrid.meeting:
                return hybrid.mean, hybrid.sd
            return policy.intercept + policy.rho * level, np.sqrt(policy.variance)

        for i, (a, b, p) in enumerate(zip(dates, ends, periods)):
            if i in releases:
                # A new announcement can coincide with an older effective date.
                old_level, old_date = announced, pending
                mean, sd = transition(releases[i], announced)
                announced = mean + sd * (tape.policy[:, i] - lk)
                pending = releases[i].effective
                if old_date and old_date <= a:
                    active = old_level
            if pending and pending <= a:
                active = announced
                pending = None
            k[:, i] = active
            if i:
                flags = dict(
                    first=p != periods[i - 1],
                    last=a == last[p],
                    month_end=(a.year, a.month) != (b.year, b.month),
                    long_interval=(b - a).days > 1,
                )
                z[:, i] = self.pressure.predict(
                    z[:, i - 1], flags
                ) + self.pressure.sigma * (tape.liquidity[:, i] - lz)
            else:
                z[:, 0] = state.z * scales[0]
            # Conditional P expectation given the current (possibly Q) state.
            expected = announced if pending and pending <= last[p] else active
            for j, e in events:
                if (
                    i < j
                    and e.effective <= last[p]
                    and (e.release < last[p] or not e.after_fixing)
                ):
                    expected, _ = transition(e, expected)
            A[:, i] = expected - active
            if fixes[i] == a:
                terms = self.segment.evaluate(
                    z[:, i] / scales[i]
                    if self.pressure_mode == "comparable"
                    else z[:, i],
                    active + low,
                    active + high,
                    self.regime or self.segment.regime,
                    self.segment.sigma,
                )
                rate[:, i] = (
                    terms["mixed_rate"]
                    + self.segment.alpha
                    + self.segment.beta_A * A[:, i]
                )
                elapsed = 0.0
                previous = 0.0
            else:
                rate[:, i] = rate[:, i - 1]
            # Split one simple accrual at a PU boundary without compounding twice.
            elapsed += deltas[i]
            cumulative, tail[:, i] = log_factor(elapsed * rate[:, i])
            growth[:, i] = cumulative - previous
            previous = cumulative
        return Paths(
            dates,
            ends[-1],
            k,
            z,
            rate,
            growth,
            A,
            tail,
            measure,
            state.calendar_version,
            tuple(deltas),
            fixes,
        )
