"""Python 3.12, openpyxl, pyarrow. Validate the 2026-12-14 liquidity snapshot."""
from datetime import datetime, date
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo
import hashlib, json
import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq

DATA = Path(__file__).resolve().parents[1] / "data"
BOOK = DATA / "raw/cbr/cbr_liquidity_2018-2026.xlsx"
OUT = DATA / "clean/liquidity.parquet"
MSK = ZoneInfo("Europe/Moscow")
TS = pa.timestamp("us", tz=MSK.key)
FIELDS = """deficit_rub deficit_ex_accounts_rub standard_claims_rub
repo_fx_auctions_rub secured_loan_auctions_rub repo_fx_standing_rub
secured_loan_standing_rub standard_liabilities_rub deposit_auctions_rub
standing_deposits_rub cbr_bonds_rub nonstandard_net_rub
current_accounts_rub required_avg_rub""".split()
SCHEMA = pa.schema([("value_date",pa.date32()),("credited_date",pa.date32())]
    + [(k,pa.int64()) for k in FIELDS]
    + [("uor_preliminary",pa.bool_()),("known_drain_rub",pa.int64()),
       ("value",pa.int64()),("event_ts",TS),("published_ts",TS),
       ("ingested_ts",TS),("available_ts",TS)]
    + [(k,pa.string()) for k in "series_id instrument_id unit status vintage source".split()])

def check(ok, msg):
    if not ok:
        raise ValueError(msg)

def read_sheet(sheet):
    rows = {}
    for r in sheet.values:
        if len(r)<2 or not isinstance(r[1],datetime):
            continue
        d = r[1].date()
        check(d not in rows and len(r)==16, d)
        vals = [Decimal(str(x))*10**9 for x in r[2:]]
        check(all(x.is_finite() and x==int(x) for x in vals),d)
        rows[d] = tuple(map(int,vals))
    return rows

def validate(table, source):
    check(table.schema==SCHEMA and table.num_rows==2259,"schema or coverage")
    records=table.to_pylist()
    check([r["value_date"] for r in records]==sorted(source),"dates")
    maxima=[0]*4
    for r in records:
        d=r["value_date"]
        v=tuple(r[k] for k in FIELDS)
        check(v==source[d] and r["value"]==v[0],d)
        check(v[-1]>0 and v[-2]>=0 and r["unit"]=="RUB",d)
        check(all(r[k] is None for k in ("credited_date","known_drain_rub","uor_preliminary","published_ts")),d)
        check(r["available_ts"]==r["ingested_ts"] and r["event_ts"].date()==d,d)
        errors=[v[2]-sum(v[3:7]),v[7]-sum(v[8:11]),v[1]-v[2]+v[7]-v[11],v[0]-v[1]+v[12]-v[13]]
        maxima=[max(a,abs(b)) for a,b in zip(maxima,errors)]
        check(max(maxima)<=100_000_000,(d,errors))
    print("Maximum absolute residuals RUB",maxima)

def main():
    files=json.loads((DATA/"metadata/manifest.json").read_text())["files"]
    ref=next(f for f in files if f["path"]==BOOK.relative_to(DATA).as_posix())
    check(hashlib.sha256(BOOK.read_bytes()).hexdigest()==ref["sha256"],"source hash")
    wb=openpyxl.load_workbook(BOOK,read_only=True,data_only=True)
    original=read_sheet(wb["Как на сайте ЦБ"])
    analysis=read_sheet(wb["Для анализа"])
    url=next(r[1].split(" ",1)[1] for r in wb["Для анализа"].values
             if len(r)>1 and str(r[1]).startswith("Источник: https://www.cbr.ru/hd_base/bliquidity/"))
    wb.close()
    check(original==analysis and len(original)==2259,"source mismatch")
    check((min(original),max(original))==(date(2018,1,1),date(2026,12,14)),"range")
    stamp=datetime.fromtimestamp(BOOK.stat().st_mtime,MSK)
    rows=[dict(zip(FIELDS,v),value_date=d,event_ts=datetime(d.year,d.month,d.day,tzinfo=MSK),
               series_id="cbr.liquidity.deficit",instrument_id="RUB_BANKING_SECTOR",
               value=v[0],unit="RUB",status="snapshot_only",source=url,
               vintage="2026-12-14",ingested_ts=stamp,available_ts=stamp)
          for d,v in sorted(analysis.items())]
    table=pa.Table.from_pylist(rows,schema=SCHEMA)
    tmp=OUT.with_suffix(".parquet.tmp")
    pq.write_table(table,tmp,compression="zstd")
    restored=pq.read_table(tmp)
    check(restored.equals(table),"round trip")
    validate(restored,original)
    tmp.replace(OUT)
    print(OUT,restored.shape)

if __name__=="__main__":
    main()
