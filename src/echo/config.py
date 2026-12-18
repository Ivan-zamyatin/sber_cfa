"""Configuration and contract metadata for the research release."""

import csv
from pathlib import Path

import yaml


def load_config(directory="config"):
    directory = Path(directory)
    with (directory / "base.yaml").open(encoding="utf-8") as file:
        config = yaml.safe_load(file)
    if config["timezone"] != "Europe/Moscow" or not 0 < config["holdout"] < 1:
        raise ValueError("Invalid timezone or holdout")
    with (directory / "instruments.csv").open(encoding="utf-8-sig") as file:
        rows = list(csv.DictReader(file))
    catalog = {r["provider_id"]: r for r in rows}
    if not catalog or len(catalog) != len(rows):
        raise ValueError("Invalid swap catalog")
    for row in rows:
        row["intraday_eligible"] = row["intraday_eligible"] == "True"
    return dict(config, instruments=catalog)
