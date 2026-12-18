from pathlib import Path
import pyarrow.parquet as pq,datetime as dt,statistics as st,csv,re
from bisect import bisect_right
from decimal import Decimal
from fractions import Fraction
from build_reserve_periods import METRICS
data=Path(__file__).resolve().parents[1]/'data'
meta=data/'metadata'
def official(name):
    result={}
    for tr in re.findall(r'<tr[^>]*>(.*?)</tr>',(meta/'audit_sources'/name).read_text(),re.S):
        cells=re.findall(r'<td[^>]*>(.*?)</td>',tr,re.S)
        if cells and re.fullmatch(r'\d\d\.\d\d\.\d{4}',cells[0]):
            d=dt.datetime.strptime(cells[0],'%d.%m.%Y').date()
            if d in result: raise ValueError(d)
            result[d]=[Decimal(''.join(re.sub('<[^>]+>','',x).split()).replace(',','.')) for x in cells[1:]]
    return result
def read(n):return pq.read_table(data/'clean'/f'{n}.parquet').to_pylist()
l={r['value_date']:r for r in read('liquidity')}
ks=sorted(l)
p=[r for r in read('reserve_periods') if r['status']=='closed']
day=dt.timedelta(days=1)
web=official('BSliquidityMA.html')
out=[]
for r in p:
    s=r['start_date']; n=r['days']; dates=[s+i*day for i in range(n)]
    if len(web[s])!=len(METRICS): raise ValueError(s)
    for k,v in zip(METRICS,web[s]):
        if r[k]!=v*(1 if k.endswith('_bp') else 10**9):raise ValueError((s,k,v,r[k]))
    target=r['avg_current_accounts_rub']
    obs=[ks[bisect_right(ks,d)] for d in dates]
    gap=sum(d+day not in l for d in dates)
    err=Fraction(sum(l[d]['current_accounts_rub'] for d in obs),n)-target
    deficit=Fraction(sum(l[d]['deficit_rub'] for d in obs),n)-r['avg_deficit_rub']
    out.append([s,n,gap,target,round(err),abs(err)<=10**8,round(deficit),abs(err+deficit)<=2*10**8])
print(len(out),sum(x[1] for x in out),sum(x[2] for x in out),sum(x[5] for x in out),sum(x[7] for x in out if not x[5]),st.median(abs(x[4]) for x in out))
with (meta/'reserve_accounts_audit.csv').open('w',encoding='utf-8-sig',newline='') as fp:
    writer=csv.writer(fp)
    writer.writerow('start,days,missing_next_calendar_openings,official_accounts_rub,proxy_error_rub,within_rounding,deficit_error_rub,combined_within_rounding'.split(','))
    writer.writerows(out)

