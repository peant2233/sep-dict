from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from lxml import html as LH

ENTRY_LINK_RE = re.compile(r'entries/([^/#?]+)')


def clean_text(value: str | None) -> str:
    return re.sub(r'\s+', ' ', value or '').strip()


@dataclass
class OfficialEntry:
    slug: str
    title: str
    raw: str
    context: str
    url: str
    display_title: str = ''


def _direct_anchor(li):
    """Return an anchor representing this <li>'s own entry, if any."""
    for child in li:
        if child.tag == 'a' and child.get('href') and 'entries/' in child.get('href'):
            return child
    for a in li.xpath('./*[self::strong or self::em or self::b or self::i]/a[contains(@href,"entries/")]'):
        return a
    return None


def _label_before_list(li) -> str:
    """Text that appears before the nested list of an ancestor <li>."""
    # `li.text` is the text before the first child element; this is the grouping label.
    label = clean_text(li.text)
    if label:
        return label
    # Sometimes the label is wrapped in a span/em/strong together with the list.
    for child in li:
        if child.tag in {'span', 'strong', 'em', 'b', 'i'}:
            t = clean_text(child.text_content())
            if t:
                return t
    return ''


def _is_see_occurrence(a) -> bool:
    """True when the link text is a "— see X" cross-reference."""
    parent = a.getparent()
    if parent is None:
        return False
    before = clean_text(parent.text_content())
    text = clean_text(a.text_content())
    pos = before.find(text)
    if pos < 0:
        return False
    pre = before[:pos]
    return bool(re.search(r'(?:\bsee\b|——\s*见|—\s*见|—\s*see|–\s*see)\s*$', pre, re.I))


def _context_for(a) -> tuple[str, str]:
    """Return (parent title, grouping label) for an anchor occurrence."""
    parent_title = ''
    group_label = ''
    for li in a.xpath('ancestor::li'):
        direct = _direct_anchor(li)
        if direct is not None and direct is not a:
            parent_title = clean_text(direct.text_content())
            break
        label = _label_before_list(li)
        if label:
            group_label = label
            break
    return parent_title, group_label


def parse_official_contents(path: str | Path) -> dict[str, OfficialEntry]:
    root = LH.fromstring(Path(path).read_text(encoding='utf-8'))
    occurrences: dict[str, list[dict]] = {}

    for a in root.xpath('//a[contains(@href,"entries/")]'):
        href = a.get('href') or ''
        m = ENTRY_LINK_RE.search(href)
        if not m:
            continue
        slug = m.group(1)
        raw = clean_text(a.text_content())
        if not raw:
            continue
        parent_title, group_label = _context_for(a)
        prefix = parent_title or group_label
        title = raw
        if prefix and not raw.lower().startswith(prefix.lower()):
            title = f'{prefix}: {raw}'
        if raw.startswith('*'):
            raw = raw.lstrip('*').strip()
        occurrences.setdefault(slug, []).append(
            {
                'raw': raw,
                'title': title,
                'prefix': prefix,
                'see': _is_see_occurrence(a),
                'href': href,
            }
        )

    entries: dict[str, OfficialEntry] = {}
    for slug, occs in occurrences.items():
        seen = [o for o in occs if not o['see']]
        candidates = seen or occs
        # Prefer a context-bearing occurrence when the same link is repeated often.
        chosen = candidates[0]
        title = chosen['title']
        raw = chosen['raw']
        # A leading lower-case fragment such as "in critical theory" is a child of
        # something; if we did not obtain context, keep it as-is rather than inventing.
        entries[slug] = OfficialEntry(
            slug=slug,
            title=title,
            raw=raw,
            context=chosen['prefix'],
            url=f'https://plato.stanford.edu/entries/{slug}/',
        )
    return entries


if __name__ == '__main__':
    entries = parse_official_contents('sep-dict/source/sep-contents.html')
    print('official entries', len(entries))
    for slug in ['shared-agency', 'aesthetics-critical-theory', 'logic-action', 'ancient-political', 'abortion', 'beauty', 'agency']:
        e = entries.get(slug)
        print(slug, (e.title, e.context) if e else None)
    from collections import Counter
    dups = [k for k, v in Counter(e.title for e in entries.values()).items() if v > 1]
    print('duplicate titles', len(dups), dups[:20])
