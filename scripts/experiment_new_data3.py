"""Read-only comparison against rc1. Prints aggregate diagnostics only."""

import hashlib
import json
import zipfile
from pathlib import Path
import numpy as np
import pandas as pd
from echo import DataStore
from echo.ecm import Sample, diagnostics
from echo.product_forecast import backtest

root = Path("new_data3")
store = DataStore()


def load(n):
    return store.load(n).to_pandas()


def file(s):
    (p,) = root.glob(s + "*")
    return p


def csv(s):
    return pd.read_csv(file(s))


def require(ok):
    if not ok:
        raise ValueError("Check input integrity")


def history(obj):
    h = obj["history"]
    return pd.DataFrame(h["data"], columns=h["columns"])


def main():
    store.validate()
    files = {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.iterdir()
        if p.is_file() and not p.name.startswith(".")
    }
    copies = []
    for p in sorted(root.glob("*.zip")):
        with zipfile.ZipFile(p) as z:
            require(z.testzip() is None)
            for name in z.namelist():
                k = Path(name).name
                if k in files and hashlib.sha256(z.read(name)).hexdigest() == files[k]:
                    copies.append(k)
    print(
        "Files, ZIPs, identical archived copies",
        len(files),
        len(list(root.glob("*.zip"))),
        len(copies),
    )
    print(
        "Input fingerprint",
        hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest(),
    )
    o = load("overnight")
    o["rate_date"] = o.trade_date.astype(str)
    u = csv("ruonia")
    r = o.dropna(subset=["ruonia"]).merge(u, on="rate_date", validate="1:1")
    print(
        "RUONIA matched, rate errors, publication day errors, added",
        len(r),
        sum(abs(r.ruonia * 100 - r.ruonia_pct) > 1e-8),
        sum(r.ruonia_update_ts.dt.date.astype(str) != r.publication_date),
        sum(~u.rate_date.isin(r.rate_date)),
    )
    print(
        pd.crosstab(
            r.status_xml.fillna(-1), r.calculation_status.fillna("unknown")
        ).to_string()
    )
    dates = []
    for f in sorted(root.glob("RUSFAR*.json")):
        a = history(json.loads(f.read_text()))
        require(
            a.TRADEDATE.is_unique
            and a.SECID.eq(f.name.split("_")[0]).all()
            and a.CLOSE.gt(0).all()
        )
        dates.append(set(a.TRADEDATE))
        print(f.stem, len(a), a.CLOSE.iloc[-1])
    print("new paired days", len(dates[0] & dates[1] & set(u.rate_date)))
    k = csv("key_rate")
    k = k[k.event_type == "decision"]
    pol = set(load("policy").meeting_date.astype(str))
    print(
        "policy missing / extra since 2019",
        sorted(pol - set(k.event_date)),
        sorted(set(k.event_date[k.event_date >= "2019"]) - pol),
    )
    v = csv("reserve")
    pu = load("reserve_periods")
    print(
        "PU exact boundaries",
        len(
            set(zip(v.archive_averaging_start, v.archive_averaging_end))
            & set(zip(pu.start_date.astype(str), pu.end_inclusive.astype(str)))
        ),
        "changed",
        sum(v.comparison == "changed"),
    )
    m = csv("cbr_macro")
    print(
        "survey rounds / dated",
        m.round_month.nunique(),
        m.dropna(subset=["verified_publication_date"]).round_month.nunique(),
    )
    w = csv("cbr_liq")
    require(
        w.forecast_date.is_unique
        and (
            (pd.to_datetime(w.period_end) - pd.to_datetime(w.period_start)).dt.days + 1
            == w.period_days
        ).all()
    )
    f = load("liquidity_factors").value_date.astype(str)
    print(
        "forecasts / nonweekly / inside fact span / forecast before start",
        len(w),
        sum(w.period_days != 7),
        sum((w.period_start >= f.min()) & (w.period_end <= f.max())),
        sum(w.forecast_date < w.period_start),
    )
    p = load("products")
    p["month"] = p.month.astype(str).str[:7]
    h = csv("mortgage_public")
    j = p[p.instrument == "mortgage"].merge(
        h, left_on="month", right_on="origination_month", validate="1:1"
    )
    print(
        "mortgage matches, max rate bp, volume RUB, term months",
        len(j),
        abs(j.rate * 100 - j.weighted_rate_pct).max() * 100,
        abs(j.amount_rub - j.volume_mln_rub * 1e6).max(),
        abs(j.avg_term_months - j.weighted_term_months).max(),
    )
    b = csv("mortgage_back")
    require(len(b.merge(h)) == 5)
    print(
        "mortgage complete months to June 2022",
        h.query("'2017-07' <= origination_month <= '2022-06'")
        .dropna()
        .origination_month.nunique(),
    )
    n = csv("nfc")
    n = n[n.segment == "all_nfc"].copy()
    n["maturity_bucket"] = n.tenor.replace(
        dict(
            le_30d_incl_on_demand="short_all",
            le_1y_incl_on_demand="upto_1y",
            gt_3y="over_3y",
            gt_1y="over_1y",
        )
    )
    j = n.merge(
        p[p.instrument_id.str.startswith("nonfinancial_corporations.loan.")],
        on=["month", "maturity_bucket"],
        validate="1:1",
    )
    print(
        "NFC matches, differences >0.5bp, median ex-subsidy minus all bp through June 2022",
        len(j),
        sum(abs(j.rate * 100 - j.all_loans_pct) > 0.005001),
        j[j.month <= "2022-06"].without_minus_all_bp.median(),
    )
    from run_products import inputs
    from echo.products import ProductPanel

    rows, bases = inputs()
    mort = [r for r in rows if r["instrument"] == "mortgage"]
    for row in b.itertuples():
        mort.append(
            dict(
                mort[0],
                month=pd.Timestamp(row.origination_month).date(),
                avg_term_months=row.weighted_term_months,
                rate=row.weighted_rate_pct / 100,
            )
        )
    panel = Sample.from_panel(ProductPanel.build(mort, bases))
    print("mortgage with matched KBD", panel.y.shape, diagnostics(panel)[0]["route"])
    a = csv("cbr_new_credit")
    delta = (
        a.rub_currency_mln_rub
        + a.foreign_currency_mln_rub_equivalent
        - a.all_currency_mln_rub
    )
    print(
        a.assign(delta=delta)
        .loc[delta.abs() > 1, ["operation_month", "population", "delta"]]
        .to_string(index=False)
    )
    print(
        "volumes unique months",
        a.groupby("population").operation_month.nunique().to_dict(),
        "max currency residual mln",
        abs(
            a.rub_currency_mln_rub
            + a.foreign_currency_mln_rub_equivalent
            - a.all_currency_mln_rub
        ).max(),
    )
    a = csv("cbr_new_operation")
    t = (
        a[a.bucket_type == "tenor_bucket"]
        .groupby(["population", "operation_month"])
        .share_pct.sum(min_count=1)
    )
    print(
        "shares groups / missing / deviation >0.1pp",
        len(t),
        t.isna().sum(),
        sum(abs(t - 100) > 0.10001),
    )
    print(t.groupby(level=0).agg(["min", "max"]).to_string())
    print("share types", a.bucket_type.value_counts().to_dict())
    z = csv("rois")
    s = load("swaps").query("family=='ROISfix'").copy()
    s["date"] = s.value_date.astype(str)
    j = z.merge(s, on=["date", "tenor"], validate="1:1").dropna(
        subset=["rate_pct", "value"]
    )
    print(
        "ROISfix vs Cbonds matches, >0.5bp, max bp",
        len(j),
        sum(abs(j.rate_pct - j.value * 100) > 0.005001),
        abs(j.rate_pct - j.value * 100).max() * 100,
    )
    print(z.quality_flag.value_counts().to_dict())
    p = p[
        p.in_partition
        & p.maturity_bucket.isin(["short_term", "short_all", "31_90d"])
        & (p.month < "2024-04")
    ].copy()
    p["tenor"] = np.where(p.maturity_bucket == "31_90d", "2M", "2W")
    z["month"] = z.date.str[:7]
    for mode, col in [("combined", "rate_pct"), ("NFA", "nfa_raw_rate_pct")]:
        a = z[z[col] > 0].groupby(["month", "tenor"])[col].mean().rename("f_pp")
        j = p.join(a, on=["month", "tenor"])
        j["y_pp"] = 100 * j.rate
        j["series"] = j.instrument_id
        j["month"] = pd.to_datetime(j.month).dt.date
        print(mode, len(j), "missing", j.f_pp.isna().sum())
        if j.f_pp.isna().any():
            continue
        sample = Sample.from_panel(j.to_dict("records"))
        print(sample.y.shape, [(x["series"], x["route"]) for x in diagnostics(sample)])
        if mode == "combined":
            forecasts = pd.DataFrame(backtest(sample))
            print(
                forecasts.groupby(["h", "method"])
                .error_bp.agg(["size", lambda x: x.abs().mean()])
                .round(2)
                .to_string()
            )
    c = load("collateral").query("status=='close'").copy()
    c["TRADEDATE"] = c.value_date.astype(str)
    with zipfile.ZipFile(file("MOEX_OFZ")) as archive:
        for name in sorted(archive.namelist()):
            if "TQOB" not in name:
                continue
            a = history(json.loads(archive.read(name)))
            j = a.merge(
                c,
                left_on=["SECID", "TRADEDATE"],
                right_on=["instrument_id", "TRADEDATE"],
                validate="1:1",
            )
            if "26238" in name:
                days = (
                    pd.to_datetime(j.TRADEDATE) - pd.Timestamp("2021-06-16")
                ).dt.days
                print(
                    "26238 alternative 16 June ACT/365 matches",
                    sum(abs((days * 71 / 365).round(2) - j.ACCINT) < 0.001),
                )
            err = (j.ACCINT - j.accrued_rub.astype(float)).abs()
            print(
                "ACCINT differences >0.01 RUB",
                sum(err > 0.010001),
                "max date",
                j.TRADEDATE[err.idxmax()] if err.max() else "-",
            )
            print(
                name,
                len(a),
                a.CLOSE.count(),
                len(j),
                abs(j.CLOSE - j.clean_pct.astype(float)).max(),
                abs(j.ACCINT - j.accrued_rub.astype(float)).max(),
            )
    print(
        csv("ncc")
        .groupby("assetid1")[["discount", "repodiscount"]]
        .agg(["min", "max"])
        .to_string()
    )


if __name__ == "__main__":
    main()
