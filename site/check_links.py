#!/usr/bin/env python3
"""Check published HTML links and fragments locally, without network requests."""
import json
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit


class Links(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.ids = set()
        self.links = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get('id'):
            self.ids.add(attrs['id'])
        if tag in {'a', 'link', 'script', 'img'}:
            href = attrs.get('href') if tag in {'a', 'link'} else attrs.get('src')
            if href:
                self.links.append(href)


def _challenge_fragments(site):
    """Permalinks that challenge.html resolves from its hash at load time.

    The challenge portal selects a mission from ``#<challenge_id>``, and an
    entrant and inspector tab from ``#<challenge_id>/<entrant>[/<tab>]``, in JS,
    so those fragments have no matching element id in the static HTML. They are
    valid only when the mission and entrant are published in
    data/challenges.json (a verified-tier row is addressed as
    ``<entrant_id>@verified``) and the tab is one challenge.js defines.
    """
    data = site / 'data' / 'challenges.json'
    if not data.is_file():
        return set()
    payload = json.loads(data.read_text(encoding='utf-8'))
    script = site / 'assets' / 'challenge.js'
    tabs = set()
    if script.is_file():
        tabs = set(re.findall(r'\{\s*id:\s*"([A-Za-z0-9_]+)",\s*label:', script.read_text(encoding='utf-8')))
    fragments = set()
    for ch in payload.get('challenges', []):
        cid = ch.get('challenge_id')
        if not cid:
            continue
        fragments.add(cid)
        keys = {e.get('entrant_id') for e in ch.get('entries') or [] if e.get('entrant_id')}
        keys |= {f"{e.get('entrant_id')}@verified" for e in ch.get('verified_entries') or []
                 if e.get('entrant_id') and e.get('reporting_tier') == 'verified'}
        for key in keys:
            fragments.add(f'{cid}/{key}')
            fragments.update(f'{cid}/{key}/{tab}' for tab in tabs)
    return fragments


def check_links(site):
    site = site.resolve()
    challenge_page = (site / 'challenge.html').resolve()
    challenge_ids = _challenge_fragments(site)
    pages = {p.resolve(): Links(p.read_text(encoding='utf-8')) for p in site.rglob('*.html')}
    errors = []
    for source, parsed in pages.items():
        for href in parsed.links:
            url = urlsplit(href)
            if url.scheme or url.netloc:
                continue
            path = unquote(url.path)
            # Project Pages root-relative links use the deployment prefix.
            if path.startswith('/makerbench-hwe/'):
                path = path[len('/makerbench-hwe/'):]
                target = site / path
            elif path.startswith('/'):
                target = site / path.lstrip('/')
            else:
                target = source.parent / path if path else source
            target = target.resolve()
            if target.is_dir():
                target /= 'index.html'
            if not target.is_relative_to(site) or not target.is_file():
                errors.append(f'{source.relative_to(site)}: missing file {href}')
            elif url.fragment and target in pages and unquote(url.fragment) not in pages[target].ids:
                if target == challenge_page and unquote(url.fragment) in challenge_ids:
                    continue
                errors.append(f'{source.relative_to(site)}: missing fragment {href}')
    return sorted(set(errors))


if __name__ == '__main__':
    errors = check_links(Path(__file__).resolve().parent)
    print('\n'.join(errors) if errors else 'All internal links and fragments resolve.')
    raise SystemExit(bool(errors))
