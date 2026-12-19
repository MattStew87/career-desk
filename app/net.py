from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from html import escape, unescape
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup, Comment, NavigableString


def canonical_url(url: str) -> str:
    url=url.strip()
    if not url: return ''
    if '://' not in url: url='https://'+url
    p=urlsplit(url)
    if p.scheme not in ('http','https') or not p.hostname or p.username or p.password:
        raise ValueError('Use a public http or https link without embedded credentials')
    query=[(k,v) for k,v in parse_qsl(p.query,keep_blank_values=True) if not k.lower().startswith('utm_') and k.lower() not in ('ref','source','tracking','referral')]
    return urlunsplit((p.scheme,p.netloc.lower(),p.path.rstrip('/') or '/',urlencode(query),''))


async def public_url(url: str, allow_local=False):
    p=urlsplit(canonical_url(url))
    if allow_local and p.hostname in ('127.0.0.1','localhost'): return
    if p.port not in (None,80,443): raise ValueError('Only standard web ports are supported')
    if p.hostname.endswith(('.local','.internal','.localhost')) or p.hostname=='localhost':
        raise ValueError('Local network destinations are not allowed')
    try:
        addresses=await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(p.hostname,p.port or 443,type=socket.SOCK_STREAM),10)
    except (OSError,TimeoutError) as e:
        raise ValueError('The website could not be resolved') from e
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError('Local or private network destinations are not allowed')


def free_contact_source(url):
    host = (urlsplit(url).hostname or '').lower().rstrip('.')
    return host != 'hunter.io' and not host.endswith('.hunter.io')


async def fetch(url: str, *, accept='application/json', allow_local=False,max_bytes=8_000_000,headers=None,allow_url=None) -> httpx.Response:
    async with httpx.AsyncClient(timeout=30,headers={'User-Agent':'CareerDesk/1.0 (personal job search)','Accept':accept,**(headers or {})},follow_redirects=False) as client:
        for _ in range(6):
            if allow_url and not allow_url(url):
                raise ValueError('This address is excluded from public research.')
            await public_url(url,allow_local)
            async with client.stream('GET',url) as r:
                if r.is_redirect:
                    url=str(r.url.join(r.headers['location']))
                    continue
                r.raise_for_status()
                chunks=[]
                length=0
                async for b in r.aiter_bytes():
                    length+=len(b)
                    if length>max_bytes: raise ValueError('Website response is too large')
                    chunks.append(b)
                # aiter_bytes already decompresses the wire body.
                headers={k:v for k,v in r.headers.items() if k.lower() not in ('content-encoding','content-length','transfer-encoding')}
                return httpx.Response(r.status_code,headers=headers,content=b''.join(chunks),request=r.request)
        raise ValueError('Too many website redirects')


def description_soup(value: str):
    # Some boards escape the entire HTML fragment, sometimes more than once.
    for _ in range(3):
        decoded=unescape(value or '')
        if decoded==value: break
        value=decoded
    soup=BeautifulSoup(value or '', 'html.parser')
    for node in soup(['script','style','nav','footer','iframe','object','embed','svg','math','form','template','noscript']):
        node.decompose()
    for node in soup.find_all(string=lambda s:isinstance(s,Comment)): node.extract()
    return soup


def plain(html: str) -> str:
    soup=description_soup(html)
    for node in soup.find_all('br'): node.replace_with('\n')
    for node in soup.find_all(['p','div','section','article','h1','h2','h3','h4','h5','h6','ul','ol','li','tr']):
        node.insert_before('\n');node.insert_after('\n')
        if node.name=='li': node.insert(0,'• ')
    lines=[re.sub(r'[^\S\n]+',' ',line).strip() for line in soup.get_text().splitlines()]
    return re.sub(r'\n{3,}','\n\n','\n'.join(lines)).strip()


def description_html(value: str) -> str:
    """Return display markup with no source scripts, styles, images or attributes."""
    soup=description_soup(value)
    allowed={'p','div','section','article','h1','h2','h3','h4','h5','h6','ul','ol','li','strong','b','em','i','u','br','blockquote','pre','code','hr','table','thead','tbody','tr','th','td'}
    def render(node):
        if isinstance(node,NavigableString): return escape(str(node))
        content=''.join(render(child) for child in node.children)
        tag=node.name
        if tag=='a':
            href=str(node.get('href','')).strip()
            try:
                url=urlsplit(href)
                safe=url.scheme in ('http','https') and url.hostname and not url.username and not url.password
            except ValueError: safe=False
            if safe: return '<a href="'+escape(href,quote=True)+'" target="_blank" rel="noopener noreferrer">'+content+'</a>'
        if tag not in allowed: return content
        if tag in ('h1','h2'): tag='h3'
        if tag in ('br','hr'): return '<'+tag+'>'
        return '<'+tag+'>'+content+'</'+tag+'>'
    if not soup.find(list(allowed|{'a'})):
        text=soup.get_text().strip()
        return ''.join('<p>'+escape(p).replace('\n','<br>')+'</p>' for p in re.split(r'\n\s*\n',text) if p)
    return ''.join(render(node) for node in soup.children)
