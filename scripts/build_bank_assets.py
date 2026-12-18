"""Preserve each published asset measure and validate its local provenance."""

import csv
import hashlib
import io
import math
import zipfile
from collections import Counter
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pyarrow as pa
import pyarrow.parquet as pq

data = Path(__file__).resolve().parents[1] / "data"
archive = data / "raw/bank_assets/bank_assets_csv.zip"
metadata = data / "metadata"
digest = hashlib.sha256(archive.read_bytes()).hexdigest()
assert digest == (metadata / "bank_assets_inputs.sha256").read_text().split()[0]
tz = ZoneInfo("Europe/Moscow")
ingested = datetime.fromtimestamp(archive.stat().st_mtime, tz)
with zipfile.ZipFile(archive) as source:
    assert source.testzip() is None
    files = {
        name: list(csv.DictReader(io.StringIO(source.read(name).decode("utf-8-sig"))))
        for name in source.namelist()
        if name.endswith(".csv")
    }

panel = {
    (row["bank_id"], row["value_date"])
    for row in pq.read_table(
        data / "clean/bank_panel.parquet", columns=["bank_id", "value_date"]
    ).to_pylist()
}
measures = [
    ("form806", "assets_806", "assets_806_k_rub", None),
    ("proxy101", "monthly_proxy_101", "assets_proxy_k_rub", None),
    ("ria_gross", "ria_controls", "gross_proxy_k_rub", None),
    ("ria_net", "ria_controls", "net_proxy_k_rub", None),
    ("bankiros", "bankiros_controls", "assets_current_k_rub", "Текущий период"),
    ("bankiros", "bankiros_controls", "assets_previous_k_rub", "Предыдущий период"),
]
rows = {}
for method, member, field, period_field in measures:
    member += ".csv"
    for record in files[member]:
        regnum = record["regnum"] or None
        assert (regnum is None and method == "bankiros") or (
            regnum and regnum.isascii() and regnum.isdecimal()
        )
        day = date.fromisoformat(record["report_date"]) if not period_field else None
        period = record[period_field] if period_field else None
        published = record.get("publication_date") or None
        publication_date = date.fromisoformat(published) if published else None
        if publication_date:
            assert day <= publication_date
        # The next midnight makes a date-only publication usable after that day.
        available = (
            datetime.combine(publication_date + timedelta(days=1), time.min, tz)
            if publication_date
            else ingested
        )
        value = int(record[field]) * 1000
        assert value >= 0 and record["Источник"].startswith("https://"), (
            member,
            record,
        )
        key = method, regnum or record["Банк"], day, period
        assert key not in rows
        rows[key] = dict(
            series_id=f"bank.assets.{method}",
            method=method,
            regnum=regnum,
            instrument_id=f"REGN:{regnum}" if regnum else None,
            bank_name=record["Банк"],
            report_date=day,
            value_date=day,
            period_label=period,
            zero_assets=value == 0,
            publication_date=publication_date,
            ingested_ts=ingested,
            available_ts=available,
            snapshot_only=publication_date is None,
            value=value,
            assets_rub=value,
            unit="RUB",
            status="reported" if method == "form806" else "proxy",
            source=record["Источник"],
            source_member=member,
            vintage=digest,
            source_rank=int(record["rank_source"])
            if record.get("rank_source")
            else None,
            source_check=record.get("Сверка 806"),
            source_provider=record.get("Поставщик"),
            source_location=record.get("Место в форме"),
            source_exclusion=record.get("Вне ранга") or None,
            source_nko=record.get("НКО_по_источнику"),
            source_note=record.get("Пометка_источника"),
            matches_bank_panel=(regnum, day) in panel if day else None,
        )

expected = dict(form806=349, proxy101=14256, ria_gross=1817, ria_net=1817, bankiros=40)
assert Counter(x["method"] for x in rows.values()) == expected
controls = files["crosscheck_806_101.csv"]
assert len(controls) == len({(r["regnum"], r["report_date"]) for r in controls}) == 243
for r in controls:
    key = r["regnum"], date.fromisoformat(r["report_date"]), None
    official = rows[("form806", *key)]["value"]
    proxy = rows[("proxy101", *key)]["value"]
    assert official == int(r["assets_806_k_rub"]) * 1000
    assert proxy == int(r["assets_proxy_k_rub"]) * 1000
    assert proxy - official == int(r["proxy_minus_806_k_rub"]) * 1000
    assert math.isclose(
        (proxy - official) / official, float(r["relative_gap"]), abs_tol=1e-14
    )

records = list(rows.values())
table = pa.table({k: [r[k] for r in records] for k in records[0]})
for name in ("event_ts", "published_ts"):
    table = table.append_column(
        name, pa.nulls(len(records), pa.timestamp("us", tz=tz.key))
    )
out = data / "clean/bank_assets.parquet"
tmp = out.with_suffix(".tmp")
pq.write_table(table, tmp, compression="zstd")
readback = pq.read_table(tmp)
assert readback.equals(table)
coverage = []
for method in expected:
    subset = [r for r in readback.to_pylist() if r["method"] == method]
    coverage.append(
        (
            method,
            len(subset),
            len({r["report_date"] for r in subset if r["report_date"]}),
            sum(r["publication_date"] is not None for r in subset),
            sum(r["matches_bank_panel"] is True for r in subset),
        )
    )
assert coverage[0][-1] == 284 and coverage[1][-1] == 14130
with (metadata / "bank_assets_coverage.csv").open("w", newline="") as file:
    writer = csv.writer(file)
    writer.writerow(["method", "rows", "dates", "dated_publications", "panel_matches"])
    writer.writerows(coverage)
tmp.replace(out)
print(coverage)
