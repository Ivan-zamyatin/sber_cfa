"""Extend rc1 with independently reconciled ROISfix archive observations."""

import csv
import hashlib
import io
import json
import re
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from html import unescape
from pathlib import Path
from zipfile import ZipFile

import pyarrow as pa
import pyarrow.parquet as pq

from echo import DataStore

INPUT = Path("new_data3")
OUT = Path("data/rc2")
ARCHIVE = "ROISfix_block_VII_2011-2026.zip"
LONG = "roisfix_daily_long.csv"
TENORS = ("1W", "2W", "1M", "2M", "3M", "6M", "1Y", "2Y")
URLS = {
    "NFA": "https://roisfix.ru/archive",
    "CBR": "https://www.cbr.ru/archive/db/roisfix/",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def decimal(text):
    text = "".join(unescape(text).split()).replace(",", ".")
    return Decimal(text) if re.fullmatch(r"-?\d+(?:\.\d+)?", text) else None


def source_points(archive):
    nfa, cbr = {}, {}
    for name in sorted(p for p in archive.namelist() if p.startswith("raw/nfa_")):
        stream = io.StringIO(archive.read(name).decode("cp1251"))
        reader = csv.reader(stream, delimiter=";")
        next(reader)
        terms = next(reader)[1:]
        require(set(filter(None, terms)) <= set(TENORS), name)
        for row in reader:
            if not row or not row[0]:
                continue
            d = datetime.strptime(row[0], "%d-%m-%Y").date()
            for tenor, text in zip(terms, row[1:]):
                if tenor:
                    v = decimal(text)
                    require(nfa.setdefault((d, tenor), v) == v, (name, d, tenor))
    markup = archive.read("raw/cbr_full.html").decode("utf-8-sig")
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", markup, re.S):
        cells = re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S)
        if len(cells) == 7 and re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", cells[0].strip()):
            d = datetime.strptime(cells[0].strip(), "%d.%m.%Y").date()
            for tenor, text in zip(TENORS[:6], cells[1:], strict=True):
                key = (d, tenor)
                require(key not in cbr, key)
                cbr[key] = decimal(text)
    require(len({d for d, _ in nfa}) == 3873 and len(cbr) == 2678 * 6, "Raw coverage")
    return nfa, cbr


def build():
    raw = {name: (INPUT / name).read_bytes() for name in (ARCHIVE, LONG)}
    with ZipFile(io.BytesIO(raw[ARCHIVE])) as archive:
        require(raw[LONG] == archive.read(LONG), "Archive/loose CSV mismatch")
        nfa, cbr = source_points(archive)

    store = DataStore()
    legacy = store.load("swaps")
    old = legacy.to_pylist()
    existing = {
        (r["value_date"], r["tenor"]): r["value"]
        for r in old
        if r["family"] == "ROISfix"
    }
    meetings = {
        r["meeting_date"]
        for r in store.load("policy").to_pylist()
        if r["status"] == "announced"
    }
    added, summary, keys = [], Counter(), set()
    for r in csv.DictReader(io.StringIO(raw[LONG].decode("utf-8-sig"))):
        d, tenor = date.fromisoformat(r["date"]), r["tenor"]
        key = d, tenor
        require(
            tenor in TENORS and key not in keys and not r["publication_at_msk"], key
        )
        keys.add(key)
        n, b = nfa.get(key), cbr.get(key)
        require(
            n == decimal(r["nfa_raw_rate_pct"]) and b == decimal(r["cbr_rate_pct"]),
            ("raw mismatch", key, n, b),
        )
        selected = n if n else b
        require(
            selected == decimal(r["rate_pct"])
            and r["source"] == ("NFA" if n else "CBR" if b else ""),
            key,
        )
        if selected is None:
            summary["missing_archive"] += 1
            continue
        require(0 < selected < 100, key)
        source = r["source"]
        summary["archive_valid"] += 1
        summary["nfa_cbr_difference"] += bool(n and b and n != b)
        summary["archive_cbr_fallback"] += source == "CBR"
        value = float(selected / 100)
        if key in existing:
            require(
                abs(existing[key] - value) < 1e-12, ("Cbonds overlap mismatch", key)
            )
            summary["overlap"] += 1
            continue
        provider = f"{source.lower()}.roisfix.{tenor.lower()}"
        added.append(
            dict(
                family="ROISfix",
                tenor=tenor,
                fixing_index="RUONIA",
                index="RUONIA",
                currency="RUB",
                provider_id=provider,
                instrument_id=f"ROISfix.{tenor}",
                series_id=provider,
                quote_type="fixing",
                source=URLS[source],
                source_file=f"{ARCHIVE}!{LONG}",
                unit="annual_decimal",
                vintage="2026-12-16",
                status="snapshot_only",
                value_date=d,
                value=value,
                meeting_date_flag=d in meetings if d >= min(meetings) else None,
                roisfix_quality_flag=r["quality_flag"] or None,
            )
        )
        summary[f"added_{source.lower()}"] += 1
    require(
        len(keys) == 3874 * 8
        and summary["archive_valid"] == 27051
        and summary["overlap"] == 14870,
        summary,
    )
    previous = {}
    for row in sorted(added, key=lambda row: (row["provider_id"], row["value_date"])):
        key = row["provider_id"]
        v, run = previous.get(key, (None, 0))
        v_new = row["value"]
        row["unchanged_run"] = run + 1 if v == v_new else 1
        previous[key] = v_new, row["unchanged_run"]
    schema = legacy.schema.append(
        pa.field("roisfix_quality_flag", pa.string())
    ).with_metadata(
        {
            **legacy.schema.metadata,
            b"dataset_version": b"1.0-rc2",
            b"roisfix_join": b"Combine on family, tenor and value_date. Original Cbonds rows take precedence on exact overlaps.",
        }
    )
    t = pa.Table.from_pylist(
        sorted(old + added, key=lambda r: (r["value_date"], r["family"], r["tenor"])),
        schema=schema,
    )
    require(
        len({(r["provider_id"], r["value_date"]) for r in t.to_pylist()}) == len(t),
        "Duplicate provider key",
    )
    summary["cbonds_only"] = len(existing) - summary["overlap"]
    return t, dict(summary), {k: hashlib.sha256(v).hexdigest() for k, v in raw.items()}


if __name__ == "__main__":
    table, summary, inputs = build()
    path = OUT / "swaps.parquet"
    temporary = path.with_suffix(".tmp")
    pq.write_table(table, temporary, compression="zstd")
    require(pq.read_table(temporary).equals(table, check_metadata=True), "round trip")
    temporary.replace(path)
    manifest_path = OUT / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["tables"][path.name] = dict(
        rows=len(table),
        columns=table.num_columns,
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        reconciliation=summary,
    )
    manifest["input_sha256"].update(inputs)
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    print(summary)
