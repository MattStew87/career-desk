"""Remote first, with explicit city-level exceptions for office attendance."""
import re

CITIES=('Boston, MA','Washington, DC')
PATTERNS={
    'Boston, MA':r'\bboston(?:\s*,?\s*(?:ma|massachusetts))?\b',
    'Washington, DC':r'\b(?:washington\s*,?\s*(?:d\.?c\.?|district of columbia)|district of columbia|dc metro|dmv area)\b',
}

def alert_only(job):
    requirements = job.get('requirements')
    fields = requirements.get('alert_fields', []) if isinstance(requirements, dict) else []
    return 'location' in job.get('alert_fields', fields)


def employer_location(job):
    """An alert is a useful lead but cannot authorize or rule out a work location."""
    return '' if alert_only(job) else (job.get('location') or '')


def allowed_office(job,profile):
    # Use the posting location, never an incidental HQ/client mention in prose.
    location=employer_location(job)
    if re.search(r'\bboston\s*,?\s*(?:uk|england|united kingdom)\b',location,re.I):return False
    adjacent={
        'Boston, MA':r'\b(?:Cambridge|Somerville|Brookline|Newton|Quincy|Chelsea|Everett|Revere|Medford|Milton|Watertown|Dedham|Winthrop|Arlington|Waltham|Wellesley|Belmont|Needham|Malden),?\s+(?:MA|Massachusetts)\b',
        'Washington, DC':r'\b(?:(?:Arlington|Alexandria|Falls Church|McLean|Tysons|Annandale|Fairfax|Vienna|Reston),?\s+(?:VA|Virginia)|(?:Bethesda|Silver Spring|Chevy Chase|Takoma Park|Hyattsville|Rockville|College Park),?\s+(?:MD|Maryland))\b',
    }
    if any(re.search(adjacent[c],location,re.I) for c in profile.get('nonremote_locations',[]) if c in adjacent):return True
    return any(city in PATTERNS and re.search(PATTERNS[city],location,re.I)
               for city in profile.get('nonremote_locations',[]))

def arrangement(job):
    text=employer_location(job)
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
    location=employer_location(job)
    title=job.get('title') or ''
    if not allowed_office(job,profile):
        us_scope=r'\b(?:united states|usa|u\.?s\.?|north america|namer|amer|americas|worldwide|global|anywhere|massachusetts|boston)\b'
        other_scope=r'\b(?:emea|apac|latam|europe|eu|uk|united kingdom|canada|romania|sweden|italy|india|australia|new zealand|singapore|japan|germany|france|poland|portugal|spain|ireland|bulgaria|netherlands|brazil|mexico|costa rica|south korea|south africa)\b'
        title_scope=re.search(r'(?:\(| - )(UK|EU|EMEA|APAC|Canada|India|Australia)\)?\s*$',title,re.I)
        scope=location+(' '+title_scope[1] if title_scope else '')
        if profile.get('country')=='United States' and re.search(other_scope,scope,re.I) and not re.search(us_scope,scope,re.I):
            return 'The listed hiring locations are outside the United States.'
        # Only match unambiguous single-market labels. Never reject a mixed
        # location list solely because one option is outside the US.
        if profile.get('country')=='United States' and re.fullmatch(
                r'(?:(?:remote|hybrid|on[- ]?site)\W+)?(?:toronto|bucharest|bengaluru|bangalore|milan|stockholm|sydney|london|dublin|barcelona|hyderabad|mumbai|vancouver,? bc|montreal|new delhi)(?:,? karnataka)?(?:\W+(?:remote|hybrid|on[- ]?site)\W*)?',
                location.strip(),re.I):
            return 'The only hiring location is outside the United States.'
    if not profile.get('remote_only',True):return ''
    remote_option=re.search(r'\bor remote\b|\bremote (?:or|and|option)\b|\bfully remote\b|\bremote[\s:·,(–-]+(?:in )?(?:the )?(?:us|usa|united states|north america|worldwide)\b|\b(?:us|united states) remote\b',location,re.I)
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
    if allowed_office(job,profile) or remote_option or re.search(r'\boptional\b',location,re.I):return ''
    if re.search(r'\b(?:hybrid|on[- ]?site|in[- ]office)\b',location,re.I) and not re.search(r'\boptional\b',location,re.I):return reason
    if isinstance(job.get('requirements'),dict) and job['requirements'].get('remote')=='no':return reason
    if re.search(r'\b(?:relocate|move to|in.office|hybrid|work.{0,65}office)\b',question,re.I):
        if not allowed_office({'location':question},profile) and not re.search(r'\boptional\b|\bremote\b',question+' '+location,re.I):return reason
    return ''


def commute_review(job):
    if arrangement(job)=='remote':
        return False
    return bool(re.search(
        r'\b(?:Annandale|Fairfax|Vienna|Reston|Rockville|College Park|Hyattsville|Waltham|'
        r'Wellesley|Needham|Dedham|Milton|Winthrop|Revere)\b',employer_location(job),re.I))


def apply_office_permission(job,profile,result,minimum=0):
    """Correct attendance permission without deciding residence or legal eligibility."""
    if not allowed_office(job,profile):return
    residence=r'\b(?:resid(?:e|es|ing|ence|ency|ent|ents)|citizen(?:ship)?|work authori[sz]ation|sponsorship|must (?:currently )?live|currently (?:based|located)|live within|authori[sz]ed to work|eligible to work|visa|based in|located in|local candidates|local applicants)\b'
    if re.search(residence,job.get('description') or '',re.I):return
    gates=result.get('eligibility',[])
    if any(re.search(residence,gate.get('requirement','')+' '+gate.get('posting_quote',''),re.I) for gate in gates):return
    policy_sources={'profile.remote_only','profile.nonremote_locations'}
    rejected=result.get('decision')=='skip' and bool(re.search(r'outside|not (?:an? )?approved|not covered|conflicts? with profile',result.get('summary','')+' '+' '.join(result.get('concerns',[])),re.I))
    corrected=False
    for gate in gates:
        if re.search(r'\b(?:within|minutes?|miles?|kilomet(?:er|re)s?|km|radius)\b',gate.get('requirement','')+' '+gate.get('posting_quote',''),re.I):continue
        if (gate.get('kind') in ('essential','level') and (gate.get('status') in ('unknown','conflict') or (rejected and gate.get('status')=='supported'))
                and gate.get('posting_quote','').strip() and (' '.join(gate['posting_quote'].split()).casefold() in ' '.join((job.get('description') or '').split()).casefold() or published_office_quote(job,profile,gate))
                and gate.get('candidate_sources') and set(gate['candidate_sources'])<=policy_sources
                and re.search(r'office|on[- ]?site|commut|hybrid',gate.get('requirement','')+' '+gate.get('posting_quote',''),re.I)):
            old=gate.get('reason','').strip().rstrip('.').casefold()
            result['concerns']=[text for text in result['concerns'] if text.strip().rstrip('.').casefold()!=old]
            gate.update(status='supported',reason='The actual office is within a saved city attendance exception.')
            corrected=True
    if corrected and result.get('eligible_location') in ('no','unclear'):
        result['eligible_location']='yes'
        note='Office attendance is allowed in this saved city area; other qualifications remain separate.'
        if note not in result['concerns']:result['concerns'].append(note)
    if corrected and rejected and result.get('score',0)>=minimum:
        result['decision']='review'
        result['summary']='Office attendance is within your saved city areas; review any remaining role requirements.'
        result['concerns']=[text for text in result['concerns'] if not (re.search(r'office|onsite|hybrid|profile\.nonremote_locations|profile\.remote_only',text,re.I) and re.search(r'outside|not (?:an? )?approved|not covered|conflicts? with profile',text,re.I))]
    return corrected


def published_office_quote(job,profile,gate):
    if not allowed_office(job,profile) or gate.get('kind') not in ('essential','level'):return False
    sources=gate.get('candidate_sources') or []
    if not sources or not set(sources)<={'profile.remote_only','profile.nonremote_locations'}:return False
    text=gate.get('requirement','')+' '+gate.get('posting_quote','')
    if not re.search(r'office|on[- ]?site|commut|hybrid|attendance',text,re.I):return False
    if re.search(r'resid|citizen|authori[sz]|visa|sponsor|\b(?:within|minutes?|miles?|kilomet(?:er|re)s?|km|radius)\b',text,re.I):return False
    quote=' '.join(gate.get('posting_quote','').split()).casefold()
    return bool(quote and quote==' '.join(employer_location(job).split()).casefold())
