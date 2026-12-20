"""Read Wellfound job alerts without following any links."""
import re
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Alert:
    companies: tuple[str, ...]
    postings: tuple[str, ...]


def sender(value: str) -> bool:
    value = value.strip()
    display = re.fullmatch(r'[^<>,@\r\n]*<([^<>]+)>', value)
    address = display[1] if display else value
    return bool(re.fullmatch(r'[\w.+-]+@(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)*wellfound\.com', address, re.I | re.ASCII))


def host(url: str) -> bool:
    try:
        domain = urlsplit(url).hostname or ''
    except ValueError:
        return False
    return domain in ('wellfound.com', 'angel.co') or domain.endswith(('.wellfound.com', '.angel.co'))


_URL = re.compile(r'''(?:^|[\s(<])(https://[^\s<>"')]+)''', re.I)
_UUID = r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}'
_BOARD = r'[a-z0-9][a-z0-9_-]{0,79}'
_POSTING = re.compile(
    rf'https://(?:(?:job-)?boards\.greenhouse\.io/{_BOARD}/jobs/[0-9]{{1,20}}'
    rf'|jobs\.(?:eu\.lever\.co|lever\.co|ashbyhq\.com)/{_BOARD}/{_UUID})/?',
    re.I | re.ASCII,
)
_CAMPAIGN = re.compile(r'(?:gh_src|utm_(?:source|medium|campaign|term|content))=[a-zA-Z0-9_.-]{1,100}')
_COMPANY_LINK = re.compile(r'https://(?:www\.)?wellfound\.com/company/([a-z0-9-]{2,80})(?:/jobs)?/?', re.I | re.ASCII)
_LIMIT = 15


def _bounded(body):
    # Gmail stores at most 60,000 characters. Drop a possibly truncated last line.
    return body if len(body) < 60000 else body[:60000].rpartition('\n')[0]


def safe_postings(body: str) -> tuple[str, ...]:
    postings = {}
    for match in _URL.finditer(_bounded(body)):
        url = match[1].rstrip('.,;')
        path, sep, query = url.partition('?')
        if not _POSTING.fullmatch(path):
            continue
        if sep and not all(_CAMPAIGN.fullmatch(field) for field in query.split('&')):
            continue
        postings.setdefault(path.rstrip('/'), url)
        if len(postings) == _LIMIT:
            break
    return tuple(postings.values())


_ALERT = re.compile(
    r'\b(?:job (?:alerts?|matches|recommendations?|digest)'
    r'|(?:new|recommended|featured) (?:[\w+-]+ ){0,5}(?:jobs|roles|openings)'
    r'|1 new job\b|new job (?:for you|matching)'
    r'|jobs (?:for you|matching|you (?:may|might|will)|based on)'
    r'|new matches for your (?:saved )?search|saved search has new matches)\b', re.I)
_OTHER = re.compile(
    r'\b(?:welcome|verify|verification|confirm(?:ation)?|password|sign[ -]?in|log[ -]?in'
    r'|application(?! engineer)|applied|applying|interview|recruiter|message|unsubscribe|manage'
    r'|activate|created|enabled|disabled|subscribed|alerts? (?:is |are )?(?:active|on|off))\b|^(?:re|fw|fwd):', re.I)
_COMPANY = re.compile(
    r'\b(?:(?:company|employer)\s*:'
    r'|(?:engineer|developer|manager|designer|scientist|analyst|specialist|architect|lead|intern|role) at)'
    r'\s+(.+)', re.I)
_NOISE = re.compile(
    r'\b(?:wellfound|unsubscribe|remote|stealth|confidential|jobs?|engineer|hiring|apply|settings'
    r'|preferences|login|sign in|click here|and \d+ others)\b', re.I)


def parse(subject: str, body: str) -> Alert | None:
    if len(subject) > 1000 or _OTHER.search(subject) or not _ALERT.search(subject):
        return None
    companies = {}

    def add(name):
        name = ' '.join(name.split()).strip(' .')
        if not re.fullmatch(r"[\w][\w .&'’+-]{1,79}", name) or not any(c.isalpha() for c in name):
            return
        if _NOISE.search(name):
            return
        companies.setdefault(re.sub(r'[\W_]', '', name.casefold()), name)

    for line in (subject + '\n' + _bounded(body)).splitlines():
        labeled = _COMPANY.search(line)
        if labeled:
            add(re.split(r'\s[-–—]\s|[|•·(]|https?://', labeled[1], maxsplit=1)[0])
        for match in _URL.finditer(line):
            if len(companies) >= _LIMIT:
                break
            link = _COMPANY_LINK.fullmatch(match[1].partition('?')[0])
            if link:
                add(link[1].replace('-', ' ').title())
        if len(companies) >= _LIMIT:
            break
    return Alert(tuple(companies.values()), safe_postings(body))
