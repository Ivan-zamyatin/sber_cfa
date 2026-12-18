"""Reconcile published table 4 and explicitly separate incomplete bank coverage."""

import csv
import hashlib
import re
from decimal import Decimal
import openpyxl


def rub(x):
    return round(Decimal(str(x)) * 10**9)


def verify_issues(meta, groups, sector):
    with (meta / "bank_panel_coverage.csv").open() as f:
        stale = {x["date"]: int(x["stale"]) for x in csv.DictReader(f)}
    with (meta / "bank_panel_bounds.csv").open() as f:
        bounds = {x["date"]: int(x["joint_shortfall_rub"]) for x in csv.DictReader(f)}
    audit = []
    formulas = []
    common = {}
    for line in (meta / "bank_panel_issues.sha256").read_text().splitlines():
        sha, name = line.split("  ", 1)
        path = meta.parent / "raw/bank_reports/issues" / name
        assert hashlib.sha256(path.read_bytes()).hexdigest() == sha
        w = openpyxl.load_workbook(path, data_only=True, read_only=True)
        counts = list(w["3"].values)
        t = list(w["4"].values)
        d = str(t[3][15].date())
        assert counts[3][6] == t[3][15] and t[4][17] == "Всего"
        notes = str(list(w["Навигация"].values)) + str(list(w["2"].values))
        assert "ТРАСТ" in notes or "без банка непрофильных активов" in notes
        alg = list(w["Алгоритмы (табл.4)"].values)
        split = next(i for i, r in enumerate(alg) if r[1] == "Итого активов")
        asset = alg[split][3]
        assert "f155." in asset and "30302-30301" in asset
        formulas.append((d, name, "assets", asset))
        for key, part in [
            ("4.1", alg[:split]),
            ("1.1", alg[split:]),
            ("2.1.2", alg[split:]),
        ]:
            (formula,) = [r[3] for r in part if r[1] == key]
            assert re.fullmatch(r"(?:\+\d{5})+", formula)
            assert common.setdefault(key, formula) == formula
            formulas.append((d, name, key, formula))
        assert set(re.findall("317[0-9]{2}", common["1.1"] + common["2.1.2"])) == {
            "31701",
            "31702",
            "31703",
            "31704",
        }
        assert "20313+20314" in common["2.1.2"]
        assert "47817+47818+32401+32402" in common["4.1"]
        a = {r[1]: rub(r[17]) for r in t[6:137] if isinstance(r[17], (float, int))}
        p = {r[1]: rub(r[17]) for r in t[138:] if isinstance(r[17], (float, int))}
        assert a["Итого активов"] == sum(a[str(i)] for i in range(1, 11))
        assert a["4"] == sum(v for k, v in a.items() if str(k).startswith("4."))
        assert p["2.1"] == sum(p["2.1." + str(i)] for i in range(1, 4))
        ref = sector[d]
        vals = [a["Итого активов"], a["4.1"], p["1.1"], p["2.1.2"]]
        assert vals == [
            ref[k]
            for k in (
                "gross_vs_sector_assets",
                "320_323_vs_placed",
                "312_329_vs_cbr",
                "313_316_vs_borrowed",
            )
        ]
        g = [x for x in groups[d].values() if not x["is_bna"]]
        assert len(g) == len(groups[d]) - 1

        def total(k):
            return sum(x[k] or 0 for x in g)

        assert total("section2_liabilities_rub") == 0
        upper = total("funding_joint_proxy_rub") + total(
            "masked_section3_liabilities_rub"
        )
        gap = p["1.1"] + p["2.1.2"] - upper
        assert bounds[d] == max(0, gap)
        audit.append(
            (
                d,
                name,
                counts[4][6],
                len(g),
                stale[d],
                counts[4][6] - len(g) - stale[d],
                counts[4][6] - len(g),
                sum(x["status"] == "masked" for x in g),
                *vals,
                total("section3_overdue_317_rub"),
                upper,
                max(0, gap),
            )
        )
        w.close()
    assert len(audit) == 4
    for key, cols, rows in [
        (
            "issues",
            "date book sector_count panel_ex_bna stale_count count_gap_including_stale count_gap masked sector_assets_rub sector_placed_rub sector_cbr_rub sector_borrowed_rub disclosed_317_rub covered_joint_upper_rub uncovered_min_rub",
            audit,
        ),
        ("formulas", "date book metric formula_text", formulas),
    ]:
        with (meta / f"bank_panel_{key}.csv").open("w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(cols.split())
            writer.writerows(sorted(rows))
    print("Verified table 4:", len(audit))
