from build_products import *
from collections import Counter
import re
months='январь февраль март апрель май июнь июль август сентябрь октябрь ноябрь декабрь'.split()
rows=pq.read_table(OUT).to_pylist()
index={(r['month'],r['segment'],r['maturity_bucket']):r for r in rows}
terms=list(TERMS)[:11]
short=[terms[i] for i in [1,3,4,5,6,8,9,10]]
def validate_source(filename,sheets,labels):
    wb=openpyxl.load_workbook(META/'audit_sources'/filename,read_only=True,data_only=True)
    for pos,col in zip(sheets,['rate','turnover_share']):
        checked=set()
        missing=0
        errors=[]
        for r in wb.worksheets[pos].values:
            if not r:continue
            bits=str(r[0]).lower().split()
            if len(bits)!=2 or bits[0] not in months or not bits[1].isdigit():continue
            d=date(int(bits[1]),months.index(bits[0])+1,1)
            if not date(2014,1,1)<=d<=date(2026,10,1):continue
            for i,(name,term) in enumerate(labels,1):
                key=d,name,TERMS[term][0]
                v=r[i]
                if not isinstance(v,(float,int)):
                    missing+=1
                    v=None
                if index[key][col]!=pct(v):errors.append((key,index[key][col],r[i]))
                checked.add(key)
        print(filename,col,len(checked),missing,len(errors),errors[:2])
        check(len(checked)==154*len(labels) and not errors,col)
    wb.close()
validate_source('deposits.xlsx',[0,3],[('Вклады ФЛ',t) for t in terms]+[('Депозиты НФО',t) for t in short])
validate_source('loans_nonfin.xlsx',[0,4],[('Кредиты НФО',t) for t in short])
