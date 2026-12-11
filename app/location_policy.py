"""Remote first, with explicit city-level exceptions for office attendance."""
import re

CITIES=('Boston, MA','Washington, DC')
PATTERNS={
    'Boston, MA':r'\bboston(?:\s*,?\s*(?:ma|massachusetts))?\b',
    'Washington, DC':r'\b(?:washington\s*,?\s*(?:d\.?c\.?|district of columbia)|district of columbia)\b',
}

def allowed_office(job,profile):
    # Use the posting location, never an incidental HQ/client mention in prose.
    location=job.get('location') or ''
    if re.search(r'\bboston\s*,?\s*(?:uk|england|united kingdom)\b',location,re.I):return False
    return any(city in PATTERNS and re.search(PATTERNS[city],location,re.I)
               for city in profile.get('nonremote_locations',[]))

def arrangement(job):
    text=job.get('location') or ''
    if re.search(r'\bhybrid\b',text,re.I):return 'hybrid'
    if re.search(r'\b(?:on[- ]?site|in[- ]office)\b',text,re.I):return 'onsite'
    if re.search(r'\bremote\b|home.based',text,re.I):return 'remote'
    return 'unclear'

def requires_remote(job,profile):
    return profile.get('remote_only',True) and not allowed_office(job,profile)

def priority(job):
    return {'remote':0,'hybrid':30,'onsite':60,'unclear':60}[arrangement(job)]
