from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from .documents import approved_resume
from .roles import TARGETS, SECONDARY, EXCLUSIONS, ROLE_GUIDANCE


class Profile(BaseModel):
    name: str = ''
    email: str = ''
    primary_email: str = ''
    phone: str = ''
    city: str = 'Boston'
    region: str = 'Massachusetts'
    country: str = 'United States'
    citizen: bool = True
    authorized_us: bool = True
    needs_sponsorship: bool = False
    linkedin: str = ''
    github: str = ''
    portfolio: str = ''
    start_date: str = ''
    remote_only: bool = True
    nonremote_locations: list[str] = Field(default_factory=list)
    employment: str = 'Full-time employee with benefits'
    salary_min: int = Field(0, ge=0, le=1000000)
    salary_preferred_min: int = Field(100000, ge=0, le=1000000)
    salary_target_low: int = Field(120000, ge=0, le=1000000)
    salary_target_high: int = Field(140000, ge=0, le=1000000)
    salary_default: int = Field(130000, ge=0, le=1000000)
    earliest_hour: int = Field(8, ge=0, le=23)
    latest_hour: int = Field(18, ge=1, le=24)
    hours_confirmed: bool = False
    apply_with_missing_terms: bool = False
    volume_mode: bool = False
    meeting_flexibility: str = ''
    on_call: str = 'Acceptable; highlight requirements'
    travel: str = 'Occasional company travel acceptable; highlight requirements'
    targets: str = TARGETS
    secondary: str = SECONDARY
    exclusions: str = EXCLUSIONS
    review_roles: str = ROLE_GUIDANCE
    employer_exclusions: str = ''
    existing_reviewed: bool = False
    background: str = ''
    salary_statement: str = 'I’m targeting a base salary around $120,000–$140,000, depending on the role’s scope, benefits, and overall compensation. I’m open to discussing the budgeted range.'
    demographic_policy: str = 'Prefer not to disclose'
    cover_letters: bool = True
    auto_submit: bool = False
    auto_create_accounts: bool = False
    facts_confirmed: bool = False

    @field_validator('nonremote_locations')
    @classmethod
    def office_cities(cls,value):
        from .location_policy import CITIES
        if any(city not in CITIES for city in value):raise ValueError('Choose Boston, MA or Washington, DC')
        return list(dict.fromkeys(value))

    @field_validator('email')
    @classmethod
    def email_valid(cls, v):
        if v and ('@' not in v or '\n' in v or len(v)>254): raise ValueError('Enter a valid email address')
        return v.strip()


class ModelRoute(BaseModel):
    api: str = ''
    codex: str = ''
    effort: str = 'low'

    @field_validator('effort')
    @classmethod
    def valid_effort(cls,value):
        if value not in ('none','low','medium'): raise ValueError('Choose none, low or medium reasoning')
        return value


class Preferences(BaseModel):
    paused: bool = True
    daily_volume_uncapped: bool = False
    daily_limit: int = Field(15, ge=1, le=150)
    daily_match_limit: int = Field(60, ge=1, le=1000)
    daily_model_call_limit: int = Field(250, ge=0, le=100000)
    scan_minutes: int = Field(180, ge=30, le=1440)
    mail_minutes: int = Field(5, ge=2, le=60)
    model_api: str = ''
    model_codex: str = ''
    model_routes: dict[str,ModelRoute] = Field(default_factory=dict)
    provider: str = 'api_first'
    api_exhausted: bool = False
    api_input_price: float = Field(0, ge=0)
    api_output_price: float = Field(0, ge=0)
    api_session_budget: float = Field(0, ge=0)
    min_score: int = Field(75, ge=0, le=100)
    browser_steps: int = Field(35, ge=5, le=70)
    telegram_enabled: bool = True
    telegram_digest: bool = True
    telegram_mode: str = 'alerts'
    followup_days: int = Field(10, ge=1, le=60)
    company_daily_limit: int = Field(10, ge=1, le=10)
    hn_enabled: bool = True
    sec_enabled: bool = False
    sec_contact: str = ''

    @field_validator('telegram_mode')
    @classmethod
    def valid_telegram_mode(cls,value):
        if value not in ('daily','alerts'): raise ValueError('Choose daily summary or task alerts')
        return value

    @field_validator('model_routes')
    @classmethod
    def valid_routes(cls,value):
        if set(value)-{'match','application','writing','email','intake','research'}: raise ValueError('Unknown model routing section')
        return value

    @field_validator('provider')
    @classmethod
    def provider_valid(cls,v):
        if v not in ('api_first','api_only','codex_only'): raise ValueError('Unknown provider')
        return v

def readiness(store):
    p=Profile(**store.get('profile',{}))
    settings=Preferences(**store.get('preferences',{}))
    items=[]
    def check(ok,label,section):
        items.append({'ok':bool(ok),'label':label,'section':section})
    check(p.email and p.phone,'Application email and phone','profile')
    check(p.start_date,'Start date / notice period','profile')
    check(p.hours_confirmed and p.earliest_hour<p.latest_hour,'Working-hour preferences','preferences')
    check(p.facts_confirmed and p.existing_reviewed,'Confirmed facts and existing applications','profile')
    if store.get('base_resume_review_pending',False):
        check(False,'Approve the revised base résumé after final cleanup','resume')
    pdf=approved_resume(store,p.email)
    docx=approved_resume(store,p.email,'docx')
    if store.get('resume_pair'):
        from .resume_policy import selected
        try:
            pair_ready = bool(selected(store) and selected(store, {'title':'Software Engineer'}))
        except ValueError: pair_ready = False
        check(pair_ready,'Approved AI and software/data PDFs with application email','resume')
    else:
        check(pdf and docx and pdf['parent_id']==docx['id'] and all((store.root/d['path']).is_file() for d in (pdf,docx)),'Approved PDF and DOCX with application email','resume')
    check(store.get('gmail_email')==p.email and store.secret('gmail_tokens'),'Connected application mailbox','connections')
    api=bool(store.secret('openai_key') and settings.model_api and not settings.api_exhausted)
    codex=bool(store.get('codex_connected') and settings.model_codex)
    check((api if settings.provider=='api_only' else codex if settings.provider=='codex_only' else api or codex),'Connected AI provider and selected model','connections')
    check(p.auto_submit,'Permission to submit matching applications','profile')
    return items
