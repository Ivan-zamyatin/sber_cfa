"""Retrospective short-rate experiment. No historical vintage is inferred."""

from bisect import bisect_right
from datetime import datetime, time, timedelta
import csv
import numpy as np
from .calendar import MarketCalendar
from .data import MSK
from .reserves import ReserveLedger
from .policy import PolicyModel
from .pressure import PressureModel
from .segments import SegmentModel, Regime
from .validation import split_periods


def prepare(store):
    calendar = MarketCalendar(store)
    periods = [
        p for p in store.load("reserve_periods").to_pylist() if p["status"] == "closed"
    ]
    periods.sort(key=lambda p: p["start_date"])
    grid = calendar.intervals(periods[0]["start_date"], periods[-1]["end_exclusive"])
    strict = ReserveLedger.build(store, grid)
    proxy = ReserveLedger.build(store, grid, opening_proxy=True)
    pu = {p["pu_id"]: [] for p in periods}
    rates = {r["trade_date"]: r for r in store.load("overnight").to_pylist()}
    liquid = {r["value_date"]: r for r in store.load("liquidity").to_pylist()}
    dates = sorted(liquid)
    for r, s in zip(proxy, strict, strict=True):
        o = rates[r["fixing_date"]]
        r.update(
            update=o["ruonia_update_ts"],
            strict_gap=s["gap"],
            key=o["key_rate"],
            low=o["corridor_low"],
            high=o["corridor_high"],
            ruonia=o["ruonia"],
            spread=o["ruonia"] - o["key_rate"],
            iqr=None if o["q25"] is None or o["q75"] is None else o["q75"] - o["q25"],
            claims=liquid[r["start"]]["standard_claims_rub"],
        )
        pu[r["pu_id"]].append(r)
    with (store.root / "metadata/reserve_accounts_audit.csv").open(
        encoding="utf-8-sig"
    ) as f:
        control = {r["start"]: int(r["proxy_error_rub"]) for r in csv.DictReader(f)}
    audit = []
    for p in periods:
        rows = pu[p["pu_id"]]
        d = p["start_date"]
        days = [d + timedelta(days=i) for i in range(p["days"])]
        error = (
            np.mean(
                [
                    liquid[dates[bisect_right(dates, x)]]["current_accounts_rub"]
                    for x in days
                ]
            )
            - p["avg_current_accounts_rub"]
        )
        bp = 1e4 * np.average(
            [r["spread"] for r in rows],
            weights=[
                r["days"] if p["spread_method"] == "calendar_days" else 1 for r in rows
            ],
        )
        if (
            abs(error - control[str(d)]) > 1
            or abs(bp - p["ruonia_spread_bp"]) > 0.500001
            or sum(r["days"] for r in rows) != p["days"]
        ):
            raise ValueError(f"Reconciliation failed {d}")
        audit.append(
            dict(
                start=d,
                proxy_error_rub=error,
                within_100m=abs(error) <= 1e8,
                computed_bp=bp,
                official_bp=p["ruonia_spread_bp"],
                method=p["spread_method"],
            )
        )
    config = store.config
    events = store.load("policy").to_pylist()
    for rows in pu.values():
        end = rows[-1]["start"]
        for i, r in enumerate(rows):
            d = r["start"]
            cutoff = datetime.combine(d, time(config["decision_hour"]), MSK)
            known = [
                e
                for e in events
                if e["available_ts"]
                and e["available_ts"] <= cutoff
                and e["announced_rate"] is not None
            ]
            model = PolicyModel(config["short_rate"]["min_decisions"]).fit(known)
            pending = max(
                (
                    (e["effective_date"], e["announced_rate"])
                    for e in known
                    if e["effective_date"] and e["effective_date"] > d
                ),
                default=None,
            )
            future = [
                dates[bisect_right(dates, e["meeting_date"])]
                for e in events
                if e["scheduled"] and d <= e["meeting_date"] < end and e not in known
            ]
            state = dict(as_of=d, level=r["key"], pending=pending, future=future)
            terminal = model.expected_level(state, end)
            r.update(
                A=terminal - r["key"],
                policy_n=model.n,
                policy_rho=model.rho,
                policy_c=model.intercept,
                policy_var=model.variance,
                expected_A=[
                    terminal - model.expected_level(state, j["start"]) for j in rows[i:]
                ],
            )
    return pu, audit


def paths(rows, model, innovations):
    """Same paths for all regimes. Current pressure is observed at origin."""
    n = len(rows)
    i, j = np.triu_indices(n)
    z = np.empty((len(i), innovations.shape[1]))
    a = np.concatenate([r["expected_A"] for r in rows])
    pos = 0
    for start, r in enumerate(rows):
        z[pos] = r["z"]
        pos += 1
        for k in range(start + 1, n):
            z[pos] = model.predict(z[pos - 1], rows[k]) + innovations[k] * model.sigma
            pos += 1
    w = np.array([r["days"] for r in rows])[j]

    def average(values):
        return 1e4 * np.bincount(i, w * values) / np.bincount(i, w)

    lo = np.array([r["low"] - r["key"] for r in rows])[i, None]
    hi = np.array([r["high"] - r["key"] for r in rows])[i, None]

    def forecast(fit):
        return average(fit.predict(z, lo, hi, a[:, None]).mean(axis=1))

    return average(np.array([r["spread"] for r in rows])[j]), forecast


def experiment(pu, config):
    cfg = config["short_rate"]
    train, test = split_periods(pu, config["holdout"])
    rng = np.random.default_rng(cfg["seed"])
    history = []
    losses = []
    profiles = []
    forecasts = []
    for pid in train:
        rows = pu[pid]
        if len(set(r["pu_id"] for r in history)) >= cfg["min_periods"]:
            pressure = PressureModel().fit(history)
            cutoff = datetime.combine(
                rows[0]["start"], time(config["decision_hour"]), MSK
            )
            calibration = [
                r for r in history if r["update"] is not None and r["update"] <= cutoff
            ]
            tape = rng.standard_normal((len(rows), cfg["draws"]))
            actual, forecast = paths(rows, pressure, tape)
            _, ar0 = paths(rows, PressureModel().fit(history, ar0=True), tape)
            predictions = {"zero": np.zeros(len(rows))}
            cache = {}
            for wi, weights in enumerate(cfg["weights"]):
                for limit in cfg["limits"]:
                    name = f"w{wi}_F{limit}"
                    regime = Regime(*weights, limit)
                    # All unconstrained paths and proportional shocks coincide.
                    key = (
                        "free" if np.isinf(limit) or regime.omega == regime.pi else name
                    )
                    if key not in cache:
                        fit = SegmentModel().fit(
                            calibration, regime, cfg["sigma_bounds"]
                        )
                        cache[key] = fit, forecast(fit)
                    fit, predictions[name] = cache[key]
                    profiles.append(
                        dict(
                            pu_id=pid,
                            model=name,
                            n=len(calibration),
                            rho_z=pressure.rho,
                            constrained=bool(pressure.constrained),
                            shock_sd=pressure.sigma,
                            ar0_mse=pressure.ar0_mse,
                            sigma=fit.sigma,
                            alpha=fit.alpha,
                            beta_A=fit.beta_A,
                            identified_A=bool(fit.identified_A),
                            boundary=bool(fit.boundary),
                            residual_sd=fit.residual_sd,
                            near=fit.near_optima,
                            profile=fit.profile,
                        )
                    )
            predictions["free_ar0"] = ar0(cache["free"][0])
            predictions["historical_mean"] = np.full(
                len(rows), 1e4 * np.mean([r["spread"] for r in calibration])
            )
            for i, r in enumerate(rows):
                forecasts.append(
                    dict(
                        pu_id=pid,
                        date=r["start"],
                        actual_bp=actual[i],
                        **{k: v[i] for k, v in predictions.items()},
                    )
                )
            losses.append(
                dict(
                    pu_id=pid,
                    **{k: np.abs(v - actual).mean() for k, v in predictions.items()},
                )
            )
        history.extend(rows)
    if not losses:
        raise ValueError("Insufficient training periods")
    index = rng.integers(len(losses), size=(cfg["bootstrap"], len(losses)))
    scores = []
    for name in list(losses[0])[1:]:
        delta = np.array([r[name] - r["w0_Finf"] for r in losses])
        low, high = np.quantile(delta[index].mean(1), [0.025, 0.975])
        scores.append(
            dict(
                model=name,
                mae_bp=np.mean([r[name] for r in losses]),
                vs_free_bp=delta.mean(),
                lower=low,
                upper=high,
            )
        )
    return scores, losses, forecasts, profiles, test
