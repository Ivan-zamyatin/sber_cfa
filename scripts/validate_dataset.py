"""Generate coverage and field reports for the pinned ECHO release."""

import csv
from pathlib import Path
from echo import DataStore

root = Path(__file__).resolve().parents[1]
store = DataStore(root / "data")
meta = store.root / "metadata"
report = store.validate().to_pylist()
with (meta / "infrastructure_coverage.csv").open("w", newline="") as file:
    writer = csv.DictWriter(file, fieldnames=report[0].keys())
    writer.writeheader()
    writer.writerows(report)
with (meta / "infrastructure_fields.csv").open("w", newline="") as file:
    writer = csv.writer(file)
    writer.writerow(["table", "field", "arrow_type", "key", "null_count"])
    for name in store.tables:
        table = store.load(name)
        for field in table.schema:
            writer.writerow(
                [
                    name,
                    field.name,
                    str(field.type),
                    field.name in store.config["keys"][name],
                    table[field.name].null_count,
                ]
            )
print(len(report), sum(x["rows"] for x in report))
