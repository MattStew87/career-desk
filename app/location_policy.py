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
    adjacent={
        'Boston, MA':r'\b(?:Cambridge|Somerville|Brookline|Newton|Quincy|Chelsea|Everett|Revere|Medford|Milton|Watertown|Dedham|Winthrop|Arlington),?\s+(?:MA|Massachusetts)\b',
        'Washington, DC':r'\b(?:(?:Arlington|Alexandria|Falls Church|McLean|Tysons|Annandale),?\s+(?:VA|Virginia)|(?:Bethesda|Silver Spring|Chevy Chase|Takoma Park|Hyattsville),?\s+(?:MD|Maryland))\b',
    }
    if any(re.search(adjacent[c],location,re.I) for c in profile.get('nonremote_locations',[]) if c in adjacent):return True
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


def blocker(job,profile,question='',form=''):
    """A required move overrides an otherwise remote listing. Optional moves do not."""
    if not profile.get('remote_only',True):return ''
    location=job.get('location') or ''
    remote_option=re.search(r'\bor remote\b|\bremote (?:or|and|option)\b|\bfully remote\b',location,re.I)
    reason='Required relocation or office attendance outside your approved areas.'
    for text in (job.get('description') or '',form):
        for sentence in re.split(r'(?<=[.!?])\s+|\n',text):
            if re.search(r'\b(?:no relocation required|relocation is not required|not required to relocate|relocation is optional)\b',sentence,re.I):continue
            match=re.search(r'\b(?:(?:must|required to|need to|have to|expected to) (?:be (?:willing|able) to )?(?:relocate|move to|commute to|work (?:on[- ]?site|in[- ]office|from (?:our|the) office))|(?:relocation|office attendance|on[- ]?site presence) (?:is )?(?:mandatory|required))\b',sentence,re.I)
            if match:
                dest=sentence[match.start():]
                if allowed_office({'location':dest},profile):continue
                if not re.search(r'\bto (?!relocate|move|commute|work|be)\w+',dest,re.I) and allowed_office(job,profile):continue
                return reason
    if allowed_office(job,profile) or remote_option:return ''
    if re.search(r'\b(?:hybrid|on[- ]?site|in[- ]office)\b',location,re.I) and not re.search(r'\boptional\b',location,re.I):return reason
    if job.get('requirements',{}).get('remote')=='no':return reason
    if re.search(r'\b(?:relocate|move to|in.office|hybrid|work.{0,65}office)\b',question,re.I):
        if not allowed_office({'location':question},profile) and not re.search(r'\boptional\b|\bremote\b',question+' '+location,re.I):return reason
    return ''
