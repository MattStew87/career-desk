"""Resolve known email wrappers to read-only job pages, never email action links."""
import base64,json,re,zlib
from urllib.parse import urlsplit,parse_qs
from .net import canonical_url

_HANDSHAKE=re.compile(r'(?:[a-z0-9-]+\.)?joinhandshake\.com')
_JOB=re.compile(r'/(?:stu/)?jobs/([0-9]{1,20})')


def posting_url(value):
    url=canonical_url(value);p=urlsplit(url);host=p.hostname or ''
    if host=='cts.indeed.com':
        match=re.fullmatch(r'/v3/([A-Za-z0-9_-]{1,16000})/[^/]+',p.path)
        if not match:raise ValueError('This Indeed email link could not be resolved to a job posting')
        try:
            compressed=base64.urlsafe_b64decode(match[1]+'===')
            decoder=zlib.decompressobj(16+zlib.MAX_WBITS)
            raw=decoder.decompress(compressed,65537)
            if len(raw)>65536 or not decoder.eof:raise ValueError()
            target=json.loads(raw)['u']
            if not isinstance(target,str):raise ValueError()
            p=urlsplit(canonical_url(target));host=p.hostname or ''
            if host not in ('indeed.com','www.indeed.com'):raise ValueError()
            url=canonical_url(target)
        except (ValueError,KeyError,TypeError,zlib.error):
            raise ValueError('This Indeed email link could not be resolved to a job posting') from None
    if re.fullmatch(r'(?:[a-z]+\.)?indeed\.(?:com|co\.uk|ca)',host):
        if p.path in ('/viewjob','/rc/clk','/pagead/clk'):
            key=parse_qs(p.query).get('jk',[''])[0]
            if re.fullmatch(r'[a-fA-F0-9]{16}',key):return 'https://www.indeed.com/viewjob?jk='+key.lower()
            if p.path=='/pagead/clk' and re.fullmatch(r'[A-Za-z0-9_=\-]{20,12000}',parse_qs(p.query).get('ad',[''])[0]):
                return url  # Signed ad redirects resolve to a posting in the guarded reader.
    if host in ('linkedin.com','www.linkedin.com'):
        match=re.fullmatch(r'/(?:comm/)?jobs/view/(?:[^/]*-)?(\d+)/?',p.path)
        if match:return 'https://www.linkedin.com/jobs/view/'+match[1]
    if _HANDSHAKE.fullmatch(host):
        if p.scheme=='https' and p.netloc==host and _JOB.fullmatch(p.path):
            return 'https://'+host+p.path
        raise ValueError('Use a direct Handshake job link')
    if urlsplit(value).hostname=='cts.indeed.com':raise ValueError('The Indeed email link is not a supported job-posting link')
    if re.search(r'/(?:unsubscribe|email-preferences|settings|messaging|feedback)(?:/|$)',p.path,re.I):
        raise ValueError('Use the job-posting link, not an email action or application action link')
    return url


def board_job_key(value):
    host=urlsplit(canonical_url(value)).hostname or ''
    if _HANDSHAKE.fullmatch(host):
        match=_JOB.fullmatch(urlsplit(posting_url(value)).path)
        return 'handshake:'+match[1]
    if host not in ('cts.indeed.com','linkedin.com','www.linkedin.com') and not re.fullmatch(r'(?:[a-z]+\.)?indeed\.(?:com|co\.uk|ca)',host):return None
    url=posting_url(value);p=urlsplit(url)
    if p.hostname=='www.indeed.com' and p.path=='/viewjob':
        key=parse_qs(p.query).get('jk',[''])[0]
        if re.fullmatch(r'[a-f0-9]{16}',key):return 'indeed:'+key
    if p.hostname=='www.linkedin.com' and re.fullmatch(r'/jobs/view/\d+',p.path):return 'linkedin:'+p.path.rsplit('/',1)[-1]
    return None
