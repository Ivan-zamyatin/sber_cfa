"""Reconcile the frozen ECHO snapshot. Use saved CBR HTML snapshots."""
from pathlib import Path
from datetime import datetime
from decimal import Decimal
from collections import Counter
import csv,re,sys
import pyarrow.parquet as pq

data=Path(__file__).resolve().parents[1]/'data'
def load(name):
    return {r['value_date']:r for r in pq.read_table(data/'clean'/f'{name}.parquet').to_pylist()}

def official(path):
    result={}
    for tr in re.findall(r'<tr[^>]*>(.*?)</tr>',Path(path).read_text(),re.S):
        cells=re.findall(r'<td[^>]*>(.*?)</td>',tr,re.S)
        if cells and re.fullmatch(r'\d\d\.\d\d\.\d{4}',cells[0]):
            d=datetime.strptime(cells[0],'%d.%m.%Y').date()
            if d in result: raise ValueError(d)
            result[d]=[int(Decimal(''.join(x.split()).replace(',','.'))*10**9) for x in cells[1:]]
    return result

f=load('liquidity_factors')
l=load('liquidity')
for src,local,fields in [(data/"metadata/audit_sources/flikvid.html",f,list(next(iter(f.values())))[1:9]),
                         (data/"metadata/audit_sources/bliquidity.html",l,list(next(iter(l.values())))[2:16])]:
    if not src.exists() and local is l:
        print("Balances from local snapshot only")
        continue
    web=official(src)
    dates={d for d in local if d>=min(f)}
    bad=[d for d in dates if web.get(d)!=[local[d][k] for k in fields]]
    print(src,len(web),len(dates),len(bad),bad[:4])
    if bad: raise ValueError('Mismatch with CBR')
# Common openings. Each intervening flow counts exactly once.
keys=sorted(l.keys()&f.keys())+[max(l)]
rows=[]
for i,j in zip(keys,keys[1:]):
    flows=[d for d in f if i<=d<j]
    residual=l[j]['current_accounts_rub']-l[i]['current_accounts_rub']-sum(f[d]['net_flow_rub'] for d in flows)
    rows.append((i,j,flows,residual))
with (data/'metadata/liquidity_factors_reconciliation.csv').open(encoding='utf-8-sig') as file:
    original={r['flow_dates']:int(r['residual_rub']) for r in csv.DictReader(file) if r['beyond_rounding']=='True'}
audit=[]
for n,(i,j,flows,r) in enumerate(rows):
    for d in flows:
        if str(d) not in original: continue
        matches=[]
        for m in [n-1,n+1]:
            if 0<=m<len(rows):
                a,b,g,s=rows[m]
                if r*s<0 and abs(r+s)<=(2*(len(flows)+len(g))+1)*10**8:
                    matches.append((abs(r+s),a,r+s))
        _,partner,pair=min(matches,default=(None,None,None))
        flag='calendar' if abs(r)<=(2*len(flows)+1)*10**8 else 'offset_candidate' if partner else 'unresolved'
        audit.append([d,original[str(d)],i,j,r,flag,partner,pair])
if len(audit)!=len(original): raise ValueError('Incomplete coverage')
print(Counter(r[5] for r in audit))
print('new',[(i,r) for i,j,g,r in rows if abs(r)>(2*len(g)+1)*10**8 and not any(str(d) in original for d in g)])
print('largest unresolved',sorted([r for r in audit if r[5]=='unresolved'],key=lambda x:-abs(x[4]))[:4])
print('multi',[(i,j,g,r) for i,j,g,r in rows if len(g)>1])
with (data/'metadata/liquidity_factors_258.csv').open('w',encoding='utf-8-sig',newline='') as file:
    w=csv.writer(file)
    w.writerow('flow_date original_residual_rub common_start common_end aligned_residual_rub flag adjacent_start two_interval_residual_rub'.split())
    w.writerows(audit)

with (data/'metadata/liquidity_factors_aligned.csv').open('w',encoding='utf-8-sig',newline='') as file:
    w=csv.writer(file)
    w.writerow('start,end,flow_dates,residual_rub,rounding_bound_rub,beyond_rounding,new_exception'.split(','))
    for i,j,g,r in rows:
        bound=(2*len(g)+1)*10**8
        w.writerow([i,j,','.join(map(str,g)),r,bound,abs(r)>bound,abs(r)>bound and not any(str(d) in original for d in g)])
