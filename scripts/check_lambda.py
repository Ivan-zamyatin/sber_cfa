from datetime import datetime, time
from pathlib import Path
from bisect import bisect_right
from dataclasses import replace
import csv
from echo import (
    DataStore,
    MarketCalendar,
    State,
    Decision,
    PolicyModel,
    PressureModel,
    SegmentModel,
    PathEngine,
    SurveyHybrid,
    ShockTape,
    Swap,
    template_legs,
    Sessions,
    split_periods,
    Regime,
)
from echo.data import MSK
from echo.short_rate import prepare
from echo.pressure_check import signal
from echo.risk import paired, implied, quote, long_price
from echo.policy_check import survey
from check_policy import read


def write(name, rows):
    root = Path("outputs/risk_check")
    root.mkdir(exist_ok=True, parents=True)
    with (root / (name + ".csv")).open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0])
        w.writeheader()
        w.writerows(rows)


def main(review=None):
    s = DataStore()
    cal = MarketCalendar(s)
    pu, _ = prepare(s)
    train, test = split_periods(pu, s.config["holdout"])
    stop = pu[test[0]][0]["start"]
    archive = {r["start"]: r for p in train for r in pu[p]}
    sessions = Sessions([*archive, stop])
    bank = cal.dates("bank")
    banks = read("panel_expanded_2021_2026_round22/selected.csv")
    events = sorted(
        [e for e in s.load("policy", end=stop).to_pylist() if e["scheduled"]],
        key=lambda e: e["meeting_date"],
    )
    market = {
        (r["value_date"], r["provider_id"]): r
        for r in s.load(
            "swaps",
            end=stop,
            columns=[
                "value_date",
                "provider_id",
                "value",
                "unchanged_run",
                "meeting_date_flag",
            ],
        ).to_pylist()
    }
    rows = []
    history = []
    coverage = []
    long = []
    seed = s.config["paths"]["seed"]
    for e in events:
        meeting = e["meeting_date"]
        cutoff, _ = cal.decision(meeting)
        d = cutoff.date()
        known = s.asof(cutoff).load("policy").sort_by("meeting_date").to_pylist()
        policy = PolicyModel().fit(known)
        if policy.n < 20:
            continue
        obs = dict(
            meeting=meeting,
            cutoff=cutoff,
            hold=known[-1]["announced_rate"],
            available_ts=e["available_ts"],
            actual=e["announced_rate"],
            **survey(meeting, cutoff, banks, []),
        )
        hybrid = SurveyHybrid.fit(obs, history)
        history.append(obs)
        target = market.get((d, "93208"))
        audit = dict(
            date=d,
            meeting=meeting,
            status="eligible",
            one_year="not_tested",
            two_year="not_tested",
        )
        coverage.append(audit)
        if not hybrid or not target or d not in archive or target["meeting_date_flag"]:
            audit["status"] = (
                "warmup" if not hybrid else "missing_1m" if not target else "calendar"
            )
            continue
        r = archive[d]
        pid = r["pu_id"]
        t = datetime.combine(pu[pid][0]["start"], time(s.config["decision_hour"]), MSK)
        hist = [dict(x, z=signal(x, "scaled")) for p in train if p < pid for x in pu[p]]
        sample = [x for x in hist if x["update"] and x["update"] <= t]
        pressure = PressureModel().fit(hist)
        seg = SegmentModel().fit(sample, Regime(), (0.001, 100))
        state = State(
            d, r["key"], r["key"], None, r["z"], pid, (r["low"], r["high"]), "observed"
        )
        primary = None
        for code, label in [
            ("93208", "status"),
            ("93232", "one_year"),
            ("93220", "two_year"),
        ]:
            spec = s.config["instruments"][code]
            try:
                fixed, floating = template_legs(spec, d, sessions)
            except ValueError as ex:
                if str(ex) != "Calendar coverage":
                    raise
                audit[label] = "outside_training_calendar"
                continue
            if (d, code) not in market:
                audit[label] = "missing"
                continue
            contract = Swap(fixed, floating, spec["model_floating_method"])
            end = max(c.pay for c in fixed + floating)
            grid = cal.intervals(d, end, sessions.days)
            for g in grid:
                period = pu[g["pu_id"]]
                g.update(pu_start=period[0]["start"], pu_end=period[-1]["end"])
            grid[-1]["pu_last_start"] = period[-1]["start"]
            decisions = tuple(
                Decision(m, bank[bisect_right(bank, m)], True)
                for m in (v["meeting_date"] for v in events)
                if d < m <= period[-1]["start"]
            )
            base = PathEngine(
                policy, pressure, seg, decisions, hybrid=hybrid, pressure_mode="scaled"
            )
            if review is not None:
                review(base, state, grid, contract, target, market, pu, train, t, seed)
                break
            if code != "93208":
                if primary is None:
                    continue
                for lk in (0.0, primary):
                    price = long_price(base, state, grid, contract, lk, seed + 1)
                    value = market[d, code]["value"]
                    long.append(
                        dict(
                            date=d,
                            code=code,
                            target=value,
                            lambda_k=lk,
                            **price,
                            error_bp=(price["par"] - value) * 1e4,
                        )
                    )
                audit[label] = "diagnostic"
                continue
            tape = paired(grid, 2048, seed)
            for variant, engine in [
                ("hybrid", base),
                ("ar", replace(base, hybrid=None)),
                ("limited", replace(base, regime=replace(seg.regime, forward=0.005))),
                ("z_minus", replace(base, lambda_z=-0.05)),
                ("z_plus", replace(base, lambda_z=0.05)),
            ]:

                def price(lk):
                    return quote(engine, state, grid, tape, contract, lk)["par"]

                fit = implied(price, target["value"])
                if variant == "hybrid":
                    primary = fit["lambda_k"]
                    audit[label] = fit["status"]
                check = {}
                if primary is not None and variant == "hybrid":
                    for n in (32768, 65536):
                        check = quote(
                            engine,
                            state,
                            grid,
                            ShockTape.normal(grid, n, seed + 1),
                            contract,
                            primary,
                        )
                        if check["se_bp"] < 0.5:
                            break
                rois = market.get((d, "3971"), {}).get("value")
                rows.append(
                    dict(
                        date=d,
                        meeting=meeting,
                        variant=variant,
                        source=hybrid.source,
                        forecast=hybrid.mean,
                        sd=hybrid.sd,
                        market=target["value"],
                        run=target["unchanged_run"],
                        rois=rois,
                        **fit,
                        check=check.get("par"),
                        se_bp=check.get("se_bp"),
                        n=check.get("n_paths"),
                        gap_bp=(check["par"] - target["value"]) * 1e4
                        if check
                        else None,
                    )
                )
    if review is not None:
        return
    write("history", rows)
    write("coverage", coverage)
    write("transfer", long)


if __name__ == "__main__":
    main()
