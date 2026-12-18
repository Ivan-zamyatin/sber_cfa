"""Build the 14 Dec 2026 snapshot. Python 3.12 with pyarrow and openpyxl."""
import csv, hashlib, json
from datetime import datetime, date
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo
from bisect import bisect_right
import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq

DATA = Path(__file__).resolve().parents[1]/"data"
BOOK = DATA/"raw/cbr/cbr_liquidity_factors_2021-2026.xlsx"
OUT = DATA/"clean/liquidity_factors.parquet"
REPORT = DATA/"metadata/liquidity_factors_reconciliation.csv"
MSK = ZoneInfo("Europe/Moscow")
TS = pa.timestamp("us", tz=MSK.key)
FIELDS = """cash_flow_rub government_and_other_flow_rub domestic_debt_flow_rub
treasury_deposits_flow_rub treasury_repo_flow_rub minfin_fx_flow_rub
cbr_fx_flow_rub cbr_liquidity_flow_rub""".split()
SCHEMA = pa.schema([("value_date",pa.date32())]+
    [(k,pa.int64()) for k in FIELDS+["net_flow_rub","value"]]+
    [(k,TS) for k in ("event_ts","published_ts","available_ts","ingested_ts")]+
    [(k,pa.string()) for k in "series_id instrument_id status unit vintage source".split()],
    metadata={"net_flow_rub":"Sum of cash, government and other, CBR FX, CBR liquidity. Positive = inflow.",
              "scope":"Realized daily flows. Fields 3-6 within government and other. No forecast."})

def check(ok, msg):
    if not ok:
        raise ValueError(msg)

def read(sheet):
    rows={}
    for r in sheet.values:
        if len(r)<2 or not isinstance(r[1],datetime):
            continue
        d=r[1].date()
        check(d not in rows and len(r)==10,d)
        v=[Decimal(str(x))*10**9 for x in r[2:]]
        check(all(x.is_finite() and x==int(x) for x in v),d)
        rows[d]=tuple(map(int,v))
    return rows

def reconcile(records):
    # Retrospective check only. Never expose the next balance as an input.
    balances=pq.read_table(DATA/"clean/liquidity.parquet",columns=["value_date","current_accounts_rub"])
    l={r["value_date"]:r["current_accounts_rub"] for r in balances.to_pylist()}
    dates=sorted(l)
    intervals={}
    for r in records:
        i=bisect_right(dates,r["value_date"])
        check(0<i<len(dates),r["value_date"])
        intervals.setdefault((dates[i-1],dates[i]),[]).append(r)
    results=[]
    for (a,b),group in intervals.items():
        flow=sum(r["net_flow_rub"] for r in group)
        change=l[b]-l[a]
        # Four flows per day and two balances, each rounded to 0.1 billion.
        limit=(4*len(group)+2)*50_000_000
        results.append((a,b,','.join(str(r["value_date"]) for r in group),flow,change,
                        change-flow,limit,abs(change-flow)>limit))
    print("intervals, beyond rounding, largest residual",len(results),sum(r[-1] for r in results),
          max(results,key=lambda r:abs(r[5])))
    tmp=REPORT.with_suffix('.csv.tmp')
    with tmp.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow("opening_date,next_opening_date,flow_dates,flow_rub,change_rub,residual_rub,rounding_bound_rub,beyond_rounding".split(','))
        writer.writerows(results)
    tmp.replace(REPORT)

def main():
    files=json.loads((DATA/"metadata/manifest.json").read_text())["files"]
    ref=next(f for f in files if f["path"]==BOOK.relative_to(DATA).as_posix())
    check(hashlib.sha256(BOOK.read_bytes()).hexdigest()==ref["sha256"],"source hash")
    wb=openpyxl.load_workbook(BOOK,read_only=True,data_only=True)
    original=read(wb["Как на сайте ЦБ"])
    analysis=read(wb["Для анализа"])
    url=next(r[1].split(" ",1)[1] for r in wb["Для анализа"].values
             if len(r)>1 and str(r[1]).startswith("Источник: https://www.cbr.ru/statistics/flikvid/"))
    wb.close()
    check(original==analysis and len(original)==1479,"sheet mismatch")
    check((min(original),max(original))==(date(2021,1,11),date(2026,12,11)),"range")
    stamp=datetime.fromtimestamp(BOOK.stat().st_mtime,MSK)
    rows=[]
    for d,v in sorted(analysis.items()):
        total=v[0]+v[1]+v[6]+v[7]
        rows.append(dict(zip(FIELDS,v),value_date=d,series_id="cbr.liquidity.net_flow",
                         instrument_id="RUB_BANKING_SECTOR",status="snapshot_only",unit="RUB",
                         vintage="2026-12-14",source=url,ingested_ts=stamp,available_ts=stamp,
                         net_flow_rub=total,value=total))
    table=pa.Table.from_pylist(rows,schema=SCHEMA)
    tmp=OUT.with_suffix(".parquet.tmp")
    pq.write_table(table,tmp,compression="zstd")
    restored=pq.read_table(tmp)
    check(restored.equals(table,check_metadata=True),"round trip")
    records=restored.to_pylist()
    check([r['value_date'] for r in records]==sorted(original),"dates")
    for r in records:
        d=r["value_date"]
        check(tuple(r[k] for k in FIELDS)==original[d],d)
        check(r['net_flow_rub']==r['value']==sum(original[d][:2]+original[d][-2:]),d)
        check(r['published_ts'] is None and r['available_ts']==stamp and r['unit']=='RUB',d)
    reconcile(records)
    tmp.replace(OUT)
    print(OUT,restored.shape)

if __name__=="__main__":
    main()
