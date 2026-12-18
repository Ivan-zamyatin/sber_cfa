"""Reconcile OFZ 26238 coupon accrual against two historical TQOB pages."""

import argparse
import csv
import json
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from itertools import pairwise
from pathlib import Path
from zipfile import ZipFile

import pyarrow.parquet as pq

ISS_URL = (
    "https://iss.moex.com/iss/history/engines/stock/markets/bonds/boards/TQOB/"
    "securities/SU26238RMFS4.json?from=2021-06-16&till=2022-01-10&start="
)
OUTPUT = Path("outputs/new_data3/ofz_26238_accint.csv")
FACE = Decimal(1000)
FIRST = date(2021, 6, 16)
PAY = date(2021, 12, 8)
NEXT = date(2022, 6, 8)
CENT = Decimal(".01")


def cents(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def table(document, section):
    block = document[section]
    return [dict(zip(block["columns"], row, strict=True)) for row in block["data"]]


def observations(pages):
    rows = []
    total = None
    for page in pages:
        document = json.loads(page.read_bytes(), parse_float=Decimal)
        (cursor,) = table(document, "history.cursor")
        if cursor["INDEX"] != len(rows) or total not in (None, cursor["TOTAL"]):
            raise ValueError(f"Inconsistent ISS page {page}")
        total = cursor["TOTAL"]
        rows.extend((cursor["INDEX"], row) for row in table(document, "history"))
    if len(rows) != total:
        raise ValueError("Incomplete history")
    return rows


def reconcile(pages):
    with ZipFile("new_data3/MOEX_OFZ_26238_26243_sample.zip") as archive:
        schedule = json.loads(
            archive.read("OFZ_26238_bondization.json"), parse_float=Decimal
        )
        sample = json.loads(
            archive.read("OFZ_26238_TQOB_page0.json"), parse_float=Decimal
        )
    coupons = table(schedule, "coupons")
    first, second = coupons[:2]
    for coupon, start, end, amount in (
        (first, FIRST, PAY, Decimal("34.04")),
        (second, PAY, NEXT, Decimal("35.40")),
    ):
        if (coupon["startdate"], coupon["coupondate"], coupon["value_rub"]) != (
            str(start),
            str(end),
            amount,
        ):
            raise ValueError("Unexpected coupon terms")

    rows = observations(pages)
    old_sample = table(sample, "history")
    keys = ("TRADEDATE", "SECID", "CLOSE", "ACCINT", "FACEVALUE")
    if len(rows) < len(old_sample) or any(
        any(old[k] != new[k] for k in keys) for old, (_, new) in zip(old_sample, rows)
    ):
        raise ValueError("TQOB overlap differs from supplied sample")
    old = {
        row["value_date"]: row
        for row in pq.read_table(
            "data/clean/collateral.parquet",
            filters=[("instrument_id", "=", "SU26238RMFS4"), ("status", "=", "close")],
        ).to_pylist()
    }
    dates = [date.fromisoformat(r["TRADEDATE"]) for _, r in rows]
    if (
        PAY not in dates
        or dates[0] >= PAY
        or dates[-1] <= PAY
        or any(a >= b for a, b in pairwise(dates))
    ):
        raise ValueError("Require strictly ordered observations around payment")
    result = []
    for day, (offset, row) in zip(dates, rows, strict=True):
        if (row["SECID"], row["BOARDID"], row["FACEVALUE"]) != (
            "SU26238RMFS4",
            "TQOB",
            FACE,
        ):
            raise ValueError(f"Unexpected security or nominal on {day}")
        start, end, coupon = (FIRST, PAY, first) if day < PAY else (PAY, NEXT, second)
        if not start <= day < end:
            raise ValueError(f"Unsupported coupon period on {day}")
        elapsed = (day - start).days
        accrued = cents(coupon["value_rub"] * elapsed / (end - start).days)
        annualized = cents(FACE * coupon["valueprc"] * elapsed / (100 * 365))
        if accrued != row["ACCINT"]:
            raise ValueError(f"ACCINT differs on {day}")
        legacy = old[day]["accrued_rub"] if day in old else None
        clean = row["CLOSE"]
        result.append(
            dict(
                trade_date=day,
                coupon_start=start,
                coupon_end=end,
                elapsed_days=elapsed,
                coupon_rub=coupon["value_rub"],
                close_pct=clean,
                accint_iss_rub=row["ACCINT"],
                accint_calc_rub=accrued,
                accint_annual_rate_rub=annualized,
                legacy_accrued_rub=legacy,
                delta_rub=accrued - legacy if legacy is not None else None,
                dirty_rub=clean * FACE / 100 + accrued if clean is not None else None,
                cash_coupon_on_trade_date_rub=first["value_rub"] if day == PAY else 0,
                source=ISS_URL + str(offset),
            )
        )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pages", type=Path, nargs=2)
    result = reconcile(parser.parse_args().pages)
    with OUTPUT.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=result[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(result)
