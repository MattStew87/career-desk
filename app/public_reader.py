"""Bounded public-page reader; no accounts, write requests or model calls."""
import asyncio
import httpx
import re
from urllib.parse import urlsplit
from bs4 import BeautifulSoup
from .net import fetch, public_url

BROWSER_LIMIT=asyncio.Semaphore(2)


def _has_careers_link(html):
    soup=BeautifulSoup(html,'html.parser')
    return any(re.search(r'career|jobs|positions|join',a.get('href','')+' '+a.get_text(),re.I)
               for a in soup.select('a[href]'))


async def read(url, *, browser=False, require_links=False):
    if not browser:
        try:
            response=await fetch(url,accept='text/html')
            html=response.text
            if not require_links or await asyncio.to_thread(_has_careers_link,html):
                return str(response.url),html
        except Exception:
            pass
    from playwright.async_api import async_playwright
    await public_url(url)
    async with BROWSER_LIMIT, async_playwright() as p:
        b=await p.chromium.launch(executable_path='/usr/bin/google-chrome',headless=True,chromium_sandbox=True)
        try:
            context=await b.new_context(service_workers='block',accept_downloads=False)
            async def route(r):
                req=r.request
                if req.method not in ('GET','HEAD') or req.resource_type in ('image','font','media','websocket','eventsource'):
                    return await r.abort()
                try:await public_url(req.url)
                except Exception:return await r.abort()
                await r.continue_()
            await context.route('**/*',route)
            await context.route_web_socket('**/*',lambda ws:ws.close())
            page=await context.new_page()
            response=await page.goto(url,wait_until='domcontentloaded',timeout=15000)
            await page.wait_for_timeout(700)
            if response and response.status in (404,410):
                httpx.Response(response.status,request=httpx.Request('GET',page.url)).raise_for_status()
            if not response or response.status>=400:raise ValueError('Public page unavailable')
            html=await page.content()
            title=(await page.title()).lower()
            if any(x in title for x in ('just a moment','access denied','captcha','verify you')):
                raise ValueError('Public page blocked by verification')
            return page.url,html
        finally:await b.close()
