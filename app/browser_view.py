"""On-demand human verification in a retained browser page; never reopen or submit."""
import asyncio
import base64
import math
import re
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


async def lumen_sms(page,store,jid):
    url=urlsplit(page.url)
    if url.scheme!='https' or url.netloc!='careers.lumen.com' or url.path.rstrip('/')!='/careers/apply':
        return None
    job=store.job(jid)
    if job['company']!='Lumen Technologies' or job['status']!='needs_you' or job['archived'] or job['submission_state']!='none':
        return None
    phone=re.sub(r'[^0-9]','',store.get('profile',{}).get('phone',''))
    heading=page.get_by_text('Check your SMS',exact=True)
    if len(phone)<10 or await heading.count()!=1 or not await heading.is_visible():
        return None
    panel=heading.locator('xpath=ancestor::*[count(.//input)=6 and .//button[normalize-space(.)="Verify"]][1]')
    if await panel.count()!=1:
        return None
    text=await panel.inner_text(timeout=1500)
    if 'Enter one-time code' not in text or not re.search(r'sent an SMS to [*+() -]+'+phone[-4:]+r'\b',text):
        return None
    fields=panel.locator('input:visible:is([maxlength="1"],[autocomplete="one-time-code"],[inputmode="numeric"])')
    verify=panel.get_by_role('button',name='Verify',exact=True)
    if await fields.count()==6 and await verify.count()==1 and await verify.is_visible():
        return fields,verify


async def enter_sms(page,store,jid,code):
    target=await lumen_sms(page,store,jid)
    if not target or not isinstance(code,str) or not re.fullmatch('[0-9]{6}',code):
        raise ValueError('Check the six digits and refresh the Lumen verification screen.')
    fields,verify=target
    try:
        for index,digit in enumerate(code):
            await fields.nth(index).fill(digit,timeout=1500)
        await verify.click(timeout=2000)
        await verify.wait_for(state='hidden',timeout=5000)
    except Exception:
        raise ValueError('Could not confirm SMS verification. Refresh the screen to check Lumen.') from None
    finally:
        for field in await fields.all():
            try:await field.fill('',timeout=500)
            except Exception:pass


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
            if action not in ('open','refresh','click','scroll','sms','release','finish'): raise ValueError('Unknown browser view action')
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
            if action in ('click','scroll','sms'):
                if not body.get('revision') or body.get('revision')!=lease.get('revision'): raise ValueError('The image is out of date. Refresh the screen before interacting.')
                if action=='sms':
                    await enter_sms(page,self.browser.store,jid,body.get('code'))
                    await self.browser.save(jid)
                    s.pop('viewer',None)
                    return {'released':True,'message':'SMS screen closed. Select Retry application to continue.'}
                elif action=='click':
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
            return {'available':True,'sms':bool(await lumen_sms(page,self.browser.store,jid)),'image':'data:image/jpeg;base64,'+base64.b64encode(data).decode(),
                    **viewport,'host':urlsplit(page.url).hostname,'lease':lease['token'],'revision':lease['revision'],'expires':lease['until']}
