"""Reproduce Block III reports from the frozen archive."""

from collections import defaultdict
import csv
from curve_chart import render
from pathlib import Path
from datetime import date, timedelta
import numpy as np
from echo import (
    DataStore,
    ZeroCurve,
    CurveBuilder,
    Sessions,
    Quote,
    Schedule,
    pathwise_par,
    template_legs,
)
from echo.instruments import year_fraction

OUT = Path("outputs/curves")


def write(name, rows):
    with (OUT / f"{name}.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def government(store):
    dates = defaultdict(list)
    for r in store.load(
        "gov_zero",
        columns=[
            "date",
            "tenor_years",
            "yield",
            "yield_cc",
            "compounding",
            "discount_factor",
        ],
    ).to_pylist():
        dates[r["date"]].append(r)
    audit = []
    nodes = []
    for d, rows in sorted(dates.items()):
        if any(r["compounding"] is None for r in rows):
            audit.append(
                dict(
                    date=d,
                    n=len(rows),
                    max_discount_error=None,
                    max_zero_error=None,
                    reason="unknown_compounding",
                )
            )
            continue
        c = ZeroCurve.from_zeros(d, rows)
        e = max(abs(c.discount(r["tenor_years"]) - r["discount_factor"]) for r in rows)
        y = max(abs(c.zero(r["tenor_years"]) - r["yield_cc"]) for r in rows)
        if max(e, y) > 1e-10:
            raise ValueError(d)
        audit.append(
            dict(
                date=d, n=len(rows), max_discount_error=e, max_zero_error=y, reason=None
            )
        )
        if d == max(dates):
            for a, b in zip(c.times, c.times[1:]):
                nodes.append(
                    dict(
                        date=d,
                        start_year=a,
                        end_year=b,
                        discount=c.discount(b),
                        zero_cc=c.zero(b),
                        forward_simple=c.forward(a, b, b - a),
                        forward_cc=(c.log_df(a) - c.log_df(b)) / (b - a),
                    )
                )
    write("gov_audit", audit)
    write("gov_nodes", nodes)
    (OUT / "gov_curve.svg").write_text(render(OUT / "gov_nodes.csv"), encoding="utf-8")
    print(
        "Gov",
        len(dates),
        sum(r["n"] for r in audit),
        max(r["max_discount_error"] for r in audit if not r["reason"]),
    )


def swaps(store):
    specs = store.config["instruments"]
    series = defaultdict(list)
    cols = "provider_id value_date value bid ask collateral conventions_id quote_ts unchanged_run".split()
    for r in store.load("swaps", columns=cols).to_pylist():
        series[r["provider_id"]].append(r)
    obs = {
        r["trade_date"]: r
        for r in store.load(
            "overnight", columns=["trade_date", "ruonia", "key_rate"]
        ).to_pylist()
        if r["ruonia"] is not None
    }
    cal = Sessions(obs)
    # Discount the realised scenario on the same RUONIA path, including payment lags.
    logs = {cal.days[0]: 0.0}
    for a, b in zip(cal.days, cal.days[1:]):
        logs[b] = logs[a] - np.log1p(
            obs[a]["ruonia"] * year_fraction(a, b, "Act/Act (ISDA)")
        )
    rates = {k: {d: [r[k]] for d, r in obs.items()} for k in ("key_rate", "ruonia")}
    audit = []
    realised = []
    cashflows = []
    for pid, rows in sorted(series.items()):
        spec = specs[pid]
        template = spec["pdf_scope"] == "explicit_model_template"
        reasons = []
        if not template:
            reasons.append("no_contract_template")
        elif int(spec["model_payment_lag_bd"]):
            reasons.append("lag_requires_paths")
        else:
            reasons.append("no_ois_discount_curve")
        for key in ("collateral", "conventions_id", "quote_ts"):
            if all(r[key] is None for r in rows):
                reasons.append("missing_" + key)
        pairs = [r for r in rows if r["bid"] is not None and r["ask"] is not None]
        if any(r["bid"] > r["ask"] for r in pairs):
            raise ValueError(pid)
        finished = 0
        for r in sorted(rows, key=lambda x: x["value_date"]):
            d = r["value_date"]
            if not template or d not in obs:
                continue
            try:
                fixed, floating = template_legs(spec, d, cal)
            except ValueError as exc:
                if str(exc) == "Calendar coverage":
                    continue
                raise
            payments = {
                c.pay: [np.exp(logs[c.pay] - logs[d])] for c in fixed + floating
            }
            field = "ruonia" if spec["fixing_index"] == "RUONIA" else "key_rate"
            price = pathwise_par(
                fixed, floating, rates[field], payments, spec["model_floating_method"]
            )["par"]
            realised.append(
                dict(
                    provider_id=pid,
                    date=d,
                    start=fixed[0].start,
                    end=fixed[-1].end,
                    pay=fixed[-1].pay,
                    quote=r["value"],
                    realised_par=price,
                    difference_bp=1e4 * (price - r["value"]),
                )
            )
            finished += 1
            if finished == 1:
                for side, leg in [("fixed", fixed), ("floating", floating)]:
                    for c in leg:
                        cashflows.append(
                            dict(
                                provider_id=pid,
                                trade=d,
                                side=side,
                                start=c.start,
                                end=c.end,
                                pay=c.pay,
                                alpha=c.alpha,
                                observations=len(c.fixing_dates),
                                discount=payments[c.pay][0],
                            )
                        )
        audit.append(
            dict(
                provider_id=pid,
                family=spec["family"],
                tenor=spec["tenor"],
                n=len(rows),
                two_sided=len(pairs),
                repeated=sum(r["unchanged_run"] > 1 for r in rows),
                realised=finished,
                reason="|".join(reasons),
            )
        )
    stats = []
    for pid in sorted({r["provider_id"] for r in realised}):
        rows = [r for r in realised if r["provider_id"] == pid]
        diff = np.array([r["difference_bp"] for r in rows])
        raw = sorted(series[pid], key=lambda r: r["value_date"])
        changes = np.diff([r["value"] for r in raw]) * 1e4
        stats.append(
            dict(
                provider_id=pid,
                n=len(rows),
                first=rows[0]["date"],
                last=rows[-1]["date"],
                mean_realised_minus_quote_bp=diff.mean(),
                mae_realised_bp=np.abs(diff).mean(),
                next_observed_n=len(changes),
                unchanged_quote_mae_bp=np.abs(changes).mean(),
            )
        )
    write("scenario_summary", stats)
    write("swap_coverage", audit)
    write("realised_scenarios", realised)
    write("sample_schedules", cashflows)
    print(
        "Swaps",
        len(audit),
        sum(r["n"] for r in audit),
        [(r["provider_id"], r["realised"]) for r in audit if r["realised"]],
    )


def controls():
    d = date(2023, 1, 1)
    cal = Sessions(d + timedelta(days=i) for i in range(1100))
    builder = CurveBuilder(d)
    quotes = []
    for n in (30, 90, 180, 365, 731, 1096):
        end = d + timedelta(days=n)
        leg = Schedule.build(d, end, cal, months=12, floating=False)

        def df(t):
            return np.exp(-0.1 * (t - d).days / 365)

        market = (1 - df(end)) / sum(c.alpha * df(c.pay) for c in leg)
        quotes.append(Quote(str(n), d, "RUONIA", "RUB", market, leg, leg))
    c = builder.fit_ois(quotes)
    report = builder.reprice(quotes, c)
    if max(abs(r["error_bp"]) for r in report) > 1e-7:
        raise ValueError("Repricing failure")
    write("synthetic_reprice", report)
    write("synthetic_omit", builder.leave_one_out(quotes))
    print("Control", max(abs(r["error_bp"]) for r in report))


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True, parents=True)
    s = DataStore()
    controls()
    government(s)
    swaps(s)
