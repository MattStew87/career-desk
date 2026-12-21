"""Resolve an employer detail page using only evidence from that page."""
import json
import re
from urllib.parse import urljoin, urlsplit

from . import company_boards, wellfound
from .job_links import board_job_key
from .net import canonical_url
from .research_access import board_host


def employer_page(url):
    return not (board_host(url) or board_job_key(url) or wellfound.host(url) or company_boards.aggregate(url))


def job_postings(soup):
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            stack = [json.loads(script.string or script.text)]
        except (ValueError, RecursionError):
            continue
        visited=0
        while stack and visited<4096:
            node = stack.pop();visited+=1
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                for field in ('@graph','itemListElement','item'):
                    if field in node:stack.append(node[field])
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
            or tag.has_attr('inert') or tag.has_attr('disabled') or tag.get('aria-disabled') == 'true'
            or tag.get('aria-hidden') == 'true'
            or re.search(r'(?:display\s*:\s*none|visibility\s*:\s*hidden)', tag.get('style', ''), re.I))


def _visible_text(tag):
    text = ' '.join(t for t in tag.strings if not any(map(_excluded, t.parents)))
    return ' '.join(text.split()).casefold()



def visible_job_location(soup):
    main=soup.select_one('[itemtype$="/JobPosting"]') or soup.find('main') or soup.find('article')
    if not main:return ''
    locations=[]
    for tag in main.select('[itemprop="jobLocation"],[data-testid="job-location"],.job-location,.posting-location'):
        text=' '.join(value for value in tag.strings if not any(_excluded(parent) for parent in value.parents))
        text=' '.join(text.split())
        if text and len(text)<=500 and text not in locations:locations.append(text)
    if not locations:
        for tag in main.select('header .job__meta,header .job-meta,header .job-metadata'):
            if any(_excluded(parent) for parent in [tag,*tag.parents]):continue
            text=' '.join(tag.get_text(' ',strip=True).split())
            for clause in text.split('·'):
                clause=clause.strip()
                if re.fullmatch(r'(?:fully |100% )?remote',clause,re.I) and clause not in locations:
                    locations.append(clause)
    return ' · '.join(locations) if len(locations)<=8 else ''


def primary_posting(soup, url, visible_company=''):
    """Keep one coherent set of facts. A tie falls back to the visible page."""
    page = canonical_url(url)
    linked, unlinked = [], []
    for node in job_postings(soup):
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


def application_url(soup, url, number):
    """Only accept a published control for this exact HTTPS posting or its form."""
    page = urlsplit(canonical_url(url))
    if page.scheme != 'https' or page.port not in (None, 443) or page.path == '/':
        return ''
    base = soup.find('base', href=True)
    try:
        origin = urljoin(url, base['href']) if base else url
    except ValueError:
        return ''
    main = soup.find('main') or soup.body or soup
    routes = set()
    for anchor in main.find_all('a', href=True):
        href = anchor['href'].strip()
        if not href or href.startswith(('#', '?')) or anchor.has_attr('download'):
            continue
        label = _visible_text(anchor)
        specific = number and label == 'apply to ' + number.casefold()
        if not specific and label not in ('apply', 'apply now', 'apply for this job'):
            continue
        try:
            target = urlsplit(canonical_url(urljoin(origin, href)))
        except ValueError:
            continue
        if target._replace(path=page.path) != page:
            continue
        if target.path in (page.path + '/apply', page.path + '/application') or (specific and target == page):
            routes.add(target.geturl())
    return routes.pop() if len(routes) == 1 else ''
