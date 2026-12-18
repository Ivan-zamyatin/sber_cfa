"""Conditional Gaussian quasi-likelihood for scheduled levels, pressure, RUONIA and swaps."""

from copy import copy
from dataclasses import dataclass, replace
from datetime import datetime

import numpy as np
from scipy.optimize import minimize

from .joint_pricing import BatchOIS
from .paths import Decision, PathEngine, ShockTape, State
from .policy import PolicyModel
from .pressure import PressureModel, features
from .pricing import Pricer, Swap
from .segments import SegmentModel


@dataclass(frozen=True)
class Observation:
    state: State
    grid: list
    events: tuple[Decision, ...]
    contract: Swap
    market: float
    tenor: str
    scale: float
    known: datetime
    hybrid: object = None


@dataclass(frozen=True)
class Training:
    cutoff: datetime
    events: list
    days: list
    quotes: list

    def validate(self):
        if not self.quotes or not self.days or not self.events:
            raise ValueError("Incomplete training set")
        for r in self.events:
            if not r["available_ts"] or r["available_ts"] > self.cutoff:
                raise ValueError("Future decision")
        for r in self.days:
            if (
                r["end"] > self.cutoff.date()
                or not r["update"]
                or r["update"] > self.cutoff
            ):
                raise ValueError("Future fixing")
        if any(a["start"] >= b["start"] for a, b in zip(self.days, self.days[1:])):
            raise ValueError("Unordered training days")
        for q in self.quotes:
            if (
                not q.known
                or q.state.as_of > q.known.date()
                or q.known > self.cutoff
                or max(c.pay for c in q.contract.fixed + q.contract.floating)
                > self.cutoff.date()
            ):
                raise ValueError("Incomplete quote horizon")
            if not np.isfinite([q.scale, q.market]).all() or q.scale < 1e-4:
                raise ValueError("Invalid price or scale")


def quote_scale(bid=None, ask=None, held_out=(), fallback_bp=None):
    if bid is not None and ask is not None:
        if ask < bid:
            raise ValueError("Crossed sides")
        s = (ask - bid) / 2
    elif len(held_out):
        s = np.median(np.abs(held_out))
    elif fallback_bp is not None:
        s = fallback_bp * 1e-4
    else:
        raise ValueError("Specify a quote error scenario")
    if s < 0 or not np.isfinite(s):
        raise ValueError("Invalid price scale")
    return max(1e-4, s)


def rank_check(jac, scales):
    j = np.asarray(jac) / np.asarray(scales)[:, None]
    singular = np.linalg.svd(j, compute_uv=False)
    return (
        float(singular[-1] / singular[0])
        if len(singular) == 2 and singular[0] > 0
        else 0.0
    )


def normal_nll(error, sd):
    return float(0.5 * np.sum((error / sd) ** 2 + 2 * np.log(sd) + np.log(2 * np.pi)))


def unpack(x, regime):
    k = PolicyModel()
    k.intercept, k.rho, k.variance = x[0], x[1], np.exp(2 * x[2])
    z = PressureModel()
    z.rho, z.beta, z.sigma = x[3], x[4:9], np.exp(x[9])
    m = SegmentModel()
    m.alpha, m.beta_A, m.sigma, m.residual_sd, m.regime = (
        x[10],
        x[11],
        np.exp(x[12]),
        np.exp(x[13]),
        regime,
    )
    return PathEngine(k, z, m, lambda_k=x[14], lambda_z=x[15], pressure_mode="scaled")


def engine_for(x, regime, q):
    return replace(unpack(x, regime), decisions=q.events, hybrid=q.hybrid)


def standard_prices(x, regime, quotes, tape):
    result = []
    for q in quotes:
        m = len(q.grid)
        paths = engine_for(x, regime, q).simulate(
            q.state, q.grid, ShockTape(tape.policy[:, :m], tape.liquidity[:, :m]), "Q"
        )
        result.append(Pricer().swap(paths, q.contract)["par"])
    return np.array(result)


class Physical:
    """Fixed regressors, including known pending levels and future meeting counts."""

    def __init__(self, train, regime):
        self.regime = regime
        events = sorted(train.events, key=lambda e: e["available_ts"])
        k = PolicyModel().fit(events)
        if not k.risk_price_free:
            raise ValueError("Policy variance not identified")
        self.lag, self.K = np.array(
            [
                (a["announced_rate"], b["announced_rate"])
                for a, b in zip(events, events[1:])
                if b["scheduled"]
            ]
        ).T
        days = train.days
        z = PressureModel().fit(days)
        self.Z = np.array([r["z"] for r in days])
        self.z_input = self.Z
        design = []
        for i, r in enumerate(days):
            if not r["first"] and (
                not i
                or days[i - 1]["end"] != r["start"]
                or days[i - 1]["pu_id"] != r["pu_id"]
            ):
                raise ValueError("Noncontiguous pressure history")
            design.append([0 if r["first"] else self.Z[i - 1], *features(r)])
        self.X = np.array(design)
        self.key, self.pending, self.count, self.low, self.high, self.U = np.array(
            [
                [
                    r[k]
                    for k in (
                        "key",
                        "pending_level",
                        "n_future",
                        "low",
                        "high",
                        "ruonia",
                    )
                ]
                for r in days
            ]
        ).T
        A = self.expectation(k.intercept, k.rho)[0]
        m = SegmentModel().fit(
            [dict(r, A=a) for r, a in zip(days, A)], regime, (0.001, 100)
        )
        self.start = np.array(
            [
                k.intercept,
                k.rho,
                np.log(k.variance) / 2,
                z.rho,
                *z.beta,
                np.log(z.sigma),
                m.alpha,
                m.beta_A,
                np.log(m.sigma),
                np.log(m.residual_sd),
                0.0,
                0.0,
            ]
        )

    def expectation(self, c, rho):
        y = self.pending.copy()
        dc = np.zeros_like(y)
        dr = np.zeros_like(y)
        for i in range(int(self.count.max())):
            mask = self.count > i
            dr[mask] = y[mask] + rho * dr[mask]
            dc[mask] = 1 + rho * dc[mask]
            y[mask] = c + rho * y[mask]
        return y - self.key, dc, dr

    def means(self, x):
        A, dc, dr = self.expectation(*x[:2])
        terms = SegmentModel.evaluate(
            self.z_input, self.low, self.high, self.regime, np.exp(x[12])
        )
        return (
            x[0] + x[1] * self.lag,
            self.X @ x[3:9],
            terms["mixed_rate"] + x[10] + x[11] * A,
        ), (A, dc, dr, terms)

    def loss(self, x):
        means, (A, dc, dr, terms) = self.means(x)
        sigma = np.exp(x[[2, 9, 13]])
        errors = [a - b for a, b in zip(means, (self.K, self.Z, self.U))]
        parts = [normal_nll(e, s) for e, s in zip(errors, sigma)]
        dk, dz, du = [e / s**2 for e, s in zip(errors, sigma)]
        grad = np.zeros(len(x))
        grad[[2, 9, 13]] = [
            len(e) - np.sum((e / s) ** 2) for e, s in zip(errors, sigma)
        ]
        grad[0] = dk.sum() + x[11] * (du @ dc)
        grad[1] = dk @ self.lag + x[11] * (du @ dr)
        grad[3:9] = dz @ self.X
        grad[10] = du.sum()
        grad[11] = du @ A
        r = self.regime
        large = np.where(self.z_input > 0, r.omega, r.pi) * self.z_input - terms["x"]

        def f(v):
            return -v * np.exp(-0.5 * v * v) / np.sqrt(2 * np.pi)

        grad[12] = du @ (
            (self.high - self.low)
            * (
                r.w * f(large / (r.pi * np.exp(x[12])))
                + (1 - r.w) * f((self.z_input - large) / ((1 - r.pi) * np.exp(x[12])))
            )
        )
        return parts, grad


NAMES = "c_k rho_k log_sd_k rho_z c_z first last month_end long_interval log_sd_z alpha beta_A log_sigma log_sd_u lambda_k lambda_z".split()


class JointModel:
    def __init__(self, starts=5, seed=20261215, rank_tol=1e-6):
        self.starts, self.seed, self.rank_tol = starts, seed, rank_tol

    def prices(self, x):
        if self.batch is not None:
            return self.batch.prices(x)

        def fun(v):
            return standard_prices(v, self.regime, self.train.quotes, self.tape)

        steps = np.maximum(1.0, np.abs(x)) * np.cbrt(np.finfo(float).eps)
        jac = np.column_stack(
            [
                (fun(x + h) - fun(x - h)) / (2 * step)
                for h, step in zip(np.diag(steps), steps)
            ]
        )
        return fun(x), jac

    def objective(self, x):
        parts, g = self.physical.loss(x)
        price, j = self.prices(x)
        diff = price - self.market
        parts.append(normal_nll(diff, self.scales))
        return np.array(parts), g + j.T @ (diff / self.scales**2)

    def optimize(self, initial, free, starts):
        # Local scales put intercepts, volatilities and persistence on comparable steps.
        units = np.array(
            [
                0.002,
                0.02,
                0.1,
                0.015,
                0.001,
                0.005,
                0.005,
                0.005,
                0.004,
                0.03,
                0.0001,
                0.05,
                0.06,
                0.03,
                0.15,
                0.1,
            ]
        )
        bounds = [
            (-0.3, 0.3),
            (0, 0.999),
            (-12, 0),
            (-0.999, 0.999),
            *([(-5, 5)] * 5),
            (-12, 2),
            (-0.2, 0.2),
            (-10, 10),
            (-6.908, 4.605),
            (-14, 0),
            (-8, 8),
            (-8, 8),
        ]
        idx = np.array(free)

        def expand(y):
            x = initial.copy()
            x[idx] += units[idx] * y
            return x

        def loss(y):
            parts, g = self.objective(expand(y))
            return sum(parts), g[idx] * units[idx]

        limits = [
            (
                (bounds[i][0] - initial[i]) / units[i],
                (bounds[i][1] - initial[i]) / units[i],
            )
            for i in idx
        ]
        rng = np.random.default_rng(self.seed)
        trials = []
        for i in range(starts):
            x0 = np.zeros(len(idx)) if i == 0 else rng.normal(size=len(idx))
            res = minimize(
                loss,
                x0,
                jac=True,
                bounds=limits,
                method="L-BFGS-B",
                options=dict(ftol=1e-11, maxiter=300),
            )
            trials.append(res)
        self.trials = [
            dict(nll=float(r.fun), success=bool(r.success), iterations=r.nit)
            for r in trials
        ]
        good = [r for r in trials if r.success and np.isfinite(r.fun)]
        if not good:
            raise RuntimeError(trials[0].message)
        return expand(min(good, key=lambda r: r.fun).x)

    def fit(self, train, regime, tape):
        train.validate()
        if (
            tape.policy.ndim != 2
            or tape.policy.shape != tape.liquidity.shape
            or not len(tape.policy)
            or tape.policy.shape[1] < max(len(q.grid) for q in train.quotes)
            or not np.isfinite(tape.policy).all()
            or not np.isfinite(tape.liquidity).all()
        ):
            raise ValueError("Invalid common shock tape")
        self.train, self.regime, self.tape = train, regime, tape
        self.market = np.array([q.market for q in train.quotes])
        self.scales = np.array([q.scale for q in train.quotes])
        self.physical = Physical(train, regime)
        self.batch = None
        if np.isinf(regime.forward) and np.isinf(regime.reverse):
            try:
                self.batch = BatchOIS(train.quotes, tape)
            except ValueError:
                pass
        self.initial = self.physical.start
        self.stage = self.optimize(self.initial, [14], 1)
        j = self.prices(self.stage)[1][:, 14:]
        if not np.any(abs(j[:, 0]) > 1e-12):
            raise ValueError("Quotes insensitive to decision risk")
        self.rank_ratio = rank_check(j, self.scales)
        self.second = (
            len({q.tenor for q in train.quotes}) > 1
            and self.rank_ratio >= self.rank_tol
        )
        self.free = list(range(16 if self.second else 15))
        self.params = self.optimize(self.stage, self.free, self.starts)
        self.components = {k: self.objective(x)[0] for k, x in self.estimates().items()}
        return self

    def estimates(self):
        return dict(physical=self.initial, two_step=self.stage, joint=self.params)

    def bootstrap(self, n, seed, tape=None):
        """Conditional parametric refits, holding lagged inputs, origins and tape fixed."""
        rng = np.random.default_rng(seed)
        run = copy(self)
        run.physical = copy(self.physical)
        if tape is not None:
            run.tape = tape
            if self.batch is not None:
                run.batch = BatchOIS(self.train.quotes, tape)
        x = self.params
        pred = run.prices(x)[0]
        means = self.physical.means(x)[0]
        sd = np.exp(x[[2, 9, 13]])
        for i in range(n):
            run.physical.K, run.physical.Z, run.physical.U = [
                rng.normal(m, s) for m, s in zip(means, sd)
            ]
            run.market = rng.normal(pred, self.scales)
            params = run.optimize(x, self.free, 1)
            yield dict(replica=i + 1, **run.trials[0], **dict(zip(NAMES, params)))
