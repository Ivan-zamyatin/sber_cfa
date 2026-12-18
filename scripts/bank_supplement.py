"""Form 123 and independent sector controls for bank_panel."""

from datetime import datetime
import hashlib
from collections import defaultdict, Counter
import openpyxl


def enrich(rows, folder, meta, db, save, tz):
    inputs = {}
    for line in (meta / "bank_panel_inputs.sha256").read_text().splitlines():
        sha, name = line.split("  ", 1)
        path = folder / name
        assert hashlib.sha256(path.read_bytes()).hexdigest() == sha
        inputs[path] = sha
    batches = defaultdict(list)
    for row in rows:
        batches[row["value_date"]].append(row)
    assert len(inputs) == 48 and len(batches) == 45
    gaps = []
    summary = []
    for d, batch in batches.items():
        dt = d.strftime("%Y%m%d")
        path = folder / f"123-{dt}.rar"
        stamp = datetime.fromtimestamp(path.stat().st_mtime, tz)
        b = path.read_bytes()
        labels = [x["C2_1"] for x in db(b, "*123N.*") if x["C1"] == "000"]
        assert len(labels) == 1 and labels[0].startswith(
            "Собственные средства (капитал), итого"
        )
        reports = list(db(b, "*123B.*"))
        banks = {x["REGN"]: x for x in reports}
        assert len(banks) == len(reports)
        values = {}
        for x in db(b, "*123D.*"):
            if x["C1"] == "000":
                r = x["REGN"]
                assert r not in values and r in banks
                values[r] = int(x["C3"]) * 1000
        ids = {x["bank_id"] for x in batch}
        for r, v in banks.items():
            assert v["DT"] <= dt
            if r not in ids:
                gaps.append((d, r, v["NAME_B"], v["DT"], "outside_101"))
        for x in batch:
            r = x["bank_id"]
            actual = banks.get(r, {}).get("DT")
            status = (
                "missing"
                if not actual
                else "stale"
                if actual != dt
                else "no_000"
                if r not in values
                else "matched"
            )
            x.update(
                capital_status=status,
                capital_rub=values[r] if status == "matched" else None,
                capital_source="https://www.cbr.ru/vfs/credit/forms/" + path.name,
                capital_vintage=inputs[path],
            )
            if status != "matched":
                gaps.append((d, r, x["bank_name"], actual, status))
            for key in ("available_ts", "ingested_ts"):
                x[key] = max(x[key], stamp)
        n = Counter(x["capital_status"] for x in batch)
        total = sum(x["capital_rub"] or 0 for x in batch)
        assert total == sum(
            v for r, v in values.items() if r in ids and banks[r]["DT"] == dt
        )
        summary.append(
            (
                d,
                len(batch),
                len(banks),
                n["matched"],
                n["missing"],
                n["stale"],
                n["no_000"],
                total,
            )
        )
    checks = []
    for path in sorted(inputs):
        if path.suffix != ".xlsx":
            continue
        w = openpyxl.load_workbook(path, read_only=True, data_only=True)
        new = len(w.sheetnames) == 10
        assert len(w.sheetnames) in (10, 13)
        a, p = [list(w[s].values) for s in ("Активы - всего", "Пассивы - всего")]

        def dates(sheet):
            return {
                v.date(): i
                for i, v in enumerate(sheet[3 if new else 1])
                if isinstance(v, datetime)
            }

        da, dp = dates(a), dates(p)
        count = 0
        for d, batch in batches.items():
            if d not in da:
                continue
            count += 1

            def rub(sheet, num):
                v = sheet[num - 1][(da if sheet is a else dp)[d]]
                return round(v * 1e9) if isinstance(v, (float, int)) else None

            assets = rub(a, 137 if new else 61)
            liabilities = rub(p, 80 if new else 54)
            assert assets and liabilities

            def panel(*keys):
                vals = [x[k] for x in batch for k in keys if x.get(k) != None]
                return sum(vals) if vals else None

            for metric, observed, reference in [
                ("sector_balance", assets, liabilities),
                ("gross_vs_sector_assets", panel("assets_gross_rub"), assets),
                ("312_vs_cbr", panel("cbr_312_all_rub"), rub(p, 7 if new else 4)),
                ("312_329_vs_cbr", panel("cbr_all_rub"), rub(p, 7 if new else 4)),
                (
                    "313_316_vs_borrowed",
                    panel("borrowed_loans_all_rub", "borrowed_other_all_rub"),
                    rub(p, 13 if new else 7),
                ),
                (
                    "320_323_vs_placed",
                    panel("placed_loans_all_rub", "placed_other_all_rub"),
                    rub(a, 17 if new else 14),
                ),
                ("30102_vs_corr", panel("corr_cbr_rub"), rub(a, 11 if new else 8)),
            ]:
                delta = (
                    observed - reference
                    if observed != None and reference != None
                    else None
                )
                checks.append((d, path.name, metric, observed, reference, delta))
        print(path.name, count)
        w.close()
    assert len({x[0] for x in checks}) == 45
    print(Counter(x[-1] for x in gaps), Counter(x["capital_status"] for x in rows))
    save("capital", "date n101 n123 matched missing stale no_000 capital_rub", summary)
    save("capital_gaps", "date bank_id bank_name actual_dt reason", gaps)
    save("sector", "date book metric observed_rub reference_rub delta_rub", checks)
