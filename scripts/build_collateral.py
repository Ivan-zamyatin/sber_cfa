"""One row per security and observation type/date. RUB per bond."""

import csv, hashlib, json
from pathlib import Path
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
from decimal import Decimal as Dec
from collateral_daily import merge_daily
import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq

D = Path(__file__).resolve().parents[1] / "data"
M = D / "metadata"
R = D / "raw/moex/free_data_pack_2026-12-11"
book = D / "raw/reference/ofz_payments_26238_26243.xlsx"
prices = R / "ofz_collateral_prices.csv"
tz = ZoneInfo("Europe/Moscow")
hashes = {
    D / f["path"]: f["sha256"]
    for f in json.loads((M / "manifest.json").read_text())["files"]
}


def checked(p):
    assert hashlib.sha256(p.read_bytes()).hexdigest() == hashes[p]
    return p


def stamp(p):
    return datetime.fromtimestamp(p.stat().st_mtime, tz)


def tqob(block):
    (row,) = [
        dict(zip(block["columns"], r))
        for r in block["data"]
        if r[block["columns"].index("BOARDID")] == "TQOB"
    ]
    return row


def money(x):
    return Dec(str(x)).quantize(Dec(".01"))


w = openpyxl.load_workbook(checked(book), data_only=True, read_only=True)
with checked(prices).open(encoding="utf-8-sig") as f:
    quotes = list(csv.DictReader(f))
rows = []
coverage = []
for num, n in [(26238, 40), (26243, 30)]:
    p = checked(R / f"raw/ofz{num}_current.json")
    js = json.loads(p.read_bytes())
    sec = tqob(js["securities"])
    md = tqob(js["marketdata"])
    sid = sec["SECID"]
    assert sid == md["SECID"] == f"SU{num}RMFS4"
    face = money(sec["FACEVALUE"])
    mat = date.fromisoformat(sec["MATDATE"])
    rate = Dec(str(sec["COUPONPERCENT"])) / 100
    sheet = list(w[f"ОФЗ {num}"].values)
    assert f"{sec['ISIN']} / {sid}" in sheet[4]
    flows = [
        (i, dt.date(), money(c), money(pr), money(t))
        for _, i, dt, c, pr, t, _ in sheet[8:]
        if isinstance(i, int)
    ]
    assert len(flows) == n and flows[-1][1] == mat and face == 1000

    def add(kind, day, src, val, **extra):
        rows.append(
            dict(
                instrument_id=sid,
                isin=sec["ISIN"],
                series_id="ofz." + kind,
                value_date=day,
                value=val,
                unit="RUB",
                status=kind,
                source=str(src.relative_to(D)),
                vintage=hashes[src],
                ingested_ts=stamp(src),
                available_ts=max(stamp(src), stamp(p)),
                snapshot_only=True,
                maturity=mat,
                face_value_rub=face,
                coupon_rate=rate,
                **extra,
            )
        )

    for j, (i, d, c, pr, t) in enumerate(flows, 1):
        assert i == j and c > 0 and t == c + pr and pr == (face if i == n else 0)
        if i > 1:
            assert d - flows[i - 2][1] == timedelta(days=182) and c == money(
                sec["COUPONVALUE"]
            )
        add("scheduled", d, book, t, coupon_number=i, coupon_rub=c, principal_rub=pr)
    snap = datetime.fromisoformat(md["SYSTIME"]).replace(tzinfo=tz)
    assert min(x[1] for x in flows if x[1] > snap.date()) == date.fromisoformat(
        sec["NEXTCOUPON"]
    )

    def price(kind, day, src, clean, acc, settle, **extra):
        dirty = face * clean / 100 + acc
        assert clean > 0 and acc >= 0 and day < mat and dirty == money(dirty)
        add(
            kind,
            day,
            src,
            money(dirty),
            clean_pct=clean,
            accrued_rub=acc,
            dirty_rub=money(dirty),
            board="TQOB",
            settlement_date=settle,
            **extra,
        )
        return dirty

    for q in quotes:
        if q["secid"] != sid:
            continue
        path = checked(R / q["raw_file"])
        x = tqob(json.loads(path.read_bytes())["history"])
        assert (
            x["SECID"] == sid
            and x["TRADEDATE"] == q["trade_date"]
            and q["isin"] == sec["ISIN"]
            and q["maturity"] == str(mat)
        )
        assert (
            Dec(q["face_value_rub"]) == face
            and not q["quantity_units"]
            and not q["haircut_pct"]
        )
        clean = Dec(q["clean_close_pct"])
        acc = Dec(q["accrued_interest_rub"])
        assert clean == Dec(str(x["CLOSE"])) and acc == money(x["ACCINT"])
        assert price(
            "close", date.fromisoformat(x["TRADEDATE"]), path, clean, acc, None
        ) == Dec(q["dirty_value_rub"])
    settle = date.fromisoformat(sec["SETTLEDATE"])
    prev = max(d for _, d, *_ in flows if d <= settle)
    assert money(face * rate * (settle - prev).days / 365) == money(sec["ACCRUEDINT"])
    assert md["CLOSEPRICE"] is None
    price(
        "intraday_last",
        snap.date(),
        p,
        Dec(str(md["LAST"])),
        money(sec["ACCRUEDINT"]),
        settle,
        snapshot_ts=snap,
    )
    coverage.append(
        (
            sid,
            n,
            mat,
            sum(x[2] for x in flows),
            face,
            sum(x[1] > date(2024, 12, 13) for x in flows),
        )
    )
assert (
    len(rows)
    == len({(r["instrument_id"], r["series_id"], r["value_date"]) for r in rows})
    == 76
)
daily_summary = merge_daily(D, rows)
assert (
    len(rows)
    == len({(r["instrument_id"], r["series_id"], r["value_date"]) for r in rows})
    == 2352
)
cols = {k: [r.get(k) for r in rows] for k in dict.fromkeys(k for r in rows for k in r)}
for k, ty in [
    ("quantity_units", pa.int64()),
    ("haircut", pa.float64()),
    ("event_ts", pa.timestamp("us", tz=tz.key)),
    ("published_ts", pa.timestamp("us", tz=tz.key)),
]:
    cols[k] = pa.nulls(len(rows), ty)
table = pa.table(cols).sort_by(
    [("instrument_id", "ascending"), ("value_date", "ascending")]
)
out = D / "clean/collateral.parquet"
tmp = out.with_suffix(".tmp")
pq.write_table(table, tmp, compression="zstd")
assert pq.read_table(tmp).equals(table)
with (M / "collateral_coverage.csv").open("w", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(
        "instrument_id scheduled_payments maturity coupon_total_rub principal_total_rub remaining_after_20241213".split()
    )
    writer.writerows(coverage)
with (M / "collateral_daily_coverage.csv").open("w", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(
        "instrument_id first_close last_close closes coupon_transitions matched_iss finmarket_checks".split()
    )
    writer.writerows(daily_summary)
tmp.replace(out)
print(coverage)
