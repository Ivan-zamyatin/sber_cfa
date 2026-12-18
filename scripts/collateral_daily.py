"""Join vendor closes to ISS without duplicating observations."""

import csv, io, hashlib, zipfile
from decimal import Decimal as D, ROUND_HALF_UP
from datetime import date, datetime
from zoneinfo import ZoneInfo


def merge_daily(root, rows):
    archive = root / "raw/collateral/ofz_collateral_csv.zip"
    sha = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert sha == (root / "metadata/collateral_inputs.sha256").read_text().split()[0]
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None

        def read(name):
            return list(
                csv.DictReader(io.StringIO(z.read(name + ".csv").decode("utf-8-sig")))
            )

        daily = read("daily_ofz")
        payments = read("cashflows")
        comparisons = read("vendor_checks")
    tz = ZoneInfo("Europe/Moscow")
    stamp = datetime.fromtimestamp(archive.stat().st_mtime, tz)
    flows = {}
    observed = {}
    for r in rows:
        key = (r["instrument_id"], r["value_date"])
        if r["status"] == "scheduled":
            flows[key] = r
        else:
            r.update(
                price_source="MOEX_ISS",
                accrual_method="ACCINT" if r["status"] == "close" else "ACCRUEDINT",
            )
            if r["status"] == "close":
                observed[key] = r
    assert len(payments) == len(flows) == 70
    seen = set()
    for x in payments:
        k = x["secid"], date.fromisoformat(x["payment_date"])
        assert k not in seen
        seen.add(k)
        r = flows[k]
        assert (
            r["isin"],
            r["coupon_number"],
            r["coupon_rub"],
            r["principal_rub"],
            r["value"],
        ) == (
            x["isin"],
            int(x["coupon_no"]),
            D(x["coupon_rub"]),
            D(x["principal_rub"]),
            D(x["cashflow_rub"]),
        )
    controls = {
        (x["secid"], date.fromisoformat(x["trade_date"])): x for x in comparisons
    }
    seen = set()
    summary = []
    for sid, first in [("SU26238RMFS4", "2021-06-23"), ("SU26243RMFS4", "2023-06-21")]:
        schedule = sorted(d for s, d in flows if s == sid)
        issue = date.fromisoformat(first)
        dates = []
        paid = 0
        for x in sorted(
            (x for x in daily if x["secid"] == sid), key=lambda x: x["trade_date"]
        ):
            d = date.fromisoformat(x["trade_date"])
            k = sid, d
            assert k not in seen and issue <= d < schedule[-1]
            seen.add(k)
            end = next(t for t in schedule if t > d)
            start = max([issue] + [t for t in schedule if t <= d])
            f = flows[sid, end]
            assert (
                x["isin"] == f["isin"]
                and x["board"] == "TQOB"
                and D(x["face_rub"]) == f["face_value_rub"]
            )
            assert str(start) == x["coupon_start"] and str(end) == x["next_coupon"]
            acc = (f["coupon_rub"] * (d - start).days / (end - start).days).quantize(
                D(".01"), rounding=ROUND_HALF_UP
            )
            clean = D(x["close_pct"])
            dirty = clean * 10 + acc
            assert D(x["low_pct"]) <= clean <= D(x["high_pct"]) and clean > 0
            assert (
                D(x["clean_rub"]) == clean * 10
                and acc == D(x["acc_model_trade_rub"])
                and dirty == D(x["dirty_model_rub"])
            )
            if dates:
                cash = sum(
                    flows[sid, t]["coupon_rub"] for t in schedule if dates[-1] < t <= d
                )
                assert cash == D(x["cash_coupon_since_prev_rub"])
                paid += int(cash > 0)
            dates.append(d)
            fetched = datetime.fromisoformat(x["fetched_at_utc"]).astimezone(tz)
            assert fetched.date() >= d
            if k in observed:
                r = observed[k]
                assert (r["clean_pct"], r["accrued_rub"], r["value"]) == (
                    clean,
                    acc,
                    dirty,
                )
            else:
                r = {
                    name: f[name]
                    for name in (
                        "instrument_id",
                        "isin",
                        "unit",
                        "snapshot_only",
                        "maturity",
                        "face_value_rub",
                        "coupon_rate",
                    )
                }
                r.update(
                    series_id="ofz.close",
                    status="close",
                    value_date=d,
                    source=str(archive.relative_to(root)) + "!daily_ofz.csv",
                    vintage=sha,
                    ingested_ts=stamp,
                    clean_pct=clean,
                    accrued_rub=acc,
                    dirty_rub=dirty,
                    value=dirty,
                    board="TQOB",
                    price_source="TradeAlmanac",
                    accrual_method="coupon_fraction_trade_date",
                )
                rows.append(r)
            volume = D(x["volume"])
            assert volume > 0 and volume == int(volume)
            r.update(
                available_ts=max(
                    stamp, fetched, f["available_ts"], r.get("available_ts", stamp)
                ),
                vendor_fetched_ts=fetched,
                vendor_url=x["Источник"],
                vendor_volume=int(volume),
                vendor_vintage=sha,
                accrued_model_rub=acc,
                coupon_start=start,
                next_coupon=end,
            )
            if k in controls:
                v = controls[k]
                assert clean == D(v["ta_close_pct"]) and clean - D(
                    v["finmarket_last_pct"]
                ) == D(v["diff_pct_pt"])
                r["finmarket_diff_pp"] = D(v["diff_pct_pt"])
        assert paid == sum(d <= dates[-1] for d in schedule)
        summary.append(
            (
                sid,
                dates[0],
                dates[-1],
                len(dates),
                paid,
                sum((sid, d) in observed for d in dates),
                sum((sid, d) in controls for d in dates),
            )
        )
    assert (
        len(seen) == len(daily) == 2280
        and observed.keys() <= seen
        and controls.keys() <= seen
    )
    return summary
