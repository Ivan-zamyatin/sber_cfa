"""Pre-holdout expanding-window comparison at the decision cutoffs."""

from pathlib import Path
from dataclasses import replace
from copy import copy

import csv
import numpy as np
from echo import DataStore, MarketCalendar, ShockTape, Pricer, split_periods
from echo.policy_check import forecasts, survey, SurveyHybrid
from run_paths import setup

root = Path("data/raw/forecasts")


def read(name):
    with (root / name).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def write(name, rows):
    out = Path("outputs/policy_check")
    out.mkdir(exist_ok=True)
    with (out / (name + ".csv")).open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)


def main():
    s = DataStore()
    cal = MarketCalendar(s)
    banks = read("panel_expanded_2021_2026_round22/selected.csv")
    polls = read("polls_expansion_round3_2026_12_11/polls_all.csv")
    _, test = split_periods(
        [
            p["start_date"]
            for p in s.load("reserve_periods").to_pylist()
            if p["status"] == "closed"
        ],
        s.config["holdout"],
    )
    rows = []
    for e in s.load("policy").to_pylist():
        d = e["meeting_date"]
        if not e["scheduled"] or d >= test[0]:
            continue
        cutoff, gap = cal.decision(d)
        fit = forecasts(
            s.asof(cutoff).load("policy").to_pylist(),
            s.config["short_rate"]["min_decisions"],
        )
        if fit is None:
            continue
        rows.append(
            dict(
                meeting=d,
                cutoff=cutoff,
                days=gap,
                actual=e["announced_rate"],
                available_ts=e["available_ts"],
                **fit,
                **survey(d, cutoff, banks, polls),
            )
        )
    for r in rows:
        for n in (2, 3):
            r[f"hybrid{n}"] = r["panel"] if r["n_banks"] >= n else r["hold"]
    intervals = []
    for r in rows:
        h = SurveyHybrid.fit(r, rows)
        if h is None:
            continue
        lo, hi = h.interval()
        intervals.append(
            dict(
                meeting=h.meeting,
                forecast=h.mean,
                source=h.source,
                n=h.n_errors,
                scale=h.scale_source,
                sd_bp=h.sd * 1e4,
                low=lo,
                high=hi,
                actual=r["actual"],
                covered=lo <= r["actual"] <= hi,
            )
        )
    write("intervals", intervals)
    write("meetings", rows)
    summary = []
    for key in ("all", "panel", "three_banks", "poll"):
        sample = [
            r
            for r in rows
            if key == "all"
            or (r["n_banks"] >= 3 if key == "three_banks" else r[key] is not None)
        ]
        for model in ["hold", "ar", "lag_step"] + (
            ["hybrid2", "hybrid3"]
            if key == "all"
            else ["panel" if key == "three_banks" else key]
        ):
            if not sample:
                continue
            errors = np.array([r[model] - r["actual"] for r in sample]) * 1e4
            summary.append(
                dict(
                    sample=key,
                    n=len(sample),
                    model=model,
                    mae_bp=np.abs(errors).mean(),
                    rmse_bp=np.sqrt(np.mean(errors**2)),
                    bias_bp=errors.mean(),
                )
            )
    write("scores", summary)
    state, grid, engines, contract, meta = setup(s)
    cfg = meta["config"]
    row = next(r for r in rows if r["cutoff"].date() == state.as_of)
    base = engines["neutral"]
    assert (
        row["meeting"] == base.decisions[0].release
        and contract.fixed[-1].pay < base.decisions[1].release
    )
    (target,) = [
        r["value"]
        for r in s.load(
            "swaps", columns=["provider_id", "value_date", "value"]
        ).to_pylist()
        if r["provider_id"] == cfg["template"] and r["value_date"] == state.as_of
    ]
    # The first meeting is the only one affecting this contract. Keep its shock SD fixed.
    tape = ShockTape.normal(grid, 32768, cfg["seed"])
    cases = []
    for model in ("ar", "hold", "lag_step", "poll"):
        policy = copy(base.policy)
        policy.intercept = row[model] - policy.rho * state.k_active
        engine = replace(base, policy=policy, decisions=base.decisions[:1])
        price = Pricer().swap(engine.simulate(state, grid, tape, "Q"), contract)
        cases.append(
            dict(
                model=model,
                forecast=row[model],
                actual=row["actual"],
                daily_quote=target,
                **price,
                residual_bp=(target - price["par"]) * 1e4,
            )
        )
    hybrid = SurveyHybrid.fit(row, rows)
    if hybrid is None:
        raise ValueError("Insufficient hybrid history")
    scenarios = {
        name: replace(engines[name], hybrid=hybrid) for name in ("neutral", "shift")
    }
    report = Pricer().control(
        scenarios,
        state,
        grid,
        [grid[-1]["end"]],
        contracts={"ois": contract},
        seed=cfg["seed"],
    )
    write(
        "hybrid_paths",
        [
            dict(
                scenario=name,
                **report.curves[name][0],
                swap=report.swaps[name]["ois"]["par"],
                swap_se_bp=report.swaps[name]["ois"]["se_bp"],
                converged=report.converged,
            )
            for name in scenarios
        ],
    )
    write("ois", cases)


if __name__ == "__main__":
    main()
