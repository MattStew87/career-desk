"""Evidence-based ranking for professional introductions, independent of job grading."""
import re
from dataclasses import dataclass

from ..company_policy import company_key, excluded
from ..roles import ML_TITLE, MODEL_DUTY

APPLIED = re.compile(
    r'\b(?:applied AI|AI (?:engineer|product|integrat|automation|app|agent|tool|workflow|implementation)\w*|'
    r'agentic|LLMs?|RAG|MCP servers?|retrieval.augmented|workflow automation|automating workflows|'
    r'(?:integrations?|internal tools|business systems|forward deployed) engineer\w*|AI-powered)\b', re.I)
DATA = re.compile(
    r'\b(?:data (?:engineer\w*|infrastructure|platforms?|pipelines?|integration|ingestion|warehouse\w*|lake\w*)|'
    r'ETL|ELT|stream processing|event streaming|batch processing|data orchestration)\b', re.I)
LEAD = re.compile(r'\b(?:engineering manager|manager[, ]+.+engineer|tech(?:nical)? lead|lead .*engineer)\b', re.I)
FOUNDER = re.compile(r'\b(?:co[- ]?founder|founder|CTO|chief technology officer|VP of engineering|head of engineering)\b', re.I)
PROFESSION = re.compile(r'\b(?:engineer\w*|developer|architect|technical lead|integrations? specialist|automation specialist)\b', re.I)
IRRELEVANT = re.compile(r'\b(?:recruit\w*|talent acquisition|sales|presales|QA|industrial|research scientist|student|intern|marketing)\b', re.I)
WORK = re.compile(r'\b(?:built|created|developed|designed|automated|implemented|scaled|led|launched|migrated|shipped|deployed|maintain\w*|authored|architected|integrated|building|developing|delivered|leading|founded)\b', re.I)
YEARS = re.compile(r'\b(\d{1,2})\+? years? (?:of )?(?:professional |industry |engineering |software )*(?:experience|in (?:software|engineering|technology))\b', re.I)
SCHOOL = r'(?:alumn\w*|attended|graduated (?:at|from)|graduate of|studied (?:\w+ ){0,4}at|education|bachelor\w*|master\w*|class of \d{4})'
MEMBER = r'(?:member|brother|president|officer|alumn\w*|treasurer|secretary|joined|chapter chair)'
METHOD_POINTS = {'email':10,'direct':8,'connect':6,'premium':1,'':0}


def phrases(values):
    return '|'.join(re.escape(x.strip()) for x in values if x and x.strip())


def mentions(text, value):
    return bool(value and re.search(r'(?<!\w)'+re.escape(value)+r'(?!\w)', text, re.I))


def associated(text, marker, target):
    """Require an explicit relationship in the same short statement."""
    if not target:
        return False
    def pair(a,b):
        return rf'\b(?:{a})\b[^.!?\n]{{0,56}}\b(?:{b})\b'
    return bool(re.search(pair(marker,target)+'|'+pair(target,marker),text,re.I))


@dataclass(frozen=True)
class Targets:
    school: str
    prefs: dict
    profile: dict
    companies: tuple

    def links(self, text):
        school = phrases([self.school,*self.prefs.get('school_aliases',[])])
        fraternity = phrases([self.prefs.get('fraternity','')])
        # LinkedIn separates headings, institution names and degrees onto adjacent lines.
        text = re.sub(r'(?i)\bEducation\s*\n\s*','Education ',text)
        text = re.sub(r'\n(?=(?:Bachelor|Master|Activities and societies|Class of)\b)',' ',text,flags=re.I)
        alum = associated(text,SCHOOL,school)
        member = associated(text,MEMBER,fraternity)
        same = alum and member and bool(re.search(
            rf'\b(?:{fraternity})\b (?:chapter )?(?:at|of|@) (?:{school})\b|'
            rf'\b(?:{school})(?:.s)? (?:chapter of )?(?:{fraternity})\b',text,re.I))
        badges = []
        if alum:
            badges.append(self.school)
        if member:
            badges.append(self.prefs['fraternity']+(' · same chapter' if same else ''))
        points = 25 if same else (19 if alum else 0) + (3 if member else 0)
        if re.search(r'\b[1-9]\d* mutual connections?\b',text,re.I):
            badges.append('Mutual connections')
            points += 4
        return badges,points

    def grade(self, person, text, method='', *, verified=False):
        role = person['role']
        company = person['company']
        key = company_key(company)
        if (not key or excluded(self.profile,person) or IRRELEVANT.search(role)
                or ML_TITLE.search(role) or MODEL_DUTY.search(text[:1000])):
            return None
        priority = key in self.companies
        founder = FOUNDER.search(role)
        if not (PROFESSION.search(role) or LEAD.search(role) or founder):
            return None
        context = role+' '+text
        ai, data = APPLIED.search(context), DATA.search(context)
        if not ai and not data and not priority:
            return None
        if founder and (ai or data):
            category,alignment = 'Technical founders & leaders',22
        elif LEAD.search(role) and (ai or data):
            category,alignment = 'Engineering leads',24
        elif ai:
            category,alignment = 'Applied AI',30
        elif data:
            category,alignment = 'Data engineering',27
        elif PROFESSION.search(role) and priority:
            category,alignment = 'Software engineering',18
        else:
            return None

        badges,shared = self.links(text)
        specific = bool(WORK.search(text))
        if specific and (ai or data):
            shared += 5
        years = YEARS.search(text)
        baseline = self.prefs.get('years_experience')
        insight = 10 if specific else 5
        if years and type(baseline) is int:
            gap = int(years[1])-baseline
            if 3 <= gap <= 10:
                insight = 15
        elif years and 4 <= int(years[1]) <= 12:
            insight = 13
        local = any(mentions(text,r) for r in self.prefs.get('regions',[]))
        points = {'professional':alignment,'shared':min(25,shared),
                  'company':15 if priority else 10 if specific else 7,
                  'insight':insight,'access':METHOD_POINTS[method],'location':5 if local else 0}
        score = sum(points.values())
        if verified and (not method or score < (75 if method=='premium' else 55)):
            return None
        return {'category':category,'affiliations':badges,'score':score,'points':points,
                'audience':'opportunity' if priority else 'relationship','method':method}
