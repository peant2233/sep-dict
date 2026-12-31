"""Resolve old SEP entry URLs that now show a retirement notice."""
import concurrent.futures
import json
import re
import sys
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
from sepdict.official import parse_official_contents

MISSING = [
    'scientific-explanation', 'qm-action-distance', 'privacy-medicine', 'time-experience',
    'croce-aesthetics', 'disability-health', 'pufendorf-moral', 'continental-rationalism',
    'theory-bioethics', 'wisdom', 'pineal-gland', 'plato-utopia', 'al-Farabi-logic',
    'al-Farabi-soc-rel', 'epigenesis', 'evolution-to-1872', 'evolutionary-genetics',
    'biology-self', 'wyclif-political', 'statphys-boltzmann', 'Russellian-monism',
]
official = parse_official_contents(BASE / 'source' / 'sep-contents.html')


def fetch(slug):
    url = f'https://plato.stanford.edu/entries/{slug}/'
    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'SEP-Dict local personal dictionary builder'})
        html = urllib.request.urlopen(req, timeout=25).read().decode('utf-8', 'replace')
    except Exception as exc:
        return slug, 'ERR', str(exc)
    title = re.search(r'<title>(.*?)</title>', html, re.S)
    title = re.sub(r'\s+', ' ', re.sub('<[^>]+>', '', title.group(1))).strip() if title else ''
    if 'Document Retired' not in html:
        if 'Document Not Found' in html:
            return slug, 'NOT_FOUND', title
        return slug, 'CURRENT', title
    # Find the first entry link in the retirement body (usually the replacement).
    links = re.findall(r'href="(?:\.\./|https?://plato\.stanford\.edu/entries/)([^"/#?]+)/?"', html)
    links = [x for x in links if x != slug]
    return slug, 'RETIRED', links[:4]


with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
    results = list(pool.map(fetch, MISSING))

mapping = {}
for slug, status, detail in results:
    if status == 'RETIRED':
        for candidate in detail:
            if candidate in official:
                mapping[slug] = candidate
                break
        print(f'{status:9s} {slug:28s} -> {detail}  chosen={mapping.get(slug)}')
    else:
        print(f'{status:9s} {slug:28s} {detail}')

out = BASE / 'source' / 'sep-retired-links.json'
out.write_text(json.dumps(mapping, ensure_ascii=False, indent=1), encoding='utf-8')
print('saved', out, 'mapping', len(mapping))
