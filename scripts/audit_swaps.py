"""Audit the archived swap observations and map PDF evidence by Cbonds ID."""

import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

import openpyxl
import pyarrow.parquet as pq

data = Path(__file__).resolve().parents[1] / "data"
meta = data / "metadata"
pdf = data / "raw/reference/swap_conventions_and_quotes.pdf"
hashes = {
    r["path"]: r["sha256"]
    for r in json.loads((meta / "manifest.json").read_text())["files"]
}
assert (
    hashlib.sha256(pdf.read_bytes()).hexdigest() == hashes[str(pdf.relative_to(data))]
)
with (meta / "swaps_sources.csv").open(encoding="utf-8-sig") as file:
    catalog = {r["provider_id"]: r for r in csv.DictReader(file)}
by_id = defaultdict(dict)
table = pq.read_table(data / "clean/swaps.parquet")
for row in table.to_pylist():
    pid = row["provider_id"]
    day = row["value_date"]
    assert day not in by_id[pid]
    by_id[pid][day] = row
assert set(by_id) == set(catalog) and len(by_id) == 57
transition = date(2025, 9, 22)
direct = {"62927": 1, "93208": 1, "93220": 1, "3971": 2, "93232": 2, "198163": 3}
summary = []
for pid, observations in sorted(by_id.items()):
    spec = catalog[pid]
    family, tenor = spec["family"], spec["tenor"]
    paths = {r["source_file"] for r in observations.values()}
    (rel,) = paths
    path = data / rel
    assert hashlib.sha256(path.read_bytes()).hexdigest() == hashes[rel]
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    values = iter(wb.active.values)
    assert next(values) == ("Дата", spec["title"])
    raw = {}
    for stamp, value in values:
        assert stamp.date() not in raw
        raw[stamp.date()] = float(Decimal(str(value)) / 100)
    wb.close()
    assert set(raw) == set(observations)
    for day, rate in raw.items():
        row = observations[day]
        assert (
            row["family"],
            row["tenor"],
            row["fixing_index"],
            row["quote_type"],
        ) == (family, tenor, spec["index"], spec["type"])
        assert row["value"] == rate
        assert row["mid"] == (rate if spec["type"] == "mid" else None)
    if pid in {"93208", "93220", "93232"}:
        scope = "explicit_model_template"
        use = "model_schedule_under_pdf_assumptions"
    elif pid in direct:
        scope = "explicit_index_or_quote_method"
        use = "benchmark_only"
    else:
        scope = "family_reference_only"
        use = (
            "benchmark_only"
            if family in {"ROISfix", "RUB-IRS-RUSF3M"}
            else "pending_contract_specification"
        )
    summary.append(
        dict(
            provider_id=pid,
            family=family,
            tenor=tenor,
            fixing_index=spec["index"],
            pdf_page=direct.get(pid),
            pdf_scope=scope,
            use=use,
            model_csa_currency="RUB" if scope == "explicit_model_template" else None,
            fixed_payments={
                "93208": "maturity",
                "93220": "annual",
                "93232": "maturity",
            }.get(pid),
            floating_payments={
                "93208": "maturity",
                "93220": "annual",
                "93232": "quarterly",
            }.get(pid),
            model_day_count="Act/Act (ISDA)"
            if scope == "explicit_model_template"
            else None,
            model_calendar=("SPFI/MOSCOW" if pid == "93232" else "SPFI/MOSCOW/RUONIA")
            if scope == "explicit_model_template"
            else None,
            model_business_day_rule="Modified Following"
            if scope == "explicit_model_template"
            else None,
            model_stub="Short Initial" if scope == "explicit_model_template" else None,
            model_fixing_lag_bd=0 if scope == "explicit_model_template" else None,
            model_start_lag_bd=1 if scope == "explicit_model_template" else None,
            model_payment_lag_bd=(0 if pid == "93232" else 1)
            if scope == "explicit_model_template"
            else None,
            model_floating_method=(
                "KEYRATE-AVERAGE" if pid == "93232" else "RUONIA-OIS-COMPOUND"
            )
            if scope == "explicit_model_template"
            else None,
            rows=len(raw),
            first_date=min(raw),
            last_date=max(raw),
            rows_before_20250922=sum(d < transition for d in raw),
            meeting_rows=sum(r["meeting_date_flag"] for r in observations.values()),
            source=spec["url"],
            source_file=rel,
        )
    )
assert len(summary) == 57 and sum(r["rows"] for r in summary) == len(table) == 68981
null_fields = (
    "quote_ts",
    "published_ts",
    "start_date",
    "end_date",
    "bid",
    "ask",
    "contributor",
    "collateral",
    "conventions_id",
)
assert all(table[k].null_count == len(table) for k in null_fields)
with (meta / "swaps_contract_audit.csv").open("w", newline="") as file:
    writer = csv.DictWriter(file, fieldnames=summary[0].keys())
    writer.writeheader()
    writer.writerows(summary)
print(Counter(r["pdf_scope"] for r in summary))
for family in sorted({r["family"] for r in summary}):
    group = [r for r in summary if r["family"] == family]
    print(
        family,
        len(group),
        sum(r["rows"] for r in group),
        sum(r["rows_before_20250922"] for r in group),
    )
print("Meeting observations", sum(r["meeting_rows"] for r in summary))
