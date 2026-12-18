"""Refit normalized pressure, separately controlling the units of the pricing equation."""

import csv
from dataclasses import replace
from datetime import datetime, time
from pathlib import Path
import numpy as np
from echo import (
    DataStore,
    PressureModel,
    SegmentModel,
    Regime,
    SurveyHybrid,
    Pricer,
    split_periods,
)
from echo.data import MSK
from echo.short_rate import prepare, paths
from echo.pressure_check import signal
from run_paths import setup
from check_policy import read
from echo.policy_check import survey

out = Path("outputs/scale_check")


def write(name, rows):
    out.mkdir(exist_ok=True, parents=True)
    with (out / (name + ".csv")).open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)


class Converted:
    def __init__(self, fit, rows):
        self.fit = fit
        self.scale = np.array(
            [r["remaining"] / (r["remaining"] + r["completed_days"]) for r in rows]
        )[np.triu_indices(len(rows))[1], None]

    def predict(self, z, low, high, A):
        return self.fit.predict(z / self.scale, low, high, A)


def main():
    s = DataStore()
    cfg = s.config["paths"]
    block = s.config["short_rate"]
    pu, _ = prepare(s)
    train, _ = split_periods(pu, s.config["holdout"])
    state, grid, engines, contract, meta = setup(s)
    for r in grid:
        period = pu[r["pu_id"]]
        r.update(pu_start=period[0]["start"], pu_end=period[-1]["end"])
    base = engines["neutral"]
    meeting = base.decisions[0].release
    cutoff = meta["cutoff"]
    banks = read("panel_expanded_2021_2026_round22/selected.csv")
    import pyarrow.compute as pc

    prior = s.asof(cutoff).load("policy")
    from echo import MarketCalendar

    cal = MarketCalendar(s)
    history = []
    for e in prior.sort_by("meeting_date").to_pylist():
        if not e["scheduled"]:
            continue
        d = e["meeting_date"]
        t, _ = cal.decision(d)
        known = prior.filter(pc.less_equal(prior["available_ts"], t)).to_pylist()
        if sum(r["scheduled"] for r in known[1:]) < block["min_decisions"]:
            continue
        history.append(
            dict(
                meeting=d,
                cutoff=t,
                hold=known[-1]["announced_rate"],
                available_ts=e["available_ts"],
                actual=e["announced_rate"],
                **survey(d, t, banks, []),
            )
        )
    hybrid = SurveyHybrid.fit(
        dict(
            meeting=meeting,
            cutoff=cutoff,
            hold=state.k_active,
            **survey(meeting, cutoff, banks, []),
        ),
        history,
    )
    if not hybrid:
        raise ValueError("Missing uncertainty history")
    rng = np.random.default_rng(block["seed"])
    losses = []
    raw = []
    scaled = []
    variants = {}
    for i, pid in enumerate(train):
        data = pu[pid]
        rows = [dict(r, z=signal(r, "scaled")) for r in data]
        if i >= block["min_periods"]:
            t = datetime.combine(rows[0]["start"], time(s.config["decision_hour"]), MSK)
            pressure = PressureModel().fit(scaled)
            tape = rng.standard_normal((len(rows), block["draws"]))
            actual, forecast = paths(rows, pressure, tape)
            loss = dict(pu_id=pid)
            for mode, hist in [("scaled", scaled), ("comparable", raw)]:
                sample = [r for r in hist if r["update"] and r["update"] <= t]
                for label, f in [("free", np.inf), ("limited", cfg["forward_limit"])]:
                    name = mode + "_" + label
                    fit = SegmentModel().fit(sample, Regime(forward=f), (0.001, 100))
                    price = Converted(fit, rows) if mode == "comparable" else fit
                    loss[name] = np.mean(abs(actual - forecast(price)))
                    if pid == state.pu_id:
                        variants[name] = replace(
                            base,
                            pressure=pressure,
                            pressure_mode=mode,
                            segment=fit,
                            hybrid=hybrid,
                        )
            losses.append(loss)
        raw.extend(data)
        scaled.extend(rows)
    write("losses", losses)
    scores = []
    idx = rng.integers(len(losses), size=(5000, len(losses)))
    for name in variants:
        ref = name.split("_")[0] + "_free"
        diff = np.array([r[name] - r[ref] for r in losses])
        lo, hi = np.quantile(diff[idx].mean(1), [0.025, 0.975])
        scores.append(
            dict(
                model=name,
                mae=np.mean([r[name] for r in losses]),
                vs_free=diff.mean(),
                lo=lo,
                hi=hi,
            )
        )
    write("scores", scores)
    variants["raw"] = replace(base, hybrid=hybrid)
    cases = {}
    for name, e in variants.items():
        cases[name] = e
        cases[name + "_shift"] = replace(e, lambda_k=cfg["lambda_k_scenario"])
    report = Pricer().control(
        cases,
        state,
        grid,
        [grid[-1]["end"]],
        contracts={"ois": contract},
        seed=cfg["seed"],
        initial=65536,
    )
    write(
        "pricing",
        [
            dict(
                model=k,
                rho=e.pressure.rho,
                sigma=e.segment.sigma,
                hybrid_mean=hybrid.mean,
                sd=hybrid.sd,
                **report.curves[k][0],
                swap=report.swaps[k]["ois"]["par"],
                swap_se=report.swaps[k]["ois"]["se_bp"],
                converged=report.converged,
            )
            for k, e in cases.items()
        ],
    )


if __name__ == "__main__":
    main()
