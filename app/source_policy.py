"""Shared posting URL classification and source run controls."""
import re
from urllib.parse import urlsplit

AGGREGATORS={'linkedin.com','indeed.com','builtin.com','venturefizz.com','myhatchpad.com','news.ycombinator.com','wellfound.com','glassdoor.com','remotive.com','tally.so','typeform.com','forms.gle','docs.google.com','youtube.com','github.com','recruiterforge.com','adzuna.com'}

def normalized(value):return re.sub(r'[^a-z0-9]','',value.casefold())

def company_name(value):
    value=value.strip().strip('*').strip()
    value=re.sub(r'\s*\((?:https?://[^)]*|YC [^)]*|Series [^)]*)\)','',value).strip()
    if len(value)<2 or len(value)>80 or re.search(r'https?://|\bis hiring\b|\bwe.re\b|\bseeking\b|\bconfidential\b|\bstealth\b|\bupdate\b',value,re.I):return ''
    if re.fullmatch(r'(?:senior |full stack |backend |devops |AI integration )?(?:software )?engineer|early-stage startup|small company',value,re.I):return ''
    return value

def aggregate(url):
    h=(urlsplit(url).hostname or '').removeprefix('www.')
    return any(h==a or h.endswith('.'+a) for a in AGGREGATORS)

def paused(store):
    return store.get('preferences',{}).get('paused',True) or store.get('application_drain',{}).get('enabled')
