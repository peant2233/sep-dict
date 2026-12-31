"""Local HTTP server for the SEP dictionary.

Usage:
    python server.py --port 8787
"""
from __future__ import annotations

import argparse
import hashlib
import html as html_lib
import json
import mimetypes
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse, quote

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / 'static'
DEFAULT_DB = BASE_DIR / 'data' / 'sep.db'

sys.path.insert(0, str(BASE_DIR))
from sepdict.text import normalize_search, tokenize_fts  # noqa: E402

SLUG_RE = re.compile(r'^[A-Za-z0-9._~-]+$')
ENTRY_LINK_RE = re.compile(r'href="/entry/([A-Za-z0-9._~-]+)"')

def _load_ai_settings() -> tuple[str, str, str]:
    """Environment variables take precedence; otherwise read a local ai_config.json.

    The file is intentionally separate from the data database so an API key can
    be configured on this machine without ever being written into SEP data.
    """
    base = os.environ.get('SEP_AI_BASE_URL', '').strip()
    model = os.environ.get('SEP_AI_MODEL', '').strip()
    key = os.environ.get('SEP_AI_API_KEY', '').strip()
    config_path = BASE_DIR / 'ai_config.json'
    if config_path.exists():
        try:
            config = json.loads(config_path.read_text(encoding='utf-8'))
            base = base or str(config.get('base_url') or '').strip()
            model = model or str(config.get('model') or '').strip()
            key = key or str(config.get('api_key') or '').strip()
        except Exception:
            pass
    return (base or 'https://api.deepseek.com', model or 'deepseek-chat', key)


AI_BASE_URL, AI_MODEL, AI_API_KEY = _load_ai_settings()


def escape_like(value: str) -> str:
    return value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


def build_fts_query(query: str) -> str:
    terms: list[str] = []
    for term in query.split():
        tokens = tokenize_fts(term).split()
        if not tokens:
            continue
        phrase = '"' + ' '.join(tokens) + '"'
        if len(tokens) == 1 and tokens[0].isascii() and tokens[0].isalpha() and len(tokens[0]) >= 3:
            phrase += '*'
        terms.append(phrase)
    return ' AND '.join(terms)


class SEPPreambleParser(HTMLParser):
    """Collect the text of SEP's <div id="preamble"> abstract."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.preamble_depth = None
        self.done = False
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == 'div':
            self.depth += 1
            if self.preamble_depth is None:
                values = dict(attrs)
                if values.get('id') == 'preamble':
                    self.preamble_depth = self.depth
        if self.preamble_depth is not None and not self.done and tag in {'p', 'li', 'blockquote', 'h2', 'h3', 'br'}:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if self.preamble_depth is not None and not self.done and tag in {'p', 'li', 'blockquote'}:
            self.parts.append('\n')
        if tag == 'div':
            if self.preamble_depth is not None and self.depth == self.preamble_depth:
                self.done = True
            self.depth = max(0, self.depth - 1)

    def handle_data(self, data):
        if self.preamble_depth is not None and not self.done:
            self.parts.append(data)

    def text(self) -> str:
        return re.sub(r'\s+', ' ', ''.join(self.parts)).strip()


def sep_html_to_text(value: str) -> str:
    value = re.sub(r'<(script|style|nav)\b.*?</\1>', ' ', value, flags=re.S | re.I)
    value = re.sub(r'</?(?:p|div|li|h[1-6]|br|tr|blockquote)\b[^>]*>', '\n', value, flags=re.I)
    value = re.sub(r'<[^>]+>', ' ', value)
    value = html_lib.unescape(value)
    value = value.replace('\xa0', ' ')
    return re.sub(r'\s+', ' ', value).strip()


def extract_sep_excerpt(page_html: str, limit: int = 4200) -> str:
    parser = SEPPreambleParser()
    parser.feed(page_html)
    text = parser.text()
    if len(text) < 80:
        # Older or unusual entries may not have the preamble wrapper.
        m = re.search(r'<div[^>]+id="main-text"[^>]*>(.*)', page_html, re.S | re.I)
        if m:
            text = sep_html_to_text(m.group(1))
    if not text:
        text = sep_html_to_text(page_html)
    if len(text) > limit:
        cut = text[:limit]
        boundary = max(cut.rfind('.'), cut.rfind('。'), cut.rfind(';'), cut.rfind('；'))
        text = cut[:boundary + 1] if boundary > limit * 0.5 else cut
    return text


def is_sep_entry_url(value: str) -> bool:
    try:
        parsed = urlparse(value)
    except Exception:
        return False
    return parsed.scheme in {'http', 'https'} and parsed.netloc.lower() in {'plato.stanford.edu'} and parsed.path.startswith('/entries/')


def fetch_sep_excerpt(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={
            'User-Agent': 'SEP-Dict local dictionary AI-reference reader',
            'Accept': 'text/html,application/xhtml+xml',
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            raw = resp.read(5_000_000)
            page = raw.decode('utf-8', 'replace')
    except Exception as exc:
        raise RuntimeError(f'无法读取 SEP 英文条目：{exc}') from exc
    excerpt = extract_sep_excerpt(page)
    if len(excerpt) < 80:
        raise RuntimeError('没有从 SEP 页面提取到足够的可参考英文文本。')
    return excerpt


def is_local_api_base(base_url: str) -> bool:
    try:
        host = (urlparse(base_url).hostname or '').lower()
    except Exception:
        return False
    return host in {'localhost', '127.0.0.1', '::1'}


def chat_endpoint(base_url: str) -> str:
    base = (base_url or '').strip().rstrip('/')
    if not base:
        raise ValueError('请填写 API Base URL。')
    parsed = urlparse(base)
    if parsed.scheme not in {'http', 'https'} or not parsed.netloc:
        raise ValueError('API Base URL 需要以 http:// 或 https:// 开头。')
    if base.endswith('/chat/completions'):
        return base
    if base.endswith('/v1') or base.endswith('/api/v1'):
        return base + '/chat/completions'
    # DeepSeek exposes /chat/completions directly under its API host.  Most
    # other OpenAI-compatible services use an /v1 prefix.
    if parsed.netloc.lower() == 'api.deepseek.com':
        return base + '/chat/completions'
    return base + '/v1/chat/completions'


def build_ai_prompt(title: str, authors: str, source_url: str, excerpt: str) -> list[dict]:
    system = (
        '你是一位严谨的哲学词典编辑。请只根据用户提供的 SEP 英文条目开头，用简体中文写一段简短的参考，'
        '约 180 到 300 字。先点明条目主题，再概括核心问题或主要立场。只使用给定材料，不要补充材料之外的事实，'
        '不要写参考文献，不要使用标题或列表，不要声称覆盖整篇条目。保留必要的英文术语。'
    )
    user = (
        f'条目：{title}\n'
        f'作者：{authors}\n'
        f'SEP 链接：{source_url}\n\n'
        f'英文条目开头（可能只是摘要或导言）：\n{excerpt}\n\n'
        '请写一段中文参考：'
    )
    return [
        {'role': 'system', 'content': system},
        {'role': 'user', 'content': user},
    ]


def call_chat_api(base_url: str, api_key: str, model: str, messages: list[dict]) -> str:
    endpoint = chat_endpoint(base_url)
    payload = {
        'model': model or AI_MODEL,
        'messages': messages,
        'temperature': 0.2,
        'max_tokens': 600,
        'stream': False,
    }
    headers = {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'User-Agent': 'SEP-Dict local dictionary AI-reference client',
    }
    if api_key:
        headers['Authorization'] = 'Bearer ' + api_key
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
        headers=headers,
        method='POST',
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            raw = resp.read(4_000_000).decode('utf-8', 'replace')
    except urllib.error.HTTPError as exc:
        detail = ''
        try:
            body = exc.read().decode('utf-8', 'replace')
            try:
                parsed = json.loads(body)
                error = parsed.get('error')
                if isinstance(error, dict):
                    detail = error.get('message') or error.get('code') or ''
                else:
                    detail = parsed.get('message') or ''
            except Exception:
                detail = body
        except Exception:
            pass
        detail = re.sub(r'\s+', ' ', detail or '').strip()[:400]
        raise RuntimeError(f'AI API 调用失败（HTTP {exc.code}）' + (f'：{detail}' if detail else '')) from exc
    except Exception as exc:
        raise RuntimeError(f'无法连接 AI API：{exc}') from exc
    try:
        data = json.loads(raw)
        message = data['choices'][0]['message']
        content = message.get('content', '')
        if isinstance(content, list):
            content = ''.join(part.get('text', '') if isinstance(part, dict) else str(part) for part in content)
        content = (content or '').strip()
    except Exception as exc:
        raise RuntimeError('AI API 返回了无法解析的响应。') from exc
    if not content:
        raise RuntimeError('AI API 返回了空内容。')
    return content[:5000]


class Dictionary:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.ai_lock = threading.Lock()
        self.ai_db_ready = self._ensure_ai_table()

    def _ensure_ai_table(self) -> bool:
        try:
            conn = sqlite3.connect(self.db_path)
            conn.execute(
                """CREATE TABLE IF NOT EXISTS ai_references (
                    slug TEXT PRIMARY KEY,
                    text TEXT NOT NULL,
                    model TEXT NOT NULL DEFAULT '',
                    base_url TEXT NOT NULL DEFAULT '',
                    source_url TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )"""
            )
            conn.commit()
            conn.close()
            return True
        except sqlite3.Error as exc:
            sys.stderr.write(f'AI reference cache unavailable: {exc}\n')
            return False

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA query_only=ON')
        return conn

    # ---- search ---------------------------------------------------------
    def search(self, query: str, limit: int = 30, translated: bool = False,
               include_body: bool = True) -> dict:
        query = (query or '').strip()
        if not query:
            return {'query': '', 'items': [], 'total': 0, 'partial': False}
        q_low = query.lower()
        q_esc = escape_like(q_low)
        prefix = q_esc + '%'
        contains = '%' + q_esc + '%'
        title_scores: dict[int, int] = {}
        conn = self.connect()
        try:
            kind_filter = " AND kind='entry'" if translated else ''
            rows = conn.execute(
                f"""
                SELECT id, CASE
                    WHEN lower(title_zh)=? OR lower(title_en)=? THEN 1000
                    WHEN lower(title_zh) LIKE ? ESCAPE '\\' OR lower(title_en) LIKE ? ESCAPE '\\' THEN 850
                    WHEN lower(title_zh) LIKE ? ESCAPE '\\' OR lower(title_en) LIKE ? ESCAPE '\\' THEN 600
                    ELSE 0 END AS title_score
                FROM entries
                WHERE (lower(title_zh) LIKE ? ESCAPE '\\' OR lower(title_en) LIKE ? ESCAPE '\\') {kind_filter}
                ORDER BY title_score DESC, length(title_zh) ASC, sort_title ASC
                LIMIT 200
                """,
                (q_low, q_low, prefix, prefix, contains, contains, contains, contains),
            ).fetchall()
            for r in rows:
                title_scores[r['id']] = r['title_score']

            fts_scores: dict[int, float] = {}
            if include_body:
                match = build_fts_query(query)
                if match:
                    try:
                        fts_rows = conn.execute(
                            f"""
                            SELECT e.id, bm25(search_fts, 10.0, 4.0, 1.0) AS rank
                            FROM search_fts JOIN entries e ON e.id=search_fts.rowid
                            WHERE search_fts MATCH ? {kind_filter.replace('kind=', 'e.kind=')}
                            ORDER BY rank LIMIT 200
                            """,
                            (match,),
                        ).fetchall()
                        for r in fts_rows:
                            fts_scores[r['id']] = -r['rank']
                    except sqlite3.OperationalError:
                        # Malformed user query: fall back to title matches only.
                        pass

            scores: dict[int, float] = {}
            for id_, score in title_scores.items():
                scores[id_] = float(score)
            for id_, score in fts_scores.items():
                scores[id_] = max(scores.get(id_, 0.0), 50.0 + score)

            if not scores:
                return {'query': query, 'items': [], 'total': 0, 'partial': False}
            ids = sorted(scores, key=lambda i: (-scores[i], i))[: max(1, min(limit, 100))]
            placeholders = ','.join('?' for _ in ids)
            items = conn.execute(
                f"""
                SELECT id, slug, kind, title_zh, title_en, authors, category, summary,
                       body_chars, reading_minutes, letter
                FROM entries WHERE id IN ({placeholders})
                """,
                ids,
            ).fetchall()
            by_id = {r['id']: dict(r) for r in items}
            result = []
            for id_ in ids:
                if id_ not in by_id:
                    continue
                item = by_id[id_]
                item['score'] = round(scores[id_], 3)
                result.append(item)
            return {
                'query': query,
                'items': result,
                'total': len(scores),
                'partial': len(scores) > len(ids),
            }
        finally:
            conn.close()

    # ---- browse ---------------------------------------------------------
    def browse(self, letter: str = '', category: str = '', kind: str = '',
               translated: bool = False, page: int = 1, per_page: int = 24) -> dict:
        page = max(1, page)
        per_page = max(1, min(per_page, 60))
        where = ['1=1']
        params: list = []
        if translated:
            where.append("kind='entry'")
        elif kind in {'entry', 'untranslated', 'collection'}:
            where.append('kind=?')
            params.append(kind)
        if letter:
            where.append('letter=?')
            params.append(letter.upper())
        if category:
            where.append('category=?')
            params.append(category)
        where_sql = ' AND '.join(where)
        conn = self.connect()
        try:
            total = conn.execute(f'SELECT count(*) FROM entries WHERE {where_sql}', params).fetchone()[0]
            rows = conn.execute(
                f"""
                SELECT id, slug, kind, title_zh, title_en, authors, category, summary,
                       body_chars, reading_minutes, letter
                FROM entries WHERE {where_sql}
                ORDER BY sort_title ASC, title_zh ASC
                LIMIT ? OFFSET ?
                """,
                params + [per_page, (page - 1) * per_page],
            ).fetchall()
            return {
                'items': [dict(r) for r in rows],
                'total': total,
                'page': page,
                'per_page': per_page,
                'pages': max(1, (total + per_page - 1) // per_page),
            }
        finally:
            conn.close()

    # ---- entry ----------------------------------------------------------
    def entry(self, slug: str) -> dict | None:
        conn = self.connect()
        try:
            row = conn.execute('SELECT * FROM entries WHERE slug=?', (slug,)).fetchone()
            if row is None:
                return None
            entry = dict(row)
            entry['aliases'] = json.loads(entry.get('aliases') or '[]')
            ai_reference = None
            if self.ai_db_ready:
                try:
                    ai_row = conn.execute(
                        'SELECT text, model, created_at FROM ai_references WHERE slug=?',
                        (slug,),
                    ).fetchone()
                    ai_reference = dict(ai_row) if ai_row else None
                except sqlite3.Error:
                    ai_reference = None
            entry['ai_reference'] = ai_reference
            children = conn.execute(
                """SELECT slug, title_zh, title_en, kind, category, summary
                   FROM entries WHERE parent_slug=? ORDER BY sort_title ASC""",
                (slug,),
            ).fetchall()
            entry['children'] = [dict(c) for c in children]
            parent = None
            if entry.get('parent_slug'):
                p = conn.execute(
                    'SELECT slug, title_zh, title_en, kind FROM entries WHERE slug=?',
                    (entry['parent_slug'],),
                ).fetchone()
                parent = dict(p) if p else None
            entry['parent'] = parent
            # Related entries: internal links found in the rendered article.
            links = ENTRY_LINK_RE.findall(entry.get('html') or '')
            counts: dict[str, int] = {}
            for s in links:
                if s != slug:
                    counts[s] = counts.get(s, 0) + 1
            related = []
            if counts:
                top = sorted(counts, key=lambda s: (-counts[s], s))[:12]
                marks = ','.join('?' for _ in top)
                rel_rows = conn.execute(
                    f"""SELECT slug, title_zh, title_en, kind, summary
                        FROM entries WHERE slug IN ({marks})""",
                    top,
                ).fetchall()
                rel_by = {r['slug']: dict(r) for r in rel_rows}
                for s in top:
                    if s in rel_by:
                        related.append(rel_by[s])
            entry['related'] = related
            return entry
        finally:
            conn.close()

    # ---- meta -----------------------------------------------------------
    def meta(self) -> dict:
        conn = self.connect()
        try:
            meta = {r['key']: r['value'] for r in conn.execute('SELECT * FROM meta')}
            for k in list(meta):
                if k.endswith('_count') or k.endswith('_covered'):
                    try:
                        meta[k] = int(meta[k])
                    except ValueError:
                        pass
            categories = [
                dict(r) for r in conn.execute(
                    "SELECT category, count(*) AS count FROM entries WHERE category <> '' "
                    "GROUP BY category ORDER BY count DESC, category ASC"
                )
            ]
            letters = {r['letter']: r['count'] for r in conn.execute(
                "SELECT letter, count(*) AS count FROM entries GROUP BY letter"
            )}
            kinds = {r['kind']: r['count'] for r in conn.execute(
                'SELECT kind, count(*) AS count FROM entries GROUP BY kind'
            )}
            meta['categories'] = categories
            meta['letters'] = letters
            meta['kinds'] = kinds
            meta['ai'] = {
                'base_url': AI_BASE_URL,
                'model': AI_MODEL,
                'server_key': bool(AI_API_KEY),
                'database_ready': self.ai_db_ready,
            }
            # Deterministic entry of the day (only translated articles).
            day = date.today().isoformat()
            daily = self._pick_by_hash(conn, day, kind='entry')
            meta['daily'] = daily
            return meta
        finally:
            conn.close()

    def _pick_by_hash(self, conn: sqlite3.Connection, seed: str, kind: str = 'entry') -> dict | None:
        total = conn.execute('SELECT count(*) FROM entries WHERE kind=?', (kind,)).fetchone()[0]
        if not total:
            return None
        n = int(hashlib.sha256(seed.encode()).hexdigest(), 16) % total
        row = conn.execute(
            'SELECT slug, title_zh, title_en, authors, category, summary, kind, reading_minutes '
            'FROM entries WHERE kind=? ORDER BY id LIMIT 1 OFFSET ?',
            (kind, n),
        ).fetchone()
        return dict(row) if row else None

    def random(self, kind: str = 'entry') -> dict | None:
        if kind not in {'entry', 'untranslated', 'collection'}:
            kind = 'entry'
        conn = self.connect()
        try:
            row = conn.execute(
                'SELECT slug, title_zh, title_en, authors, category, summary, kind, reading_minutes '
                'FROM entries WHERE kind=? ORDER BY RANDOM() LIMIT 1',
                (kind,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            conn.close()

    # ---- AI reference ---------------------------------------------------
    def _ai_cached(self, slug: str) -> dict | None:
        if not self.ai_db_ready:
            return None
        conn = self.connect()
        try:
            row = conn.execute(
                'SELECT text, model, created_at FROM ai_references WHERE slug=?', (slug,)
            ).fetchone()
            return dict(row) if row else None
        except sqlite3.Error:
            return None
        finally:
            conn.close()

    def generate_ai_reference(self, slug: str, base_url: str = '', api_key: str = '',
                              model: str = '', force: bool = False) -> dict:
        if not self.ai_db_ready:
            raise RuntimeError('AI 参考缓存不可用，请确认数据库文件可写。')
        conn = self.connect()
        try:
            entry = conn.execute(
                'SELECT slug, kind, title_zh, title_en, authors, source_url FROM entries WHERE slug=?',
                (slug,),
            ).fetchone()
        finally:
            conn.close()
        if entry is None:
            raise ValueError('词条不存在。')
        if entry['kind'] != 'untranslated':
            raise ValueError('目前只为暂无中文正文的词条生成参考。')
        if not is_sep_entry_url(entry['source_url']):
            raise ValueError('该词条没有可用的 SEP 英文原文链接。')
        if not force:
            cached = self._ai_cached(slug)
            if cached:
                return {**cached, 'slug': slug, 'cached': True}

        base = (base_url or AI_BASE_URL).strip()
        key = (api_key or AI_API_KEY).strip()
        mdl = (model or AI_MODEL).strip()
        if not base:
            raise ValueError('请先配置 AI API Base URL。')
        if not key and not is_local_api_base(base):
            raise ValueError('请先配置 API Key。')

        with self.ai_lock:
            if not force:
                cached = self._ai_cached(slug)
                if cached:
                    return {**cached, 'slug': slug, 'cached': True}
            # Use the official English title for the prompt where possible.
            title = entry['title_en'] or entry['title_zh'] or slug
            if entry['title_zh'] and entry['title_en']:
                title = f"{entry['title_zh']} / {entry['title_en']}"
            excerpt = fetch_sep_excerpt(entry['source_url'])
            messages = build_ai_prompt(title, entry['authors'] or '', entry['source_url'], excerpt)
            text = call_chat_api(base, key, mdl, messages)
            created = datetime.now(timezone.utc).astimezone().isoformat(timespec='seconds')
            write = sqlite3.connect(self.db_path)
            try:
                write.execute(
                    """INSERT INTO ai_references (slug, text, model, base_url, source_url, created_at)
                       VALUES (?,?,?,?,?,?)
                       ON CONFLICT(slug) DO UPDATE SET
                         text=excluded.text, model=excluded.model, base_url=excluded.base_url,
                         source_url=excluded.source_url, created_at=excluded.created_at""",
                    (slug, text, mdl, base, entry['source_url'], created),
                )
                write.commit()
            finally:
                write.close()
        return {
            'slug': slug,
            'text': text,
            'model': mdl,
            'created_at': created,
            'cached': False,
        }


class Handler(BaseHTTPRequestHandler):
    server_version = 'SEPDict/1.0'
    dictionary: Dictionary

    def log_message(self, fmt, *args):  # quieter logs
        sys.stderr.write('[%s] %s\n' % (self.log_date_time_string(), fmt % args))

    # helpers -------------------------------------------------------------
    def send_bytes(self, data: bytes, content_type: str, status: int = 200,
                   cache: str = 'no-store', extra: dict | None = None):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', cache)
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'strict-origin-when-cross-origin')
        self.send_header(
            'Content-Security-Policy',
            "default-src 'self'; img-src 'self' https: http: data:; "
            "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; "
            "font-src 'self' data:; connect-src 'self'; frame-src 'none'",
        )
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, obj, status: int = 200):
        self.send_bytes(
            json.dumps(obj, ensure_ascii=False).encode('utf-8'),
            'application/json; charset=utf-8',
            status=status,
            cache='no-store',
        )

    def send_error_json(self, message: str, status: int = 400):
        self.send_json({'error': message}, status=status)

    # routing -------------------------------------------------------------
    def do_POST(self):
        parsed = urlparse(self.path)
        if parsed.path != '/api/ai/reference':
            self.send_error_json('未知的 API 路径', 404)
            return
        try:
            length = int(self.headers.get('Content-Length', '0') or 0)
        except ValueError:
            length = 0
        if length <= 0 or length > 1_000_000:
            self.send_error_json('请求体为空或过大。', 400)
            return
        try:
            body = json.loads(self.rfile.read(length).decode('utf-8'))
        except Exception:
            self.send_error_json('请求格式无效。', 400)
            return
        if not isinstance(body, dict):
            self.send_error_json('请求格式无效。', 400)
            return
        slug = str(body.get('slug', '') or '').strip()
        if not is_safe_slug(slug):
            self.send_error_json('无效的条目编号', 400)
            return
        force_raw = body.get('force')
        force = force_raw is True or force_raw in {1, '1', 'true', 'True'}
        try:
            result = self.dictionary.generate_ai_reference(
                slug,
                base_url=str(body.get('base_url', '') or ''),
                api_key=str(body.get('api_key', '') or ''),
                model=str(body.get('model', '') or ''),
                force=force,
            )
            self.send_json(result)
        except ValueError as exc:
            self.send_error_json(str(exc), 400)
        except RuntimeError as exc:
            self.send_error_json(str(exc), 502)
        except Exception as exc:
            sys.stderr.write(f'AI reference error for {slug}: {exc!r}\n')
            self.send_error_json('生成参考时发生内部错误。', 500)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path.startswith('/api/'):
                self.handle_api(path, parse_qs(parsed.query))
            elif path.startswith('/static/'):
                self.serve_static(path[len('/static/') :])
            elif path == '/favicon.ico':
                self.serve_static('favicon.svg')
            else:
                self.serve_index()
        except BrokenPipeError:
            pass
        except Exception as exc:  # keep the local server alive on unexpected input
            sys.stderr.write(f'Unhandled error for {self.path}: {exc!r}\n')
            try:
                if path.startswith('/api/'):
                    self.send_error_json('服务器内部错误', 500)
                else:
                    self.send_bytes(b'Internal Server Error', 'text/plain; charset=utf-8', 500)
            except Exception:
                pass

    def handle_api(self, path: str, qs: dict[str, list[str]]):
        d = self.dictionary

        def one(name: str, default: str = '') -> str:
            v = qs.get(name)
            return v[0] if v else default

        if path == '/api/meta':
            self.send_json(d.meta())
            return
        if path == '/api/search':
            query = one('q')
            limit = int(one('limit', '30') or 30)
            translated = one('translated', '0') in {'1', 'true', 'yes'}
            mode = one('mode', 'full')
            result = d.search(query, limit=limit, translated=translated,
                              include_body=(mode != 'title'))
            self.send_json(result)
            return
        if path == '/api/suggest':
            query = one('q')
            result = d.search(query, limit=8, translated=False, include_body=False)
            if not result['items'] and query.strip():
                result = d.search(query, limit=8, translated=False, include_body=True)
            self.send_json(result)
            return
        if path == '/api/entries':
            result = d.browse(
                letter=one('letter'),
                category=one('category'),
                kind=one('kind'),
                translated=one('translated', '0') in {'1', 'true', 'yes'},
                page=int(one('page', '1') or 1),
                per_page=int(one('per_page', '24') or 24),
            )
            self.send_json(result)
            return
        if path == '/api/random':
            kind = one('kind', 'entry')
            self.send_json(d.random(kind) or {})
            return
        if path.startswith('/api/entry/'):
            slug = unquote(path[len('/api/entry/') :]).strip('/')
            if not is_safe_slug(slug):
                self.send_error_json('无效的条目编号', 400)
                return
            entry = d.entry(slug)
            if entry is None:
                self.send_error_json('未找到该条目', 404)
                return
            self.send_json(entry)
            return
        self.send_error_json('未知的 API 路径', 404)

    def serve_static(self, rel: str):
        # Resolve and confine to the static directory.
        target = (STATIC_DIR / rel).resolve()
        static_root = STATIC_DIR.resolve()
        if not target.is_relative_to(static_root) or not target.is_file():
            self.send_bytes(b'Not found', 'text/plain; charset=utf-8', 404)
            return
        ctype = mimetypes.guess_type(str(target))[0] or 'application/octet-stream'
        if target.suffix == '.js':
            ctype = 'text/javascript; charset=utf-8'
        elif target.suffix in {'.css', '.html', '.svg'}:
            ctype = f'{ctype}; charset=utf-8' if 'charset' not in (ctype or '') else ctype
        data = target.read_bytes()
        # Application code should update immediately on refresh; only the large
        # vendored MathJax bundle and icons are safe to cache for a while.
        if target.suffix in {'.html', '.css', '.js'}:
            cache = 'no-cache'
        elif target.suffix in {'.svg', '.png', '.jpg', '.jpeg', '.woff', '.woff2'} or 'mathjax' in target.parts:
            cache = 'public, max-age=3600'
        else:
            cache = 'no-cache'
        self.send_bytes(data, ctype, cache=cache)

    def serve_index(self):
        # The front-end is a small SPA; all non-API routes fall back to it.
        index = STATIC_DIR / 'index.html'
        if not index.exists():
            self.send_bytes(b'index.html not found', 'text/plain; charset=utf-8', 500)
            return
        self.send_bytes(index.read_bytes(), 'text/html; charset=utf-8', cache='no-cache')


def is_safe_slug(slug: str) -> bool:
    return bool(slug) and len(slug) <= 160 and bool(SLUG_RE.fullmatch(slug))


def main():
    parser = argparse.ArgumentParser(description='Serve the local SEP dictionary.')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8787)
    parser.add_argument('--db', type=Path, default=DEFAULT_DB)
    parser.add_argument('--open', action='store_true', help='Open the dictionary in the default browser.')
    args = parser.parse_args()

    if not args.db.exists():
        print(f'Database not found: {args.db}', file=sys.stderr)
        print('Run: python -m sepdict.build', file=sys.stderr)
        raise SystemExit(1)
    Handler.dictionary = Dictionary(args.db)
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f'http://{args.host}:{args.port}/'
    print('SEP 哲学词典 is running at', url)
    print('Press Ctrl+C to stop.')
    if args.open:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nStopping...')
    finally:
        server.server_close()


if __name__ == '__main__':
    main()
