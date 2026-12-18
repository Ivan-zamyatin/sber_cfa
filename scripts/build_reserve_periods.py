"""Build the 2019–2026 schedule and reported results. Python 3.12, openpyxl, pyarrow."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo
from bisect import bisect_right
from fractions import Fraction
import csv, hashlib, json, re
import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq

D=Path(__file__).resolve().parents[1]/'data'
C=D/'raw/cbr'
CAL=C/'cbr_reserve_averaging_calendar_2019-2026.xlsx'
AGG=C/'cbr_liquidity_averaging_2018-2026.xlsx'
RATES=C/'cbr_interest_rate_corridor_2019-2026.xlsx'
OUT=D/'clean/reserve_periods.parquet'
REPORT=D/'metadata/reserve_periods_check.csv'
ASOF=date(2026,12,14)
DAY=timedelta(days=1)
TZ=ZoneInfo('Europe/Moscow')
TS=pa.timestamp('us',tz=TZ.key)
MONTHS='январь февраль март апрель май июнь июль август сентябрь октябрь ноябрь декабрь'.split()
METRICS=('avg_current_accounts_rub avg_special_reserves_rub avg_deficit_rub '
         'avg_market_liquidity_need_rub avg_auction_absorption_rub avg_auction_provision_rub '
         'avg_standing_net_rub avg_special_net_rub key_change_bp ruonia_spread_bp '
         'avg_ruonia_outstanding_rub').split()
SCHEMA=pa.schema([(k,pa.string()) for k in (
    'pu_id status schedule_note spread_method series_id instrument_id unit vintage source schedule_source').split()]
    +[(k,pa.date32()) for k in 'start_date end_inclusive end_exclusive reporting_month regulation_start regulation_end value_date'.split()]
    +[('days',pa.int16())]+[(k,pa.int64()) for k in METRICS+['value']]
    +[(k,TS) for k in 'schedule_known_ts event_ts published_ts available_ts ingested_ts'.split()],
    metadata={'interval':'[start_date,end_exclusive)','value':'Official RUONIA spread, bp. Snapshot only.',
              'avg_special_reserves_rub':'Special accounts, not the averaging requirement.'})

def check(ok,reason):
    if not ok:
        raise ValueError(reason)

def dates(text):
    return [datetime.strptime(s,'%d.%m.%Y').date() for s in re.findall(r'\d{2}\.\d{2}\.\d{4}',text)]

def sheet_rows(path,name):
    wb=openpyxl.load_workbook(path,read_only=True,data_only=True)
    rows=[r for r in wb[name].values if len(r)>1 and isinstance(r[1],datetime)]
    wb.close()
    return rows

def schedule():
    wb=openpyxl.load_workbook(CAL,read_only=True,data_only=True)
    years=[]
    for year in range(2019,2027):
        for r in wb[str(year)].values:
            if len(r)>2 and isinstance(r[2],int):
                month,y,*_=r[3].lower().split()
                years.append((year,*dates(r[1]),r[2],date(int(y),MONTHS.index(month)+1,1),*dates(r[4])))
    rows=[]
    for r in wb['Все периоды'].values:
        if len(r)>2 and isinstance(r[2],datetime):
            rows.append(tuple(x.date() if isinstance(x,datetime) else x for x in r[1:]))
    wb.close()
    check(len(rows)==96 and [r[:-1] for r in rows]==years,'Annual sheet disagreement')
    return rows

def main():
    hashes={r['path']:r['sha256'] for r in json.loads((D/'metadata/manifest.json').read_text())['files']}
    for path in (CAL,AGG,RATES):
        check(hashlib.sha256(path.read_bytes()).hexdigest()==hashes[path.relative_to(D).as_posix()],path)
    stamp=datetime.fromtimestamp(max(CAL.stat().st_mtime,AGG.stat().st_mtime),TZ)
    periods=schedule()
    agg={}
    for r in sheet_rows(AGG,'Периоды усреднения'):
        s=r[1].date()
        check(s not in agg and len(r)==13,s)
        values=[Decimal(str(v))*(1 if k.endswith('_bp') else 10**9) for k,v in zip(METRICS,r[2:])]
        check(all(v.is_finite() and v==int(v) for v in values),s)
        agg[s]=dict(zip(METRICS,map(int,values)))
    check(set(agg)=={r[1] for r in periods if r[2]<ASOF}|{date(2018,12,5)},'Unexpected coverage')
    rates={r[1].date():round(r[7]*100)-round(r[2]*100) for r in sheet_rows(RATES,'Для анализа') if r[7] is not None}
    fixes=sorted(rates)
    policy=pq.read_table(D/'clean/policy.parquet').to_pylist()
    balances={r['value_date']:r['current_accounts_rub'] for r in pq.read_table(D/'clean/liquidity.parquet').to_pylist()}
    openings=sorted(balances)
    rows=[]
    audit=[['2018-12-05','outside_schedule']+['']*7]
    prev=date(2019,1,9)
    for year,s,b,n,m,rs,re_,note in periods:
        end=b+DAY
        check(s==prev and s.year==year and n==(end-s).days and s<=rs<=re_<=b,s)
        prev=end
        current=s<=ASOF<=b
        check(current==(s not in agg),s)
        daily=s>=date(2025,1,15)
        result=agg.get(s,{})
        rows.append(dict(pu_id='PU-'+str(s),start_date=s,end_inclusive=b,end_exclusive=end,days=n,
            reporting_month=m,regulation_start=rs,regulation_end=re_,schedule_note=note,
            status='open' if current else 'closed',spread_method='calendar_days' if daily else 'fixing_days',
            value_date=s,series_id='cbr.reserve_periods.spread',instrument_id='RUONIA_MINUS_KEY',
            value=result.get('ruonia_spread_bp'),unit='bp',vintage=str(ASOF),
            source='https://www.cbr.ru/hd_base/BSliquidityMA/',schedule_source='https://www.cbr.ru/oper_br/oap/',
            ingested_ts=stamp,available_ts=None if current else stamp,**result))
        if current:
            audit.append([s,'open']+['']*7)
            continue
        days=[s+i*DAY for i in range(n)]
        fix_days=[fixes[bisect_right(fixes,d)-1] for d in days]
        check(all(k<=d for k,d in zip(fix_days,days)),s)
        selected=fix_days if daily else [d for d in days if d in rates]
        spread=Fraction(sum(rates[k] for k in selected),len(selected))
        change=sum(p['change_bp'] for p in policy if p['effective_date'] and s<=p['effective_date']<end)
        check(change==result['key_change_bp'] and abs(spread-result['ruonia_spread_bp'])<=Fraction(1,2),s)
        # Ex-post diagnostic only. Do not assign future opening balances to forecast inputs.
        estimate=Fraction(sum(balances[openings[bisect_right(openings,d)]] for d in days),n)
        diff=estimate-result['avg_current_accounts_rub']
        audit.append([s,'closed',change,result['key_change_bp'],round(float(spread),6),
                      result['ruonia_spread_bp'],result['avg_current_accounts_rub'],round(diff),abs(diff)<=100000000])
    check(prev==date(2027,1,13) and sum(r['status']=='closed' for r in rows)==95,'window')
    tmp=OUT.with_suffix('.parquet.tmp')
    table=pa.Table.from_pylist(rows,schema=SCHEMA)
    pq.write_table(table,tmp,compression='zstd')
    back=pq.read_table(tmp)
    check(back.equals(table,check_metadata=True),'round trip')
    for r in back.to_pylist():
        check(all(r[k]==agg.get(r['start_date'],{}).get(k) for k in METRICS),r['pu_id'])
    with REPORT.open('w',encoding='utf-8-sig',newline='') as fp:
        w=csv.writer(fp)
        w.writerow('start,status,computed_key_bp,official_key_bp,computed_spread_bp,official_spread_bp,official_accounts_rub,trial_minus_official_rub,within_100m'.split(','))
        w.writerows(audit)
    tmp.replace(OUT)
    print(back.shape,sum(r['days'] for r in rows),sum(r[-1] is True for r in audit),max(abs(r[-2]) for r in audit if r[1]=='closed'))
if __name__=='__main__':
    main()
