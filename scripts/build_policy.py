"""Build and check the 2026-12-14 policy snapshot with Python 3.12."""
import csv, hashlib, json, re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq

DATA = Path(__file__).resolve().parents[1] / "data"
AUDIT = DATA / "raw/forecasts/cbr_audit_polls_2026_12_11"
BOOK = DATA / "raw/cbr/cbr_interest_rate_corridor_2019-2026.xlsx"
OUT = DATA / "clean/policy.parquet"
MSK = ZoneInfo("Europe/Moscow")
TS = pa.timestamp("us", tz=MSK.key)
VINTAGE = "2026-12-14"
SCHEMA = pa.schema([(k, pa.string()) for k in (
    "event_id","series_id","instrument_id","status","action","unit","vintage",
    "source","decision_source","schedule_source","time_basis","effective_status"
)] + [("scheduled",pa.bool_())] + [(k,pa.date32()) for k in (
    "meeting_date","value_date","effective_date","corridor_date"
)] + [(k,TS) for k in ("release_ts","event_ts","published_ts","available_ts","ingested_ts")]
 + [(k,pa.float64()) for k in ("value","announced_rate","change_bp","corridor_low","corridor_high")])

def check(ok, msg):
    if not ok:
        raise ValueError(msg)

def load():
    hashes = {x["path"]:x["sha256"] for x in json.loads((DATA/"metadata/manifest.json").read_text())["files"]}
    files = [AUDIT/(n+".csv") for n in ("calendar","official_change_audit","four_unresolved_dates")]
    for f in files+[BOOK]:
        check(hashlib.sha256(f.read_bytes()).hexdigest()==hashes[f.relative_to(DATA).as_posix()],str(f))
    tables = []
    for f in files:
        with f.open(encoding="utf-8-sig") as stream:
            tables.append(list(csv.DictReader(stream)))
    wb = openpyxl.load_workbook(BOOK,read_only=True,data_only=True)
    daily = {}
    for r in wb["Для анализа"].values:
        if len(r)>1 and isinstance(r[1],datetime):
            d = r[1].date()
            check(d not in daily and r[3]<r[2]<r[5] and r[4]==r[5],d)
            daily[d] = tuple(round(v*100) for v in (r[2],r[3],r[5]))
    wb.close()
    check(len(daily)==1967,"daily coverage")
    return *tables,daily

def build(calendar,daily):
    rows = []
    prior = daily[min(daily)][0]
    ingested = datetime.fromtimestamp((AUDIT/"calendar.csv").stat().st_mtime,MSK)
    for r in calendar:
        d = date.fromisoformat(r["meeting_date"])
        done = d<=date.fromisoformat(VINTAGE)
        check(done==bool(r["announced_rate_pct"]),d)
        eff = r["decision_effective_date_cbr_verified"]
        eff = date.fromisoformat(eff) if eff else None
        bp = round(float(r["announced_rate_pct"])*100) if done else None
        cd = (eff or d) if done else None
        match = re.search(r'file=(\d{8})_(\d{6})key',r["cbr_release_source"],re.I)
        stamp = datetime.strptime(''.join(match.groups()),'%d%m%Y%H%M%S').replace(tzinfo=MSK) if match else None
        check(not stamp or stamp.date()==d,d)
        available = stamp or (datetime.combine(d+timedelta(days=1),time(),MSK) if done else None)
        rate = bp/10000 if done else None
        rows.append(dict(event_id=f"CBR-{d}",series_id="cbr.policy",instrument_id="RUB_KEY_RATE",
            status="announced" if done else "planned",scheduled=r["meeting_type"]=="scheduled",
            action=r["action"] or None,meeting_date=d,value_date=d,effective_date=eff,
            effective_status="verified" if eff else "unresolved_hold" if done else "pending",
            release_ts=stamp,event_ts=stamp,published_ts=None,available_ts=available,
            time_basis="release_filename_proxy" if stamp else "next_day" if done else "pending",
            ingested_ts=ingested,vintage=VINTAGE,unit="annual_decimal",value=rate,announced_rate=rate,
            change_bp=bp-prior if done else None,corridor_date=cd,
            corridor_low=daily[cd][1]/10000 if cd else None,corridor_high=daily[cd][2]/10000 if cd else None,
            source=r["cbr_release_source"] or r["schedule_source"],
            decision_source=r["cbr_decision_source"] or None,schedule_source=r["schedule_source"]))
        if done:
            prior=bp
    return pa.Table.from_pylist(rows,schema=SCHEMA)

def validate(table,changes,unknown,daily):
    check(table.schema==SCHEMA,"schema")
    rows=table.to_pylist()
    dates=[r["meeting_date"] for r in rows]
    check(len(rows)==68 and dates==sorted(set(dates)),"unique dates")
    check(rows[-1]["meeting_date"]==date(2026,12,18) and rows[-1]["status"]=="planned" and
          all(rows[-1][k] is None for k in ("value","announced_rate","change_bp","available_ts","effective_date","corridor_low","corridor_high")),"future")
    check(sum(r["scheduled"] for r in rows[:-1])==63,"scheduled")
    check({r["meeting_date"].isoformat() for r in rows[:-1] if not r["effective_date"]}==
          {u["meeting_date"] for u in unknown},"unresolved")
    expected={a["meeting_date"]:(a["effective_date"],round(float(a["key_rate_pct"])*100),round(float(a["change_pp"])*100)) for a in changes}
    actual={}
    for r in rows[:-1]:
        d,e,b=r["meeting_date"],r["effective_date"],r["change_bp"]
        rate=round(10000*r["announced_rate"])
        check(r["action"]==("снизить" if b<0 else "повысить" if b>0 else "сохранить"),d)
        check((not e or e>=d) and daily[e or d][0]==rate,d)
        check(r["available_ts"].date()>=d and r["value"]==r["announced_rate"],d)
        if b:
            actual[d.isoformat()]=(e.isoformat(),rate,b)
    check(actual==expected and len(actual)==42,"official changes")
    steps={r["effective_date"]:round(r["value"]*10000) for r in rows[:-1] if r["change_bp"]}
    level=daily[min(daily)][0]
    for d in sorted(daily):
        level=steps.get(d,level)
        check(level==daily[d][0],d)

if __name__=="__main__":
    calendar,changes,unknown,daily=load()
    table=build(calendar,daily)
    tmp=OUT.with_suffix(".parquet.tmp")
    pq.write_table(table,tmp,compression="zstd")
    restored=pq.read_table(tmp)
    check(restored.equals(table),"round trip")
    validate(restored,changes,unknown,daily)
    tmp.replace(OUT)
    print("OK",OUT,table.shape)
