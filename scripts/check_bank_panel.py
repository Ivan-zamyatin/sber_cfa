"""Independent readback with fixed-width ASCII keys and signed Form 123 values."""

import csv
from collections import defaultdict, Counter
from pathlib import Path
import subprocess
import pyarrow.parquet as pq

D = Path(__file__).resolve().parents[1] / "data"
M = D / "metadata"


def records(path, kind, columns):
    b = subprocess.check_output(["tar", "-xOf", str(path), "*123" + kind + ".*"])
    h = int.from_bytes(b[8:10], "little")
    size = int.from_bytes(b[10:12], "little")
    offsets = {}
    start = 1
    for pos in range(32, h - 1, 32):
        name = b[pos : pos + 11].split(bytes(1))[0].decode()
        end = start + b[pos + 16]
        offsets[name] = slice(start, end)
        start = end
    assert start == size
    for i in range(h, len(b) - size + 1, size):
        rec = b[i : i + size]
        if rec[:1] == b" ":
            yield tuple(rec[offsets[c]].strip(b" \x00").decode() for c in columns)


def metadata(tag):
    with (M / f"bank_panel_{tag}.csv").open() as f:
        return list(csv.DictReader(f))


groups = defaultdict(dict)
for x in pq.read_table(D / "clean/bank_panel.parquet").to_pylist():
    group = groups[str(x["value_date"])]
    assert x["bank_id"] not in group
    group[x["bank_id"]] = x
assert len(groups) == 45
assert Counter(
    (x["archive_date"], x["bank_id"], x["actual_dt"]) for x in metadata("stale")
) == Counter(
    (x["date"], x["bank_id"], x["actual_dt"])
    for x in metadata("capital_gaps")
    if x["reason"] == "outside_101"
)
flags = Counter()
for date, g in groups.items():
    dt = date.replace("-", "")
    path = D / "raw/bank_reports/supplement" / f"123-{dt}.rar"
    dates = dict(records(path, "B", ["REGN", "DT"]))
    caps = {
        r: int(v) * 1000
        for r, k, v in records(path, "D", ["REGN", "C1", "C3"])
        if k == "000" and dates[r] == dt
    }
    assert caps.keys() <= g.keys()
    for r, x in g.items():
        v = caps.get(r)
        assert v == x["capital_rub"] and (v is None) == (
            x["capital_status"] == "missing"
        )
        flags[
            "missing" if v is None else "negative" if v < 0 else "matched_nonnegative"
        ] += 1
        if x["status"] != "detail":
            assert x.get("borrowed_rub") is None and x.get("corr_cbr_rub") is None
        if x["status"] == "masked":
            assert x["cbr_all_rub"] is None
sector = defaultdict(dict)
old = {}
for x in metadata("sector"):
    d = x["date"]
    if x["metric"] == "sector_balance":
        assert int(x["delta_rub"]) == 0
    if "20с.xlsx" in x["book"]:
        sector[d][x["metric"]] = int(x["reference_rub"])
    if "do_2024" in x["book"] and x["metric"] == "312_329_vs_cbr":
        old[d] = int(x["reference_rub"])
assert len(old) == 11 and set(sector) == set(groups)
assert round(groups["2026-01-01"]["3279"]["cbr_all_rub"] / 1e9, 1) == 1290.2
checks = []
assets = []
for d, g in sorted(groups.items()):
    trust = g["3279"]["cbr_all_rub"]
    if d in old:
        assert old[d] - sector[d]["312_329_vs_cbr"] == trust
    population = [x for r, x in g.items() if r != "3279"]

    def total(*keys):
        return sum(x.get(k) or 0 for x in population for k in keys)

    for x in population + [g["3279"]]:
        if x["status"] != "masked":
            assert x["cbr_all_rub"] == x["cbr_312_all_rub"] + x["cbr_329_all_rub"]
        if x["status"] == "detail":
            v = x["cbr_312_rub"] + x["cbr_329_rub"]
            assert x["cbr_rub"] == v
            den = v + x["borrowed_rub"]
            assert x["cbr_share"] == (v / den if den else None)
    a = total("masked_section3_assets_rub")
    p = total("masked_section3_liabilities_rub")
    ref = sector[d]
    c = ref["312_329_vs_cbr"] - total("cbr_all_rub")
    b = ref["313_316_vs_borrowed"] - total(
        "borrowed_loans_all_rub", "borrowed_other_all_rub"
    )
    l = ref["320_323_vs_placed"] - total("placed_loans_all_rub", "placed_other_all_rub")
    corr = (
        ref["30102_vs_corr"] - total("corr_cbr_rub")
        if any(x["status"] == "detail" for x in population)
        else None
    )
    assert 0 <= c <= p
    overdue = total("section3_overdue_317_rub")
    metal_bound = total("section2_liabilities_rub")
    shortfall = max(0, c + b - p - overdue - metal_bound)
    assert (
        total("funding_joint_proxy_rub")
        == total("cbr_all_rub", "borrowed_loans_all_rub", "borrowed_other_all_rub")
        + overdue
    )
    checks.append(
        (
            d,
            len(g),
            ";".join(
                sorted(x["bank_id"] for x in population if x["status"] == "masked")
            ),
            old.get(d),
            trust,
            total("cbr_312_all_rub"),
            total("cbr_329_all_rub"),
            ref["312_329_vs_cbr"],
            c,
            b,
            p,
            shortfall == 0,
            l,
            corr,
            a,
            l + (corr or 0) <= a,
            overdue,
            metal_bound,
            shortfall,
        )
    )
    gross = total("assets_gross_rub")
    parts = [total("asset_" + k + "_rub") for k in ("303", "706", "707", "708")]
    residual = gross - sum(parts)
    assets.append(
        (
            d,
            gross,
            *parts,
            residual,
            ref["gross_vs_sector_assets"],
            residual - ref["gross_vs_sector_assets"],
        )
    )
for file, columns, rows in [
    (
        "bounds",
        "date n101 masked_regn prior_series_rub trust_rub ex_trust_312_rub ex_trust_329_rub sector_cbr_rub gap_cbr_rub gap_borrowed_rub masked_passive3_rub joint_passive_possible gap_placed_rub gap_corr_rub masked_active3_rub joint_active_possible disclosed_317_rub section2_passive_bound_rub joint_shortfall_rub",
        checks,
    ),
    (
        "assets",
        "date gross_ex_trust_rub disclosed_303_rub disclosed_706_rub disclosed_707_rub disclosed_708_rub diagnostic_residual_rub sector_assets_rub delta_rub",
        assets,
    ),
]:
    with (M / f"bank_panel_{file}.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(columns.split())
        writer.writerows(rows)
print(flags, checks[-1], assets[-1])
print([r[0] for r in checks if not r[11] or not r[15]])

from bank_issues import verify_issues

verify_issues(M, groups, sector)
