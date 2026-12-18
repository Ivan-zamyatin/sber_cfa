"""Reproduce the 14 Dec 2026 government zero curve snapshot, Python 3.12."""
import math,calendar,csv,hashlib,json,re
from datetime import date,datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo
import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq

D=Path(__file__).resolve().parents[1]/'data'
META=D/'metadata'
BOOK=D/'raw/cbr/cbr_ofz_zero_curve_daily_quarterly.xlsx'
OLD=D/'raw/reference/indicators_data (1).xlsx'
HTML=META/'audit_sources/zcyc_params.html'
OUT=D/'clean/gov_zero.parquet'
TENORS=(.25,.5,.75,1,2,3,5,7,10,15,20,30)
TZ=ZoneInfo('Europe/Moscow')
TS=pa.timestamp('us',tz=TZ.key)
SCHEMA=pa.schema([('date',pa.date32()),('value_date',pa.date32()),('tenor_years',pa.float64()),
    ('yield',pa.float64()),('yield_cc',pa.float64()),('discount_factor',pa.float64()),('value',pa.float64()),('quarter_last',pa.bool_()),('quarter_closed',pa.bool_())]
    +[(k,pa.string()) for k in ('quarter compounding day_count support currency instrument_id series_id unit status source vintage').split()]
    +[(k,TS) for k in ('event_ts','published_ts','available_ts','ingested_ts')],
    metadata={'yield':'Published annual percent / 100. No rate conversion or interpolation.',
              'quarter_last':'Last available observation, not a liquidity test. Require quarter_closed for completed quarters.',
              'compounding':'Annual effective from 2005-12-05. Earlier unverified. Time is quoted in years; no date conversion.'})

def check(ok,reason):
    if not ok: raise ValueError(reason)

def rate(x):
    v=Decimal(str(x).replace(',','.'))/100
    check(v.is_finite() and 0<v<1,x)
    return float(v)

def read():
    hashes={r['path']:r['sha256'] for r in json.loads((META/'manifest.json').read_text())['files']}
    for f in (BOOK,OLD):
        check(hashlib.sha256(f.read_bytes()).hexdigest()==hashes[f.relative_to(D).as_posix()],f)
    wb=openpyxl.load_workbook(BOOK,read_only=True,data_only=True)
    daily=[r for r in wb['Дневные данные ЦБ'].values if any(r)]
    q=[r for r in wb['Кварталы'].values if any(r)]
    wb.close()
    for header in (daily[5][2:],q[6][7:]):
        check(tuple(float(str(v).split()[0].replace(',','.')) for v in header)==TENORS,'tenors')
    values={}
    groups={}
    for _,ts,*v in daily[6:]:
        d=ts.date()
        check(d not in values and len(v)==12,d)
        values[d]=tuple(map(rate,v))
        groups.setdefault(f'{d.year}Q{(d.month+2)//3}',[]).append(d)
    check(len(values)==6078 and list(values)==sorted(values),'dates')
    check((min(values),max(values))==(date(2003,1,4),date(2026,12,11)),'range')
    check(len(groups)==len(q[7:])==96,'quarters')
    info={}
    for row,(label,dates) in zip(q[7:],groups.items()):
        _,name,end,last,lag,count,status,*y=row
        d=dates[-1]
        month=int(label[-1])*3
        close=date(d.year,month,calendar.monthrange(d.year,month)[1])
        closed=close<=date(2026,12,14)
        check((name,end.date(),last.date(),lag,count,status)==(label,close,d,(close-d).days,len(dates),'Завершён' if closed else 'Неполный'),label)
        check(tuple(map(rate,y))==values[d],label)
        for t in dates: info[t]=(label,t==d,closed)
    return values,info

def audit(back,values,info):
    observed={}
    for batch in back.select(['date','tenor_years','yield','quarter_last','quarter_closed']).to_batches():
        for d,t,y,last,closed in zip(*[c.to_pylist() for c in batch.columns]):
            check((d,t) not in observed and values[d][TENORS.index(t)]==y and info[d][1:]==(last,closed),(d,t))
            observed[d,t]=y
    check(len(observed)==72936,'coverage')
    wb=openpyxl.load_workbook(OLD,read_only=True,data_only=True)
    rows=wb.active.values
    names=next(rows)
    next(rows)
    check('10 лет' in names[4] and '1 год' in names[5],'old tenors')
    counts={10:0,1:0}
    for r in rows:
        for i,t in [(4,10),(5,1)]:
            if r[i] is not None:
                check(rate(r[i])==observed[r[0].date(),t],(r[0],t))
                counts[t]+=1
    wb.close()
    check(counts=={10:1706,1:1706},counts)
    print('Old Excel',counts)
    if HTML.exists():
        verified=set()
        for tr in re.findall(r'<tr[^>]*>(.*?)</tr>',HTML.read_text(),re.S):
            cells=re.findall(r'<td[^>]*>(.*?)</td>',tr,re.S)
            if not cells or not re.fullmatch(r'\d\d\.\d\d\.\d{4}',cells[0]):continue
            d=datetime.strptime(cells[0],'%d.%m.%Y').date()
            check(d not in verified and len(cells)==13,d)
            for t,v in zip(TENORS,cells[1:]):
                check(rate(v)==observed[d,t],(d,t,v))
            verified.add(d)
        check(verified==set(values),len(verified))
        print('CBR HTML',len(verified)*12)

def conventions(back,values):
    for batch in back.select(['date','tenor_years','yield','yield_cc','discount_factor','compounding']).to_batches():
        for d,t,y,cc,df,mode in zip(*[c.to_pylist() for c in batch.columns]):
            if d<date(2005,12,5):
                check(cc is df is mode is None,d)
            else:
                check(mode=='annual_effective' and abs(math.expm1(cc)-y)<1e-14 and
                      0<df<1 and abs(df-(1+y)**(-t))<1e-14,(d,t))
    results=[]
    for path in sorted((META/'audit_sources/gcurve').glob('gov*.json')):
        j=json.loads(path.read_text())
        d,ts,b1,b2,b3,tau,*g=j['params']['data'][0]
        iss={r[2]:r[3] for r in j['yearyields']['data'] if r[:2]==[d,ts]}
        check(len(g)==9 and len(iss)>=10,d)
        for t,y in zip(TENORS,values[date.fromisoformat(d)]):
            u=t/tau
            base=b1-(b2+b3)*math.expm1(-u)/u-b3*math.exp(-u)
            G=base+sum(x*math.exp(-((t-(1.6**i-1))/(.6*1.6**i))**2) for i,x in enumerate(g))
            model=math.expm1(G/10000)
            check(abs(model-y)*10000<=.5,(d,t))
            if t in iss:
                check(abs(model*100-iss[t])<=.000051,(d,t,iss[t]))
            results.append([d,t,y,G/10000,model,iss.get(t),round((model-y)*10000,6),round(G-y*10000,6)])
    check(len(results)==60,'ISS samples')
    with (META/'gov_zero_conventions.csv').open('w',newline='') as stream:
        writer=csv.writer(stream)
        writer.writerow('date,years,cbr_decimal,moex_cc,moex_effective,iss_pct,effective_error_bp,continuous_error_bp'.split(','))
        writer.writerows(results)
    print('ISS checks',sum(r[5] is not None for r in results),'max annual error',max(abs(r[6]) for r in results),'min continuous error',min(abs(r[7]) for r in results),'unverified',back['yield_cc'].null_count)

def main():
    values,info=read()
    stamp=datetime.fromtimestamp(BOOK.stat().st_mtime,TZ)
    rows=[]
    for d,curve in values.items():
        q,last,closed=info[d]
        for t,v in zip(TENORS,curve):
            verified=d>=date(2005,12,5)
            cc=math.log1p(v) if verified else None
            rows.append({'compounding':'annual_effective' if verified else None,
                         'day_count':'quoted_years','yield_cc':cc,
                         'discount_factor':math.exp(-t*cc) if verified else None,'date':d,'value_date':d,'tenor_years':t,'yield':v,'value':v,
                         'quarter':q,'quarter_last':last,'quarter_closed':closed,
                         'support':'observed','currency':'RUB','instrument_id':f'OFZ_ZERO_{int(t*12)}M',
                         'series_id':'cbr.zcyc_params','unit':'annual_decimal','status':'snapshot_only',
                         'source':'https://www.cbr.ru/hd_base/zcyc_params/','vintage':'2026-12-14',
                         'available_ts':stamp,'ingested_ts':stamp})
    table=pa.Table.from_pylist(rows,schema=SCHEMA)
    tmp=OUT.with_suffix('.parquet.tmp')
    pq.write_table(table,tmp,compression='zstd')
    back=pq.read_table(tmp)
    check(back.equals(table,check_metadata=True),'round trip')
    audit(back,values,info)
    conventions(back,values)
    with (META/'gov_zero_coverage.csv').open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.writer(stream)
        writer.writerow('tenor_years,first,last,dates,distinct_yields,min_decimal,max_decimal,closed_quarters'.split(','))
        for i,t in enumerate(TENORS):
            col=[v[i] for v in values.values()]
            writer.writerow([t,min(values),max(values),len(col),len(set(col)),min(col),max(col),sum(last and closed for _,last,closed in info.values())])
    tmp.replace(OUT)
    print(back.shape)

if __name__=='__main__':main()
