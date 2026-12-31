"""Smoke tests for the running local dictionary API."""
import json
import re
import urllib.parse
import urllib.request

BASE = 'http://127.0.0.1:8787'
FAILS = []


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=20) as r:
        return r.status, r.read().decode('utf-8')


def check(cond, msg):
    print(('PASS ' if cond else 'FAIL ') + msg)
    if not cond:
        FAILS.append(msg)


status, body = get('/api/meta')
meta = json.loads(body)
check(status == 200 and meta['entry_count'] == 2118, 'meta count / status')
check(meta['translated_count'] == 1690, 'translated count')
check(meta['untranslated_count'] == 253, 'untranslated count')
check(meta['collection_count'] == 175, 'collection count')
check(meta['official_count'] == 1877, 'official count')
check(len(meta['categories']) >= 20, 'categories present')
check(meta['daily'] is not None, 'daily entry present')
check(meta.get('ai', {}).get('database_ready') is True, 'AI cache table ready')

status, body = get('/api/search?' + urllib.parse.urlencode({'q': '道德运气', 'limit': '5'}))
res = json.loads(body)
check(res['items'] and res['items'][0]['slug'] == 'moral-luck', 'Chinese search ranks moral-luck first')
check(res['items'][0]['title_en'] == 'Moral Luck', 'canonical English title')

status, body = get('/api/search?' + urllib.parse.urlencode({'q': 'akrasia', 'limit': '5'}))
res = json.loads(body)
check(res['items'] and res['items'][0]['slug'] == 'weakness-will', 'alias search -> weakness-will')

status, body = get('/api/search?' + urllib.parse.urlencode({'q': 'problem of evil', 'limit': '5'}))
res = json.loads(body)
check(any(i['slug'] == 'evil' for i in res['items']), 'English full-text search finds evil')

status, body = get('/api/entry/abduction')
entry = json.loads(body)
check(entry['title_en'] == 'abduction' and entry['kind'] == 'entry', 'entry payload')
check(entry['html'] and entry['summary'], 'entry has rendered HTML and summary')
check('href="/entry/' in entry['html'], 'SEP links rewritten internally')
check('<script' not in entry['html'].lower() and 'onerror=' not in entry['html'].lower(), 'HTML sanitized')
check('Academic Tools' not in entry['html'], 'academic tools stripped')
check(bool(entry['related']), 'related entries present')

status, body = get('/api/entry/beauty')
entry = json.loads(body)
check(entry['kind'] == 'untranslated' and not entry['html'], 'untranslated page')

status, body = get('/api/entries?letter=M&per_page=5')
res = json.loads(body)
check(res['total'] >= 100 and len(res['items']) == 5, 'browse by letter')

status, body = get('/api/random?kind=entry')
random_entry = json.loads(body)
check(bool(random_entry.get('slug')), 'random entry')

for path in ['/', '/about', '/browse', '/bookmarks', '/entry/abduction', '/static/app.js', '/static/style.css']:
    status, body = get(path)
    check(status == 200 and len(body) > 100, f'GET {path}')

if FAILS:
    print(f'\n{len(FAILS)} FAILURES')
    raise SystemExit(1)
print('\nAll smoke tests passed.')
