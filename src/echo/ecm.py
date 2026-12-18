"""Product-rate diagnostics and conditional error correction. All rates in pp."""

import warnings
from dataclasses import dataclass

import numpy as np

from .products import month_id


@dataclass(frozen=True)
class Sample:
    months: tuple
    names: tuple
    y: np.ndarray
    f: np.ndarray

    @classmethod
    def from_panel(cls, panel):
        cells = {}
        for r in panel:
            k = (r["month"], r["series"])
            if k in cells or r["y_pp"] is None or r["f_pp"] is None:
                raise ValueError("Require one complete observation per cell")
            cells[k] = (r["y_pp"], r["f_pp"])
        months = tuple(sorted({k[0] for k in cells}))
        names = tuple(sorted({k[1] for k in cells}))
        if (
            not cells
            or len(cells) != len(months) * len(names)
            or np.any(np.diff([month_id(m) for m in months]) != 1)
        ):
            raise ValueError("Unbalanced panel or missing month")
        z = np.array([[cells[m, k] for k in names] for m in months], float)
        if not np.isfinite(z).all():
            raise ValueError("Invalid observations")
        return cls(months, names, z[:, :, 0], z[:, :, 1])

    def prefix(self, n):
        return Sample(self.months[:n], self.names, self.y[:n], self.f[:n])


def diagnostics(sample, seed=20261215):
    """Report separate tests, no inference of cointegration from a prior."""
    from statsmodels.regression.linear_model import OLS
    from statsmodels.tools.sm_exceptions import InterpolationWarning
    from statsmodels.tsa.ardl import UECM
    from statsmodels.tsa.stattools import adfuller, coint, kpss

    def tests(x):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", InterpolationWarning)
            return adfuller(x, regression="c", autolag="BIC", result_object=False)[
                1
            ], kpss(x, regression="c", nlags="auto", result_object=False)[1]

    result = []
    for j, key in enumerate(sample.names):
        y, f = sample.y[:, j], sample.f[:, j]
        row = dict(series=key, n=len(y), end=sample.months[-1])
        order = []
        for k, x in [("y", y), ("f", f), ("spread", y - f)]:
            a, b = tests(x)
            da, db = tests(np.diff(x))
            row.update(
                {k + "_adf": a, k + "_kpss": b, k + "_d_adf": da, k + "_d_kpss": db}
            )
            if k != "spread":
                order.append(
                    "I0"
                    if a < 0.05 <= b
                    else "I1"
                    if a >= 0.05 > b and da < 0.05 <= db
                    else "uncertain"
                )
        eg = coint(y, f, trend="c", autolag="BIC")[1]
        bounds = (
            UECM(y, 1, f[:, None], 2, trend="c")
            .fit()
            .bounds_test(case=3, asymptotic=False, nsim=5000, rng=seed)
        )
        # One lagged first difference of f, unrestricted intercept.
        dy, df = np.diff(y), np.diff(f)
        X = np.column_stack([np.ones(len(y) - 2), y[1:-1], f[1:-1], df[1:], df[:-1]])
        reg = OLS(dy[1:], X).fit()
        correction = -reg.params[1]
        spread = (
            y
            - np.column_stack([np.ones(len(y)), f])
            @ np.linalg.lstsq(np.column_stack([np.ones(len(y)), f]), y, rcond=None)[0]
        )
        feedback = OLS(
            df[1:],
            np.column_stack([np.ones(len(y) - 2), spread[1:-1], dy[:-1], df[:-1]]),
        ).fit(cov_type="HAC", cov_kwds={"maxlags": 3})
        p = feedback.pvalues[1]
        stationary_d = all(
            row[v + "_d_adf"] < 0.05 <= row[v + "_d_kpss"] for v in ("y", "f")
        )
        if order == ["I0", "I0"]:
            route = "levels_ardl" if 0 < correction < 2 else "unstable"
        elif not stationary_d:
            route = "check_I2"
        elif (
            not 0 < correction < 2
            or bounds.pvalue["upper"] >= 0.05
            or (order == ["I1", "I1"] and eg >= 0.05)
        ):
            route = "differences"
        elif "uncertain" in order:
            route = "uncertain"
        elif p < 0.05:
            route = "vecm"
        else:
            route = "ecm"
        row.update(
            y_order=order[0],
            f_order=order[1],
            eg_p=eg,
            bounds_stat=bounds.statistic,
            bounds_upper_p=bounds.pvalue["upper"],
            feedback_p=p,
            correction=correction,
            route=route,
        )
        result.append(row)
    return result


def convergence(idata):
    import arviz as az

    variables = list(idata.posterior.data_vars)

    def extreme(stat, op):
        return float(op(stat.to_dataarray().values))

    rh = extreme(az.rhat(idata, var_names=variables), np.max)
    bulk = extreme(az.ess(idata, method="bulk", var_names=variables), np.min)
    tail = extreme(az.ess(idata, method="tail", var_names=variables), np.min)
    div = int(idata.sample_stats.diverging.sum())
    return dict(
        rhat=rh,
        ess_bulk=bulk,
        ess_tail=tail,
        divergences=div,
        passed=rh < 1.01 and min(bulk, tail) > 400 and not div,
    )


class ProductECM:
    """Hierarchical conditional model for supported series; no forced long-run links."""

    def __init__(
        self,
        *,
        prior_scale=1.0,
        beta_center=1.0,
        overshoot=False,
        seed=20261215,
        feedback=False,
        lag_y=False,
    ):
        self.scale = prior_scale
        self.center = beta_center
        self.cap = 2 if overshoot else 1
        self.seed = seed
        self.feedback = feedback
        self.lag_y = lag_y

    def fit(
        self,
        panel,
        *,
        draws=1000,
        tune=1000,
        cores=4,
        target_accept=0.995,
        controls=None,
    ):
        sample = panel if isinstance(panel, Sample) else Sample.from_panel(panel)
        self.checks = diagnostics(sample)
        allowed = {"vecm"} if self.feedback else {"ecm"}
        keep = [i for i, r in enumerate(self.checks) if r["route"] in allowed]
        if not keep:
            raise ValueError("No supported error correction relationship")
        self.names = [sample.names[i] for i in keep]
        self.means = np.array([v[:, keep].mean(0) for v in (sample.y, sample.f)])
        y, f = [v[:, keep] - a for v, a in zip((sample.y, sample.f), self.means)]
        dy, df = np.diff(y, axis=0), np.diff(f, axis=0)
        import pymc as pm

        scale = self.scale
        groups, ix = np.unique(
            [n.split(".")[1] for n in self.names], return_inverse=True
        )
        self.control_stats = None
        if controls is not None:
            controls = np.asarray(controls, float)
            if (
                controls.ndim != 2
                or len(controls) != len(y)
                or not np.isfinite(controls).all()
                or np.any(controls.std(0) == 0)
            ):
                raise ValueError("Controls must be finite varying training columns")
            center, sd = controls.mean(0), controls.std(0)
            self.control_stats = (center, sd)
            controls = (controls - center) / sd
        with pm.Model(coords={"series": self.names, "group": groups}):

            def pool(name, loc, sd, spread):
                m = pm.Normal(name + "_mean", loc, scale * sd, dims="group")
                tau = pm.HalfNormal(name + "_tau", scale * spread, dims="group")
                z = pm.Normal(name + "_raw", 0, 1, dims="series")
                return m[ix] + tau[ix] * z

            beta = pm.Deterministic(
                "beta", pool("b", self.center, 0.5, 0.3), dims="series"
            )
            k = pm.Deterministic(
                "kappa",
                self.cap * pm.math.sigmoid(pool("k", -1, 1.2, 0.7)),
                dims="series",
            )
            a = pm.Normal("a", 0, 3 * scale, dims="series")
            t0 = pm.Normal("theta0", 0, 0.6 * scale, dims="series")
            t1 = pm.Normal("theta1", 0, 0.3 * scale, dims="series")
            sigma = pm.HalfNormal("sigma", scale, dims="series")
            gap = y[1:-1] - a - beta * f[1:-1]
            if self.feedback:
                # Triangular VECM. f moves first, then y conditional on that move.
                load = pm.Normal("market_loading", 0, 0.3 * scale, dims="series")
                lag = pm.Normal("market_lag", 0, 0.3 * scale, dims="series")
                noise = pm.HalfNormal("market_sigma", scale, dims="series")
                pm.StudentT(
                    "market",
                    nu=6,
                    mu=load * gap + lag * df[:-1],
                    sigma=noise,
                    observed=df[1:],
                )
            mu = -k * gap + t0 * df[1:] + t1 * df[:-1]
            if self.lag_y:
                # Jury conditions for roots of z²−(1−k+phi)z+phi inside the unit disc.
                phi = pm.TruncatedNormal(
                    "phi", 0, 0.3 * scale, lower=k / 2 - 1, upper=1, dims="series"
                )
                mu = mu + phi * dy[:-1]
            if controls is not None:
                gamma = pm.Normal(
                    "gamma", 0, 0.5 * scale, shape=(controls.shape[1], len(keep))
                )
                mu = mu + pm.math.dot(controls[2:], gamma)
            pm.StudentT("change", nu=6, mu=mu, sigma=sigma, observed=dy[1:])
            self.idata = pm.sample(
                draws=draws,
                tune=tune,
                chains=4,
                cores=cores,
                random_seed=self.seed,
                progressbar=False,
                target_accept=target_accept,
                return_inferencedata=True,
            )
        self.diagnostics = convergence(self.idata)
        self.draws = {
            v: self.idata.posterior[v].values.reshape(-1, len(keep))
            for v in ["kappa", "beta", "theta0", "theta1", "a", "sigma"]
        }
        if self.lag_y:
            self.draws["phi"] = self.idata.posterior["phi"].values.reshape(
                -1, len(keep)
            )
        return self

    @staticmethod
    def response(draws, shock_pp=1.0, *, gap=False, horizon=60):
        k, b, t0, t1, phi = np.broadcast_arrays(
            *[
                np.asarray(draws.get(name, 0.0), float)
                for name in ("kappa", "beta", "theta0", "theta1", "phi")
            ]
        )
        if not np.isfinite([k, b, t0, t1, phi]).all() or np.any(
            (k <= 0) | (k >= 2 * (1 + phi)) | (abs(phi) >= 1)
        ):
            raise ValueError("Unstable error correction")
        response = np.zeros(k.shape + (horizon + 1,))
        response[..., 0] = shock_pp if gap else t0 * shock_pp
        target = 0.0 if gap else b * shock_pp
        for h in range(1, horizon + 1):
            last = response[..., h - 1]
            change = last - response[..., h - 2] if h > 1 else (0 if gap else last)
            response[..., h] = last + k * (target - last) + phi * change
            if h == 1 and not gap:
                response[..., h] += t1 * shock_pp
        return response

    @staticmethod
    def half_time(paths, target, amplitude):
        """First month remaining inside the half-band through the last observation."""
        amp = np.abs(np.asarray(amplitude))
        outside = (
            abs(paths - np.asarray(target)[..., None]) > 0.5 * amp[..., None] + 1e-12
        )
        h = np.max(np.where(outside, np.arange(paths.shape[-1]), -1), axis=-1) + 1
        return np.where(amp < 0.05, np.nan, np.where(h >= paths.shape[-1], np.inf, h))
