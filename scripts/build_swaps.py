"""Rebuild swaps from the 14 Dec 2026 archive (Python 3.12, openpyxl, pyarrow)."""
from datetime import date,datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo
import csv,hashlib,itertools,json
import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq

D=Path(__file__).resolve().parents[1]/'data'
META=D/'metadata'
OUT=D/'clean/swaps.parquet'
TZ=ZoneInfo('Europe/Moscow')
TS=pa.timestamp('us',tz=TZ.key)
SCHEMA=pa.schema([(k,pa.string()) for k in (
    'family tenor fixing_index index currency provider_id instrument_id series_id quote_type '
    'source source_file unit vintage status contributor collateral conventions_id').split()]
    +[(k,pa.date32()) for k in ('value_date','start_date','end_date','start','maturity')]
    +[(k,TS) for k in ('quote_ts','event_ts','published_ts','available_ts','ingested_ts')]
    +[(k,pa.float64()) for k in ('value','mid','bid','ask')]
    +[('meeting_date_flag',pa.bool_()),('unchanged_run',pa.int32())],
    metadata={'value':'Annual decimal, read quote_type before use. No forward filling.',
              'availability':'Snapshot only. Source times unknown. Exclude meeting days per II.09.',
              'unchanged_run':'Consecutive equal observed values, including current observation. Not quote age.',
              'pricing':'Confirm contract conventions and collateral before pricing.'})

def check(ok,msg):
    if not ok: raise ValueError(msg)

def build():
    hashes={r['path']:r['sha256'] for r in json.loads((META/'manifest.json').read_text())['files']}
    meetings={r['meeting_date'] for r in pq.read_table(D/'clean/policy.parquet').to_pylist() if r['status']=='announced'}
    with (META/'swaps_sources.csv').open(encoding='utf-8-sig') as file:
        catalog={r['title']:r for r in csv.DictReader(file)}
    check(len(catalog)==len({r['provider_id'] for r in catalog.values()})==57,'catalog')
    files=sorted((D/'raw/cbonds').glob('*.xlsx'),key=lambda f:(len(f.name),f.name))
    check(len(files)==58,'file count')
    rows,coverage,seen,expected=[],[],{},{}
    for path in files:
        rel=path.relative_to(D).as_posix()
        check(hashlib.sha256(path.read_bytes()).hexdigest()==hashes[rel],rel)
        wb=openpyxl.load_workbook(path,read_only=True)
        check(len(wb.worksheets)==1,rel)
        head,*pairs=wb.active.values
        wb.close()
        check(head[0]=='Дата' and head[1] in catalog,head)
        s=catalog[head[1]]
        pid=s['provider_id']
        prices={}
        for ts,v in pairs:
            check(isinstance(ts,datetime) and ts.date() not in prices and isinstance(v,(float,int)),(rel,ts))
            x=Decimal(str(v))/100
            check(x.is_finite() and 0<x<1,(rel,x))
            prices[ts.date()]=float(x)
        if pid in seen:
            check(prices==seen[pid] and s['family']=='RUB-OIS-RUOQTE' and s['tenor']=='3Y',rel)
            print('Excluded duplicate',rel,len(prices))
            continue
        seen[pid]=prices
        dates=sorted(prices)
        check(dates[-1].isoformat()==s['last_date'],head)
        if s['last_pct']:
            check(prices[dates[-1]]==float(Decimal(s['last_pct'])/100),head)
        stamp=datetime.fromtimestamp(path.stat().st_mtime,TZ)
        prev=None
        longest=run=0
        for d in dates:
            v=prices[d]
            run=run+1 if prev==v else 1
            prev=v
            longest=max(longest,run)
            expected[pid,d]=v
            rows.append(dict(family=s['family'],tenor=s['tenor'],fixing_index=s['index'],index=s['index'],
                currency='RUB',provider_id=pid,instrument_id=s['family']+'.'+s['tenor'],series_id='cbonds.'+pid,
                quote_type=s['type'],source=s['url'],source_file=rel,unit='annual_decimal',vintage='2026-12-14',
                status='snapshot_only',value_date=d,available_ts=stamp,ingested_ts=stamp,value=v,
                mid=v if s['type']=='mid' else None,meeting_date_flag=d in meetings,unchanged_run=run))
        coverage.append([pid,s['family'],s['tenor'],dates[0],dates[-1],len(dates),len(set(prices.values())),
                         longest,max((b-a).days for a,b in zip(dates,dates[1:])),len(set(dates)&meetings),rel])
    check(len(seen)==57,'missing series')
    rows.sort(key=lambda r:(r['value_date'],r['family'],r['tenor']))
    table=pa.Table.from_pylist(rows,schema=SCHEMA)
    tmp=OUT.with_suffix('.parquet.tmp')
    pq.write_table(table,tmp,compression='zstd')
    back=pq.read_table(tmp)
    check(back.equals(table,check_metadata=True),'round trip')
    check(len(expected)==len(rows),'duplicate key')
    for batch in back.select(['provider_id','value_date','value','mid','quote_type']).to_batches():
        for r in batch.to_pylist():
            check(expected.pop((r['provider_id'],r['value_date']))==r['value'],'price')
            check(r['mid']==(r['value'] if r['quote_type']=='mid' else None),'type')
    check(not expected,'unmatched')
    for family in sorted({r[1] for r in coverage}):
        group=[r for r in coverage if r[1]==family]
        common=set.intersection(*(set(seen[r[0]]) for r in group))
        print(family,len(group),sum(r[5] for r in group),len(common),len(common-meetings))
    with (META/'swaps_coverage.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream)
        writer.writerow('provider_id,family,tenor,start,last,rows,unique_prices,max_run,max_gap_calendar_days,meeting_rows,source_file'.split(','))
        writer.writerows(sorted(coverage))
    tmp.replace(OUT)
    print(back.shape,sum(r['meeting_date_flag'] for r in rows))

if __name__=='__main__':
    build()
