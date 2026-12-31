from __future__ import annotations

import re
import unicodedata
import html as html_lib
from dataclasses import dataclass, field
from typing import Iterable

CJK_RE = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')
CJK_CHAR_RE = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')
HYPHEN_RE = re.compile(r'\s*(?:——|—|–|--|-)\s*(?:see|见)\b', re.I)
ALIAS_SEE_RE = re.compile(r'\s*(?:—|–|--|-)\s*see\s+', re.I)
ALIAS_CN_SEE_RE = re.compile(r'\s*(?:——|—|–|--|-)\s*见\s*')

MATH_DOLLAR_RE = re.compile(r'(?<!\$)\$(?!\s)([^$\n]+?)(?<!\s)\$(?!\$)', re.S)
MATH_DOLLAR2_RE = re.compile(r'\$\$(.+?)\$\$', re.S)

ICON_ALT = {'sep man icon', 'inpho icon', 'phil papers icon'}
ICON_URL_RE = re.compile(r'(?:sepman-icon|inpho(?:\.png)?|pp\.(?:gif|png))', re.I)


def has_cjk(s: str) -> bool:
    return bool(CJK_RE.search(s))


def unescape_md(s: str) -> str:
    """Undo the small set of Markdown escapes used in SEP-CN headings."""
    return (s or '').replace('\\[', '[').replace('\\]', ']').replace('\\*', '*') \
        .replace('\\_', '_').replace('\\#', '#')


def strip_accents(s: str) -> str:
    s = unicodedata.normalize('NFKD', s)
    return ''.join(c for c in s if not unicodedata.combining(c))


def normalize_for_match(s: str) -> str:
    """Normalize English titles for matching: case/diacritics/punctuation-insensitive."""
    s = strip_accents(s or '').casefold()
    s = re.sub(r'[^a-z0-9]+', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


def normalize_search(s: str) -> str:
    """Normalize text for LIKE-based title search; keeps CJK."""
    s = strip_accents(s or '').casefold()
    s = re.sub(r'[^\w\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


def tokenize_fts(s: str) -> str:
    """Produce the whitespace-separated token stream used by the FTS index.

    Each CJK character becomes its own token, so a query for any substring of a
    Chinese title can be expressed as an FTS phrase.  Latin runs stay as words.
    """
    s = strip_accents(s or '').casefold()
    out: list[str] = []
    for ch in s:
        if CJK_CHAR_RE.match(ch):
            out.append(' ')
            out.append(ch)
            out.append(' ')
        elif ch.isalnum():
            out.append(ch)
        else:
            out.append(' ')
    return re.sub(r'\s+', ' ', ''.join(out)).strip()


@dataclass
class TitleInfo:
    raw: str
    title_zh: str = ''
    title_en: str = ''
    authors: str = ''
    official: object | None = None
    is_alias: bool = False
    alias_name: str = ''
    alias_target: str = ''
    title_full: str = ''


@dataclass
class OfficialIndex:
    entries: list
    by_norm: dict[str, object] = field(default_factory=dict)
    raw_by_norm: dict[str, list] = field(default_factory=dict)
    full_by_norm: dict[str, list] = field(default_factory=dict)

    def __post_init__(self):
        for e in self.entries:
            self.by_norm.setdefault(normalize_for_match(e.title), e)
            self.full_by_norm.setdefault(normalize_for_match(e.title), []).append(e)
            self.raw_by_norm.setdefault(normalize_for_match(e.raw), []).append(e)


def split_authors(text: str) -> tuple[str, str]:
    """Remove a trailing author parenthetical if it looks like one."""
    text = text.strip()
    # Find the final top-level parenthetical with balanced parentheses.  Nested
    # parentheses occur in author lists such as "Evangelia (Lina) Papadaki".
    if text.endswith(')'):
        depth = 0
        open_pos = -1
        for i in range(len(text) - 1, -1, -1):
            ch = text[i]
            if ch == ')':
                depth += 1
            elif ch == '(':
                depth -= 1
                if depth == 0:
                    open_pos = i
                    break
        if open_pos >= 0:
            before = text[:open_pos].rstrip()
            inside = text[open_pos + 1 : -1].strip()
            if inside and len(inside) <= 260 and not has_cjk(inside) and not re.match(r'^(?:see|see also|见)\b', inside, re.I):
                words = re.findall(r"[A-Za-zÀ-ž][A-Za-zÀ-ž'’\-\.]*", inside)
                author_like = bool(words) and inside[:1].isupper() and (
                    len(words) >= 2 or re.search(r'[.,&]|\band\b', inside, re.I)
                )
                if author_like:
                    return before, inside
    # Handle a truncated author list with a missing closing parenthesis.
    m = re.search(r'\s+\(([^()]*\b(?:and|&)\b[^()]*)$', text)
    if m:
        inside = m.group(1).strip()
        if inside[:1].isupper() and not has_cjk(inside) and len(inside) < 220:
            return text[:m.start()].strip(), inside
    return text, ''


def _official_suffix(core: str, index: OfficialIndex):
    """Find an official entry whose title is a suffix of core, case-insensitively."""
    folded = core.casefold()
    best = None
    for e in index.entries:
        t = e.title.casefold()
        if len(t) <= len(folded) and folded.endswith(t):
            prefix = core[: len(core) - len(t)].strip()
            if prefix and not has_cjk(prefix):
                continue
            if best is None or len(t) > len(best[0].title):
                best = (e, prefix)
    return best


def _heuristic_split(core: str) -> tuple[str, str]:
    """Split ``中文 English`` at the last CJK character."""
    if not core:
        return '', ''
    if not has_cjk(core):
        return '', core.strip()
    last = -1
    for i, ch in enumerate(core):
        if CJK_CHAR_RE.match(ch):
            last = i
    if last < 0:
        return '', core.strip()
    m = re.search(r'[A-Za-z0-9]', core[last + 1 :])
    if not m:
        return core.strip(), ''
    boundary = last + 1 + m.start()
    zh = core[:boundary].strip(' \t\r\n·:：,，.。;；')
    en = core[boundary:].strip()
    # A leading year in the English fragment usually belongs to the Chinese
    # title, e.g. "古代至 1800 history of ...".
    m_year = re.match(r'^(\d{3,4})\s+([A-Za-z].*)$', en)
    if m_year and not re.search(r'\d{3,4}\s*$', zh):
        zh = (zh + ' ' + m_year.group(1)).strip()
        en = m_year.group(2).strip()
    return zh, en


def _match_english(en: str, index: OfficialIndex):
    if not en:
        return None
    n = normalize_for_match(en)
    full = index.full_by_norm.get(n, [])
    if len(full) == 1:
        return full[0]
    raw = index.raw_by_norm.get(n, [])
    if len(raw) == 1:
        return raw[0]
    # Fall back to the first full-title match for stability; ambiguity is rare.
    return full[0] if full else None


def _parse_core(core: str, index: OfficialIndex) -> tuple[str, str, object | None]:
    # The Chinese title is a prefix and the SEP English title is a suffix.  A
    # naïve official-title suffix match mistakes "... psychology and epistemology"
    # for the official entry "epistemology", so split at the Chinese/English
    # boundary first and match the complete English headword instead.
    zh, en = _heuristic_split(core)
    e = _match_english(en, index)
    if e is not None:
        return zh, en, e
    # Special case: no Chinese prefix at all (English-only heading).
    if not has_cjk(core):
        e = _match_english(core, index)
        if e is not None:
            return '', core.strip(), e
    return zh, en, None


def _parse_alias(head: str) -> tuple[str, str] | None:
    # Work on a version with a leading '*' removed.
    text = head.lstrip('*').strip()
    # Prefer an explicit English "see" when present, otherwise the Chinese marker.
    m = list(re.finditer(r'\s*(?:—|–|--|-)\s*see\s+', text, re.I))
    if m:
        mm = m[-1]
        before = text[: mm.start()].strip()
        target = text[mm.end() :].strip()
        return before, target
    m = list(re.finditer(r'\s*(?:——|—|–|--|-)\s*见\s*', text))
    if m:
        mm = m[-1]
        before = text[: mm.start()].strip()
        target = text[mm.end() :].strip()
        return before, target
    return None


def parse_heading(heading: str, index: OfficialIndex) -> TitleInfo:
    head = re.sub(r'^#\s+', '', heading.strip()).strip()
    head = unescape_md(head)
    head = html_lib.unescape(head)
    raw = head
    alias_parts = _parse_alias(head)
    if alias_parts:
        before, target = alias_parts
        return TitleInfo(raw=raw, is_alias=True, alias_name=before, alias_target=target,
                         title_full=head)
    # The final parenthetical may be an author list or part of the title.  Try both.
    without_authors, authors = split_authors(head.lstrip('*').strip())
    zh1, en1, off1 = _parse_core(without_authors, index)
    if off1 is not None:
        return TitleInfo(raw=raw, title_zh=zh1, title_en=en1, authors=authors,
                         official=off1, title_full=without_authors)
    # Try the untrimmed heading when no official match was obtained.
    zh2, en2, off2 = _parse_core(head.lstrip('*').strip(), index)
    if off2 is not None:
        return TitleInfo(raw=raw, title_zh=zh2, title_en=en2, authors='',
                         official=off2, title_full=head.lstrip('*').strip())
    # No official match: prefer the interpretation with authors removed.
    return TitleInfo(raw=raw, title_zh=zh1, title_en=en1, authors=authors,
                     title_full=without_authors)


def extract_metadata(text: str) -> tuple[str, str, str]:
    """Return (published, updated, body_without_title_and_meta)."""
    lines = text.splitlines()
    if lines and lines[0].startswith('# '):
        lines = lines[1:]
    body = '\n'.join(lines)
    # Keep the original Chinese date phrasing; also return the matched inline text.
    m = re.search(r'首次发表于\s*(\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)', body[:1200])
    published = re.sub(r'\s+', '', m.group(1)) if m else ''
    m2 = re.search(r'实质修订于\s*(\d{4}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日)', body[:1600])
    updated = re.sub(r'\s+', '', m2.group(1)) if m2 else ''
    # Strip date-only lines from the body.
    body = re.sub(r'(?m)^\s*\*?首次发表于[^\n]*\n?', '', body, count=1)
    body = re.sub(r'(?m)^\s*\*?实质修订于[^\n]*\n?', '', body, count=1)
    # Remove a leading separator left behind by some migrated pages.
    body = re.sub(r'^\s*(?:---\s*)?\n+', '', body.lstrip('\n'))
    return published, updated, body


def md_to_text(md: str) -> str:
    """Best-effort plain text for summaries (not a full Markdown parser)."""
    s = md
    s = re.sub(r'```.*?```', ' ', s, flags=re.S)
    s = re.sub(r'`([^`]*)`', r'\1', s)
    s = re.sub(r'!\[[^\]]*\]\([^)]*\)', ' ', s)
    s = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', s)
    s = re.sub(r'<[^>]+>', ' ', s)
    s = re.sub(r'\$[^$\n]+\$', ' ', s)
    s = re.sub(r'[*_~]{1,3}', '', s)
    s = s.replace('\\', '')
    s = html_lib.unescape(s)
    s = re.sub(r'(?m)^\s*(?:#{1,6}|[-*+]|\d+\.)\s*', '', s)
    s = re.sub(r'(?m)^\s*>\s?', '', s)
    s = re.sub(r'\s+', ' ', s)
    return s.strip()


SENTENCE_RE = re.compile(r'[^。！？!?；;]+[。！？!?；;]?')


def summarize(text: str, max_len: int = 220) -> str:
    text = re.sub(r'\s+', ' ', text).strip()
    if len(text) <= max_len:
        return text
    out = ''
    for m in SENTENCE_RE.finditer(text):
        piece = m.group(0)
        if len(out) + len(piece) > max_len:
            if not out:
                out = piece[:max_len].rstrip() + '…'
            break
        out += piece
        if len(out) >= max_len * 0.65:
            break
    return out.strip() or (text[:max_len].rstrip() + '…')


def extract_summary(body: str, max_len: int = 220) -> str:
    blocks = re.split(r'\n\s*\n', body)
    for block in blocks:
        s = block.strip()
        if not s:
            continue
        if s.startswith(('#', '>', '|', '!', '<', '```', '---', '$$')):
            continue
        if re.match(r'^\s*[*+-]\s+', s) or re.match(r'^\s*\d+\.\s+', s):
            continue
        text = md_to_text(s)
        # Skip short fragments, references, and English-only metadata remnants.
        if len(text) < 50:
            continue
        return summarize(text, max_len)
    return ''


# ---------------------------------------------------------------------------
# Body conversion
# ---------------------------------------------------------------------------

def _strip_academic_tools(body: str) -> str:
    # Remove only the section titled Academic Tools, not other academic-tool-like headings.
    m = re.search(r'(?m)^#{2,4}\s*Academic Tools\s*$', body)
    if not m:
        return body
    start = m.start()
    rest = body[m.end() :]
    nxt = re.search(r'(?m)^#{2,4}\s+\S', rest)
    end = m.end() + (nxt.start() if nxt else len(rest))
    return body[:start] + body[end:]


def _remove_icon_markdown(text: str) -> str:
    # Remove inline icon images while retaining the surrounding link text.
    text = re.sub(
        r'!\[(?:sep man icon|inpho icon|phil papers icon)\]\([^)]*\)',
        '',
        text,
        flags=re.I,
    )
    # Remove remaining icon references (some use the .gitbook asset path).
    text = re.sub(
        r'!\[[^\]]*\]\((?:[^)]*\.gitbook/assets/[^)]*|[^)]*(?:sepman-icon|inpho|pp\.(?:gif|png))[^)]*)\)',
        '',
        text,
        flags=re.I,
    )
    return text


def _remove_icon_html(text: str) -> str:
    def repl(m):
        tag = m.group(0)
        low = tag.lower()
        if any(u in low for u in ('sepman-icon', 'inpho', '/pp.gif', '/pp.png', '.gitbook/assets/inpho', '.gitbook/assets/pp.')):
            return ''
        if re.search(r'alt\s*=\s*[\'"](?:sep man icon|inpho icon|phil papers icon)[\'"]', tag, re.I):
            return ''
        return tag

    return re.sub(r'<img\b[^>]*>', repl, text, flags=re.I)


def _html_attrs(tag: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for m in re.finditer(r'([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*=\s*([\'"])(.*?)\2', tag, re.S):
        attrs[m.group(1).lower()] = html_lib.unescape(m.group(3))
    return attrs


def _convert_simple_html(text: str) -> tuple[str, dict[str, str]]:
    """Convert the small HTML subset used by SEP-CN into Markdown/placeholders.

    Markdown-it runs with raw HTML disabled, so anything left untouched is shown
    literally instead of being executed.  This keeps notation such as <A> safe.
    """
    placeholders: dict[str, str] = {}

    def make_placeholder(value: str) -> str:
        key = f'SEPXPH{len(placeholders)}X'
        placeholders[key] = value
        return key

    # Raw links first so that their inner markup can still be converted below.
    def anchor_repl(m):
        tag, inner, rest = m.group(1), m.group(2), m.group(3)
        attrs = _html_attrs(tag)
        href = attrs.get('href', '').strip()
        if not href:
            return inner
        label = md_to_text(inner) or href
        label = label.replace(']', '\\]')
        return f'[{label}]({href})'

    text = re.sub(r'(<a\b[^>]*>)(.*?)(</a>)', anchor_repl, text, flags=re.I | re.S)

    def img_repl(m):
        tag = m.group(0)
        attrs = _html_attrs(tag)
        src = attrs.get('src', '').strip()
        alt = attrs.get('alt', '').strip()
        if not src:
            return ''
        if any(x in src.lower() for x in ('sepman-icon', 'inpho', '/pp.gif', '/pp.png', '.gitbook/assets/inpho', '.gitbook/assets/pp.')):
            return ''
        if alt.lower() in ICON_ALT:
            return ''
        return f'![{alt}]({src})'

    text = re.sub(r'<img\b[^>]*>', img_repl, text, flags=re.I)
    text = re.sub(r'<br\s*/?>', lambda m: make_placeholder('<br>'), text, flags=re.I)
    text = re.sub(r'</?p\s*>', '\n\n', text, flags=re.I)
    text = re.sub(r'</?(?:em|i)\s*>', '*', text, flags=re.I)
    text = re.sub(r'</?(?:b|strong)\s*>', '**', text, flags=re.I)
    text = re.sub(r'<u\s*>', lambda m: make_placeholder('<u>'), text, flags=re.I)
    text = re.sub(r'</u\s*>', lambda m: make_placeholder('</u>'), text, flags=re.I)
    text = re.sub(r'<sup\s*>', lambda m: make_placeholder('<sup>'), text, flags=re.I)
    text = re.sub(r'</sup\s*>', lambda m: make_placeholder('</sup>'), text, flags=re.I)
    text = re.sub(r'<sub\s*>', lambda m: make_placeholder('<sub>'), text, flags=re.I)
    text = re.sub(r'</sub\s*>', lambda m: make_placeholder('</sub>'), text, flags=re.I)
    return text, placeholders


def extract_math(text: str) -> tuple[str, list[tuple[str, str, bool]]]:
    """Replace $...$ / $$...$$ by placeholders; returns (text, [(token, tex, display)])."""
    items: list[tuple[str, str, bool]] = []

    def repl(m):
        # Avoid treating escaped dollars as math.
        if m.start() > 0 and text[m.start() - 1] == '\\':
            return m.group(0)
        token = f'SEXMATH{len(items)}X'
        items.append((token, m.group(1), True))
        return token

    text = MATH_DOLLAR2_RE.sub(repl, text)
    # The display regex consumed $$...$$; make a new list pass for inline.
    inline_items: list[tuple[str, str, bool]] = []

    def repl_inline(m):
        token = f'SEXMIN{len(inline_items)}X'
        inline_items.append((token, m.group(1), False))
        return token

    text = MATH_DOLLAR_RE.sub(repl_inline, text)
    # Renumber tokens so that all are unique and retain kind information.
    combined: list[tuple[str, str, bool]] = []
    for old, tex, disp in items:
        token = f'SEXM{len(combined)}X'
        text = text.replace(old, token)
        combined.append((token, tex, disp))
    for old, tex, disp in inline_items:
        token = f'SEXM{len(combined)}X'
        text = text.replace(old, token)
        combined.append((token, tex, disp))
    return text, combined


def restore_math(html: str, math_items: Iterable[tuple[str, str, bool]]) -> str:
    for token, tex, display in math_items:
        escaped = html_lib.escape(tex, quote=False)
        if display:
            # A display formula on its own paragraph becomes a block.
            pat = re.compile(r'<p>\s*' + re.escape(token) + r'\s*</p>')
            block = f'<div class="math-block">\\[{escaped}\\]</div>'
            if pat.search(html):
                html = pat.sub(lambda m: block, html, count=1)
            else:
                html = html.replace(token, f'<span class="math math-display">\\[{escaped}\\]</span>')
        else:
            html = html.replace(token, f'<span class="math">\\({escaped}\\)</span>')
    return html


def restore_html_placeholders(html: str, placeholders: dict[str, str]) -> str:
    for key, value in placeholders.items():
        html = html.replace(key, value)
    return html


def _rewrite_links(html: str, slug_map: dict[str, str] | None = None) -> str:
    slug_map = slug_map or {}

    def repl(m):
        attrs = m.group(0)
        hm = re.search(r'href="([^"]+)"', attrs, re.I)
        if not hm:
            return attrs
        href = hm.group(1)
        new = href
        m2 = re.match(r'https?://plato\.stanford\.edu/entries/([^/#?]+)/?(?:[?#].*)?$', href, re.I)
        if m2:
            slug = m2.group(1)
            mapped = slug_map.get(slug) or slug_map.get(slug.lower())
            if mapped:
                new = f'/entry/{mapped}'
        if new != href:
            return attrs[: hm.start(1)] + new + attrs[hm.end(1) :]
        return attrs

    html = re.sub(r'<a\b[^>]*>', repl, html, flags=re.I)
    # Mark external links as new-tab links and internal app links as SPA links.
    def add_target(m):
        tag = m.group(0)
        if 'href="http' in tag or 'href="//' in tag:
            if ' target=' not in tag:
                tag = tag[:-1] + ' target="_blank">'
        return tag

    return re.sub(r'<a\b[^>]*>', add_target, html, flags=re.I)


_MD_PARSER = None
_NH3 = None


def _get_parser():
    global _MD_PARSER, _NH3
    if _MD_PARSER is None:
        import sys
        from pathlib import Path

        deps = Path(__file__).resolve().parent.parent / '.builddeps'
        if deps.exists() and str(deps) not in sys.path:
            sys.path.insert(0, str(deps))
        from markdown_it import MarkdownIt
        import nh3

        parser = MarkdownIt(
            'commonmark',
            {
                'html': False,
                'linkify': False,
                'typographer': False,
                'breaks': False,
            },
        )
        parser.enable('table')
        parser.enable('strikethrough')
        _MD_PARSER = parser
        _NH3 = nh3
    return _MD_PARSER


def render_markdown(md: str) -> tuple[str, bool]:
    """Render markdown to sanitized HTML. Returns (html, has_math)."""
    parser = _get_parser()
    nh3 = _NH3

    body = _strip_academic_tools(md)
    body = _remove_icon_markdown(body)
    body = _remove_icon_html(body)
    math_items: list[tuple[str, str, bool]] = []
    body, math_items = extract_math(body)
    body, placeholders = _convert_simple_html(body)

    html = parser.render(body)

    allowed_tags = {
        'p', 'br', 'hr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'strong', 'em',
        'b', 'i', 'u', 'sup', 'sub', 'a', 'ul', 'ol', 'li', 'blockquote', 'pre',
        'code', 'table', 'thead', 'tbody', 'tfoot', 'tr', 'th', 'td', 'img',
        'figure', 'figcaption', 'dl', 'dt', 'dd', 'details', 'summary', 's',
        'del', 'ins', 'span', 'div',
    }
    allowed_attrs = {
        'a': {'href', 'title', 'target', 'class'},
        'img': {'src', 'alt', 'title', 'width', 'height', 'loading'},
        'td': {'colspan', 'rowspan', 'class'},
        'th': {'colspan', 'rowspan', 'scope', 'class'},
        'code': {'class'},
        'pre': {'class'},
        'span': {'class'},
        'div': {'class'},
    }
    html = nh3.clean(
        html,
        tags=allowed_tags,
        attributes=allowed_attrs,
        url_schemes={'http', 'https', 'mailto'},
        link_rel='noopener noreferrer',
    )
    html = restore_html_placeholders(html, placeholders)
    html = restore_math(html, math_items)
    return html, bool(math_items)
