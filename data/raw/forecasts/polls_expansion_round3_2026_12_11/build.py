import csv, datetime, pathlib
p=pathlib.Path('work/poll_next3')
with open('work/poll_next/polls_all.csv',encoding='utf-8-sig',newline='') as f:
    rows=list(csv.DictReader(f)); fields=list(rows[0])
new=[
('P37','2025-07-25','2025-07-16','10:46','not_explicit','','18','','majority:18','consensus_only','https://www.rbc.ru/quote/news/article/6877516c9a794791cdb288fa','РБК пишет, что большинство опрошенных ждёт 18%; число и состав респондентов не раскрыты, в исходном материале есть интервальные оценки 18–19%. Медиану строго не подтверждаем. Исходный материал https://www.rbc.ru/quote/news/article/686e743a9a7947677db174e9 .'),
('P38','2025-04-25','2025-04-21','09:06 AM','not_explicit','21','21','25','21:25','median_reconstructed','https://www.investing.com/news/economy-news/russian-central-bank-expected-to-keep-key-rate-on-hold-at-21-3993551','Все 25 участников Reuters указали 21%; медиана 21%. Дата после t−7. Время обновления 09:17, часовой пояс не указан.'),
('P39','2025-03-21','2025-02-28','09:12 AM','EST','','21','11','','consensus_only','https://www.streetinsider.com/Reuters/Russia%27s%2Bcentral%2Bbank%2Bseen%2Bkeeping%2Bkey%2Binterest%2Brate%2Bon%2Bhold%2Bat%2BMarch%2Bmeeting%3A%2BReuters%2Bpoll/24425776.html','Reuters: прогноз 21% по опросу 11 экономистов; распределение ответов и тип агрегата не раскрыты. Медиана не подтверждена.'),
('P40','2019-06-14','2019-05-31','10:32 AM','not_explicit','','7.5','','','average_not_median','https://www.investing.com/news/economy-news/russian-central-bank-seen-cutting-rates-in-june-as-economy-slows-reuters-poll-1884408','Reuters: средний прогноз 7,5% на заседание 14 июня; медиана и число ответов на вопрос о ставке не подтверждены. Обновлено в 10:35 по времени сайта.'),
('P41','2025-07-25','2025-07-23','14:08','not_explicit','18','18','12','18:10','median_reconstructed_secondary','https://smart-lab.ru/blog/1183429.php','Вторичный пересказ: 10 из 12 экспертов опроса Forbes за 18%; медиана восстанавливается. Сам этот источник опубликован после t−7, первоначальную дату опроса не устанавливает.')]
added=[]
for id,meeting,pub,time,tz,median,consensus,n,dist,status,url,note in new:
    cutoff=(datetime.date.fromisoformat(meeting)-datetime.timedelta(days=7)).isoformat()
    row=dict(zip(fields,[id,meeting,pub,time,tz,median,consensus,n,dist,status,cutoff,str(pub<cutoff),str(pub<meeting),'False',url,note]))
    rows.append(row);added.append(row)
for name,data in [('polls_all.csv',rows),('polls_added.csv',added)]:
    with (p/name).open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(data)
with open('work/audit_completion/calendar.csv',encoding='utf-8-sig',newline='') as f: calendar=list(csv.DictReader(f))
coverage=[]
for c in calendar:
    d=c['meeting_date']; group=[r for r in rows if r['meeting_date']==d]; early=[r for r in group if r['eligible_before_t_minus_7_by_date']=='True']; med=[r for r in early if str(r['median_rate_pct']).strip() and r['median_status'].startswith('median_')]
    coverage.append(dict(meeting_date=d,meeting_type=c['meeting_type'],polls_found=len(group),before_t7_count=len(early),before_t7_confirmed_median_count=len(med),before_t7_confirmed_median_ids=';'.join(r['poll_id'] for r in med),before_t7_other_ids=';'.join(r['poll_id'] for r in early if r not in med),last_prerelease_verified='False'))
with (p/'calendar_poll_coverage.csv').open('w',encoding='utf-8-sig',newline='') as f:
    w=csv.DictWriter(f,fieldnames=list(coverage[0]));w.writeheader();w.writerows(coverage)
assert len(rows)==41 and len({r['poll_id'] for r in rows})==41 and len(calendar)==68
print('records',len(rows),'added',len(added),'meetings',sum(bool(x['polls_found']) for x in coverage),'early confirmed',sum(bool(x['before_t7_confirmed_median_count']) for x in coverage))
