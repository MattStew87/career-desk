"""Bounded, read-only browser discovery for VentureFizz's public job board."""
from __future__ import annotations

import asyncio
import json
from urllib.parse import urlsplit, urljoin

from bs4 import BeautifulSoup
from playwright.async_api import async_playwright, Error as BrowserError

from .net import canonical_url, plain, public_url
from .roles import title_candidate

BOARD = 'https://venturefizz.com/jobs'


def is_board(url):
    p = urlsplit(url)
    return p.hostname in ('venturefizz.com', 'www.venturefizz.com') and p.path.rstrip('/') in ('', '/jobs')


def links(html):
    soup = BeautifulSoup(html, 'html.parser')
    result = {}
    for a in soup.select('h2.job-title a[href]'):
        url = canonical_url(urljoin(BOARD, a['href']))
        p = urlsplit(url)
        if p.hostname == 'venturefizz.com' and p.path.startswith('/job/') and title_candidate(a.get_text(' ', strip=True)):
            result[url] = None
    return list(result)


def parse(url, html):
    from .discovery import job_key
    soup = BeautifulSoup(html, 'html.parser')
    node = None
    for script in soup.select('script[type="application/ld+json"]'):
        try: data = json.loads(script.get_text())
        except ValueError: continue
        if isinstance(data, dict) and data.get('@type') == 'JobPosting':
            node = data
            break
    if not node: raise ValueError('VentureFizz did not return a structured job posting')
    apply = soup.select_one('a.btn-apply-job-external[href]')
    if not apply: raise ValueError('VentureFizz did not provide an employer application link')
    target = urljoin(url, apply['href'])
    if urlsplit(target).scheme not in ('http', 'https'):
        raise ValueError('Invalid employer application link')
    apply_url = canonical_url(target)
    if urlsplit(apply_url).hostname in ('venturefizz.com', 'www.venturefizz.com'):
        raise ValueError('VentureFizz application link does not identify the employer site')
    company = (node.get('hiringOrganization') or {}).get('name', '')
    title = plain(node.get('title', ''))
    description = plain(node.get('description', ''))
    if not company or not title or len(description) < 100:
        raise ValueError('Incomplete VentureFizz job posting')
    loc = node.get('jobLocation') or {}
    if isinstance(loc, list): loc = loc[0] if loc else {}
    address = loc.get('address') or ''
    location = address if isinstance(address, str) else ', '.join(str(address[k]) for k in ('addressLocality', 'addressRegion', 'addressCountry') if address.get(k))
    if node.get('jobLocationType') == 'TELECOMMUTE' and 'remote' not in location.lower(): location = 'Remote · ' + location
    return dict(title=title, company=company, description=description, location=location,
                url=url, apply_url=apply_url, external_key=job_key(apply_url), posted_at=node.get('datePosted'))


async def fetch_jobs(source=None):
    from .discovery import detail_window, advance_window
    if source is None: source = {}
    # No signed-in profile, form interactions, or changes to application browsers.
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path='/usr/bin/google-chrome', headless=True, chromium_sandbox=True)
        try:
            context = await browser.new_context(service_workers='block')
            async def route(request):
                u = urlsplit(request.request.url)
                # HTML is server-rendered: no scripts, trackers or other hosts needed.
                if request.request.resource_type != 'document' or u.hostname != 'venturefizz.com':
                    return await request.abort()
                try: await public_url(request.request.url)
                except ValueError: return await request.abort()
                await request.continue_()
            await context.route('**/*', route)
            page = await context.new_page()
            async def read(url):
                response = await page.goto(url, wait_until='domcontentloaded', timeout=10000)
                if not response or response.status != 200:
                    raise ValueError('VentureFizz returned an unavailable page')
                return await page.content()
            listing = await read(BOARD + '/?filter-orderby=newest&jobs_ppp=100')
            urls = await asyncio.to_thread(links, listing)
            if not urls: raise ValueError('VentureFizz returned no readable matching job links')
            urls = await asyncio.to_thread(detail_window, source, urls, 60)
            if not urls: return []
            results = []
            attempted = 0
            deadline = asyncio.get_running_loop().time() + 65
            for url in urls:
                if asyncio.get_running_loop().time() > deadline: break
                attempted += 1
                try: results.append(await asyncio.to_thread(parse, url, await read(url)))
                except (ValueError, TimeoutError, BrowserError): continue
            advance_window(source, attempted)
            if len(results) < len(urls): source['_partial'] = True
            if not results: raise ValueError('VentureFizz job details could not be read; no jobs imported')
            return results
        finally:
            await browser.close()
