"""On-demand human verification in a retained browser page; never reopen or submit."""
import asyncio
import base64
import math
from urllib.parse import urlsplit

from .store import now, uid


def challenge_url(url):
    parsed=urlsplit(url);host=parsed.hostname or ''
    return ((host in ('www.google.com','www.recaptcha.net','recaptcha.net','recaptcha.google.com') and parsed.path.startswith('/recaptcha/'))
            or host=='hcaptcha.com' or host.endswith('.hcaptcha.com') or host=='challenges.cloudflare.com')


async def challenge_point(page,x,y):
    frame=page.main_frame;local_x=x;local_y=y
    for _ in range(10):
        handle=await frame.evaluate_handle('([x,y])=>document.elementFromPoint(x,y)',[local_x,local_y])
        element=handle.as_element();child=await element.content_frame() if element else None
        if not child:break
        box=await element.bounding_box()
        if not box:return False
        border=await element.evaluate('e=>({x:e.clientLeft,y:e.clientTop})')
        frame=child;local_x=x-box['x']-border['x'];local_y=y-box['y']-border['y']
    else:return False
    return challenge_url(frame.url) and await frame.evaluate("([x,y])=>{const e=document.elementFromPoint(x,y);return !!e&&!e.closest('a,audio,input[type=file]')}",[local_x,local_y])


class BrowserView:
    def __init__(self,browser):
        self.browser=browser
        self.lock=asyncio.Lock()

    def status(self,jid):
        s=self.browser.sessions.get(jid)
        return {'available':bool(s and not s['page'].is_closed()),'busy':bool(s and s['busy']),
                'held':self.browser.manual_active(jid)}

    async def handle(self,jid,action,body):
        async with self.lock:
            if action not in ('open','refresh','click','scroll','release','finish'): raise ValueError('Unknown browser view action')
            async with self.browser.session_lock:
                s=self.browser.sessions.get(jid)
                if not s or s['page'].is_closed():
                    return {'available':False,'message':'The original browser page is no longer open. Saved cookies do not preserve its unfinished form or CAPTCHA. No page has been reopened and no application has been retried.'}
                if s['busy']: raise ValueError('The agent is using this page. Open it after the application stops for attention.')
                lease=s.get('viewer') or {}
                held=lease.get('until',0)>now()
                if held and body.get('lease')!=lease.get('token'): raise ValueError('This page is open in another dashboard view. Close that view or wait ten minutes.')
                if action=='open' and not held:
                    s['viewer']={'token':uid(),'until':now()+600,'revision':''}
                elif not held:
                    if action=='release': return {'released':True}
                    raise ValueError('This view expired. Open the live screen again before interacting.')
                s['viewer']['until']=now()+600;s['touched']=now()
            page=s['page'];lease=s['viewer']
            if action in ('release','finish'):
                confirmed=False
                try:
                    if action=='finish' and self.browser.store.job(jid)['submission_state']=='pending':
                        confirmed=await self.browser.confirmed(jid,retained=True)
                    await self.browser.save(jid)
                finally: s.pop('viewer',None)
                return {'released':True,'confirmed':confirmed}
            if action in ('click','scroll'):
                if not body.get('revision') or body.get('revision')!=lease.get('revision'): raise ValueError('The image is out of date. Refresh the screen before interacting.')
                if action=='click':
                    job=self.browser.store.job(jid)
                    if job['archived'] or job['submission_state']=='confirmed' or job['status'] in ('skipped','withdrawn','rejected','applied','interview','assessment','offer'):
                        raise ValueError('This application screen is available for inspection only.')
                    try: x=float(body['x']);y=float(body['y'])
                    except (KeyError,TypeError,ValueError): raise ValueError('Choose a point inside the live screen') from None
                    viewport=page.viewport_size or {'width':1280,'height':900}
                    if not (math.isfinite(x) and math.isfinite(y) and 0<=x<viewport['width'] and 0<=y<viewport['height']): raise ValueError('Click is outside the live screen')
                    if not await challenge_point(page,x,y): raise ValueError('Only CAPTCHA controls can be clicked here. Employer form fields and Submit are controlled by the agent.')
                    await page.mouse.click(x,y)
                    self.browser.store.event('manual_verification','You interacted with a CAPTCHA in the retained browser page.',jid)
                else:
                    direction=body.get('direction')
                    if direction not in ('up','down'): raise ValueError('Choose scroll up or down')
                    await page.mouse.wheel(0,600 if direction=='down' else -600)
                await asyncio.sleep(.35)
            try:
                data=await page.screenshot(type='jpeg',quality=80)
            except Exception:
                s.pop('viewer',None)
                raise ValueError('The live page is no longer available. Open the screen again.') from None
            lease['revision']=uid()
            viewport=page.viewport_size or {'width':1280,'height':900}
            return {'available':True,'image':'data:image/jpeg;base64,'+base64.b64encode(data).decode(),
                    **viewport,'host':urlsplit(page.url).hostname,'lease':lease['token'],'revision':lease['revision'],'expires':lease['until']}
