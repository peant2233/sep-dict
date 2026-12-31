"""Fetch canonical SEP page titles for entries whose table-of-contents title
was reconstructed from a nested grouping label (e.g. "luck: moral").
Results are written incrementally, so the build can use a partial map.
"""
import json
import re
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
from sepdict.official import parse_official_contents

official = parse_official_contents(BASE / 'source' / 'sep-contents.html')
out = BASE / 'source' / 'sep-canonical-titles.json'
results = {}
if out.exists():
    try:
        results = json.loads(out.read_text(encoding='utf-8'))
    except Exception:
        results = {}

targets = sorted(slug for slug, e in official.items() if e.context and slug not in results)
print('targets', len(targets), 'already', len(results), flush=True)
UA = 'SEP-Dict local personal dictionary builder'
lock = threading.Lock()
start = time.time()


def save():
    with lock:
        out.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding='utf-8')


def fetch(slug):
    url = f'https://plato.stanford.edu/entries/{slug}/'
    try:
        req = urllib.request.Request(url, headers={'User-Agent': UA, 'Connection': 'close'})
        html = urllib.request.urlopen(req, timeout=10).read().decode('utf-8', 'replace')
        h1 = re.search(r'<h1[^>]*>(.*?)</h1>', html, re.S)
        title = None
        if h1:
            title = re.sub(r'<[^>]+>', '', h1.group(1))
            title = re.sub(r'\s+', ' ', title).strip()
        if not title:
            m = re.search(r'<title>(.*?)</title>', html, re.S)
            if m:
                title = re.sub(r'\s+', ' ', m.group(1)).strip()
                title = re.sub(r'\s*\(Stanford Encyclopedia of Philosophy\)\s*$', '', title)
        return slug, title
    except Exception as exc:
        return slug, None


done = 0
with ThreadPoolExecutor(max_workers=8) as pool:
    futures = {pool.submit(fetch, slug): slug for slug in targets}
    for fut in as_completed(futures):
        slug, title = fut.result()
        done += 1
        if title:
            results[slug] = title
            if done % 10 == 0:
                save()
        if done % 25 == 0:
            print(f'progress {done}/{len(targets)} fetched={len(results)} elapsed={time.time()-start:.0f}s', flush=True)
save()
print('fetched total', len(results), 'in', round(time.time() - start, 1), 's', flush=True)
print(out, flush=True)
