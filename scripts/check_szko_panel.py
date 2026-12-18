"""Reconcile archived CBR SZKO lists with reporting-date bank panel keys."""

import csv
import hashlib
import re
from bisect import bisect_left
from datetime import datetime
from html import unescape
from pathlib import Path
from zipfile import ZipFile

from echo import DataStore

ARCHIVE = Path("new_data3/CBR_SZKO_press_releases_2015-2026.zip")
OUT = Path("outputs/new_data3")


def cells(markup, tag):
    return re.findall(rf"<{tag}\b[^>]*>(.*?)</{tag}>", markup, re.S | re.I)


def plain(markup):
    return " ".join(unescape(re.sub(r"<[^>]*>", "", markup)).split())


def members(markup):
    candidates = []
    for table in cells(markup, "table"):
        rows = [
            [plain(cell) for cell in cells(row, "td")] for row in cells(table, "tr")
        ]
        data = [
            row
            for row in rows
            if len(row) == 3 and row[0].isdigit() and row[2].isdigit()
        ]
        if data:
            if [int(row[0]) for row in data] != list(range(1, len(data) + 1)):
                raise ValueError("Unexpected list numbering")
            candidates.append({str(int(row[2])): row[1] for row in data})
            if len(candidates[-1]) != len(data):
                raise ValueError("Duplicate registration number")
    (result,) = candidates
    return result


def releases():
    records = []
    with ZipFile(ARCHIVE) as archive:
        index = archive.read("CBR_SZKO_index_2015-2026.md").decode()
        for year, day, count, filename, url in re.findall(
            r"\| (\d{4}) \| (\d{2}\.\d{2}\.\d{4}) \| (\d+) \| `([^`]+)` \| \[[^]]+\]\(([^)]+)\)",
            index,
        ):
            raw = archive.read(filename)
            markup = raw.decode("utf-8-sig")
            (stamp,) = re.findall(
                r'<p class="note">\s*(\d{2}\.\d{2}\.\d{4}) \d{2}:\d{2}:\d{2}\s*</p>',
                markup,
            )
            banks = members(markup)
            if day != stamp or len(banks) != int(count) or day[-4:] != year:
                raise ValueError(f"Release differs from index for {year}")
            records.append(
                (
                    datetime.strptime(day, "%d.%m.%Y").date(),
                    banks,
                    url,
                    hashlib.sha256(raw).hexdigest(),
                )
            )
        current = members(archive.read("releases/current.html").decode("utf-8-sig"))
    if [d.year for d, *_ in records] != list(
        range(2015, 2027)
    ) or current.keys() != records[-1][1].keys():
        raise ValueError("Incomplete history or current list differs")
    return records


def latest_release(dates, report_date):
    """Treat observations as at opening, with no same-day publication."""
    idx = bisect_left(dates, report_date) - 1
    if idx < 0:
        raise ValueError("No earlier confirmed release")
    return idx


def write(name, rows):
    with (OUT / name).open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    records = releases()
    dates = [d for d, *_ in records]
    history = []
    previous = set()
    for day, banks, source, digest in records:
        print(
            day,
            len(banks),
            "added",
            sorted(banks.keys() - previous),
            "removed",
            sorted(previous - banks.keys()),
        )
        history.extend(
            dict(
                publication_date=day,
                regnum=k,
                release_name=v,
                source=source,
                source_sha256=digest,
            )
            for k, v in sorted(banks.items(), key=lambda item: int(item[0]))
        )
        previous = banks.keys()

    panel = {}
    for row in (
        DataStore()
        .load("bank_panel", columns=["value_date", "bank_id", "available_ts"])
        .to_pylist()
    ):
        report = row["value_date"]
        by_id = panel.setdefault(report, {})
        regnum = str(int(row["bank_id"]))
        if regnum in by_id:
            raise ValueError("Duplicate panel key")
        by_id[regnum] = row["available_ts"]
    coverage = []
    joined = []
    for report, by_id in sorted(panel.items()):
        day, banks, _, _ = records[latest_release(dates, report)]
        matched = banks.keys() & by_id.keys()
        absent = sorted(banks.keys() - by_id.keys(), key=int)
        coverage.append(
            dict(
                report_date=report,
                publication_date=day,
                panel_rows=len(by_id),
                listed=len(banks),
                matched=len(matched),
                missing=len(absent),
                missing_regnums=" ".join(absent),
            )
        )
        joined.extend(
            dict(
                report_date=report,
                regnum=k,
                publication_date=day,
                is_szko=k in banks,
                panel_available_ts=v.isoformat() if v else None,
            )
            for k, v in sorted(by_id.items(), key=lambda item: int(item[0]))
        )
    print(
        "history",
        len(history),
        "panel",
        len(joined),
        "SZKO",
        sum(r["is_szko"] for r in joined),
        "snapshot-only vs date",
        sum(
            not r["panel_available_ts"]
            or r["panel_available_ts"][:10] > str(r["report_date"])
            for r in joined
        ),
    )
    print(
        "expected",
        sum(r["listed"] for r in coverage),
        "missing",
        sum(r["missing"] for r in coverage),
        "months",
        len(coverage),
        "complete",
        sum(r["missing"] == 0 for r in coverage),
    )
    write("szko_history.csv", history)
    write("szko_panel_join.csv", joined)
    write("szko_coverage.csv", coverage)


if __name__ == "__main__":
    main()
