"""Build the rc2 overnight candidate from rc1 and dated CBR/MOEX additions."""

import csv
import hashlib
import json
from datetime import date, datetime
from decimal import Decimal
from io import StringIO
from pathlib import Path
from zipfile import ZipFile

import pyarrow as pa
import pyarrow.parquet as pq

from echo import DataStore

INPUT = Path("new_data3")
OUT = Path("data/rc2")
RUONIA = "ruonia_cbr_daily_2019-2026.csv"
RATES = dict(
    ruonia="ruonia_pct",
    min_rate="min_pct",
    q25="p25_pct",
    q75="p75_pct",
    max_rate="max_pct",
)
DEC_FIELDS = {"rusfar_on": "RUSFAR", "rusfar_1m": "RUSFAR1M"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def csv_rows(data):
    return list(csv.DictReader(StringIO(data.decode("utf-8-sig"))))


def scaled(value, factor):
    return Decimal(value) * factor if value else None


def build():
    store = DataStore()
    old = store.load("overnight")
    rows = {r["trade_date"]: r for r in old.to_pylist()}
    inputs = {}

    def read(name):
        data = (INPUT / name).read_bytes()
        inputs[name] = hashlib.sha256(data).hexdigest()
        return data

    import io

    source = read(RUONIA)
    with ZipFile(io.BytesIO(read("RUONIA_CBR_publication_2019-2026.zip"))) as archive:
        require(source == archive.read(RUONIA), "RUONIA copies differ")
        xml = {
            r["rate_date"]: r
            for r in csv_rows(archive.read("ruonia_cbr_xml_reconciliation.csv"))
        }

    officials = csv_rows(source)
    require(
        len(officials) == len({r["rate_date"] for r in officials}) == len(xml) == 1953,
        "RUONIA coverage",
    )
    matched = set()
    changed = set()
    for r in officials:
        d = date.fromisoformat(r["rate_date"])
        pub = date.fromisoformat(r["publication_date"])
        status = {"": None, "Стандартный": "standard", "Резервный": "fallback"}[
            r["calculation_status"]
        ]
        x = xml[r["rate_date"]]
        updated = datetime.fromisoformat(x["DateUpdate"])
        require(d < pub == updated.date(), d)
        r_fields = {
            key: (
                float(v) if (v := scaled(r[col], Decimal(".01"))) is not None else None
            )
            for key, col in RATES.items()
        }
        volume = scaled(r["deal_volume_bn_rub"], 10**9)
        require(volume is None or volume == int(volume) > 0, d)
        r_fields.update(
            volume_rub=int(volume) if volume is not None else None,
            n_trades=int(r["deals_count"]) if r["deals_count"] else None,
            n_banks=int(r["participants_count"]) if r["participants_count"] else None,
        )
        require(Decimal(x["ruo"]) == Decimal(r["ruonia_pct"]), d)
        if status == "standard":
            require(
                r_fields["min_rate"]
                <= r_fields["q25"]
                <= r_fields["q75"]
                <= r_fields["max_rate"]
                and r_fields["min_rate"] <= r_fields["ruonia"] <= r_fields["max_rate"]
                and 0 < r_fields["n_banks"] <= 2 * r_fields["n_trades"],
                d,
            )
        if d in rows:
            current = rows[d]
            require(
                all(current[k] == v for k, v in r_fields.items())
                and current["ruonia_update_ts"].date() == pub,
                f"RC overlap {d}",
            )
            require(
                {None: None, 0: "standard", 1: "fallback"}[current["status_xml"]]
                == status,
                d,
            )
            matched.add(d)
        else:
            policy = [
                p
                for p in store.load("policy").to_pylist()
                if p["effective_date"]
                and p["effective_date"] <= d
                and p["announced_rate"] is not None
            ]
            last = max(policy, key=lambda p: p["effective_date"])
            current = rows[d] = dict(
                trade_date=d,
                value_date=d,
                key_rate=last["announced_rate"],
                corridor_low=last["corridor_low"],
                corridor_high=last["corridor_high"],
                **r_fields,
                value=r_fields["ruonia"],
                ruonia_update_ts=updated,
                outside_corridor=not last["corridor_low"]
                <= r_fields["ruonia"]
                <= last["corridor_high"],
                series_id="cbr.ruonia",
                instrument_id="RUONIA",
                status="snapshot_only",
                unit="annual_decimal",
                source="CBR.RUONIA.dynamics|CBR.policy",
            )
        current.update(ruonia_publication_date=pub, ruonia_calculation_status=status)
        changed.add(d)
    require(len(matched) == 1951, "Missing rc1 RUONIA")

    dates = []
    for field, code in DEC_FIELDS.items():
        doc = json.loads(
            read(f"{code}_2026-12-01_2026-12-15.json"), parse_float=Decimal
        )
        history = doc["history"]
        bydate = {}
        for values in history["data"]:
            r = dict(zip(history["columns"], values, strict=True))
            d = date.fromisoformat(r["TRADEDATE"])
            require(
                r["SECID"] == code
                and r["BOARDID"] == "MMIX"
                and d not in bydate
                and date(2026, 12, 1) <= d <= date(2026, 12, 15)
                and r["CLOSE"] > 0,
                d,
            )
            bydate[d] = float(Decimal(r["CLOSE"]) / 100)
        require(len(bydate) == 11, code)
        dates.append(set(bydate))
        for d, v in bydate.items():
            require(rows[d].get(field) is None, f"Existing {field} {d}")
            rows[d][field] = v
            rows[d]["source"] += f"|MOEX.{code}"
            changed.add(d)
    require(dates[0] == dates[1] and dates[0] <= changed, "December session mismatch")
    for d in changed:
        rows[d].update(vintage="2026-12-16", available_ts=None, ingested_ts=None)
    schema = old.schema.append(pa.field("ruonia_publication_date", pa.date32())).append(
        pa.field("ruonia_calculation_status", pa.string())
    )
    schema = schema.with_metadata(
        {
            **(schema.metadata or {}),
            b"dataset_version": b"1.0-rc2",
            b"availability": b"Snapshot only. Updated rows have no verified row timestamp. RUONIA publication date is day precision.",
        }
    )
    t = pa.Table.from_pylist([rows[d] for d in sorted(rows)], schema=schema)
    require(t.shape == (1969, 32), "candidate dimensions")
    require(
        [len(t) - t[k].null_count for k in ("ruonia", "rusfar_on", "rusfar_1m")]
        == [1953, 1873, 1864],
        "candidate coverage",
    )
    require(
        sum(v is True for v in t["outside_corridor"].to_pylist()) == 4, "corridor flags"
    )
    require(
        all(
            r["value"] == r["ruonia"]
            and r["corridor_low"] < r["key_rate"] < r["corridor_high"]
            for r in t.to_pylist()
        ),
        "rate units/corridor",
    )
    return t, inputs


if __name__ == "__main__":
    table, inputs = build()
    OUT.mkdir(exist_ok=True)
    file = OUT / "overnight.parquet"
    temporary = file.with_suffix(".tmp")
    pq.write_table(table, temporary, compression="zstd")
    require(pq.read_table(temporary).equals(table, check_metadata=True), "round trip")
    temporary.replace(file)
    manifest_path = OUT / "manifest.json"
    manifest = (
        json.loads(manifest_path.read_text())
        if manifest_path.exists()
        else dict(version="1.0-rc2", tables={}, input_sha256={})
    )
    manifest["tables"][file.name] = dict(
        rows=len(table),
        columns=table.num_columns,
        sha256=hashlib.sha256(file.read_bytes()).hexdigest(),
    )
    manifest["input_sha256"].update(inputs)
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(manifest)
