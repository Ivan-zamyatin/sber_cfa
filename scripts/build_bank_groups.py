"""Reproduce the fixed and publication-aware bank cohorts."""

import csv
import hashlib
import io
import zipfile
from collections import Counter
from datetime import date
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

data = Path(__file__).resolve().parents[1] / "data"
meta = data / "metadata"
archive = data / "raw/bank_assets/bank_assets_csv.zip"
digest = hashlib.sha256(archive.read_bytes()).hexdigest()
assert digest == (meta / "bank_assets_inputs.sha256").read_text().split()[0]
with zipfile.ZipFile(archive) as source:
    assert source.testzip() is None

    def read(name):
        return list(
            csv.DictReader(io.StringIO(source.read(name + ".csv").decode("utf-8-sig")))
        )

    fixed = read("fixed_groups")
    candidates = read("monthly_asof_candidates")
    months = read("month_coverage")

assets = pq.read_table(data / "clean/bank_assets.parquet").to_pylist()
panel = {
    (r["bank_id"], r["value_date"])
    for r in pq.read_table(
        data / "clean/bank_panel.parquet", columns=["bank_id", "value_date"]
    ).to_pylist()
}
as_date = date.fromisoformat
first, last = as_date("2021-12-01"), as_date("2026-11-01")
baseline = as_date("2021-10-01")
ria = sorted(
    (
        r
        for r in assets
        if r["method"] == "ria_net"
        and r["report_date"] == baseline
        and r["regnum"] != "3279"
        and "НКО" not in r["bank_name"].upper()
    ),
    key=lambda r: (-r["assets_rub"], r["regnum"]),
)
assert len(fixed) == 10
for rank, (r, claim) in enumerate(zip(ria, fixed), 1):
    assert (r["regnum"], r["assets_rub"], r["publication_date"]) == (
        claim["regnum"],
        int(claim["net_proxy_k_rub"]) * 1000,
        as_date(claim["publication_date"]),
    )
    assert r["publication_date"] < first
    assert (rank, int(rank <= 5), 1) == tuple(
        int(claim[k]) for k in ("rank_net_proxy", "top5_fixed", "top10_fixed")
    )

form806 = [
    r
    for r in assets
    if r["method"] == "form806" and not r["source_exclusion"] and r["publication_date"]
]
quarters = sorted({r["report_date"] for r in form806}, reverse=True)
core = {"1481", "1000", "354", "1326", "3251"}
rows = []
coverage = []
seen = 0


def append(method, month, r, rank, universe):
    rows.append(
        dict(
            group_method=method,
            month_start=month,
            regnum=r["regnum"],
            bank_name=r["bank_name"],
            report_date=r["report_date"],
            publication_date=r["publication_date"],
            available_ts=r["available_ts"],
            rank_observed=rank,
            top5=rank <= 5,
            top10=rank <= 10,
            assets_rub=r["assets_rub"],
            eligible_count=universe,
            matches_bank_panel=(r["regnum"], month) in panel,
            source=r["source"],
            vintage=digest,
        )
    )


for report in months:
    month = as_date(report["month_start"])
    ranked = []
    for q in quarters:
        lag = (month.year - q.year) * 12 + month.month - q.month
        if not 0 <= lag <= 6:
            continue
        eligible = [
            r
            for r in form806
            if r["report_date"] == q and r["publication_date"] < month
        ]
        if len(eligible) >= 10 and core <= {r["regnum"] for r in eligible}:
            ranked = sorted(eligible, key=lambda r: (-r["assets_rub"], r["regnum"]))
            break
    claims = [r for r in candidates if r["month_start"] == str(month)]
    assert len(claims) == (10 if ranked else 0), (month, len(ranked))
    assert int(report["n_asof_universe"]) == len(ranked), month
    assert report["source_q_date"] == (str(ranked[0]["report_date"]) if ranked else "")
    for rank, (r, claim) in enumerate(zip(ranked, claims), 1):
        assert (
            r["regnum"],
            str(r["report_date"]),
            str(r["publication_date"]),
            r["assets_rub"],
            rank,
            rank <= 5,
            True,
            len(ranked),
            lag,
        ) == (
            claim["regnum"],
            claim["source_q_date"],
            claim["publication_date"],
            int(claim["assets_806_k_rub"]) * 1000,
            int(claim["rank_observed"]),
            bool(int(claim["top5_candidate"])),
            bool(int(claim["top10_candidate"])),
            int(claim["n_known"]),
            int(claim["lag_months"]),
        ), month
        seen += 1
        if first <= month <= last:
            append("dynamic_806", month, r, rank, len(ranked))
    if first <= month <= last:
        for rank, r in enumerate(ria[:10], 1):
            append("fixed_ria", month, r, rank, len(ria))
        coverage.append(
            (
                month,
                len(ranked),
                sum((r["regnum"], month) in panel for r in ria[:10]),
                sum((r["regnum"], month) in panel for r in ranked[:10]),
            )
        )
assert seen == len(candidates) == 140 and len(coverage) == 60
assert Counter(r["group_method"] for r in rows) == {
    "fixed_ria": 600,
    "dynamic_806": 130,
}
assert len({(r["group_method"], r["month_start"], r["regnum"]) for r in rows}) == len(
    rows
)
table = pa.Table.from_pylist(rows)
out = data / "clean/bank_groups.parquet"
tmp = out.with_suffix(".tmp")
pq.write_table(table, tmp, compression="zstd")
assert pq.read_table(tmp).equals(table)
with (meta / "bank_groups_coverage.csv").open("w", newline="") as file:
    writer = csv.writer(file)
    writer.writerow(
        [
            "month_start",
            "dynamic_eligible",
            "fixed_panel_matches",
            "dynamic_panel_matches",
        ]
    )
    writer.writerows(coverage)
tmp.replace(out)
print(Counter(r[2] for r in coverage), Counter(r[3] for r in coverage if r[1]))
