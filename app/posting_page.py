"""Resolve an employer detail page using only evidence from that page."""
import json
import re
from urllib.parse import urljoin

from . import company_boards, wellfound
from .job_links import board_job_key
from .net import canonical_url
from .research_access import board_host


def employer_page(url):
    return not (board_host(url) or board_job_key(url) or wellfound.host(url) or company_boards.aggregate(url))


def _postings(soup):
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            stack = [json.loads(script.string or script.text)]
        except (ValueError, RecursionError):
            continue
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                if '@graph' in node:
                    stack.append(node['@graph'])
                kind = node.get('@type')
                if kind == 'JobPosting' or (isinstance(kind, list) and 'JobPosting' in kind):
                    yield node


def requisition(node):
    value = node.get('identifier')
    if isinstance(value, dict):
        value = value.get('value')
    if isinstance(value, (str, int)):
        text = str(value).strip()
        if re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}', text) and any(c.isdigit() for c in text):
            return text
    return ''


_REQ = re.compile(r'\breq(?:uisition)?\b(?:\s+(?:id|number|no\.?))?(?:\s*[:#])?\s*([\w.-]{1,96})(?=$|[\s,;)])', re.I)


def _excluded(tag):
    return (tag.name in ('aside', 'nav', 'footer', 'template', 'noscript') or tag.has_attr('hidden')
            or tag.get('aria-hidden') == 'true'
            or re.search(r'(?:display\s*:\s*none|visibility\s*:\s*hidden)', tag.get('style', ''), re.I))


def _visible_text(tag):
    text = ' '.join(t for t in tag.strings if not any(map(_excluded, t.parents)))
    return ' '.join(text.split()).casefold()


def primary_posting(soup, url, visible_company=''):
    """Keep one coherent set of facts. A tie falls back to the visible page."""
    page = canonical_url(url)
    linked, unlinked = [], []
    for node in _postings(soup):
        organization = node.get('hiringOrganization') or {}
        if not isinstance(organization, dict):
            continue
        company = organization.get('name')
        if visible_company and company and company_boards.normalized(str(company)) != company_boards.normalized(visible_company):
            continue
        link = node.get('url')
        if not link:
            unlinked.append(node)
        elif isinstance(link, str):
            try:
                if canonical_url(urljoin(url, link)) == page:
                    linked.append(node)
            except ValueError:
                continue
    choices = linked or unlinked
    if not choices:
        return None

    if any(requisition(node) for node in choices):
        main = soup.find('main') or soup.body or soup
        visible = {v.rstrip('.') for v in _REQ.findall(_visible_text(main)) if any(c.isdigit() for c in v)}
        if len(visible) == 1:
            choices = [node for node in choices if requisition(node).casefold() in visible]
    title = next(filter(None, map(_visible_text, soup.find_all('h1'))), '')
    if title:
        choices = [node for node in choices if ' '.join(str(node.get('title')).split()).casefold() == title]
    return choices[0] if len(choices) == 1 else None
