"""Form 0409101 snapshot. Requires libarchive tar and PyArrow."""

import csv, json, hashlib
from pathlib import Path
from datetime import datetime, date
from zoneinfo import ZoneInfo
from decimal import Decimal
import pyarrow as pa
import pyarrow.parquet as pq
import zipfile, subprocess, collections


def db(b, mask):
    p = subprocess.run(
        ["tar", "-xOf", "-", mask], input=b, capture_output=True, check=True
    ).stdout
    n = int.from_bytes(p[4:8], "little")
    h = int.from_bytes(p[8:10], "little")
    w = int.from_bytes(p[10:12], "little")
    fields = []
    i = 1
    for j in range(32, h, 32):
        if p[j] == 13:
            break
        k = p[j : j + 11].split(b"\0")[0].decode()
        s = p[j + 16]
        fields.append((k, i, i + s))
        i += s
    assert i == w and len(p) >= h + n * w
    for j in range(h, h + n * w, w):
        if p[j] == 32:
            yield {
                k: p[j + x : j + y].strip(b" \x00").decode("cp866")
                for k, x, y in fields
            }


D = Path(__file__).resolve().parents[1] / "data"
M = D / "metadata"
R = D / "raw/bank_reports"
out = D / "clean/bank_panel.parquet"
tz = ZoneInfo("Europe/Moscow")
z = {}
for f in json.loads((M / "manifest.json").read_text())["files"]:
    path = D / f["path"]
    if path.parent != R:
        continue
    assert hashlib.sha256(path.read_bytes()).hexdigest() == f["sha256"]
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            for k in archive.namelist():
                if k.endswith(".rar"):
                    assert k not in z
                    z[k] = (
                        archive.read(k),
                        datetime.fromtimestamp(path.stat().st_mtime, tz),
                    )
    else:
        periods = list(csv.DictReader(path.open(encoding="utf-8-sig"), delimiter=";"))
assert len(periods) == 60 and len(z) == 45
groups = {
    "312": ("2", "cbr_312", "312"),
    "329": ("2", "cbr_329", "329"),
    "31.1": ("2", "borrowed_loans", "313 314"),
    "31.2": ("2", "borrowed_other", "315 316"),
    "32.1": ("1", "placed_loans", "320 321"),
    "32.2": ("1", "placed_other", "322 323"),
}
rows = []
coverage = []
mapping = set()
details = []
stale = []
for period in periods:
    d = date.fromisoformat(period["отчётная дата"])
    k = period["файл"]
    audit = dict(
        date=d, status=period["статус"], banks=0, stale=0, masked=0, rub_detail=0
    )
    coverage.append(audit)
    if not k:
        assert date(2022, 3, 1) <= d <= date(2023, 5, 1)
        continue
    b, stamp = z.pop(k)
    assert hashlib.sha256(b).hexdigest() == period["SHA256"] and len(b) == int(
        period["байт"]
    )
    banks = {x["REGN"]: x for x in db(b, "*N1.*")}
    labels = {x["NUM_SC"]: x["NAME"] for x in db(b, "NAMES.*") if x["PLAN"] == "А"}
    ledger = collections.defaultdict(dict)
    for x in db(b, "*B1.*"):
        if x["PLAN"] != "А":
            continue
        r = x["REGN"]
        key = x["A_P"], x["NUM_SC"]
        assert key not in ledger[r] and key[0] in "12", (k, r, key)
        ledger[r][key] = x
    assert banks.keys() == ledger.keys(), (k, banks.keys() ^ ledger.keys())
    batch = []
    for r, book in sorted(ledger.items()):
        (dt,) = {x["DT"] for x in book.values()}
        amounts = {}
        for key, x in book.items():
            v = Decimal(x["IITG"]) * 1000
            assert v == int(v)
            amounts[key] = int(v)
        assets = amounts["1", "ITGAP"]
        for s in "12":
            assert (
                assets
                == amounts[s, "ITGAP"]
                == sum(
                    v for (side, c), v in amounts.items() if side == s and c != "ITGAP"
                )
            ), (k, r, s, assets)
        if dt != d.strftime("%Y%m%d"):
            assert dt < d.strftime("%Y%m%d")
            stale.append((d, r, dt, assets))
            audit["stale"] += 1
            continue
        masked = any("X" in c for s, c in book)
        detail = not masked and d.year <= 2022
        audit["masked"] += masked
        audit["rub_detail"] += detail
        assert assets >= 0
        if not assets:
            assert not any(amounts.values()), (d, r)
        assert all(("X" in c) == masked for _, c in book if c != "ITGAP")
        if not masked:
            assert all(bool(x["IR"]) == detail for x in book.values()), (d, r)
            if not detail:
                assert all(
                    c in groups
                    or not c.startswith(
                        (
                            "31.",
                            "32.",
                            "312",
                            "313",
                            "314",
                            "315",
                            "316",
                            "320",
                            "321",
                            "322",
                            "323",
                        )
                    )
                    for _, c in book
                )
        row = dict(
            zero_balance=assets == 0,
            value_date=d,
            bank_id=r,
            bank_name=banks[r]["NAME_B"],
            instrument_id="REGN:" + r,
            series_id="form101.assets_gross",
            value=assets,
            unit="RUB",
            assets_gross_rub=assets,
            status="masked" if masked else "detail" if detail else "aggregate",
            source=period["источник"],
            vintage=period["SHA256"],
            available_ts=stamp,
            ingested_ts=stamp,
            snapshot_only=True,
        )
        for code, (s, name, prefixes) in groups.items():
            keys = [
                (side, c)
                for side, c in book
                if side == s and (c[:3] in prefixes.split() if detail else c == code)
            ]
            row[name + "_all_rub"] = (
                None if masked else sum(amounts[key] for key in keys)
            )
            if not detail:
                if not masked:
                    mapping.add((d, code, s, name, prefixes, "aggregate"))
                continue
            rub = 0
            for key in keys:
                c = key[1]
                assert len(c) == 5 and c.isdigit()
                x = book[key]
                v = int(x["IR"]) * 1000
                assert v + int(x["IV"]) * 1000 == amounts[key]
                mapping.add((d, c, s, name, c[:3], labels[c]))
                principal = int(c[-2:]) <= 10 or name.startswith("cbr_")
                if principal:
                    rub += v
                residence = (
                    "cbr"
                    if name.startswith("cbr_")
                    else (
                        "nonresident"
                        if c[:3] in ("314", "316", "321", "323")
                        else "resident"
                    )
                )
                details.append((d, r, c, name, residence, labels[c], v, principal))
                if principal and not name.startswith("cbr_"):
                    field = name.split("_")[0] + "_" + residence + "_rub"
                    row[field] = row.get(field, 0) + v
            row[name + "_rub"] = rub
        if detail:
            row["cbr_rub"] = row["cbr_312_rub"] + row["cbr_329_rub"]
            row["cbr_deposits_312_rub"] = sum(
                int(x["IR"]) * 1000
                for (side, c), x in book.items()
                if side == "2"
                and c.startswith("312")
                and "депозит" in labels[c].lower()
            )
            row["corr_cbr_rub"] = int(book.get(("1", "30102"), {"IR": 0})["IR"]) * 1000
            mapping.add((d, "30102", "1", "corr_cbr", "301", labels["30102"]))
            for name in ("borrowed", "placed"):
                for loc in ("resident", "nonresident"):
                    row.setdefault(name + "_" + loc + "_rub", 0)
                row[name + "_rub"] = row[name + "_loans_rub"] + row[name + "_other_rub"]
            denom = row["cbr_rub"] + row["borrowed_rub"]
            row["cbr_share"] = row["cbr_rub"] / denom if denom else None
            row["net_lending_to_assets"] = (
                (row["placed_rub"] - row["borrowed_rub"]) / assets if assets else None
            )
        row["assets_ex303_rub"] = (
            None
            if masked
            else assets
            - sum(
                v
                for (side, c), v in amounts.items()
                if side == "1" and c.startswith("303")
            )
        )
        row["masked_section3_liabilities_rub"] = (
            amounts.get(("2", "3XXXX"), 0) if masked else None
        )
        row["masked_section3_assets_rub"] = (
            amounts.get(("1", "3XXXX"), 0) if masked else None
        )
        row["cbr_all_rub"] = (
            None if masked else row["cbr_312_all_rub"] + row["cbr_329_all_rub"]
        )
        for code in ("303", "706", "707", "708"):
            row["asset_" + code + "_rub"] = (
                None
                if masked
                else sum(
                    v
                    for (side, c), v in amounts.items()
                    if side == "1" and c.startswith(code)
                )
            )
        row["is_bna"] = r == "3279"
        row["section3_overdue_317_rub"] = (
            None
            if masked
            else sum(
                v
                for (side, c), v in amounts.items()
                if side == "2" and c.startswith("317")
            )
        )
        row["section2_liabilities_rub"] = sum(
            v for (side, c), v in amounts.items() if side == "2" and c.startswith("2")
        )
        row["funding_joint_proxy_rub"] = (
            None
            if masked
            else (
                row["cbr_all_rub"]
                + row["borrowed_loans_all_rub"]
                + row["borrowed_other_all_rub"]
                + row["section3_overdue_317_rub"]
            )
        )
        row["asset_measure"] = "gross_ITGAP"
        batch.append(row)
    audit["banks"] = len(batch)
    audit["zero_balance"] = sum(x["zero_balance"] for x in batch)
    audit["assets_gross_rub"] = sum(x["value"] for x in batch)
    for rank, row in enumerate(sorted(batch, key=lambda x: -x["value"]), 1):
        row["gross_rank"] = rank if row["value"] else None
        rows.append(row)
assert not z and len(rows) == len({(r["bank_id"], r["value_date"]) for r in rows})


def save(name, header, items):
    with (M / ("bank_panel_" + name + ".csv")).open(
        "w", newline="", encoding="utf8"
    ) as f:
        w = csv.writer(f)
        w.writerow(header.split())
        w.writerows(items)


from bank_supplement import enrich

enrich(rows, R / "supplement", M, db, save, tz)
schema = pa.Table.from_pylist(
    rows,
    schema=pa.schema(
        [
            (key, pa.array([r.get(key) for r in rows]).type)
            for key in dict.fromkeys(k for r in rows for k in r)
        ]
        + [
            ("published_ts", pa.timestamp("us", tz=tz.key)),
            ("event_ts", pa.timestamp("us", tz=tz.key)),
        ]
    ),
)
tmp = out.with_suffix(".tmp")
pq.write_table(schema, tmp, compression="zstd")
assert pq.read_table(tmp).equals(schema)


save("accounts", "date code side group parent description", sorted(mapping))
save("detail", "date bank_id code group residence account_label rub included", details)
save("stale", "archive_date bank_id actual_dt assets_gross_rub", stale)
fields = list(coverage[0])
save("coverage", " ".join(fields), ([x.get(k) for k in fields] for x in coverage))
tmp.replace(out)
print(len(rows), len(stale), collections.Counter(x["status"] for x in rows))
