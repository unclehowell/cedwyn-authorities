#!/usr/bin/env python3
"""Fill the Public Authorities webapp's own data store, data/central.json, with only the central-catalogue fields it needs.
Read-only against the central catalogue (https://cedwyn.bucklerfamily.estate/api/catalogue, read as paged list requests).
data/central.json is a derived cache: never edit it by hand; the central catalogue stays the single source of truth.
The store is per authority: for every authority in data/authorities.json (name, optional aliases and excludes), the
catalogue records whose title or holder names that authority (id, kind, title, date_display, date_sort, status,
holder, page; newest first), plus a count, plus a count of distinct records across all authorities.
If data/authorities.json is missing, the authority list is read from the first column of a register table in
index.html (the 8 Nov 2026 layout). If no authority is found either way the run SKIPS (exit 0) and leaves the store
as it was, so a parked page no longer turns the Actions board red. The file is rewritten only when a record it holds
changed, and a run that cannot read the whole catalogue listing leaves it as it was.
Run by .github/workflows/sync-central.yml. — Sion's Tab agent; authority file, aliases and clean skip added
1 Dec 2026 by the Claude seat (cedwyn-authorities#7)."""
import json, re, sys, time, datetime, pathlib, urllib.request
ROOT = pathlib.Path(__file__).resolve().parent.parent
API = 'https://cedwyn.bucklerfamily.estate/api/catalogue/'
FIELDS = ('id', 'kind', 'title', 'date_display', 'date_sort', 'status', 'holder', 'page')
KINDS = {'evidence', 'artifact', 'missing_record'}
OUT = ROOT / 'data' / 'central.json'   # served at /authorities/data/central.json
LIST = ROOT / 'data' / 'authorities.json'

def from_list_file():
    try:
        doc = json.loads(LIST.read_text(encoding='utf-8'))
    except FileNotFoundError:
        return []
    out = []
    for a in doc.get('authorities') or []:
        n = (a.get('name') or '').strip()
        if n:
            out.append({'name': n, 'aliases': [x for x in a.get('aliases') or [] if len(x.strip()) >= 4],
                        'exclude': [x for x in a.get('exclude') or [] if x.strip()]})
    return out

def from_index_table():
    try:
        html = (ROOT / 'index.html').read_text(encoding='utf-8')
    except FileNotFoundError:
        return []
    out = []
    for row in re.findall(r'(?s)<tr[^>]*>(.*?)</tr>', html):
        cells = re.findall(r'(?s)<td[^>]*>(.*?)</td>', row)
        if cells:
            n = re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', cells[0])).strip().replace('&amp;', '&')
            if n:
                out.append({'name': n.split(' — ')[0].strip(), 'aliases': [], 'exclude': []})
    return out

auths = from_list_file() or from_index_table()
seen, uniq = set(), []
for a in auths:
    if a['name'] not in seen:
        seen.add(a['name']); uniq.append(a)
auths = uniq
if not auths:
    print('SKIP: no authority list (data/authorities.json absent or empty, no register table); data/central.json left as it was')
    sys.exit(0)

def names(a):
    n = a['name']
    out = [n]
    if '(' in n: out.append(n.split('(')[0].strip())   # "Archaeology Data Service (ADS)" -> also the name before the bracket
    if ' — ' in n: out += [p.strip() for p in n.split(' — ')]
    for x in list(out):
        if ' / ' in x: out += [p.strip() for p in x.split(' / ')]   # "Welsh Government / Cadw" -> also each part
    out += a['aliases']
    return [x for x in dict.fromkeys(out) if len(x) >= 4]

def slug(n): return re.sub(r'[^a-z0-9]+', '-', n.lower()).strip('-')

all_rows, total, off = [], None, 0
try:   # one paged listing (/api/catalogue?limit=500&offset=N, edge-cached), matched here
    while True:
        req = urllib.request.Request(f"{API.rstrip('/')}?limit=500&offset={off}", headers={'User-Agent': 'cedwyn-webapp-sync/1.2'})
        page = json.load(urllib.request.urlopen(req, timeout=60))
        rows = page.get('items') or []
        total = page.get('total', total)
        all_rows += rows
        off += len(rows)
        if not rows or (total is not None and off >= total): break
        time.sleep(1)
except Exception as e:
    sys.exit(f'catalogue listing could not be read ({type(e).__name__}: {e}); data/central.json left as it was')
if total is None or len({it.get('id') for it in all_rows if it.get('id')}) < total:
    sys.exit(f'catalogue listing incomplete ({len(all_rows)} of {total}); data/central.json left as it was')

by, distinct = {}, set()
for a in auths:
    recs = {}
    excl = [x.lower() for x in a['exclude']]
    for nm in names(a):
        for it in all_rows:
            hay = ((it.get('title') or '') + ' ' + (it.get('holder') or '')).lower()
            if not it.get('id') or it.get('kind') not in KINDS: continue
            if nm.lower() in hay and not any(x in hay for x in excl):
                recs[it['id']] = {k: it.get(k) for k in FIELDS}
    rows = sorted(recs.values(), key=lambda r: (r.get('date_sort') or '', r['id']), reverse=True)
    distinct.update(recs)
    by[slug(a['name'])] = {'name': a['name'], 'count': len(rows), 'records': rows}

prev = {}
try: prev = json.loads(OUT.read_text(encoding='utf-8'))
except Exception: pass
if prev.get('authorities') == by:
    print('no change', len(distinct), 'records'); sys.exit(0)
doc = {
    'source': API.rstrip('/'),
    'note': "The Public Authorities webapp's own data store: for each authority in data/authorities.json, the "
            'central-catalogue records whose title or holder names it. Derived and read-only; never edit by hand '
            '(tools/sync_central.py rewrites it).',
    'fields': list(FIELDS),
    'match': 'authority name, the name before any bracket, each part either side of a slash or dash, and listed aliases, found in the record title or holder; listed excludes drop a record',
    'synced_utc': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
    'count': sum(v['count'] for v in by.values()),
    'distinct_records': len(distinct),
    'authorities': by}
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
print('written', len(by), 'authorities', len(distinct), 'distinct records', doc['count'], 'links')
