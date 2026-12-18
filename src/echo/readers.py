"""Explicit header mapping for supplementary raw exports."""

import csv
import hashlib
import io
import zipfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq


def read_source(
    path,
    mapping,
    *,
    numeric=(),
    sheet=0,
    member=None,
    delimiter=",",
    schema_version="1",
):
    path = Path(path)
    blob = path.read_bytes()
    digest = hashlib.sha256(blob).hexdigest()
    if member:
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            blob = archive.read(member)
    ext = Path(member or path).suffix.lower()
    if ext == ".parquet":
        table = pq.read_table(pa.BufferReader(blob))
    elif ext in (".xlsx", ".csv"):
        if ext == ".xlsx":
            book = openpyxl.load_workbook(
                io.BytesIO(blob), read_only=True, data_only=True
            )
            try:
                ws = book.worksheets[sheet] if isinstance(sheet, int) else book[sheet]
                header, *rows = ws.values
            finally:
                book.close()
        else:
            header, *rows = csv.reader(
                io.StringIO(blob.decode("utf-8-sig")), delimiter=delimiter
            )
        if len(set(header)) != len(header) or any(len(r) != len(header) for r in rows):
            raise ValueError("Duplicate headers or inconsistent row width")
        table = pa.table(
            {k: [r[i] for r in rows] for i, k in enumerate(header) if k in mapping}
        )
    else:
        raise ValueError(ext)
    if not mapping or len(set(mapping.values())) != len(mapping):
        raise ValueError("Expected distinct canonical columns")
    table = table.select(list(mapping)).rename_columns(list(mapping.values()))
    for name in numeric:
        values = [
            None
            if x is None or str(x).strip() == ""
            else float(str(x).strip().replace(",", "."))
            for x in table[name].to_pylist()
        ]
        table = table.set_column(
            table.schema.get_field_index(name),
            name,
            pa.array(values, type=pa.float64()),
        )
    return table.replace_schema_metadata(
        dict(
            source=str(path),
            member=member or "",
            sha256=digest,
            schema_version=schema_version,
            file_mtime=datetime.fromtimestamp(
                path.stat().st_mtime, ZoneInfo("Europe/Moscow")
            ).isoformat(),
        )
    )
