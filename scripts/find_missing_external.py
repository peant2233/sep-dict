import collections
import re
import sqlite3
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
c = sqlite3.connect(BASE / 'data' / 'sep.db')
rows = c.execute('select slug,html from entries').fetchall()
slugs = {r[0] for r in rows}
missing = collections.Counter()
for slug, html in rows:
    for m in re.finditer(r'href="https?://plato\.stanford\.edu/entries/([^"#?/]+)', html or ''):
        target = m.group(1)
        if target not in slugs:
            missing[target] += 1
print('missing unique', len(missing), 'refs', sum(missing.values()))
for target, n in missing.most_common():
    print(f'{n:3d} {target}')
