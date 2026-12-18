"""ECHO overnight snapshot, Python 3.12 with openpyxl and pyarrow."""
import csv,json,hashlib,math
from datetime import datetime,date,timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo
import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq

D=Path(__file__).resolve().parents[1]/'data'
C=D/'raw/cbr'
M=D/'raw/moex/free_data_extension_2026-12-11'
OUT=D/'clean/overnight.parquet'
TZ=ZoneInfo('Europe/Moscow')
TS=pa.timestamp('us',tz=TZ.key)
HASH={r['path']:r['sha256'] for r in json.loads((D/'metadata/manifest.json').read_text())['files']}
used=set()
def check(ok,msg):
    if not ok: raise ValueError(msg)

def verified(path):
    check(hashlib.sha256(path.read_bytes()).hexdigest()==HASH[path.relative_to(D).as_posix()],path)
    used.add(path)
    return path

def excel(file,sheet):
    w=openpyxl.load_workbook(verified(C/file),read_only=True,data_only=True)
    rows=list(w[sheet].values)
    w.close()
    return rows

def rate(x):
    if x is None:return None
    v=float(Decimal(str(x))/100)
    check(math.isfinite(v),x)
    return v

def market(code):
    result={}
    with verified(M/(code+'.csv')).open(encoding='utf-8-sig') as file:
        for r in csv.DictReader(file):
            d=date.fromisoformat(r['date'])
            check(d not in result and (r['indicator'],r['currency'],r['board'])==(code,'RUB','MMIX'),d)
            result[d]=rate(r['close_pct'])
    iss={}
    for path in (M/'raw').glob(code+'_[0-9]*.json'):
        h=json.loads(verified(path).read_bytes())['history']
        for values in h['data']:
            row=dict(zip(h['columns'],values))
            d=date.fromisoformat(row['TRADEDATE'])
            check(d not in iss and row['SECID']==code and row['BOARDID']=='MMIX',d)
            iss[d]=rate(row['CLOSE'])
    check(iss==result,(code,len(iss),len(result)))
    return result

def central():
    rc=excel('RC_F31_12_2018_T11_12_2026.xlsx','RC')
    check(rc[0]==tuple('DT ruo vol T C MinRate Percentile25 Percentile75 MaxRate StatusXML DateUpdate'.split()),'RC schema')
    fixes={}
    for ts,u,v,t,b,lo,q1,q3,hi,status,updated in rc[1:]:
        d=ts.date()
        check(d not in fixes and updated.date()>d and status in (0,1,None),d)
        if status==0:
            check(lo<=q1<=q3<=hi and lo<=u<=hi and 0<b<=2*t,d)
        else:
            check(all(x is None for x in (t,b,lo,q1,q3,hi)),d)
        check((v is None and status==1) or (v is not None and v>0),d)
        rub=None if v is None else Decimal(str(v))*10**9
        check(rub is None or rub==int(rub),d)
        fixes[d]=dict(ruonia=rate(u),volume_rub=None if rub is None else int(rub),n_trades=t,n_banks=b,
            min_rate=rate(lo),q25=rate(q1),q75=rate(q3),max_rate=rate(hi),status_xml=status,
            ruonia_update_ts=updated.replace(tzinfo=TZ))
    cb={}
    for r in excel('cbr_interest_rate_corridor_2019-2026.xlsx','Для анализа'):
        if len(r)<2 or not isinstance(r[1],datetime):continue
        _,ts,k,lo,repo,hi,miacr,u=r
        d=ts.date()
        check(d not in cb and lo<k<hi and hi==repo and rate(u)==fixes.get(d,{}).get('ruonia'),d)
        cb[d]=dict(key_rate=rate(k),corridor_low=rate(lo),corridor_high=rate(hi),miacr=rate(miacr))
    check(len(cb)==1967 and len(fixes)==1951 and fixes.keys()<=cb.keys(),'CB coverage')
    return cb,fixes

SCHEMA=pa.schema([('trade_date',pa.date32()),('value_date',pa.date32())]
    +[(k,pa.float64()) for k in 'key_rate corridor_low corridor_high miacr ruonia min_rate q25 q75 max_rate rusfar_on rusfar_1m value'.split()]
    +[('volume_rub',pa.int64()),('n_trades',pa.int32()),('n_banks',pa.int32()),('status_xml',pa.int8()),('outside_corridor',pa.bool_())]
    +[(k,TS) for k in 'ruonia_update_ts ingested_ts event_ts published_ts available_ts'.split()]
    +[(k,pa.string()) for k in 'series_id instrument_id status source unit vintage'.split()],
    metadata={'value':'RUONIA annual decimal. Null means missing fixing. StatusXML is preserved.',
    'availability':'Snapshot only. RC DateUpdate interpreted in Moscow time. No simultaneous quote time assumed.',
    'rusfar':'MOEX ISS MMIX CLOSE, RUB, annual decimal. No forward fill.'})

def validate(table,series):
    rows=table.to_pylist()
    check([r['trade_date'] for r in rows]==sorted(set().union(*series)),'date union')
    bydate={r['trade_date']:r for r in rows}
    for r in rows:
        d=r['trade_date']
        for src in series[:2]:
            check(all(r[k]==v for k,v in src.get(d,{}).items()),d)
        check(r['rusfar_on']==series[2].get(d) and r['rusfar_1m']==series[3].get(d),d)
        check((r['ruonia'] is not None)==(d in series[1]) and r['value']==r['ruonia'],d)
    check(sum(r['outside_corridor'] is True for r in rows)==4,'corridor flags')
    changes={p['effective_date']:p['announced_rate'] for p in pq.read_table(D/'clean/policy.parquet').to_pylist() if p['change_bp']}
    level=rows[0]['key_rate']
    for r in rows:
        level=changes.get(r['trade_date'],level)
        check(level==r['key_rate'],r['trade_date'])
    fixed={d:round(r['ruonia']*10000)-round(r['key_rate']*10000) for d,r in bydate.items() if r['ruonia'] is not None}
    count=0
    for p in pq.read_table(D/'clean/reserve_periods.parquet').to_pylist():
        if p['status']!='closed':continue
        vals=[]
        for i in range(p['days']):
            d=p['start_date']+timedelta(days=i)
            if d in fixed:vals.append(fixed[d])
            elif d>=date(2025,1,15):vals.append(fixed[max(k for k in fixed if k<d)])
        check(vals and 2*abs(sum(vals)-len(vals)*p['ruonia_spread_bp'])<=len(vals),p['pu_id'])
        count+=1
    check(count==95,'PU count')
    print(table.shape,len(used),min(bydate),max(bydate),sum(r['ruonia'] is not None and r['rusfar_on'] is not None for r in rows))
    print({k:table[k].null_count for k in table.column_names[:19]})

def main():
    cb,fixes=central()
    on,month=market('RUSFAR'),market('RUSFAR1M')
    check((len(on),len(month))==(1862,1853),'ISS coverage')
    stamp=datetime.fromtimestamp(max(f.stat().st_mtime for f in used),TZ)
    rows=[]
    for d in sorted(set(cb)|set(on)|set(month)):
        rc=fixes.get(d,{})
        rows.append(dict(trade_date=d,value_date=d,**cb.get(d,{}),**rc,rusfar_on=on.get(d),rusfar_1m=month.get(d),
            outside_corridor=(not cb[d]['corridor_low']<=rc['ruonia']<=cb[d]['corridor_high']) if rc else None,
            value=rc.get('ruonia'),ingested_ts=stamp,available_ts=stamp,status='snapshot_only',vintage='2026-12-14',
            series_id='cbr.ruonia',instrument_id='RUONIA',unit='annual_decimal',source='|'.join(
            k for k,v in [('CBR.irb_ommir',cb),('CBR.RC',fixes),('MOEX.RUSFAR',on),('MOEX.RUSFAR1M',month)] if d in v)))
    table=pa.Table.from_pylist(rows,schema=SCHEMA)
    tmp=OUT.with_suffix('.parquet.tmp')
    pq.write_table(table,tmp,compression='zstd')
    back=pq.read_table(tmp)
    check(back.equals(table,check_metadata=True),'round trip')
    validate(back,(cb,fixes,on,month))
    tmp.replace(OUT)

if __name__=='__main__':main()
