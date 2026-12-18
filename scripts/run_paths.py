"""Block IV retrospective control. Only calendar dates enter from the future."""

from bisect import bisect_right
from dataclasses import asdict, replace
from datetime import date, datetime, time
from pathlib import Path
import csv
import json
import numpy as np
from echo import (
    DataStore,
    MarketCalendar,
    State,
    Decision,
    PolicyModel,
    PressureModel,
    SegmentModel,
    Regime,
    PathEngine,
    ShockTape,
    Swap,
    template_legs,
    Sessions,
    Pricer,
    TailError,
)
from echo.data import MSK
from echo.short_rate import prepare


def setup(store):
    cfg = store.config["paths"]
    start, end = map(date.fromisoformat, (cfg["as_of"], cfg["end"]))
    cutoff = datetime.combine(start, time(store.config["decision_hour"]), MSK)
    pu, _ = prepare(store)
    periods = sorted(pu)
    block = store.config["short_rate"]
    calendar = MarketCalendar(store)
    grid = calendar.intervals(start, end)
    first = grid[0]["pu_id"]
    origin = next(r for r in pu[first] if r["start"] == start)
    train = [r for pid in periods if pid < first for r in pu[pid]]
    if pu[grid[-1]["pu_id"]][-1]["end"] != end:
        raise ValueError("Extend grid to the end of the last PU")
    # Match the monthly refit at the beginning of the current reserve period.
    refit = datetime.combine(pu[first][0]["start"], cutoff.time(), MSK)
    sample = [r for r in train if r["update"] is not None and r["update"] <= refit]
    pressure = PressureModel().fit(train)
    segment = SegmentModel().fit(
        sample, Regime(*block["weights"][0]), block["sigma_bounds"]
    )
    known = store.asof(cutoff).load("policy").to_pylist()
    policy = PolicyModel(block["min_decisions"]).fit(known)
    pending = [r for r in known if r["effective_date"] and r["effective_date"] > start]
    state = State(
        start,
        origin["key"],
        pending[-1]["announced_rate"] if pending else origin["key"],
        pending[-1]["effective_date"] if pending else None,
        origin["z"],
        first,
        (origin["low"], origin["high"]),
        "observed_RUONIA_grid_rc1",
    )
    days = calendar.dates("bank")
    events = []
    for r in store.load(
        "policy", columns=["event_id", "meeting_date", "scheduled"]
    ).to_pylist():
        d = r["meeting_date"]
        if (
            start <= d < end
            and r["scheduled"]
            and not any(k["event_id"] == r["event_id"] for k in known)
        ):
            events.append(Decision(d, days[bisect_right(days, d)], after_fixing=True))
    base = PathEngine(policy, pressure, segment, tuple(events))
    stress = replace(base, lambda_k=cfg["lambda_k_scenario"], lambda_z=cfg["lambda_z"])
    limited = replace(
        stress, regime=replace(segment.regime, forward=cfg["forward_limit"])
    )
    recalibrated = SegmentModel().fit(sample, limited.regime, block["sigma_bounds"])
    engines = {
        "neutral": base,
        "shift": stress,
        "limited": limited,
        "limited_refit": replace(limited, segment=recalibrated),
    }
    spec = store.config["instruments"][cfg["template"]]
    calendar = Sessions([r["start"] for r in grid] + [end])
    fixed, floating = template_legs(spec, start, calendar)
    contract = Swap(fixed, floating, spec["model_floating_method"])
    metadata = dict(
        state=asdict(state),
        cutoff=cutoff,
        refit=refit,
        pressure_n=pressure.n,
        policy_n=policy.n,
        decisions=[asdict(e) for e in events],
        calibration_n=len(sample),
        policy_rho=policy.rho,
        policy_c=policy.intercept,
        policy_var=policy.variance,
        pressure_rho=pressure.rho,
        pressure_sd=pressure.sigma,
        pressure_beta=pressure.beta.tolist(),
        segment_sigma=segment.sigma,
        segment_boundary=bool(segment.boundary),
        alpha=segment.alpha,
        beta_A=segment.beta_A,
        limited_refit=dict(
            sigma=recalibrated.sigma,
            alpha=recalibrated.alpha,
            beta_A=recalibrated.beta_A,
            boundary=bool(recalibrated.boundary),
        ),
        initial_regime=dict(
            pi=segment.regime.pi, omega=segment.regime.omega, w=segment.regime.w
        ),
        template_start=fixed[0].start,
        template_end=fixed[-1].end,
        template_pay=fixed[-1].pay,
        n_intervals=len(grid),
        mode="retrospective_opening_proxy",
        config=cfg,
    )
    return state, grid, engines, contract, metadata


def main():
    store = DataStore()
    cfg = store.config["paths"]
    state, grid, engines, contract, meta = setup(store)
    out = Path("outputs/paths")
    out.mkdir(parents=True, exist_ok=True)

    def write(name, rows):
        with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=rows[0].keys())
            w.writeheader()
            w.writerows(rows)

    def status(obj):
        (out / "run.json").write_text(
            json.dumps(obj, default=str, indent=2, allow_nan=False) + "\n"
        )

    status(dict(meta, status="running"))
    pricer = Pricer()
    try:
        result = pricer.control(
            engines,
            state,
            grid,
            [date.fromisoformat(d) for d in cfg["maturities"]],
            contracts={cfg["template"]: contract},
            **{k: cfg[k] for k in ("seed", "initial", "max_paths", "tolerance_bp")},
        )
    except TailError as error:
        status(dict(meta, status="rejected_tail", tail=error.frequencies))
        raise
    write("convergence", result.convergence)
    write(
        "curves",
        [
            dict(scenario=name, **row)
            for name, rows in result.curves.items()
            for row in rows
        ],
    )
    write(
        "swaps",
        [
            dict(scenario=name, template=k, **row)
            for name, rows in result.swaps.items()
            for k, row in rows.items()
        ],
    )
    diffs = []
    for name in ("limited", "limited_refit"):
        for a, b in zip(result.curves["shift"], result.curves[name], strict=True):
            diff = {
                k + "_bp": (b[k] - a[k]) * 1e4
                for k in ("OIS", "P_mean", "term_premium")
            }
            if abs(diff["OIS_bp"] - diff["P_mean_bp"] - diff["term_premium_bp"]) > 1e-6:
                raise ArithmeticError("Limit decomposition failed")
            diffs.append(dict(scenario=name, maturity=a["maturity"], **diff))
    write("limit_effect", diffs)
    # Summaries from exactly the same innovations as the pricing run.
    tape = ShockTape.normal(grid, result.n_paths, cfg["seed"])
    engine = engines["limited"]
    daily = []
    for measure in ("P", "Q"):
        paths = engine.simulate(state, grid, tape, measure)
        for i, row in enumerate(grid):
            k = paths.k[:, i]
            z = paths.z[:, i]
            lo, hi = np.asarray(state.corridor) - state.k_active
            seg = engine.segment.evaluate(
                z, k + lo, k + hi, engine.regime, engine.segment.sigma
            )
            metrics = dict(
                k=k,
                z=z,
                A=paths.A[:, i],
                rate=paths.rate[:, i],
                spread=paths.rate[:, i] - k,
                **{
                    f: seg[f] for f in ("m_L", "m_S", "x", "p_L", "p_S", "shadow_limit")
                },
            )
            for metric, v in metrics.items():
                lo5, med, hi95 = np.quantile(v, [0.05, 0.5, 0.95])
                daily.append(
                    dict(
                        measure=measure,
                        scenario="limited",
                        date=row["start"],
                        pu_id=row["pu_id"],
                        metric=metric,
                        mean=v.mean(),
                        p05=lo5,
                        median=med,
                        p95=hi95,
                    )
                )
        del paths
    write("daily", daily)
    meta.update(
        status="converged" if result.converged else "path_cap",
        n_paths=result.n_paths,
        data_version=store.version,
        seed=cfg["seed"],
    )
    status(meta)
    print(meta["status"], result.n_paths, result.convergence[-len(engines) :])


if __name__ == "__main__":
    main()
