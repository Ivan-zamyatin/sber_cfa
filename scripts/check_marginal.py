"""Read-only development checks. From project root run
PYTHONPATH=src python3 scripts/check_marginal.py
"""
from collections import Counter
import csv
from datetime import date
from pathlib import Path

import numpy as np

from echo import DataStore, split_periods
from echo.marginal import balance_loadings, reserve_paths, roll_rate


def read(name):
    with (Path("data/metadata") / name).open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def data_check():
    store = DataStore()
    pu = {r["start_date"]: r["end_exclusive"]
          for r in store.load("reserve_periods").to_pylist() if r["status"] == "closed"}
    train, _ = split_periods(pu, store.config["holdout"])
    first, stop = date(2021, 1, 13), pu[train[-1]]
    assert (first in train and stop == date(2025, 5, 7))
    fix = {r["trade_date"]: r for r in store.load("overnight", start=first, end=stop)
           .to_pylist() if r["ruonia"] is not None}
    flow = {r["value_date"]: r for r in store.load("liquidity_factors", start=first,
            end=stop).to_pylist()}
    counts = Counter(len({r["key_rate"] for t, r in fix.items() if start <= t < pu[start]})
                     for start in train if start >= first)
    print("PU by number of distinct key levels", counts)
    print("Fixings, flows, extra flow dates", len(fix), len(flow), sorted(flow.keys()-fix.keys()))
    miacr = read("alm_miacr_rub.csv")
    assert len(miacr) == len(set(r["date"] for r in miacr))
    print("MIACR available", {k: sum(bool(r[k]) for r in miacr) for k in miacr[0]})
    matched = [(fix[d]["miacr"], float(r["day1_pct"])/100) for r in miacr
               if (d := date.fromisoformat(r["date"])) in fix and r["day1_pct"]
               and fix[d]["miacr"] is not None]
    print("MIACR O/N matched, differences > 0.01 bp", len(matched),
          sum(abs(a-b) > 1e-6 for a, b in matched))

    weeks = read("alm_pffl.csv")
    print("Windows, types, empty limits", len(weeks), Counter(r["auction_type"] for r in weeks),
          [r["auction_date"] for r in weeks if not r["limit_bn"]])
    print("Same-day starts", sum(r["auction_date"] == r["start"] for r in weeks))
    covered = []
    weekly = []
    diagnostic = []
    for r in weeks:
        a, b = map(date.fromisoformat, (r["start"], r["end_inclusive"]))
        assert date.fromisoformat(r["auction_date"]) <= a <= b < stop
        days = sorted(d for d in flow if a <= d <= b)
        assert days
        covered.extend(days)
        # CBR weekly figures are means of cumulative changes over working dates.
        x = np.array([[flow[d]["cash_flow_rub"], flow[d]["government_and_other_flow_rub"]]
                      for d in days]) / 1e9
        forecast = np.array([float(r["cash_bn"]), float(r["gov_other_bn"])])
        actual = x.cumsum(axis=0).mean(axis=0)
        weekly.append([*actual, *forecast])
        # Same week ex-post association only. Final flows may follow the last trade.
        if a not in fix or b not in fix or a == b:
            continue
        group = max(t for t in train if t <= a)
        if b >= pu[group] or len({fix[d]["key_rate"] for d in days if d in fix}) != 1:
            continue
        drain = (forecast - actual).sum() / 100
        change = (fix[b]["ruonia"] - fix[a]["ruonia"]) * 1e4
        diagnostic.append((group, drain, change))
    print("Flow dates omitted, repeated", sorted(flow.keys()-set(covered)),
          len(covered)-len(set(covered)))
    groups, shock, change = zip(*diagnostic)
    g = np.array(groups)
    design = np.column_stack((np.ones(len(g)), shock))
    # Bootstrap whole reserve periods, preserving all weeks of each sampled period.
    unique = np.unique(g)
    rng = np.random.default_rng(42)
    members = [np.flatnonzero(g == key) for key in unique]
    def slope(idx):
        return np.linalg.lstsq(design[idx], np.asarray(change)[idx], rcond=None)[0][1]
    betas = [slope(np.concatenate([members[i] for i in draw]))
             for draw in rng.integers(len(unique), size=(2000, len(unique)))]
    print("Ex-post weeks, PU, bp/100bn drain, PU bootstrap interval",
          len(g), len(unique), round(slope(slice(None)), 3),
          np.round(np.quantile(betas, [.025, .975]), 3))
    print("Forecast diagnostics in RUB bn: actual SD, error SD, bias, forecast MAE, zero MAE")
    cash, gov, fc, fg = np.array(weekly).T
    for label, y, f in (("cash", cash, fc), ("government", gov, fg),
                        ("total", cash + gov, fc + fg)):
        print(label, np.round([y.std(ddof=1), (y-f).std(ddof=1), (y-f).mean(),
                               abs(y-f).mean(), abs(y).mean()], 2))


def example():
    # Synthetic 7 calendar days, same key and one PU. Units are RUB bn.
    d = np.array([1, 1, 3, 1, 1])
    shocks = np.random.default_rng(42).standard_normal((100_000, len(d)))
    L = balance_loadings(d, .5, 60.)
    for gap in (0, 150):
        sim = reserve_paths(3000 * d.sum() + gap, d, 3000, L, shocks, .15, .14, .16)
        excess = 1e4 * (roll_rate(sim["rate"], d / 365) -
                        roll_rate(np.full(len(d), .15), d / 365))
        print("Gap, p0, initial spread bp, mean roll spread bp, quantiles bp",
              gap, round(sim["p"][0, 0], 5), round(sim["spread"][0, 0]*1e4, 2),
              round(excess.mean(), 2), np.round(np.quantile(excess, [.05, .5, .95]), 2))


if __name__ == "__main__":
    data_check()
    example()
