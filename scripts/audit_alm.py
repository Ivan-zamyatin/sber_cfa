"""Read-only checks of the ECHO development sample. Run from the project root
with PYTHONPATH=src python3 scripts/audit_alm.py. Uses stored parameter estimates.
"""
import csv
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

import numpy as np

from echo import DataStore, Pricer, Regime
from echo.joint import NAMES, Physical, engine_for
from echo.risk import paired
from run_joint import compound, prepare_joint


def rows(name):
    with Path("outputs", name + ".csv").open(encoding="utf-8-sig") as source:
        return list(csv.DictReader(source))


def coverage(store):
    print("Rows", sum(store.validate()["rows"].to_pylist()))
    snap = store.asof(datetime.fromisoformat("2024-12-13T13:00:00+03:00"))
    for name in ("liquidity", "liquidity_factors", "gov_zero", "swaps", "products"):
        print(name, len(snap.load(name)))
    print("Fixings", len(snap.ruonia()), "schedules",
          len(snap.schedule("policy")), len(snap.schedule("reserve_periods")))
    ledger = rows("short_rate/ledger")
    strict = [r for r in ledger if r["strict_gap"]]
    print("Ledger, strict, strict after opening, drains", len(ledger), len(strict),
          sum(r["first"] == "False" for r in strict),
          sum(r["uses_drain"] == "True" for r in ledger))
    swaps = store.load("swaps")
    print("Swaps", len(swaps), {k: len(swaps) - swaps[k].null_count
          for k in ("quote_ts", "bid", "ask", "collateral")})
    dates = defaultdict(set)
    for r in swaps.select(["family", "value_date", "tenor", "value"]).to_pylist():
        if r["family"] == "RUB-OIS-RUOQTE" and r["value"] is not None:
            dates[r["value_date"]].add(r["tenor"])
    tenors = {"1W", "1M", "3M", "6M", "1Y"}
    print("OIS dates, five tenors on same date", len(dates),
          sum(tenors <= ts for ts in dates.values()))


def weekly_example(store):
    # CBR forecast values in RUB bn, https://www.cbr.ru/statistics/pffl/?DT=10.12.2024
    flows = store.load("liquidity_factors", start=date(2024, 12, 11),
                       end=date(2024, 12, 18)).sort_by("value_date")
    assert [d.day for d in flows["value_date"].to_pylist()] == [11, 12, 13, 16, 17]
    for col, forecast in (("cash_flow_rub", -129), ("government_and_other_flow_rub", 1041)):
        values = flows[col].to_numpy() / 1e9
        realised = values.cumsum().mean()
        print(col, "sum, average cumulative, forecast, difference (bn RUB)",
              np.round([values.sum(), realised, forecast, realised - forecast], 2))


def replay(store):
    training, quotes, days = prepare_joint(store)
    cfg = store.config["joint"]
    fits = {(r["cutoff"], r["model"]): np.array([float(r[k]) for k in NAMES])
            for r in rows("joint/fits")}
    results = {(r["date"], r["model"]): r for r in rows("joint/validation")}
    print("Training days, quotes, evaluation dates", len(training.days),
          len(training.quotes), len(quotes))
    print("Key rates", sorted({r["key"] for d, r in days.items()
                               if quotes[0].state.as_of <= d < quotes[-1].grid[-1]["end"]}))
    for model in ("physical", "joint"):
        x = fits[str(training.cutoff), model]
        sample = Physical(training, Regime())
        resid = sample.U - sample.means(x)[0][2]
        print(model, "training lag-one residual correlation",
              np.corrcoef(resid[1:], resid[:-1])[0, 1])
        stats = []
        resets = []
        errors = []
        for i, obs in enumerate(quotes):
            saved = results[str(obs.state.as_of), model]
            engine = engine_for(fits[saved["cutoff"], model], Regime(), obs)
            tape = paired(obs.grid, cfg["check_paths"] // 2, [cfg["seed"], 6, i])
            p, q = [engine.simulate(obs.state, obs.grid, tape, measure)
                    for measure in ("P", "Q")]
            coupon = obs.contract.floating[0]
            alpha = obs.contract.fixed[0].alpha
            actual = compound(coupon, alpha, lambda d: days[d]["ruonia"])
            samples = compound(coupon, alpha, lambda d: p.rate[:, p.position(d)])
            par = Pricer().swap(q, obs.contract)["par"]
            tp = Pricer().decompose(p, q, [coupon.pay])[0]["term_premium"]
            for key, value in (("pred", samples.mean()), ("actual", actual),
                               ("quote", par), ("term_premium", tp)):
                errors.append(abs(value - float(saved[key])))
            lo, hi = np.quantile(samples, [0.05, 0.95])
            meeting = any(coupon.start <= e.effective < coupon.end for e in obs.events)
            stats.append([meeting, lo <= actual <= hi, (hi - lo) * 1e4,
                          abs(samples.mean() - actual) * 1e4, abs(par - obs.market) * 1e4,
                          abs(par - samples.mean() - tp) * 1e4])
            for j, g in enumerate(obs.grid):
                if j and g["start"] == g["pu_start"]:
                    resets.append(p.z[:, j].std())
            if i == 0:
                print(model, "First coupon", coupon.start, coupon.end, coupon.pay,
                      "market, P, par, zero TP (bp)",
                      np.round(np.array([obs.market, samples.mean(), par, tp]) * 1e4, 3))
                print("SD of origin rate, fitted residual (bp)",
                      p.rate[:, 0].std() * 1e4, engine.segment.residual_sd * 1e4)
        assert max(errors) < 1e-10, max(errors)
        print(model, "max replay error", max(errors), "reset SD", np.mean(resets))
        a = np.array(stats)
        for label, b in (("all", a), ("decision", a[a[:, 0] == 1]),
                         ("no decision", a[a[:, 0] == 0])):
            if len(b):
                print(label, "covered/n", int(b[:, 1].sum()), len(b),
                      "mean width, realised MAE, quote MAE, mean and max |par gap - zero TP| (bp)",
                      np.round([*b[:, 2:].mean(axis=0), b[:, -1].max()], 3))


if __name__ == "__main__":
    data = DataStore()
    coverage(data)
    weekly_example(data)
    replay(data)
