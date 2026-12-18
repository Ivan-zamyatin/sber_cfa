"""Pathwise money-market pricing and matched physical/risk-neutral decomposition."""

from dataclasses import dataclass
import numpy as np
from scipy.special import logsumexp
from .instruments import pathwise_par
from .paths import ShockTape


class TailError(ArithmeticError):
    def __init__(self, frequencies):
        self.frequencies = frequencies
        super().__init__(f"Control rejected, tail path frequency {frequencies}")


@dataclass(frozen=True)
class Swap:
    fixed: tuple
    floating: tuple
    method: str = "RUONIA-OIS-COMPOUND"


@dataclass
class ControlReport:
    curves: dict
    swaps: dict
    convergence: list
    n_paths: int
    converged: bool


class Pricer:
    @staticmethod
    def check(*paths):
        frequencies = {x.measure: x.tail_frequency for x in paths}
        if any(frequencies.values()):
            raise TailError(frequencies)

    def swap(self, q, contract):
        """Use the same path for payment discounting and floating observations."""
        if q.measure != "Q":
            raise ValueError("Swap pricing requires Q")
        self.check(q)
        matrix = q.k if contract.method == "KEYRATE-AVERAGE" else q.rate
        rates = {d: matrix[:, i] for i, d in enumerate(q.dates)}
        discounts = {
            d: q.discount(d)
            for d in {c.pay for c in contract.fixed + contract.floating}
        }
        return pathwise_par(
            contract.fixed, contract.floating, rates, discounts, contract.method
        )

    def decompose(self, p, q, maturities):
        if (
            p.measure != "P"
            or q.measure != "Q"
            or any(
                getattr(p, k) != getattr(q, k)
                for k in ("dates", "end", "deltas", "fixing_dates", "calendar_version")
            )
            or p.rate.shape != q.rate.shape
        ):
            raise ValueError("Require aligned P and Q paths")
        self.check(p, q)
        n = len(q.rate)
        rows = []
        for d in maturities:
            h = (d - p.dates[0]).days / 365
            if h <= 0:
                raise ValueError("Nonpositive horizon")
            zp, zq = p.accumulated(d), q.accumulated(d)
            ep, eq = zp.mean() / h, zq.mean() / h
            # Center before logmeanexp to avoid cancellation at low variance.
            centered = zq - zq.mean()
            convexity = -(logsumexp(-centered) - np.log(n)) / h
            y = eq + convexity
            shift = eq - ep
            premium = y - ep
            residual = premium - shift - convexity
            if not np.isfinite(residual) or abs(residual) > 1e-10:
                raise ArithmeticError("Decomposition failed")
            disc = np.exp(-zq)
            alpha = sum(q.deltas[: q.position(d)])
            par = np.expm1(y * h) / alpha
            # Influence function for (1 - mean D)/(alpha * mean D).
            se = (
                disc.std(ddof=1) / (alpha * disc.mean() ** 2 * np.sqrt(n))
                if n > 1
                else None
            )
            if not np.isfinite(par) or (se is not None and not np.isfinite(se)):
                raise ArithmeticError("Invalid par estimate")
            rows.append(
                dict(
                    as_of=p.dates[0],
                    maturity=d,
                    H=h,
                    n_paths=n,
                    P_mean=ep,
                    Q_mean=eq,
                    OIS=y,
                    risk_shift=shift,
                    convexity=convexity,
                    term_premium=premium,
                    closure=residual,
                    discount=np.exp(-y * h),
                    par=par,
                    se_bp=None if se is None else 1e4 * se,
                    p_tail=p.tail_frequency,
                    q_tail=q.tail_frequency,
                    p05=np.quantile(zp / h, 0.05),
                    median=np.median(zp / h),
                    p95=np.quantile(zp / h, 0.95),
                )
            )
        return rows

    def control(
        self,
        engines,
        state,
        grid,
        maturities,
        *,
        contracts=None,
        seed=20261213,
        initial=2048,
        max_paths=65536,
        tolerance_bp=0.5,
    ):
        """Double common IID paths until every requested scenario and par quote passes."""
        maturities = tuple(maturities)
        if (
            not engines
            or not maturities
            or not 2 <= initial <= max_paths <= 65536
            or not tolerance_bp > 0
        ):
            raise ValueError("Invalid control settings")
        n = initial
        convergence = []
        while True:
            tape = ShockTape.normal(grid, n, seed)
            curves, swaps = {}, {}
            worst = 0.0
            for name, engine in engines.items():
                p = engine.simulate(state, grid, tape, "P")
                q = engine.simulate(state, grid, tape, "Q")
                curves[name] = self.decompose(p, q, maturities)
                swaps[name] = {
                    key: self.swap(q, spec) for key, spec in (contracts or {}).items()
                }
                errors = [r["se_bp"] for r in curves[name] + list(swaps[name].values())]
                if not np.isfinite(errors).all():
                    raise ArithmeticError("Invalid standard error")
                worst = max(worst, max(errors))
                convergence.append(
                    dict(
                        scenario=name,
                        n_paths=n,
                        max_se_bp=max(errors),
                        p_tail=p.tail_frequency,
                        q_tail=q.tail_frequency,
                    )
                )
                del p, q
            if worst < tolerance_bp or n == max_paths:
                return ControlReport(
                    curves, swaps, convergence, n, worst < tolerance_bp
                )
            n = min(2 * n, max_paths)
