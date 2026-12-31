import sqlite3, sys
from pathlib import Path
BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
from sepdict.text import tokenize_fts
conn = sqlite3.connect(BASE / 'data' / 'sep.db')
conn.row_factory = sqlite3.Row
print('meta:', {r['key']: r['value'] for r in conn.execute('select * from meta')})
print('counts:', conn.execute('select kind, count(*) from entries group by kind').fetchall())
# show entries with content and bad titles
for row in conn.execute("select slug,title_zh,title_en,authors,kind,body_chars from entries where title_en like '%(%' or title_en like '%&#%' limit 20"):
    print('BAD?', dict(row))
print('\nSamples:')
for slug in ['abduction','beauty','agency','shared-agency','aesthetics','aesthetics-critical-theory','arabic-islamic-metaphysics','logic-action','kant-immanuel','plato','voltaire']:
    row = conn.execute('select slug,title_zh,title_en,kind,body_chars,summary from entries where slug=?', (slug,)).fetchone()
    print(slug, dict(row) if row else None)
# FTS test
def q(query, limit=10):
    terms = []
    for term in query.split():
        toks = tokenize_fts(term).split()
        if not toks: continue
        q = '"' + ' '.join(toks) + '"'
        if len(toks) == 1 and toks[0].isascii() and toks[0].isalpha() and len(toks[0]) >= 3:
            q += '*'
        terms.append(q)
    match = ' AND '.join(terms)
    rows = conn.execute('select e.slug,e.title_zh,e.title_en,e.kind,bm25(search_fts,10.0,4.0,1.0) rank from search_fts join entries e on e.id=search_fts.rowid where search_fts match ? order by rank limit ?', (match, limit)).fetchall()
    return match, [dict(r) for r in rows]
for query in [' abduction', '道德运气', '康德', 'Kant', 'problem of evil', '逻辑', 'knowledge argument', 'akrasia', '美学']:
    try:
        print('\nQ', query, q(query))
    except Exception as e:
        print('ERR', query, e)
# aliases sample
print('\naliases:')
for row in conn.execute('select name,target_slug from aliases limit 20'):
    print(dict(row))
