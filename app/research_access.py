"""Restricted research browser: no general click, fill, upload, or script API."""
from __future__ import annotations
import asyncio,re
from urllib.parse import urlsplit,unquote
from pathlib import Path
import httpx
from .net import public_url, free_contact_source

SITES={'linkedin':'https://www.linkedin.com/feed/','indeed':'https://www.indeed.com/'}
BLOCKED=re.compile(r'(?:^|[/_?&=-])(messag(?:e|es|ing)|invitations?|connect|follow|unfollow|react|like|comment|share|publish|submit|upload|logout|signout|delete|settings|preferences|easyapply|apply|applications?|savejob|unsave)(?:$|[/_?&=.-])',re.I)

def board_host(url):
    h=(urlsplit(url).hostname or '').lower().rstrip('.')
    return h=='linkedin.com' or h.endswith('.linkedin.com') or bool(re.search(r'(?:^|\.)indeed\.[a-z]{2,}(?:\.[a-z]{2,})?$',h))

def application_destination(url):
    if board_host(url):raise ValueError('LinkedIn and Indeed are research-only. Use a verified employer application link.')

def allowed_request(url,method='GET',resource='document'):
    if method not in ('GET','HEAD') or resource in ('websocket','eventsource'):return False
    if not free_contact_source(url):return False
    u=urlsplit(url);h=(u.hostname or '').lower();path=u.path
    decoded=path+'?'+u.query
    for _ in range(3):decoded=unquote(decoded)
    if u.scheme not in ('https','http') or BLOCKED.search(decoded):return False
    if h.endswith('linkedin.com'):
        if resource in ('stylesheet','script','image','font'):return True
        if path in ('/','/feed/','/feed','/favicon.ico'):return True
        if path.startswith(('/in/','/jobs/view/','/jobs/search','/search/results/people')):return True
        if path.startswith('/voyager/api/'):
            # Only concrete read API families and named read GraphQL queries.
            return bool(re.search(r'/(identity|search|jobs)/',path) or ('graphql' in path and re.search(r'(Search|Profile|Job|search|profile|job)',u.query)))
        return False
    if 'indeed.' in h:
        return resource in ('stylesheet','script','image','font') or path in ('/','/jobs','/viewjob','/pagead/clk') or path.startswith(('/m/jobs','/rc/clk'))
    if resource in ('websocket','eventsource'):return False
    return resource in ('document','stylesheet','script','image','font','xhr','fetch','other')

class ResearchUnavailable(Exception):pass


def access_error(status,text):
    """Report direct evidence without guessing whether account cookies expired."""
    if status==429:return 'Rate limited (HTTP 429)'
    if status==401:return 'Authentication required (HTTP 401)'
    if re.search(r'(?im)^\s*(?:verify (?:that )?you are human|security verification|complete (?:the |this )?captcha|unusual activity|let.s do a quick security check)',text):
        return 'Site verification prompt'+(' (HTTP 403)' if status==403 else '')
    if status==403 or re.search(r'(?im)^\s*access denied\b',text):
        return 'Access denied'+(' (HTTP 403)' if status==403 else '')
    if status>=500:return 'Site unavailable (HTTP '+str(status)+')'
    return ''


def connection_state(reason):
    if reason.startswith('Rate limited'):return 'rate_limited'
    if reason.startswith('Access denied'):return 'access_denied'
    if reason.startswith('Authentication required'):return 'sign_in_needed'
    if 'verification' in reason.lower():return 'verification_needed'
    return 'unavailable'


class ResearchClient:
    def __init__(self,root):self.root=Path(root)
    async def call(self,action,**body):
        try:
            token=(self.root/'research-browser/controller-token').read_text().strip()
            async with httpx.AsyncClient(timeout=55) as c:
                r=await c.post('http://127.0.0.1:8766/control/'+action,headers={'Authorization':'Bearer '+token},json=body)
                if r.status_code!=200:raise ResearchUnavailable('Research browser is unavailable or waiting for sign-in')
                data=r.json()
                if data.get('error'):raise ResearchUnavailable(data['error'])
                return data
        except (OSError,httpx.HTTPError):raise ResearchUnavailable('Research browser is unavailable') from None

class GuardedBrowser:
    def __init__(self,profile,env,*,headless=False):
        self.cooldowns={}
        self.profile,self.env,self.headless=profile,env,headless;self.pw=None;self.context=None;self.lock=asyncio.Lock()
    async def start(self):
        from playwright.async_api import async_playwright
        self.auth_blocked={}
        self.pw=await async_playwright().start()
        self.context=await self.pw.chromium.launch_persistent_context(str(self.profile),executable_path='/usr/bin/google-chrome',headless=self.headless,chromium_sandbox=True,env=self.env,service_workers='block',accept_downloads=False,viewport={'width':1440,'height':900},args=['--disable-dev-shm-usage','--disable-gpu','--password-store=basic','--disable-session-crashed-bubble','--window-size=1440,1000'])
        async def route(r):
            try:
                req=r.request
                if not allowed_request(req.url,req.method,req.resource_type):
                    if req.is_navigation_request() and req.frame==req.frame.page.main_frame and board_host(req.url):
                        path=urlsplit(req.url).path.rstrip('/')
                        if path in ('/login','/uas/login','/authwall','/account/login','/signin'):
                            self.auth_blocked[req.frame.page]='Authentication required by account page'
                        elif path.startswith(('/auth','/checkpoint')):
                            self.auth_blocked[req.frame.page]='Sign-in or verification is needed'
                    return await r.abort()
                await public_url(req.url)
                await r.continue_()
            except Exception:await r.abort()
        await self.context.route('**/*',route)
        await self.context.route_web_socket('**/*',lambda ws:ws.close())
        # Keep one blank window alive; closing the last headed window exits Chrome.
        self.anchor=await self.context.new_page()
        for page in self.context.pages:
            if page!=self.anchor:await page.close()
    async def close(self):
        if self.context:await self.context.close()
        if self.pw:await self.pw.stop()
        self.context=self.pw=None
    async def read(self,url):
        async with self.lock:
            if not self.context:raise ResearchUnavailable('Open the browser and finish signing in first')
            host=urlsplit(url).hostname or ''
            board=next((site for site in SITES if host==site+'.com' or host.endswith('.'+site+'.com')),None)
            clock=asyncio.get_running_loop().time
            until,reason=self.cooldowns.get(board,(0,''))
            if clock()<until:raise ResearchUnavailable(reason)
            await public_url(url)
            if not allowed_request(url):raise ResearchUnavailable('This destination is not permitted for research')
            page=await self.context.new_page()
            try:
                response=await page.goto(url,wait_until='domcontentloaded',timeout=30000)
                if board=='linkedin' and '/jobs/view/' in urlsplit(url).path and response and response.ok:
                    from playwright.async_api import TimeoutError as PageTimeout
                    try:
                        await page.wait_for_function('''() =>
                            (document.querySelector('#job-details, .jobs-description-content__text, .show-more-less-html__markup')?.innerText?.length >= 100)
                            || document.body.innerText.includes('About the job')
                            || document.querySelector('script[type="application/ld+json"]')?.textContent?.includes('JobPosting')
                        ''', timeout=5000)
                    except PageTimeout:
                        pass  # Continue with the same access and posting checks.
                else:
                    await page.wait_for_timeout(1500)
                text=(await page.locator('body').inner_text(timeout=10000))[:20000]
                status=response.status if response else 0
                problem=access_error(status,text)
                if problem:
                    if board and status in (403,429):
                        delay=response.headers.get('retry-after','')
                        seconds=int(delay) if delay.isdigit() and len(delay)<10 else 0
                        self.cooldowns[board]=(clock()+max(900,seconds),problem)
                    raise ResearchUnavailable(problem)
                if '/login' in page.url or '/auth' in page.url or '/checkpoint' in page.url:
                    raise ResearchUnavailable('Sign-in or verification is needed')
                links=await page.locator('a[href]').evaluate_all("els => els.map(e=>({url:e.href,label:(e.innerText||'').slice(0,200)})).filter(x=>x.url.startsWith('http')).slice(0,160)")
                job_data=await page.evaluate('''() => {
                    const textOf=selector=>(document.querySelector(selector)?.innerText||'').trim();
                    const title=document.querySelector('.job-details-jobs-unified-top-card__job-title, .jobs-unified-top-card__job-title, .top-card-layout__title') || document.querySelector('h1');
                    const region=title?.closest('.job-details-jobs-unified-top-card, .jobs-unified-top-card, .top-card-layout, .jobsearch-JobComponent, [data-testid="jobsearch-JobComponent"], article, [data-job-id]');
                    const active=e=>!e.closest('aside, nav, footer, [inert], [hidden], [aria-hidden="true"], [aria-disabled="true"], :disabled')
                        && e.getClientRects().length && getComputedStyle(e).visibility==='visible';
                    const controls=Array.from(region?.querySelectorAll('button, [data-indeed-apply-jobid]') || []).filter(active);
                    const indeed=controls.find(e=>e.hasAttribute('data-indeed-apply-jobid'));
                    return {
                        indeed_job_id:indeed?.getAttribute('data-indeed-apply-jobid') || '',
                        title:(title?.innerText || '').trim(),
                        company:textOf('[data-testid="inlineHeader-companyName"], [data-testid="company-name"], .job-details-jobs-unified-top-card__company-name, .jobs-unified-top-card__company-name, .topcard__org-name-link, .topcard__flavor a[href*="/company/"]'),
                        location:textOf('[data-testid="job-location"], .job-details-jobs-unified-top-card__primary-description-container, .jobs-unified-top-card__bullet, .topcard__flavor--bullet'),
                        description:textOf('#jobDescriptionText, #job-details, .jobs-description-content__text, .jobs-box__html-content, .description__text .show-more-less-html__markup'),
                        json_ld:Array.from(document.querySelectorAll('script[type="application/ld+json"]')).slice(0,10).map(e=>e.textContent.slice(0,64000)),
                        buttons:controls.filter(e=>e.matches('button') && !e.closest('[data-indeed-apply-jobid]')).map(e=>(e.innerText||'').trim()).filter(Boolean).slice(0,80)
                    };
                }''')
                if url==SITES['indeed']:
                    # Only boolean account controls leave the browser, never account identifiers.
                    job_data['account_menu']=await page.locator(
                        'button[aria-label*="account menu" i]:visible, button[aria-label*="profile menu" i]:visible, '
                        '#gnav-main-container [data-gnav-element-name="AccountMenu"]:visible'
                    ).count()>0
                if board=='linkedin':
                    from .job_dom import SNAPSHOT_JS
                    card=await page.evaluate(SNAPSHOT_JS,{})
                    if card:
                        for key in ('title','company','location'):
                            if not job_data.get(key):job_data[key]=card[key]
                        if not job_data.get('buttons'):job_data['buttons']=card['buttons']
                        job_data['arrangement']=card['arrangement']
                        job_data['closed']=card['closed']
                return {'url':page.url,'title':await page.title(),'text':text,'links':links,'status':status,'job_data':job_data}
            except Exception:
                if page in self.auth_blocked:raise ResearchUnavailable(self.auth_blocked[page]) from None
                raise
            finally:
                self.auth_blocked.pop(page,None)
                await page.close()
    async def verified_check(self,site):
        result=await self.check(site)
        if result['state']=='sign_in_needed':
            # Confirm on a fresh page before prompting. Never retry restrictions here.
            return await self.check(site)
        return result

    async def check(self,site):
        try:
            data=await self.read(SITES[site]);t=data['text'].lower()
            if site=='indeed':
                host=urlsplit(data['url']).hostname or ''
                if not (host=='indeed.com' or host.endswith('.indeed.com')) or data.get('status')!=200:
                    return {'site':site,'state':'unavailable','reason':'Indeed account page could not be verified'}
                lines={line.strip() for line in t.splitlines()}
                login=bool(lines & {'sign in','log in','sign in / create account'})
                personal=any(re.fullmatch(r'hello,\s+.{1,80}',line) for line in lines)
                account=('sign out' in lines or data.get('job_data',{}).get('account_menu')
                         or (personal and 'my jobs' in lines))
                if login and not account:
                    return {'site':site,'state':'sign_in_needed','reason':'Indeed shows its sign-in prompt'}
                if login or not account:
                    return {'site':site,'state':'unavailable','reason':'Indeed login status could not be verified'}
                return {'site':site,'state':'connected','reason':''}
            connected='messaging' in t and 'network' in t
            if connected and data.get('status')==200:
                return {'site':site,'state':'connected','reason':''}
            if not connected and re.search(r'(?m)^\s*sign in\s*$',t) and 'password' in t:
                return {'site':site,'state':'sign_in_needed','reason':'LinkedIn shows its sign-in form'}
            return {'site':site,'state':'unavailable','reason':'Could not verify the signed-in account'}
        except ResearchUnavailable as e:
            msg=str(e)
            state=connection_state(msg)
            return {'site':site,'state':state,'reason':msg}
        except Exception:return {'site':site,'state':'unavailable','reason':'The site could not be checked; this is not proof of sign-out'}
