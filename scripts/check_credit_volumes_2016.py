"""Reconcile 2016 new credit flows against archived Bank of Russia workbooks."""

import csv
from datetime import date
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook

ARCHIVE = Path("new_data3/CBR_absolute_new_operations_2_3.zip")
CSV_NAME = "cbr_new_credit_volumes_2014_2026.csv"
OUTPUT = Path("outputs/new_data3/credit_volumes_2016.csv")
RETAIL = "individual_residents"
CORPORATE = "resident_legal_entities_and_sole_proprietors"


def check(condition, message):
    if not condition:
        raise ValueError(message)


def workbook(archive, name):
    return load_workbook(
        BytesIO(archive.read(f"retro/{name}.xlsx")), read_only=True, data_only=True
    )


def reconcile():
    with ZipFile(ARCHIVE) as archive:
        source_csv = archive.read(CSV_NAME)
        check(
            source_csv == (ARCHIVE.parent / CSV_NAME).read_bytes(), "CSV copies differ"
        )
        rows = [
            r
            for r in csv.DictReader(source_csv.decode("utf-8-sig").splitlines())
            if r["operation_month"].startswith("2016-")
        ]
        points = {p: {} for p in (RETAIL, CORPORATE)}
        district_support = {}
        with_workbook = workbook(archive, "302-02M_all")
        try:
            for month in range(1, 13):
                report = date(2016 + (month == 12), month % 12 + 1, 1)
                sheet = with_workbook[f"Таблица 302-02M {report:%d.%m.%Y}"]
                values = list(sheet.values)
                (country,) = [
                    r
                    for r in values
                    if r and str(r[0]).strip().lower() == "российская федерация"
                ]
                districts = [
                    r for r in values if r and "федеральный округ" in str(r[0]).lower()
                ]
                points[RETAIL][report] = (country[2], country[3], country[1])
                district_support[report] = tuple(
                    sum(r[i] for r in districts) for i in (2, 3, 1)
                )
        finally:
            with_workbook.close()
        components = []
        for name in ("302-01", "302-02"):
            book = workbook(archive, name)
            try:
                components.append(
                    {
                        r[0].date(): r[1]
                        for r in book.active.values
                        if r and hasattr(r[0], "date")
                    }
                )
            finally:
                book.close()
        for report in points[RETAIL]:
            rub, fx = (series[report] for series in components)
            points[CORPORATE][report] = (rub, fx, rub + fx)

    keys = [(r["population"], r["operation_month"]) for r in rows]
    check(len(keys) == len(set(keys)) == 24, "Unexpected 2016 coverage")
    candidate_date = date(2016, 8, 1)
    rub, fx, total = points[RETAIL][candidate_date]
    check(
        district_support[candidate_date] == (rub, fx, rub + fx),
        "District support differs",
    )
    check(total - rub - fx == 7239, "Unexpected source discrepancy")
    prior = dict.fromkeys(points, (0, 0, 0))
    candidate_prior = dict.fromkeys(points, 0)
    result = []
    for row in sorted(rows, key=lambda r: (r["operation_month"], r["population"])):
        group = row["population"]
        report = date.fromisoformat(row["archive_reference_date"])
        year, month = map(int, row["operation_month"].split("-"))
        check(
            report == date(year + (month == 12), month % 12 + 1, 1),
            "Incorrect report date",
        )
        ytd = points[group][report]
        monthly = tuple(a - b for a, b in zip(ytd, prior[group], strict=True))
        check(
            monthly
            == tuple(
                int(row[k])
                for k in (
                    "rub_currency_mln_rub",
                    "foreign_currency_mln_rub_equivalent",
                    "all_currency_mln_rub",
                )
            ),
            f"CSV differs from source for {group}, {report}",
        )
        rub_ytd, fx_ytd, published_ytd = ytd
        candidate_ytd = (
            rub_ytd + fx_ytd
            if group == RETAIL and report == candidate_date
            else published_ytd
        )
        candidate = candidate_ytd - candidate_prior[group]
        rub_month, fx_month, published_month = monthly
        result.append(
            dict(
                month=row["operation_month"],
                population=group,
                report_date=report,
                rub_ytd=rub_ytd,
                fx_ytd=fx_ytd,
                published_total_ytd=published_ytd,
                district_total_ytd=district_support[report][2]
                if group == RETAIL
                else "",
                rub_month=rub_month,
                fx_month=fx_month,
                archived_total_month=published_month,
                components_minus_archived=rub_month + fx_month - published_month,
                reconciled_total_month=candidate,
                components_minus_reconciled=rub_month + fx_month - candidate,
                total_status="district_reconciled"
                if candidate != published_month
                else "as_archived",
            )
        )
        prior[group] = ytd
        candidate_prior[group] = candidate_ytd

    for group in points:
        subset = [r for r in result if r["population"] == group]
        check(
            sum(r["reconciled_total_month"] for r in subset)
            == points[group][date(2017, 1, 1)][2],
            "Yearly total changed",
        )
    return result


if __name__ == "__main__":
    result = reconcile()
    with OUTPUT.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=result[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(result)
