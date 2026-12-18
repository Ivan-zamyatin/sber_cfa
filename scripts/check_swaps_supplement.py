"""Reconcile the 15 December evidence with the archived daily series."""

import csv
import hashlib
from collections import Counter
from datetime import datetime
from decimal import Decimal
from pathlib import Path
import openpyxl
import pyarrow.parquet as pq

data = Path(__file__).resolve().parents[1] / "data"
meta = data / "metadata"
src = data / "raw/swaps_20261215"
for line in (meta / "swaps_20261215.sha256").read_text().splitlines():
    digest, name = line.split("  ", 1)
    assert hashlib.sha256((data.parent / name).read_bytes()).hexdigest() == digest


def read(path):
    with path.open(encoding="utf-8-sig") as file:
        return list(csv.DictReader(file))


def save(name, rows):
    with (meta / name).open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


catalog = {r["title"]: r["provider_id"] for r in read(meta / "swaps_sources.csv")}
daily = {
    (x["provider_id"], str(x["value_date"])): Decimal(str(x["value"])) * 100
    for x in pq.read_table(
        data / "clean/swaps.parquet", columns=["provider_id", "value_date", "value"]
    ).to_pylist()
}
summary = []
for path in sorted(src.glob("*.xlsx")):
    book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    titles, *values = book.active.values
    for col, title in enumerate(titles[1:], 1):
        pid = catalog[title]
        new = {}
        for row in values:
            day = datetime.strptime(row[0], "%d.%m.%Y").date().isoformat()
            if row[col] is not None:
                assert day not in new
                new[day] = Decimal(str(row[col]))
        old = {d: v for (p, d), v in daily.items() if p == pid}
        common = set(old) & set(new)
        assert all(abs(old[d] - new[d]) <= Decimal("0.0000005") for d in common)
        summary.append(
            dict(
                provider_id=pid,
                title=title,
                observations=len(new),
                first=min(new),
                last=max(new),
                overlap=len(common),
                different=sum(old[d] != new[d] for d in common),
                new_only=len(new.keys() - old.keys()),
                old_only=len(old.keys() - new.keys()),
            )
        )
    book.close()
save("swaps_xlsx_check.csv", summary)
print([(r["provider_id"], *list(r.values())[4:]) for r in summary])
public = {
    (x["cbonds_id"], x["observation_date"]): Decimal(x["displayed_quote_pct"])
    for x in read(src / "offshore_ruonia_public_reference.csv")
}
quotes = read(src / "cbonds_offshore_ruonia_manual_quotes.csv")
assert len({(x["series_id"], x["quote_date"]) for x in quotes}) == len(quotes) == 16
for x in quotes:
    key = x["series_id"], x["quote_date"]
    bid, ask = Decimal(x["bid_pct"]), Decimal(x["ask_pct"])
    mid = (bid + ask) / 2
    assert bid <= ask and mid == Decimal(x["mid_calculated_pct"])
    assert (ask - bid) * 100 == Decimal(x["bid_ask_spread_bps"])
    if x["mid_reported_pct"]:
        assert mid == Decimal(x["mid_reported_pct"])
    x["public_pct"] = public.get(key)
    x["parquet_pct"] = daily.get(key)
    x["daily_check"] = (
        "missing" if key not in daily else "match" if daily[key] == mid else "different"
    )
    if key[1] == "2026-12-11":
        assert public[key] == mid
save("swaps_offshore_check.csv", quotes)
print(
    Counter(x["daily_check"] for x in quotes),
    [
        (x["series_id"], x["quote_date"], x["daily_check"])
        for x in quotes
        if x["daily_check"] != "match"
    ],
)
for pid, pct in zip(
    ("93208", "93232", "3971", "62927"), ("14", "14.71", "14.03", "16.9")
):
    assert daily[pid, "2026-12-11"] == Decimal(pct)
contracts = read(meta / "swaps_contract_audit.csv")
for r in contracts:
    family = r["family"]
    r["daily_use"] = {
        "ROISfix": "fixing_control",
        "OIS_OFFSHORE": "diagnostic",
        "RUB-IRS-RUSF3M": "optional_external",
    }.get(family, "descriptive")
    r["intraday_eligible"] = False
    r["manual_quote_count"] = sum(x["series_id"] == r["provider_id"] for x in quotes)
    r["qte_regime_review"] = (
        family.endswith("QTE") and int(r["rows_before_20250922"]) > 0
    )
save("swaps_contract_review.csv", contracts)
