"""Find high-confidence copies without equating a title or shared boilerplate with a job."""
from collections import Counter
import json
import re

from .company_policy import company_key

_REQ = re.compile(
    r'\b(?:req(?:uisition)?\.?(?:\s*(?:id|number|no\.?))?|(?:job|posting) (?:id|number|no\.?))'
    r'\s*[:#-]?\s*((?:[a-z]{1,10}\s+(?=\d))?[a-z0-9][a-z0-9_-]{2,49})\b', re.I)
_DISTINGUISHERS = re.compile(
    r'\b(?:team|department|division|client|group|product|level)\s*:[^\n.;]+'
    r'|\b(?:security clearance|clearance|on[- ]?site|hybrid|relocat\w*|(?:must|required) [^.!?\n]{1,80})'
    r'|\b\d+\+? years?\b', re.I)
_SCOPE = re.compile(r'\b[\w-]+ (?:pipeline|team|department|project|division|portfolio|product|client|service|platform)s?\b')
_CITY = {'massachusetts': 'ma', 'maryland': 'md', 'virginia': 'va', 'district of columbia': 'dc'}
_STATES = set('al ak az ar ca co ct de dc fl ga hi id il in ia ks ky la me md ma mi mn ms mo mt '
              'ne nv nh nj nm ny nc nd oh ok or pa ri sc sd tn tx ut vt va wa wv wi wy'.split())


def _words(value):
    return ' '.join(re.findall(r'[\w+#]+', (value or '').casefold()))


def requisition(job):
    value = job.get('requisition')
    if not value:
        requirements = job.get('requirements') or {}
        if isinstance(requirements, str):
            requirements = json.loads(requirements)
        value = requirements.get('posting', {}).get('requisition')
    if value:
        return str(value).casefold()
    codes = {m[1].casefold() for m in _REQ.finditer(job.get('description') or '') if re.search(r'\d', m[1])}
    return next(iter(codes)) if len(codes) == 1 else ''


def _location(value):
    place = re.sub(r'\(\s*(?:hq|headquarters)\b[^)]*\)', '', value or '', flags=re.I)
    place = _words(place)
    place = re.sub(r'\b(?:united states(?: of america)?|u s(?: a)?|usa)\b', 'us', place)
    return re.sub(r'\b(massachusetts|maryland|virginia|district of columbia)$',
                  lambda m: _CITY[m[0]], place)


def _compatible(left, right):
    a, b = _location(left['location']), _location(right['location'])
    if not a or not b or a == b:
        return True
    if 'us' in (a, b) and (b if a == 'us' else a).split()[-1] in _STATES:
        # A nationwide card and a city card are compatible only with affirmative remote duties.
        def national(job):
            text = job['description'] or ''
            if re.search(r'\b(?:on[- ]?site|hybrid)\b', text, re.I):
                return False
            return any(re.search(r'(?:^\s*|\b(?:role|job|work|position|location)\s*(?:is|:|can be)?\s*)'
                                 r'(?:fully |100% )?remote (?:within|in|across) (?:the )?(?:united states|US)\b', part, re.I)
                       and not re.search(r"\b(?:no|not|cannot|can['’]t|unable|never|except)\b", part, re.I)
                       for part in re.split(r'[.!?\n]', text))
        return national(left) and national(right)
    return False


def _same_copy(left, right):
    if not _compatible(left, right):
        return False
    primary, other = requisition(left), requisition(right)
    if primary and other and primary != other:
        return False
    same_code = bool(primary and primary == other)
    from .discovery import job_key
    try:
        a, b = job_key(left['url']), job_key(right['url'])
    except ValueError:
        return False
    if a != b and a.partition(':')[0] == b.partition(':')[0] in ('greenhouse', 'ashby', 'lever'):
        return False
    first, second = left['description'] or '', right['description'] or ''
    if _DISTINGUISHERS.findall(first.casefold()) != _DISTINGUISHERS.findall(second.casefold()):
        return False
    # One-sided additions can extend a verified requisition. A replacement is different.
    before, after = (set(_SCOPE.findall(text.casefold())) for text in (first, second))
    if before != after and (not same_code or (before - after and after - before)):
        return False
    first, second = (_REQ.sub(' ', text) for text in (first, second))
    a, b = (_words(text).split() for text in (first, second))
    if min(len(a), len(b)) < 35 or min(len(set(a)), len(set(b))) < 22:
        return False
    if a == b:
        return True
    # A different named project or number can be the only change in an employer template.
    def anchors(text):
        return set(re.findall(r'(?<![.!?]\s)\b[A-Z][\w-]+|\b\d+\b', text))
    if anchors(first) != anchors(second):
        return False
    # Multiset overlap alone can miss changed duties. Also compare the order of short phrases.
    common = sum((Counter(a) & Counter(b)).values())
    if 2 * common / (len(a) + len(b)) < (.78 if same_code else .95):
        return False
    def phrases(words):
        return set(zip(words, words[1:], words[2:], words[3:]))
    x, y = phrases(a), phrases(b)
    return len(x & y) >= min(len(x), len(y)) * (.75 if same_code else .90)


def find(connection, job, *, submitted=False):
    """Use the indexed company prefix to narrow candidates inside the caller's transaction."""
    company, title = company_key(job['company']), _words(job['title'])
    if not company or not title or len(job['description'] or '') < 150:
        return None
    prefix = company.split()[0] + '*'
    history = """AND (j.submission_state!='none' OR j.applied_at IS NOT NULL
        OR EXISTS(SELECT 1 FROM company_slot s WHERE s.job_id=j.id)
        OR EXISTS(SELECT 1 FROM event e WHERE e.job_id=j.id AND e.kind='submitting'))""" if submitted else ''
    words = [word for word in title.split() if word.isascii()][:6]
    clause = ' AND instr(lower(title),?)>0' * len(words)
    rows = connection.execute(f"""SELECT j.id,j.company,j.title,j.location,j.url,j.description,j.requirements
        FROM job j WHERE lower(company) GLOB ? {clause}
        AND j.id<>? {history} ORDER BY j.submission_state='none',j.archived,j.created_at DESC""",
                              (prefix, *words, job['id']))
    for row in rows:
        if (company_key(row['company']) == company and _words(row['title']) == title
                and _same_copy(job, dict(row))):
            return row
    return None
