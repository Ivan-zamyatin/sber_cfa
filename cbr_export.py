#!/usr/bin/env python3
"""Выгрузка HTML-таблиц ЦБ. Установка: python3 -m pip install pandas lxml
Запуск: python3 cbr_export.py [URL] [--full | --from DATE --to DATE]
Без URL скрипт попросит вставить ссылку. CSV: UTF‑8 BOM, разделитель ;.
"""
import argparse
import io
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.error import URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import pandas as pd
from lxml import html

DOT_DATE = re.compile(r"\d{2}\.\d{2}\.\d{4}")
NUMBER = re.compile(r"[+-]?(?:\d+|\d{1,3}(?:[ \u00a0\u202f]\d{3})+)(?:[,.]\d+)?")
EMPTY = {"", "-", "—", "–", "н/д", "н.д."}
MAX_BYTES = 60 * 1024 * 1024

def checked_url(url):
    u = urlsplit(url)
    if (u.scheme != "https" or not u.hostname or
        not (u.hostname == "cbr.ru" or u.hostname.endswith(".cbr.ru"))
        or u.username or u.password or u.port not in (None, 443)):
        raise ValueError("Нужна публичная HTTPS-ссылка на cbr.ru.")
    return u

class CBRRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        checked_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def fetch(url):
    checked_url(url)
    with build_opener(CBRRedirect()).open(Request(url), timeout=40) as response:
        payload = response.read(MAX_BYTES + 1)
        if len(payload) > MAX_BYTES:
            raise ValueError("Ответ больше 60 МБ. Уменьши диапазон.")
        return (response.url, response.headers.get_content_type(),
                response.headers.get_content_charset(), payload)

def clean(value):
    return re.sub(r"\s+", " ", str(value)).strip()

def date_argument(value):
    for fmt in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(value, fmt).strftime("%d.%m.%Y")
        except ValueError:
            pass
    raise argparse.ArgumentTypeError("Формат даты: ГГГГ-ММ-ДД или ДД.ММ.ГГГГ.")

def headers_page(body, encoding):
    # Страницы статистики ЦБ используют UTF-8; для явно объявленной иной
    # кодировки оставляем значение сервера.
    return html.fromstring(body, parser=html.HTMLParser(encoding=encoding or "utf-8"))

def apply_period(page, url, start, end, full):
    if not any((start, end, full)):
        return url
    forms = page.xpath("//form[.//input[@name='UniDbQuery.From'] and .//input[@name='UniDbQuery.To']]")
    if len(forms) != 1:
        raise ValueError("На странице нет единственного стандартного фильтра дат ЦБ. "
                         "Скопируй ссылку раздела с историей или убери параметры дат.")
    form = forms[0]
    values = {e.get("name"): e.get("value", "") for e in form.xpath(".//input[@name]")}
    begin, finish = "UniDbQuery.From", "UniDbQuery.To"
    if full:
        limits = form.xpath(".//*[@data-min-date and @data-max-date]")
        if not limits:
            raise ValueError("Страница не сообщает границы архива. Укажи --from и --to.")
        start, end = limits[0].get("data-min-date"), limits[0].get("data-max-date")
    parts = checked_url(url)
    pairs = dict(parse_qsl(parts.query, keep_blank_values=True))
    for k, v in values.items():
        if k.startswith("UniDbQuery.") and v:
            pairs.setdefault(k, v)
    pairs.update({begin: start or pairs.get(begin), finish: end or pairs.get(finish),
                  "UniDbQuery.Posted": "True"})
    a, b = [datetime.strptime(pairs[key], "%d.%m.%Y") for key in (begin, finish)]
    if a > b:
        raise ValueError("Начало периода позже конца.")
    return urlunsplit(parts._replace(query=urlencode(pairs), fragment=""))

def unique_names(headers):
    used = set()
    result = []
    for pos, header in enumerate(headers, 1):
        parts = header if isinstance(header, tuple) else (header,)
        names = []
        for v in parts:
            v = clean(v)
            if (v and not v.startswith("Unnamed:") and v not in names
                and not (len(parts) > 2 and re.fullmatch(r"\d+\s*=.*", v))):
                names.append(v)
        base = " / ".join(names) or f"Столбец {pos}"
        name, n = base, 1
        while name in used:
            n += 1
            name = f"{base} [{n}]"
        used.add(name)
        result.append(name)
    return result

def make_frame(table):
    # Номера столбцов с формулами — служебная строка шапки, не часть данных.
    for tr in table.xpath("./thead/tr|./tr|./tbody/tr"):
        cells = [clean(c.text_content()) for c in tr.xpath("./th|./td")]
        if len(cells) >= 3 and cells[0] == "1" and re.match(r"^2\s*=", cells[1]):
            tr.getparent().remove(tr)
    all_rows = table.xpath("./tr|./thead/tr|./tbody/tr|./tfoot/tr")
    if not all_rows:
        return None
    width = max(sum(int(c.get("colspan", 1)) for c in tr.xpath("./th|./td")) for tr in all_rows)
    fragment = io.StringIO(html.tostring(table, encoding="unicode", method="html"))
    try:
        df = pd.read_html(fragment, flavor="lxml", thousands=None,
                          keep_default_na=False, converters={i: str for i in range(width)})[0]
    except ValueError:
        return None
    if df.empty:
        return None
    # Например, на обзорной странице RUONIA даты идут по столбцам.
    if list(df.columns) == list(range(len(df.columns))) and len(df.columns) >= 2:
        first = [clean(v) for v in df.iloc[0]]
        if first[0].lower().startswith("дата") and all(DOT_DATE.fullmatch(v) for v in first[1:]):
            df = df.T.reset_index(drop=True)
            df.columns = list(df.iloc[0])
            df = df.iloc[1:].reset_index(drop=True)
    df.columns = unique_names(df.columns)
    return df

def normalize(frame):
    for col in frame:
        s = frame[col].map(clean)
        nonempty = s[~s.str.lower().isin(EMPTY)]
        if nonempty.empty:
            frame[col] = s
        elif nonempty.map(lambda v: bool(DOT_DATE.fullmatch(v))).all():
            frame[col] = pd.to_datetime(s.where(~s.str.lower().isin(EMPTY)),
                                         format="%d.%m.%Y", errors="raise").dt.strftime("%Y-%m-%d")
        elif (nonempty.map(lambda v: bool(NUMBER.fullmatch(v.replace("−", "-")))).all()
              and not nonempty.str.match(r"^0\d").any()
              and not re.search(r"\b(?:код|номер|идентификатор|инн|огрн|isin|тикер)\b", col, re.I)):
            values = s.where(~s.str.lower().isin(EMPTY)).str.replace(r"\s+", "", regex=True)
            values = values.str.replace(",", ".", regex=False).str.replace("−", "-", regex=False)
            frame[col] = pd.to_numeric(values, errors="raise")
        else:
            frame[col] = s
    return frame

def export(url, output, start=None, end=None, full=False):
    final_url, mime, encoding, payload = fetch(url)
    parsed = checked_url(final_url)
    source_path = Path(parsed.path.rstrip("/"))
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "_", source_path.name).strip("._") or "cbr"
    if slug in {"dynamic", "dynamics", "archive"} and source_path.parent.name:
        slug = f"{source_path.parent.name}_{slug}"
    if source_path.suffix.lower() in {".csv", ".xlsx", ".xls", ".xml"} and mime not in {"text/html", "application/xhtml+xml"}:
        if start or end or full:
            raise ValueError("Для прямой ссылки на файл нельзя задать период.")
        output.mkdir(parents=True, exist_ok=True)
        target = output / (slug if slug.endswith(source_path.suffix) else "cbr" + source_path.suffix)
        target.write_bytes(payload)
        print(f"Исходный файл: {target.resolve()}")
        return
    if mime not in {"text/html", "application/xhtml+xml"}:
        raise ValueError(f"Ответ не является HTML-таблицей (тип: {mime}).")
    page = headers_page(payload, encoding)
    dated_url = apply_period(page, final_url, start, end, full)
    if dated_url != final_url:
        final_url, mime, encoding, payload = fetch(dated_url)
        if mime not in {"text/html", "application/xhtml+xml"}:
            raise ValueError(f"В ответе на запрос периода не HTML: {mime}.")
        page = headers_page(payload, encoding)
        expected = dict(parse_qsl(urlsplit(dated_url).query))
        fields = {e.get("name"): e.get("value") for e in page.xpath("//input[@name]")}
        if any(fields.get(k) != expected.get(k) for k in ("UniDbQuery.From", "UniDbQuery.To")):
            raise ValueError("ЦБ не применил указанный период. Проверь границы на странице.")
    frames = []
    for table in page.xpath("//table[not(ancestor::table)]"):
        frame = make_frame(table)
        if frame is not None:
            frames.append(normalize(frame))
    if not frames:
        raise ValueError("HTML-таблиц с данными нет. Возможно, нет строк за период "
                         "или данные загружаются скриптом, доступны отдельным файлом или PDF.")
    output.mkdir(parents=True, exist_ok=True)
    print(f"Источник: {final_url}")
    for i, frame in enumerate(frames, 1):
        name = f"{slug}_{i:02}.csv" if len(frames) > 1 else f"{slug}.csv"
        target = output / name
        frame.to_csv(target, sep=";", decimal=",", index=False, encoding="utf-8-sig")
        print(f"{target.resolve()} | {len(frame)} строк × {len(frame.columns)} столбцов")
    if not (start or end or full) and page.xpath("//input[@name='UniDbQuery.From']") and "UniDbQuery.From=" not in final_url:
        print("Выгружен период по умолчанию на странице. Весь архив: --full.")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", nargs="?", help="Публичная ссылка на cbr.ru")
    parser.add_argument("--full", action="store_true", help="весь период из фильтра страницы")
    parser.add_argument("--from", dest="start", type=date_argument)
    parser.add_argument("--to", dest="end", type=date_argument)
    parser.add_argument("--out", type=Path, default=Path("cbr_data"))
    args = parser.parse_args()
    if args.full and (args.start or args.end):
        parser.error("--full нельзя совмещать с --from или --to")
    try:
        export((args.url or input("Вставь ссылку ЦБ: ")).strip(), args.out, args.start, args.end, args.full)
    except (ValueError, URLError, OSError, EOFError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
