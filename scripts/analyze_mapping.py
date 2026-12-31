import sys, re, json
from pathlib import Path
from collections import Counter, defaultdict
BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
from sepdict.official import parse_official_contents
from sepdict.text import OfficialIndex, parse_heading, extract_metadata, normalize_for_match

root = BASE / 'source' / 'SEP-CN-main'
official = parse_official_contents(BASE / 'source' / 'sep-contents.html')
index = OfficialIndex(list(official.values()))

# all entry markdown files under letter directories
files = {}
for letter in 'abcdefghijklmnopqrstuvwxyz':
    d = root / letter
    if not d.exists():
        continue
    for p in d.rglob('*.md'):
        files[p.relative_to(root).as_posix()] = p
print('files', len(files))

# category map
cat_map = {}
for line in (root / 'mu-lu-s.md').read_text(encoding='utf-8').splitlines():
    if line.startswith('# '):
        cat = line[2:].strip()
        sub = ''
    elif line.startswith('## '):
        sub = line[3:].strip()
    else:
        m = re.match(r'^\s*[*-] \[(.+?)\]\((.+?\.md)\)\s*$', line)
        if m:
            path = m.group(2)
            if path not in cat_map:
                cat_map[path] = (cat, sub)
print('cat map', len(cat_map), 'categories', len(Counter(v[0] for v in cat_map.values())))

records = {}
for rel, p in files.items():
    txt = p.read_text(encoding='utf-8')
    lines = txt.splitlines()
    heading = lines[0] if lines else ''
    info = parse_heading(heading, index)
    pub, upd, body = extract_metadata(txt)
    rec = {
        'path': rel,
        'heading': heading,
        'info': info,
        'pub': pub,
        'upd': upd,
        'body_chars': len(body.strip()),
        'has_content': len(body.strip()) >= 80 and not info.is_alias,
        'is_readme': p.name == 'README.md',
        'category': cat_map.get(rel, ('', '')),
    }
    records[rel] = rec

# parent links
for rel, rec in records.items():
    p = Path(rel)
    parent = None
    if p.name == 'README.md':
        parent_readme = root / p.parent.parent / 'README.md'
        if parent_readme.exists():
            parent = parent_readme.relative_to(root).as_posix()
    else:
        parent_readme = root / p.parent / 'README.md'
        if parent_readme.exists():
            parent = parent_readme.relative_to(root).as_posix()
    rec['parent'] = parent

# children
children = defaultdict(list)
for rel, rec in records.items():
    if rec['parent']:
        children[rec['parent']].append(rel)

# remap official for children using parent context
def map_child(rec):
    info = rec['info']
    en = info.title_en
    if not en:
        return None
    parent_rel = rec['parent']
    if not parent_rel:
        # main entry: keep global match
        return info.official
    parent = records[parent_rel]
    p_info = parent['info']
    context = p_info.official.title if p_info.official else p_info.title_en
    if not context:
        return None
    ctx = normalize_for_match(context)
    child = normalize_for_match(en)
    if not child:
        return None
    candidates = []
    for e in official.values():
        full = normalize_for_match(e.title)
        if not full.startswith(ctx + ' '):
            continue
        raw = normalize_for_match(e.raw)
        if full.endswith(child) or raw.endswith(child):
            candidates.append(e)
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    # Prefer exact raw-title match and the shortest full title.
    exact = [e for e in candidates if normalize_for_match(e.raw) == child]
    pool = exact or candidates
    pool.sort(key=lambda e: len(e.title))
    return pool[0]

for rel, rec in records.items():
    rec['mapped_official'] = map_child(rec)
    if not rec['parent']:
        rec['mapped_official'] = rec['info'].official

counts = Counter()
for rec in records.values():
    if rec['info'].is_alias:
        counts['alias'] += 1
    elif rec['has_content']:
        counts['content'] += 1
        if rec['mapped_official']:
            counts['content_official'] += 1
        else:
            counts['content_unmapped'] += 1
    else:
        counts['stub'] += 1
        if rec['mapped_official']:
            counts['stub_official'] += 1
        else:
            counts['stub_unmapped'] += 1
print(counts)
print('stub with children', sum(1 for rel, rec in records.items() if not rec['has_content'] and not rec['info'].is_alias and children[rel]))
print('stub no official children', sum(1 for rel, rec in records.items() if not rec['has_content'] and not rec['info'].is_alias and not rec['mapped_official'] and children[rel]))
print('stub no official no children', sum(1 for rel, rec in records.items() if not rec['has_content'] and not rec['info'].is_alias and not rec['mapped_official'] and not children[rel]))

# coverage
covered = set()
for rec in records.values():
    if rec['has_content'] and rec['mapped_official']:
        covered.add(rec['mapped_official'].slug)
print('official unique covered by content', len(covered), 'of', len(official))
stub_covered = set(rec['mapped_official'].slug for rec in records.values() if not rec['has_content'] and not rec['info'].is_alias and rec['mapped_official'])
print('official stub titles', len(stub_covered), 'union', len(covered | stub_covered), 'uncovered', len(official) - len(covered | stub_covered))

# collisions
by_slug = defaultdict(list)
for rel, rec in records.items():
    if rec['mapped_official'] and not rec['info'].is_alias:
        by_slug[rec['mapped_official'].slug].append(rel)
coll = {k: v for k, v in by_slug.items() if len(v) > 1}
print('slug collisions', len(coll))
for k, v in list(coll.items())[:20]:
    print(k, [(x, records[x]['info'].title_zh, records[x]['info'].title_en, records[x]['has_content']) for x in v])

# sample ambiguous mapping
for rel in ['a/a-la-bo-he-yi-si-lan-zhe-xue-xiang-guan-arabic-and-islamic-philosophy-disciplines-in/a-la-bo-he-yi-si-lan-xing-er-shang-xue-metaphysics-amos-bertolacci.md',
            'a/a-la-bo-he-yi-si-lan-zhe-xue-xiang-guan-arabic-and-islamic-philosophy-disciplines-in/README.md',
            'a/mei-xue-aesthetics/README.md',
            'a/mei-xue-aesthetics/19-shi-ji-lang-man-zhu-yi-19th-century-romantic-keren-gorodeisky.md']:
    rec = records.get(rel)
    if not rec:
        print('missing', rel)
        continue
    o = rec['mapped_official']
    print('\n', rel)
    print('zh', rec['info'].title_zh, '| en', rec['info'].title_en, '| parent', rec['parent'])
    print('official', o.slug if o else None, '|', o.title if o else None, '| content', rec['has_content'])

# unmatched contents sample
unmapped = [rec for rec in records.values() if rec['has_content'] and not rec['mapped_official'] and not rec['info'].is_alias]
print('\nunmapped content', len(unmapped))
for rec in unmapped[:30]:
    print(rec['path'], '|', rec['info'].title_zh, '|', rec['info'].title_en, '| parent', rec['parent'])

# save summary
summary = {
    'files': len(files),
    'counts': dict(counts),
    'official': len(official),
    'covered_content': len(covered),
    'covered_stub': len(stub_covered),
    'covered_union': len(covered | stub_covered),
    'collisions': {k: v for k, v in coll.items()},
}
out = BASE / 'work' / 'mapping_report.json'
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding='utf-8')
