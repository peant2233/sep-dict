"""Build the local SEP dictionary database from a SEP-CN checkout.

The resulting SQLite file is self-contained; the local server only needs the
Python standard library.  Build-time dependencies (markdown-it-py, nh3, lxml)
are used here, not at runtime.
"""
from __future__ import annotations

import argparse
import hashlib
import html as html_lib
import json
import math
import re
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from .official import parse_official_contents
from .text import (
    OfficialIndex,
    extract_metadata,
    extract_summary,
    md_to_text,
    normalize_for_match,
    normalize_search,
    parse_heading,
    render_markdown,
    strip_accents,
    tokenize_fts,
    _rewrite_links,
)

BASE_DIR = Path(__file__).resolve().parent.parent
SOURCE_DIR = BASE_DIR / 'source' / 'SEP-CN-main'
OFFICIAL_HTML = BASE_DIR / 'source' / 'sep-contents.html'
DB_PATH = BASE_DIR / 'data' / 'sep.db'

LETTERS = 'abcdefghijklmnopqrstuvwxyz'
SEARCH_TAIL_HEADINGS = (
    'Bibliography',
    'References',
    'Academic Tools',
    'Other Internet Resources',
    'Related Entries',
)


def slugify_ascii(value: str) -> str:
    value = re.sub(r'[^a-z0-9]+', '-', strip_accents(value or '').lower())
    return value.strip('-')


def short_hash(value: str) -> str:
    return hashlib.sha1(value.encode('utf-8')).hexdigest()[:8]


def refine_title_en(source_title: str, official, is_main: bool) -> str:
    """Repair abbreviated source headings using the official SEP heading.

    SEP-CN occasionally shortens an English headword ("moral" for "moral luck",
    "problem of" for "problem of evil").  When the official title clearly
    completes the fragment, prefer it for display.
    """
    if official is None:
        return source_title
    src = (source_title or '').strip()
    if not src:
        return official.title
    off = official.title
    src_n = normalize_for_match(src)
    off_n = normalize_for_match(off)
    if not src_n:
        return off
    if src_n == off_n:
        return off
    # A fragment that is only the beginning of the official title.
    if off_n.startswith(src_n + ' '):
        return off
    # A dangling "of / in / and ..." cannot be a complete English headword.
    if re.search(r'\b(of|in|and|the|to|for|on|with|from|by|a|an)$', src_n):
        return off
    if is_main and ':' in off and (off_n.endswith(src_n) or off_n.startswith(src_n + ' ')):
        return off
    return src


def searchable_body(body: str) -> str:
    """Drop reference/tool sections before building the full-text index."""
    stop = len(body)
    for heading in SEARCH_TAIL_HEADINGS:
        m = re.search(rf'(?m)^#{{2,4}}\s*{re.escape(heading)}\s*$', body)
        if m:
            stop = min(stop, m.start())
    return body[:stop]


def parse_category_map(root: Path) -> dict[str, tuple[str, str]]:
    cat_map: dict[str, tuple[str, str]] = {}
    path = root / 'mu-lu-s.md'
    if not path.exists():
        return cat_map
    cat = ''
    subcat = ''
    for line in path.read_text(encoding='utf-8').splitlines():
        if line.startswith('# '):
            cat = line[2:].strip()
            subcat = ''
        elif line.startswith('## '):
            subcat = line[3:].strip()
        else:
            m = re.match(r'^\s*[*-] \[(.+?)\]\((.+?\.md)\)\s*$', line)
            if m:
                p = m.group(2)
                if p not in cat_map:
                    cat_map[p] = (cat, subcat)
    return cat_map


def all_entry_files(root: Path) -> dict[str, Path]:
    files: dict[str, Path] = {}
    for letter in LETTERS:
        d = root / letter
        if not d.exists():
            continue
        for p in d.rglob('*.md'):
            files[p.relative_to(root).as_posix()] = p
    return files


def parent_readme(root: Path, rel: str) -> str | None:
    p = Path(rel)
    if p.name == 'README.md':
        cand = root / p.parent.parent / 'README.md'
    else:
        cand = root / p.parent / 'README.md'
    if cand.exists():
        return cand.relative_to(root).as_posix()
    return None


def map_child_official(rec: dict, records: dict[str, dict], official: dict):
    info = rec['info']
    child = normalize_for_match(info.title_en)
    if not child:
        return None
    p = rec['parent']
    if not p:
        return None
    parent = records[p]
    parent_info = parent['info']
    context = parent_info.official.title if parent_info.official else parent_info.title_en
    if not context:
        return None
    ctx = normalize_for_match(context)
    if not ctx:
        return None
    candidates = []
    for e in official.values():
        full = normalize_for_match(e.title)
        raw = normalize_for_match(e.raw)
        if not full.startswith(ctx + ' '):
            continue
        if full.endswith(child) or raw.endswith(child):
            candidates.append(e)
    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]
    exact = [e for e in candidates if normalize_for_match(e.raw) == child]
    pool = exact or candidates
    pool.sort(key=lambda e: len(e.title))
    return pool[0]


def make_records(root: Path, official: dict, index: OfficialIndex) -> tuple[dict[str, dict], dict]:
    files = all_entry_files(root)
    cat_map = parse_category_map(root)
    records: dict[str, dict] = {}
    for rel, path in files.items():
        txt = path.read_text(encoding='utf-8')
        lines = txt.splitlines()
        heading = lines[0] if lines else ''
        info = parse_heading(heading, index)
        pub, upd, body = extract_metadata(txt)
        rec = {
            'path': rel,
            'file': path,
            'heading': heading,
            'info': info,
            'pub': pub,
            'upd': upd,
            'body': body,
            'body_chars': len(body.strip()),
            'has_content': len(body.strip()) >= 80 and not info.is_alias,
            'alias': info.is_alias,
            'category': cat_map.get(rel, ('', '')),
            'parent': parent_readme(root, rel),
        }
        records[rel] = rec

    # First pass: global matches for main entries.
    for rec in records.values():
        rec['mapped_official'] = rec['info'].official

    # Second pass: subentries are matched inside the context of their parent.
    for rel, rec in records.items():
        if rec['parent']:
            rec['mapped_official'] = map_child_official(rec, records, official)

    # Collision resolution: a translated article wins over an untranslated group page.
    by_slug: dict[str, list[str]] = defaultdict(list)
    for rel, rec in records.items():
        if rec['mapped_official'] and not rec['alias']:
            by_slug[rec['mapped_official'].slug].append(rel)
    for slug, rels in by_slug.items():
        if len(rels) <= 1:
            continue
        rels.sort(key=lambda r: (not records[r]['has_content'], records[r]['path'].count('/'), records[r]['path']))
        winner = rels[0]
        for loser in rels[1:]:
            records[loser]['mapped_official'] = None
            records[loser]['collision_lost'] = True
        records[winner]['collision_won'] = True

    # Children (raw directory tree), used to classify group/collection pages.
    children: dict[str, list[str]] = defaultdict(list)
    for rel, rec in records.items():
        if rec['parent']:
            children[rec['parent']].append(rel)
    for rel, rec in records.items():
        rec['children'] = children.get(rel, [])

    # Category inheritance.
    def category_for(rel: str, seen=None):
        seen = seen or set()
        rec = records[rel]
        cat, sub = rec['category']
        if cat:
            return cat, sub
        if rec['parent'] and rec['parent'] not in seen:
            return category_for(rec['parent'], seen | {rel})
        return '', ''

    for rel, rec in records.items():
        rec['category'] = category_for(rel)

    stats = {
        'files': len(records),
        'aliases': sum(1 for r in records.values() if r['alias']),
        'content': sum(1 for r in records.values() if r['has_content']),
        'stubs': sum(1 for r in records.values() if not r['has_content'] and not r['alias']),
        'official_total': len(official),
    }
    return records, {'children': children, 'cat_map': cat_map, 'stats': stats}


def include_records(records: dict[str, dict], official: dict) -> list[dict]:
    included: list[dict] = []
    for rel, rec in records.items():
        info = rec['info']
        if rec['alias']:
            continue
        mapped = rec['mapped_official']
        children = rec['children']
        if rec['has_content']:
            kind = 'entry'
        elif mapped:
            kind = 'untranslated'
        elif children:
            kind = 'collection'
        else:
            continue
        included.append({
            'path': rel,
            'info': info,
            'pub': rec['pub'],
            'upd': rec['upd'],
            'body': rec['body'],
            'body_chars': rec['body_chars'],
            'has_content': rec['has_content'],
            'kind': kind,
            'official': mapped,
            'category': rec['category'][0],
            'subcategory': rec['category'][1],
            'parent_path': rec['parent'],
            'has_children': bool(children),
        })

    # Add untranslated official entries that have no SEP-CN page at all.
    covered = {r['official'].slug for r in included if r['official']}
    for slug, e in official.items():
        if slug in covered:
            continue
        included.append({
            'path': None,
            'info': None,
            'pub': '',
            'upd': '',
            'body': '',
            'body_chars': 0,
            'has_content': False,
            'kind': 'untranslated',
            'official': e,
            'category': '',
            'subcategory': '',
            'parent_path': None,
            'has_children': False,
        })
    return included


def assign_slugs(included: list[dict], records: dict[str, dict]) -> None:
    used: set[str] = set()
    # Official slugs first, to reserve them.
    for rec in included:
        if rec['official']:
            rec['slug'] = rec['official'].slug
            used.add(rec['slug'])
    for rec in included:
        if rec.get('slug'):
            continue
        info = rec['info']
        base = slugify_ascii(info.title_en if info and info.title_en else '')
        if not base:
            base = slugify_ascii(info.title_zh if info else '') or ('entry-' + short_hash(str(rec['path'])))
        if rec['kind'] == 'collection':
            base = 'collection-' + base
        else:
            base = 'sub-' + base
        base = base[:90].strip('-')
        slug = base
        n = 2
        while slug in used:
            slug = f'{base}-{n}'
            n += 1
        rec['slug'] = slug
        used.add(slug)

    for rec in included:
        rec['parent_slug'] = None
        if rec['parent_path']:
            p = records.get(rec['parent_path'])
            if p is not None:
                # Find the included record for this path.
                pass
    path_to_slug = {r['path']: r['slug'] for r in included if r['path']}
    for rec in included:
        if rec['parent_path']:
            rec['parent_slug'] = path_to_slug.get(rec['parent_path'])


def source_url_for(rec: dict, records: dict[str, dict]) -> str:
    if rec.get('official'):
        return rec['official'].url
    # For a translated supplement, link to the parent entry when possible.
    p = rec.get('parent_path')
    seen = set()
    while p and p not in seen:
        seen.add(p)
        parent = records.get(p)
        if parent is None:
            break
        if parent['mapped_official']:
            return parent['mapped_official'].url
        p = parent['parent']
    title = ''
    if rec['info']:
        title = rec['info'].title_en or rec['info'].title_zh
    if not title:
        return ''
    return 'https://plato.stanford.edu/search/searcher.py?query=' + quote(title)


def first_letter(rec: dict) -> str:
    title = ''
    if rec['official']:
        title = rec['official'].title
    if rec['info']:
        title = rec['info'].title_en or title
    t = strip_accents(title or '').lower()
    for ch in t:
        if 'a' <= ch <= 'z':
            return ch.upper()
    return '#'


def sort_title_for(rec: dict) -> str:
    if rec['info']:
        t = rec['info'].title_en or rec['info'].title_zh
    else:
        t = rec['official'].title if rec['official'] else ''
    return normalize_search(strip_accents(t or ''))


def create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        PRAGMA journal_mode=OFF;
        PRAGMA synchronous=OFF;
        CREATE TABLE entries (
            id INTEGER PRIMARY KEY,
            slug TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL,
            title_zh TEXT NOT NULL DEFAULT '',
            title_en TEXT NOT NULL DEFAULT '',
            title_full TEXT NOT NULL DEFAULT '',
            authors TEXT NOT NULL DEFAULT '',
            category TEXT NOT NULL DEFAULT '',
            subcategory TEXT NOT NULL DEFAULT '',
            letter TEXT NOT NULL DEFAULT '#',
            path TEXT,
            source_url TEXT NOT NULL DEFAULT '',
            source_slug TEXT,
            parent_slug TEXT,
            published TEXT NOT NULL DEFAULT '',
            updated TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            html TEXT NOT NULL DEFAULT '',
            body_chars INTEGER NOT NULL DEFAULT 0,
            has_math INTEGER NOT NULL DEFAULT 0,
            sort_title TEXT NOT NULL DEFAULT '',
            title_norm TEXT NOT NULL DEFAULT '',
            reading_minutes INTEGER NOT NULL DEFAULT 0,
            aliases TEXT NOT NULL DEFAULT '[]'
        );
        CREATE INDEX idx_entries_kind ON entries(kind);
        CREATE INDEX idx_entries_category ON entries(category);
        CREATE INDEX idx_entries_letter ON entries(letter);
        CREATE INDEX idx_entries_parent ON entries(parent_slug);
        CREATE TABLE aliases (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            target_id INTEGER NOT NULL,
            target_slug TEXT NOT NULL,
            source_url TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_aliases_target ON aliases(target_slug);
        CREATE TABLE IF NOT EXISTS ai_references (
            slug TEXT PRIMARY KEY,
            text TEXT NOT NULL,
            model TEXT NOT NULL DEFAULT '',
            base_url TEXT NOT NULL DEFAULT '',
            source_url TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )


def resolve_alias_target(target: str, official_index: OfficialIndex,
                         official: dict, entry_by_norm: dict[str, str],
                         entry_by_zh: dict[str, str]) -> tuple[str | None, str]:
    raw = (target or '').strip().strip('。.;；,，')
    if not raw:
        return None, ''
    n = normalize_for_match(raw)
    if n:
        full = official_index.full_by_norm.get(n, [])
        if len(full) == 1:
            return full[0].slug, full[0].title
        raw_hits = official_index.raw_by_norm.get(n, [])
        if len(raw_hits) == 1:
            return raw_hits[0].slug, raw_hits[0].title
        if n in entry_by_norm:
            return entry_by_norm[n], ''
    if raw in entry_by_zh:
        return entry_by_zh[raw], ''
    return None, ''


def build(db_path: Path = DB_PATH, source_dir: Path = SOURCE_DIR, official_html: Path = OFFICIAL_HTML,
          index_body: bool = True, verbose: bool = True) -> dict:
    t0 = time.time()
    official = parse_official_contents(official_html)
    canonical_path = Path(source_dir).parent / 'sep-canonical-titles.json'
    if canonical_path.exists():
        try:
            canonical = json.loads(canonical_path.read_text(encoding='utf-8'))
            for slug, title in canonical.items():
                if slug in official and title:
                    official[slug].display_title = html_lib.unescape(title).strip()
        except Exception as exc:
            if verbose:
                print('    canonical title map unreadable:', exc)
    # Links to retired SEP entries (e.g. scientific-explanation) can be
    # redirected to their current replacement when it is in this dictionary.
    link_map = {slug: slug for slug in official}
    retired_path = Path(source_dir).parent / 'sep-retired-links.json'
    if retired_path.exists():
        try:
            retired = json.loads(retired_path.read_text(encoding='utf-8'))
            for old, new in retired.items():
                if new in official:
                    link_map[old] = new
        except Exception as exc:
            if verbose:
                print('    retired link map unreadable:', exc)
    official_index = OfficialIndex(list(official.values()))
    if verbose:
        print(f'[1/7] official entries: {len(official)}')
    records, aux = make_records(source_dir, official, official_index)
    included = include_records(records, official)
    assign_slugs(included, records)
    if verbose:
        print(f'[2/7] files: {len(records)}; included: {len(included)}')
        print('    kinds:', dict(Counter(r["kind"] for r in included)))
        print('    mapped official:', len({r["official"].slug for r in included if r["official"]}))

    # Build a map from source path to included record, for lookups.
    path_to_included = {r['path']: r for r in included if r['path']}
    # Resolve categories and parent_slug again in case a parent was excluded.
    for rec in included:
        if rec['parent_path'] and rec['parent_path'] not in path_to_included:
            rec['parent_slug'] = None
    # Fill source URLs.
    for rec in included:
        rec['source_url'] = source_url_for(rec, records)

    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = db_path.with_suffix('.tmp')
    if tmp_path.exists():
        tmp_path.unlink()
    conn = sqlite3.connect(tmp_path)
    create_schema(conn)

    cursor = conn.cursor()
    entry_rows = []
    # First insert entries so alias targets have stable IDs.
    for rec in included:
        info = rec['info']
        if info is not None:
            title_zh = info.title_zh
            title_en = info.title_en
            title_full = info.title_full or info.title_en or info.title_zh
            authors = info.authors
        else:
            title_zh = ''
            title_en = (rec['official'].display_title or rec['official'].title) if rec['official'] else ''
            title_full = title_en
            authors = ''
        if rec['official']:
            # The SEP page title is authoritative when available. Otherwise the
            # reconstructed table-of-contents title is still more informative
            # than fragments such as "moral" or "problem of".
            title_en = rec['official'].display_title or rec['official'].title
        summary = ''
        html = ''
        has_math = False
        body_plain = ''
        reading_minutes = 0
        if rec['has_content']:
            summary = extract_summary(rec['body'])
            html, has_math = render_markdown(rec['body'])
            # Internal links are keyed by official SEP slug.  All official
            # entries are present in this database.
            html = _rewrite_links(html, link_map)
            main_body = searchable_body(rec['body'])
            body_plain = md_to_text(main_body)
            reading_minutes = max(1, math.ceil(len(body_plain) / 500)) if body_plain else 0

        row = {
            'slug': rec['slug'],
            'kind': rec['kind'],
            'title_zh': title_zh,
            'title_en': title_en,
            'title_full': title_full,
            'authors': authors,
            'category': rec['category'],
            'subcategory': rec['subcategory'],
            'letter': first_letter(rec),
            'path': rec['path'],
            'source_url': rec['source_url'],
            'source_slug': rec['official'].slug if rec['official'] else '',
            'parent_slug': rec['parent_slug'],
            'published': rec['pub'],
            'updated': rec['upd'],
            'summary': summary,
            'html': html,
            'body_chars': len(body_plain) if rec['has_content'] else 0,
            'has_math': 1 if has_math else 0,
            'sort_title': sort_title_for(rec),
            'title_norm': '',
            'reading_minutes': reading_minutes,
            'aliases': '[]',
        }
        entry_rows.append((row, rec, body_plain, summary))
        cursor.execute(
            """INSERT INTO entries (slug, kind, title_zh, title_en, title_full, authors,
                   category, subcategory, letter, path, source_url, source_slug, parent_slug,
                   published, updated, summary, html, body_chars, has_math, sort_title,
                   title_norm, reading_minutes, aliases)
               VALUES (:slug, :kind, :title_zh, :title_en, :title_full, :authors,
                   :category, :subcategory, :letter, :path, :source_url, :source_slug, :parent_slug,
                   :published, :updated, :summary, :html, :body_chars, :has_math, :sort_title,
                   :title_norm, :reading_minutes, :aliases)""",
            row,
        )
    conn.commit()
    if verbose:
        print(f'[3/7] entries inserted: {len(entry_rows)}')

    # Alias resolution.
    entry_rows_by_slug = {}
    for row, rec, body_plain, summary in entry_rows:
        entry_rows_by_slug[row['slug']] = (row, rec, body_plain, summary)
    entry_by_norm: dict[str, str] = {}
    entry_by_zh: dict[str, str] = {}
    for row, rec, _bp, _sum in entry_rows:
        for t in (row['title_en'], row['title_full']):
            if t:
                n = normalize_for_match(t)
                if n and n not in entry_by_norm:
                    entry_by_norm[n] = row['slug']
        if row['title_zh'] and row['title_zh'] not in entry_by_zh:
            entry_by_zh[row['title_zh']] = row['slug']

    alias_counts = Counter()
    alias_by_slug: dict[str, list[str]] = defaultdict(list)
    for rel, rec in records.items():
        if not rec['alias']:
            continue
        info = rec['info']
        target = info.alias_target if info else ''
        target_slug, target_title = resolve_alias_target(
            target, official_index, official, entry_by_norm, entry_by_zh
        )
        if not target_slug:
            alias_counts['unresolved'] += 1
            continue
        # The target may be an official entry; alias resolution above used the
        # official slug.  Make sure that slug is present in the dictionary.
        if target_slug not in entry_rows_by_slug:
            alias_counts['missing_target'] += 1
            continue
        name = info.alias_name if info else ''
        if not name:
            name = info.title_full
        cursor.execute(
            'INSERT INTO aliases (name, target_id, target_slug, source_url) VALUES (?,?,?,?)',
            (name, entry_rows_by_slug[target_slug][0]['id'] if 'id' in entry_rows_by_slug[target_slug][0] else
             cursor.execute('SELECT id FROM entries WHERE slug=?', (target_slug,)).fetchone()[0],
             target_slug, (official[target_slug].url if target_slug in official else '')),
        )
        alias_by_slug[target_slug].append(name)
        alias_counts['resolved'] += 1
    conn.commit()
    if verbose:
        print(f'[4/7] aliases: {dict(alias_counts)}')

    # Update title_norm/aliases and build the FTS index.
    fts = conn.cursor()
    fts.execute(
        "CREATE VIRTUAL TABLE search_fts USING fts5(title, summary, body, "
        "tokenize='unicode61 remove_diacritics 2', content='')"
    )
    for row, rec, body_plain, summary in entry_rows:
        slug = row['slug']
        aliases = alias_by_slug.get(slug, [])
        title_parts = [row['title_zh'], row['title_en'], row['authors'], *aliases]
        title_norm = normalize_search(' '.join(p for p in title_parts if p))
        conn.execute('UPDATE entries SET title_norm=?, aliases=? WHERE slug=?',
                     (title_norm, json.dumps(aliases, ensure_ascii=False), slug))
        entry_id = cursor.execute('SELECT id FROM entries WHERE slug=?', (slug,)).fetchone()[0]
        conn.execute(
            'INSERT INTO search_fts(rowid, title, summary, body) VALUES (?,?,?,?)',
            (
                entry_id,
                tokenize_fts(' '.join(p for p in title_parts if p)),
                tokenize_fts(summary),
                tokenize_fts(body_plain) if index_body else '',
            ),
        )
    conn.commit()
    if verbose:
        print('[5/7] FTS index built')

    # Metadata.
    counts = Counter(r['kind'] for r in included)
    official_covered = len({r['official'].slug for r in included if r['official']})
    meta = {
        'title': 'SEP 哲学词典',
        'subtitle': '斯坦福哲学百科全书 · 中文检索版',
        'built_at': datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds'),
        'source': 'Rivensa/SEP-CN (GitHub) + plato.stanford.edu',
        'source_note': '中文译文为 SEP-CN 项目的机器翻译，非官方；引用请以 SEP 英文原版为准。',
        'official_count': str(len(official)),
        'official_covered': str(official_covered),
        'entry_count': str(len(included)),
        'translated_count': str(counts.get('entry', 0)),
        'untranslated_count': str(counts.get('untranslated', 0)),
        'collection_count': str(counts.get('collection', 0)),
        'alias_count': str(alias_counts.get('resolved', 0)),
    }
    for k, v in meta.items():
        conn.execute('INSERT INTO meta (key, value) VALUES (?,?)', (k, v))
    conn.execute('PRAGMA optimize')
    conn.commit()
    conn.close()
    if tmp_path.exists():
        if db_path.exists():
            db_path.unlink()
        tmp_path.replace(db_path)
    stats = {
        'db': str(db_path),
        'db_bytes': db_path.stat().st_size,
        'seconds': round(time.time() - t0, 1),
        **{k: int(v) for k, v in meta.items() if k.endswith('_count') or k.endswith('_covered')},
        'aliases_resolved': alias_counts.get('resolved', 0),
        'aliases_unresolved': alias_counts.get('unresolved', 0),
        'files': len(records),
    }
    if verbose:
        print(f'[6/7] database written: {db_path} ({stats["db_bytes"]/1024/1024:.1f} MB)')
        print('[7/7] stats:', json.dumps(stats, ensure_ascii=False))
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description='Build the local SEP dictionary database.')
    parser.add_argument('--source', type=Path, default=SOURCE_DIR)
    parser.add_argument('--contents', type=Path, default=OFFICIAL_HTML)
    parser.add_argument('--output', type=Path, default=DB_PATH)
    parser.add_argument('--no-body-index', action='store_true', help='Index titles and summaries only.')
    parser.add_argument('--quiet', action='store_true')
    args = parser.parse_args()
    build(args.output, args.source, args.contents, index_body=not args.no_body_index, verbose=not args.quiet)


if __name__ == '__main__':
    main()
