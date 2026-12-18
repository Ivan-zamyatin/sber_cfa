"""ECHO products snapshot. Python 3.12 with openpyxl and pyarrow."""
import csv,hashlib,json,itertools
from collections import defaultdict
from datetime import datetime,date,timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo
import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq

D=Path(__file__).resolve().parents[1]/'data'
META=D/'metadata'
BOOK=D/'raw/cbr/cbr_monthly_new_operations_rub.xlsx'
OUT=D/'clean/products.parquet'
MSK=ZoneInfo('Europe/Moscow')
TS=pa.timestamp('us',tz=MSK.key)
BASE='https://www.cbr.ru/vfs/statistics/'
GROUPS={'Вклады ФЛ':('households','deposit','pdko/int_rat/deposits.xlsx'),
        'Депозиты НФО':('nonfinancial_corporations','deposit','pdko/int_rat/deposits.xlsx'),
        'Кредиты НФО':('nonfinancial_corporations','loan','pdko/int_rat/loans_nonfin.xlsx'),
        'Все кредиты ФЛ':('households','loan','pdko/int_rat/loans_ind_new.xlsx'),
        'Ипотека':('households','mortgage','BankSector/Mortgage/02_02_Mortgage.xlsx')}
# ISO durations keep day and year boundaries separate. Original labels define inclusion.
TERMS={'«до востребования»':('demand',None,None),
       'до 30 дней, включая «до востребования»':('short_all','P0D','P30D'),
       'до 30 дней, кроме «до востребования»':('short_term','P1D','P30D'),
       'от 31 до 90 дней':('31_90d','P31D','P90D'),
       'от 91 до 180 дней':('91_180d','P91D','P180D'),
       'от 181 дня до 1 года':('181d_1y','P181D','P1Y'),
       'до 1 года, включая «до востребования»':('upto_1y','P0D','P1Y'),
       'до 1 года, кроме «до востребования»':('term_upto_1y','P1D','P1Y'),
       'от 1 года до 3 лет':('1_3y','P1Y','P3Y'),
       'свыше 3 лет':('over_3y','P3Y',None),
       'свыше 1 года':('over_1y','P1Y',None),
       'Все сроки, без разбивки':('all_terms',None,None)}
SCHEMA=pa.schema([(k,pa.string()) for k in (
    'series_id instrument_id client_type instrument segment maturity_label maturity_bucket maturity_from maturity_to '
    'bucket_type rate_type currency unit status source source_sheet vintage parent_segment').split()]
    +[(k,pa.date32()) for k in ('month','value_date','report_date')]
    +[(k,pa.float64()) for k in ('rate','value','turnover_share','avg_term_months')]
    +[(k,pa.int64()) for k in ('amount_rub','loan_count','source_row')]
    +[(k,pa.bool_()) for k in ('subsidized','in_partition','in_last_60m')]
    +[(k,TS) for k in ('event_ts','published_ts','ingested_ts','available_ts')],
    metadata={'partition':'Filter in_partition within segment/month only. Mortgage overlaps household loans.',
    'maturity':'ISO duration bounds. Follow original maturity_label for inclusion.',
    'turnover_share':'Fraction of monthly flow. No absolute amount inferred.',
    'availability':'Snapshot only. report_date is not publication time.'})

def check(ok,why):
    if not ok: raise ValueError(why)

def pct(v):
    if v is None:return None
    n=Decimal(str(v))
    check(n.is_finite() and 0<=n<=100,v)
    return float(n/100)

def build():
    meta=json.loads((META/'manifest.json').read_text())
    sha=next(r['sha256'] for r in meta['files'] if r['path']==BOOK.relative_to(D).as_posix())
    check(hashlib.sha256(BOOK.read_bytes()).hexdigest()==sha,'hash')
    stamp=datetime.fromtimestamp(BOOK.stat().st_mtime,MSK)
    wb=openpyxl.load_workbook(BOOK,read_only=True,data_only=True)
    records=[]
    raw={}
    for sheet in wb.worksheets[1:]:
        for no,r in enumerate(sheet.values,1):
            if len(r)<2 or not isinstance(r[1],datetime):continue
            m=r[1].date()
            check(m.day==1,m)
            report=term=count=None
            if sheet.title=='Ипотека':
                _,_,rd,y,amount,term,count,flag=r
                seg,label,kind,share='Ипотека','Все сроки, без разбивки','Все сроки',None
                report=rd.date()
                check(report-timedelta(days=1)>=m and (report-timedelta(days=1)).replace(day=1)==m and report.day==1,m)
                check(min(amount,term,count)>0,m)
            else:
                _,_,seg,label,kind,y,share,amount,flag=r
                check(amount is None and (share is None)==(y is None),m)
            client,inst,src=GROUPS[seg]
            bucket,lo,hi=TERMS[label]
            partition=kind=='Детальный срок' or bucket in ('demand','short_term')
            key=f'{client}.{inst}.{bucket}'
            check((flag=='Да')==(date(2021,11,1)<=m<=date(2026,10,1)),m)
            rate=pct(y)
            raw[sheet.title,no]=r
            records.append(dict(series_id='cbr.'+key,instrument_id=key,client_type=client,instrument=inst,
                segment=seg,maturity_label=label,maturity_bucket=bucket,maturity_from=lo,maturity_to=hi,
                bucket_type=kind,currency='RUB',unit='annual_decimal',status='missing' if y is None else 'snapshot_only',
                month=m,value_date=m,report_date=report,rate=rate,value=rate,turnover_share=pct(share),
                amount_rub=None if amount is None else int(Decimal(str(amount))*10**6),avg_term_months=term,
                loan_count=count,in_partition=partition,in_last_60m=flag=='Да',source=BASE+src,
                parent_segment='Все кредиты ФЛ' if inst=='mortgage' else None,
                source_sheet=sheet.title,source_row=no,vintage='2026-12-14',available_ts=stamp,ingested_ts=stamp))
    reference={(r[1],r[2]):r[3:9] for r in wb.worksheets[0].values if len(r)>8 and isinstance(r[3],int)}
    wb.close()
    records.sort(key=lambda r:(r['month'],r['series_id']))
    table=pa.Table.from_pylist(records,schema=SCHEMA)
    tmp=OUT.with_suffix('.parquet.tmp')
    pq.write_table(table,tmp,compression='zstd')
    back=pq.read_table(tmp)
    check(table.equals(back,check_metadata=True),'round trip')
    validate(back.to_pylist(),raw,reference)
    tmp.replace(OUT)
    print(back.shape)

def longest(flags):
    return max((len(list(g)) for ok,g in itertools.groupby(flags) if ok),default=0)

def validate(rows,raw,reference):
    series=defaultdict(list)
    groups=defaultdict(list)
    check(len(rows)==len({(r['month'],r['series_id']) for r in rows})==5497,'keys')
    for r in rows:
        key=r['source_sheet'],r['source_row']
        v=raw.pop(key)
        mortgage=r['instrument']=='mortgage'
        y=v[3] if mortgage else v[5]
        check(r['month']==v[1].date() and r['value']==r['rate']==pct(y),key)
        if mortgage:
            check((r['report_date'],r['amount_rub'],r['avg_term_months'],r['loan_count'])==
                  (v[2].date(),v[4]*10**6,v[5],v[6]),key)
        else:
            check((r['segment'],r['maturity_label'],r['turnover_share'])==(v[2],v[3],pct(v[6])),key)
            if r['in_partition']:groups[r['month'],r['segment']].append(r['turnover_share'])
        series[r['segment'],r['maturity_label']].append(r)
    check(not raw and len(series)==36 and len(groups)==616,'coverage')
    report=[]
    for k,g in sorted(series.items()):
        months=[r['month'].year*12+r['month'].month for r in g]
        check(months==list(range(months[0],months[0]+len(g))),k)
        tail=g[-60:]
        y,s,a=([r[col] is not None for r in tail] for col in ('rate','turnover_share','amount_rub'))
        both=[x and z for x,z in zip(y,s)]
        values=[sum(y),sum(s),sum(a),sum(both),longest(both),longest([x and z for x,z in zip(y,a)])]
        check(all(ref is None or ref==val for ref,val in zip(reference[k],values)),(k,reference[k],values))
        report.append([*k,g[0]['month'],g[-1]['month'],len(g),sum(r['rate'] is None for r in g),*values])
    errors=[]
    for (m,name),v in groups.items():
        check(len(v)==(7 if name=='Вклады ФЛ' else 6),(m,name))
        if None not in v:
            errors.append(abs(sum(v)-1))
            check(errors[-1]<=len(v)*0.00005+1e-12,(m,name,v))
    check(len(errors)==599,len(errors))
    with (META/'products_coverage.csv').open('w',encoding='utf-8-sig',newline='') as fp:
        writer=csv.writer(fp)
        writer.writerow('segment,maturity_label,start,end,months,missing_rates,rates_60,shares_60,amounts_60,pairs_60,run_rate_share_60,run_rate_amount_60'.split(','))
        writer.writerows(report)
    print('Complete partitions',len(errors),'max pp',max(errors)*100)
if __name__=='__main__':build()
