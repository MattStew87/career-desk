"""Application-only capability for a single job-board posting.

Research stays read-only. Unknown board write routes fail closed, even when a
page/model asks for them. Browser action gates and request gates are independent.
"""
import re
from urllib.parse import urlsplit, parse_qs, unquote
from .job_links import board_job_key, posting_url
from .job_dom import CARD_JS,SNAPSHOT_JS
from .research_access import allowed_request, board_host

SIDE_EFFECT = re.compile(r'messag|invit|connect|follow|reaction|comment|share|publish|savejob|savedjob|unsave|notification|preference|settings|logout|signout|delete|withdraw|profile(?:edit|update)', re.I)
SIDE_CONTROL = re.compile(r'\b(?:follow|connect|message|save job|share|post|subscribe|job alerts?|update (?:my |your )?profile|save (?:to|on) (?:my |your )?profile|make .*profile|withdraw|delete|sign out|log out)\b', re.I)
SUBMIT = re.compile(r'submit|sendapplication|completeapplication|finishapplication', re.I)
FORM_ROOT = '.jobs-easy-apply-modal, .jobs-easy-apply-content, [data-testid="indeed-apply-modal"]'


def application_scope(url):
    if not board_host(url): return None
    key = board_job_key(url)
    if not key: raise ValueError('Use a specific LinkedIn or Indeed job posting for an application')
    return QuickApplyScope(posting_url(url), key)


def scoped_state(state, site):
    """Never export the other signed-in account or unrelated browser storage."""
    suffix = 'linkedin.com' if site == 'linkedin' else 'indeed.com'
    belongs = lambda host: host == suffix or host.endswith('.' + suffix)
    return {'cookies': [c for c in state.get('cookies', []) if belongs(c['domain'].lstrip('.'))],
            'origins': [o for o in state.get('origins', []) if belongs(urlsplit(o['origin']).hostname or '')]}


class QuickApplyScope:
    def __init__(self, url, key):
        self.url, self.key = url, key
        self.site, self.job_key = key.split(':', 1)
        self.active = False
        self.action = None
        self.submitting = False
        self.external = False
        self.blocked_write = False
        self.launched = False
        self.auth_blocked = False
        self.human = False

    def native_url(self, url):
        u = urlsplit(url)
        if u.scheme != 'https' or u.username or u.password: return False
        if self.site == 'linkedin':
            return u.hostname == 'www.linkedin.com' and board_job_key(url) == self.key
        return u.hostname in ('www.indeed.com', 'indeed.com') and board_job_key(url) == self.key or (
            u.hostname == 'smartapply.indeed.com' and u.path.startswith('/beta/indeedapply/') and self.active)

    def request(self, url, method, resource, body=''):
        u = urlsplit(url); host = u.hostname or ''; path = unquote(u.path)
        if u.scheme != 'https' or u.username or u.password or resource in ('websocket', 'eventsource'): return False
        if SIDE_EFFECT.search(path): return False
        query = parse_qs(u.query)
        operation = query.get('action', [''])[0]
        for name,values in query.items():
            if name.lower() in ('jk','jobkey','indeedjobkey','jobid','jobpostingid','jobpostingurn','currentjobid'):
                if any(value.rsplit(':',1)[-1]!=self.job_key for value in values):return False
        if SIDE_EFFECT.search(operation): return False
        write = method not in ('GET', 'HEAD', 'OPTIONS')
        if not write:
            if SUBMIT.search(operation) or re.search(r'/(submit|send|withdraw)(?:/|$)',path,re.I):return False
            if method == 'OPTIONS': return self.active and resource in ('fetch', 'xhr', 'other')
            if resource == 'document':
                if self.active and host=='www.linkedin.com' and path in ('/redir/redirect','/safety/go') and query.get('url'):
                    target=urlsplit(query['url'][0])
                    return len(query['url'])==1 and not board_host(query['url'][0]) and target.scheme=='https' and not target.username and not target.password
                return self.native_url(url)
            if self.site == 'linkedin' and host == 'www.linkedin.com' and path.startswith('/voyager/api/'):
                # GET is limited to existing research reads and application data.
                return allowed_request(url, method, resource) or bool(re.fullmatch(r'/voyager/api/(?:voyagerJobsDash(?:OnsiteApplyApplication|Resumes|OnsiteApplyFormElements)|jobs/(?:jobApplications|onsiteApplyApplication|resumes))(?:/[^?]*)?', path))
            if self.site == 'indeed' and host == 'smartapply.indeed.com' and self.active:
                return path.startswith('/beta/indeedapply/')
            return allowed_request(url, method, resource)
        if not self.active or self.external or self.action not in ('fill','select','check','click','upload','submit') or method not in ('POST', 'PUT'): return False
        # An application endpoint is not allowed to carry a different job ID.
        for match in re.finditer(r'(?:jobId|jobPostingId|jobPostingUrn|jobPosting|jobKey|jobkey|jk)["\s:=]+(?:urn:li:(?:fsd_)?jobPosting:)?([\w-]+)', unquote(body or '')):
            if match[1] != self.job_key: return False
        if any(key!=self.job_key for key in re.findall(r'urn:li:(?:fsd_)?jobPosting:(\d+)',unquote(body or ''))):return False
        if re.search(r'(?:followCompany|followCompanyChecked|follow|saveToProfile|subscribe)["\s:=]+["\s]*(?:true|on|1)(?:["&},\s]|$)', unquote(body or ''), re.I): return False
        if self.site=='linkedin' and self.action=='upload':
            if host in ('www.linkedin.com','media.licdn.com') and path.startswith('/dms-uploads/'):
                return method=='PUT'
            if host=='www.linkedin.com' and path=='/voyager/api/voyagerMediaUploadMetadata' and operation=='upload':
                return bool(re.search(r'job-application-resume|jobs-resume|jobApplicationResume',body or '',re.I))
        if self.site == 'linkedin' and host == 'www.linkedin.com':
            if path in ('/voyager/api/jobs/jobApplications', '/voyager/api/voyagerJobsDashOnsiteApplyApplication'):
                if operation in ('saveDraft', 'saveApplication', 'createDraft'):
                    return not SUBMIT.search(body or '')
                return operation in ('','create','submit','submitApplication','apply') and self.submitting and self.action == 'submit'
            if path in ('/voyager/api/jobs/resumes', '/voyager/api/voyagerJobsDashResumes'):
                return self.action == 'upload'
            return False
        if self.site == 'indeed' and host == 'smartapply.indeed.com':
            # Only the native application form; no profile/resume-library APIs.
            match = re.fullmatch(r'/beta/indeedapply/(?:form|api)/(contact-info|resume|questions|work-experience|education|review|save|submit|finish|complete)(?:/)?', path)
            if not match: return False
            final = match[1] in ('submit', 'finish', 'complete') or SUBMIT.search(operation + ' ' + (body or ''))
            return self.submitting and self.action == 'submit' if final else True
        return False

    async def control(self, element, page_url):
        """Recheck the live DOM, never rely solely on model-supplied labels/IDs."""
        if not self.native_url(page_url): raise ValueError('The browser left this job’s application')
        data = await element.evaluate('''(e, selector) => {
          const card=('''+CARD_JS+''')();
          const label=(e.getAttribute('aria-label')||e.innerText||e.value||'')+' '+[...(e.labels||[])].map(n=>n.innerText).join(' ');
          const root=e.closest(selector);
          return {label, inside:!!root && !!root.getClientRects().length, type:e.type||e.getAttribute('role')||'', tag:e.tagName,
            launcher:!!e.closest('.jobs-apply-button, .indeed-apply-button, #indeedApplyButton, [data-indeed-apply-jobid]') || !!card?.root.contains(e) && ['A','BUTTON'].includes(e.tagName) && /^(apply|easy apply|apply now|apply on company website)$/i.test(label.trim()),
            form:!!e.closest('form,main,[role=main]'), href:e.tagName==='A'?e.href:''};
        }''', FORM_ROOT)
        if SIDE_CONTROL.search(data['label']):
            # Declining a preselected follow/marketing option is the sole allowed action.
            if data['type'] not in ('checkbox', 'switch'): raise ValueError('Only job application controls are permitted on LinkedIn and Indeed')
            data['decline_only'] = True
        dedicated = urlsplit(page_url).hostname == 'smartapply.indeed.com'
        data['inside'] = data['inside'] or dedicated and data['form']
        if not data['inside']:
            label = data['label'].strip()
            if not data['launcher'] or not re.search(r'\b(?:easy apply|apply now|apply on indeed|apply)\b', label, re.I):
                raise ValueError('Only this job’s Apply button or application form can be used')
        return data

    async def posting_snapshot(self,page,job=None):
        if self.external or not self.native_url(page.url) or self.site!='linkedin':return None
        value=await page.evaluate(SNAPSHOT_JS,{key:job[key] for key in ('title','company')} if job else {})
        return dict(value,url=page.url) if value else None

    async def sanitize(self, page):
        """Uncheck optional social/profile additions before any advancing action."""
        for frame in page.frames:
            if not self.native_url(frame.url): continue
            dedicated = urlsplit(frame.url).hostname == 'smartapply.indeed.com'
            roots = frame.locator(':is('+('main,form,[role=main]' if dedicated else FORM_ROOT)+'):visible')
            for box in await roots.locator('input[type=checkbox], [role=checkbox]').all():
                label = await box.evaluate("e=>[e.getAttribute('aria-label'),e.name,e.id,...[...(e.labels||[])].map(l=>l.innerText)].filter(Boolean).join(' ')")
                if SIDE_CONTROL.search(label):
                    if await box.is_checked(): await box.set_checked(False)
                    if await box.is_checked(): raise ValueError('Could not turn off an unrelated follow or profile option')

    async def receipt_text(self, page):
        parts=[]
        for frame in page.frames:
            if not self.native_url(frame.url):continue
            if self.site=='indeed' and urlsplit(frame.url).hostname=='smartapply.indeed.com':
                parts.append(await frame.locator('body').inner_text())
            else:
                parts.extend(await frame.locator(FORM_ROOT+', .artdeco-modal[role=dialog]').all_inner_texts())
        return '\n'.join(parts)
