"""Stage 1. Copy and verify source files without changing the originals."""
from pathlib import Path
import hashlib, json, shutil
from collections import Counter

root = Path(__file__).resolve().parents[1]
data = root / 'data'
raw = data / 'raw'

def category(p):
    top = p.parts[0]
    if top.startswith(('panel_', 'calendar_', 'poll_', 'polls_', 'cbr_audit_polls')):
        return 'forecasts'
    if top.startswith('free_data_'):
        if p.name.startswith(('polls', 'meeting_')):
            return 'forecasts'
        if p.name.startswith(('README','manifest','sources','manual_inputs')):
            return 'reference'
        return 'moex'
    if len(p.parts) != 1:
        return None
    if top.startswith('cbr_form101_'):
        return 'bank_reports'
    if top.startswith(('ois-', 'irs-', 'roisfix-')) and p.suffix == '.xlsx':
        return 'cbonds'
    if top.startswith(('indicators_data', 'ofz_payments_')):
        return 'reference'
    if top == 'securities.csv.zip':
        return 'moex'
    if top.startswith(('cbr_', 'RC_', 'comment_', 'forecast_', 'summary_', '20')) and p.suffix in ('.pdf','.xlsx'):
        return 'cbr'

def digest(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

def main():
    for d in ['clean','derived','metadata','raw']:
        (data/d).mkdir(parents=True,exist_ok=True)
    sources = {}
    for entry in root.iterdir():
        if entry.is_symlink() or not category(Path(entry.name)):
            continue
        for f in entry.rglob('*') if entry.is_dir() else [entry]:
            rel = f.relative_to(root)
            if f.is_file() and not f.is_symlink() and not any(s.startswith('.') for s in rel.parts):
                sources[rel] = raw/category(rel)/rel
    pdf = Path('../swap_conventions_and_quotes.pdf')
    if (root/pdf).is_file():
        sources[pdf] = raw/'reference'/pdf.name
    manifest = data/'metadata/manifest.json'
    if manifest.exists():
        missing = {r['source'] for r in json.loads(manifest.read_text())['files']} - set(map(str,sources))
        if missing:
            raise RuntimeError(f'Missing original sources: {sorted(missing)[:5]}')
    records, seen = [], {}
    for rel, dest in sorted(sources.items()):
        src = root/rel
        h = digest(src)
        dest.parent.mkdir(parents=True,exist_ok=True)
        if not dest.exists():
            with src.open('rb') as inp, dest.open('xb') as out:
                shutil.copyfileobj(inp,out)
        if digest(dest) != h:
            raise RuntimeError(f'Checksum mismatch, review manually: {rel}')
        path = dest.relative_to(data).as_posix()
        records.append(dict(source=str(rel),path=path,bytes=src.stat().st_size,
                            sha256=h,duplicate_of=seen.get(h)))
        seen.setdefault(h,path)
    payload = json.dumps(dict(stage=1,files=records),ensure_ascii=False,indent=2)+'\n'
    if not manifest.exists() or manifest.read_text()!=payload:
        temp = manifest.with_suffix('.tmp')
        temp.write_text(payload)
        temp.replace(manifest)
    print(len(records),len(seen),sum(r['bytes'] for r in records),Counter(r['path'].split('/')[1] for r in records))

if __name__ == '__main__':
    main()
