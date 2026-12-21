"""Conservative checks on explicit required years, using the user's search boundary."""
import html
import re

POLICY = '''Required experience is a real eligibility boundary, not a volume-mode preference. Normally skip jobs requiring MORE THAN THREE years of software engineering, production systems, infrastructure, security, support or other specialized work. Three years is the maximum stretch to consider, not a claim that the candidate has three production years. Distinguish production engineering from freelance analytics using the saved candidate facts. Combine the non-overlapping periods only for requirements explicitly accepting that kind of analytics/SQL/data work (within the saved experience boundary), never to manufacture production, backend, ML, security or tool-specific tenure. Respect genuinely preferred years, a range whose lower bound is <=3, and an explicitly satisfied alternative pathway. Do not waive a mandatory minimum just because the work sounds interesting. No invented years or proficiency.'''
WORDS={'one':1,'two':2,'three':3,'four':4,'five':5,'six':6,'seven':7,'eight':8,'nine':9,'ten':10}
NUMBER=r'(?:\d+(?:\.\d+)?|'+ '|'.join(WORDS)+r')'
YEARS=re.compile(r'(?<![\w.,])('+NUMBER+r')\s*(?:\+|(?:-|–|—|to)\s*'+NUMBER+r'\+?)?\s*[- ]?\s*(?:years?|yrs?)\b',re.I)

def required_years(job):
    raw=re.sub(r'</(?:li|p|div|h[1-6])\s*>|<br\s*/?>','\n',job.get('description',''),flags=re.I)
    text=html.unescape(re.sub(r'<[^>]+>','',raw))
    # Employer ATS wording often repeats the number: "five (5)+ years".
    text=re.sub(r'\b(?:'+ '|'.join(WORDS)+r')\s*\((\d+)\)',r'\1',text,flags=re.I)
    text=re.sub(r'\byears?[’\']',lambda m:m[0][:-1],text,flags=re.I)
    preferred=False;results=[]
    for line in text.splitlines():
        line=' '.join(line.split()).strip(' •-')
        if not line:continue
        if len(line)<100 and not YEARS.search(line):
            if re.search(r'preferred qualifications|nice.to.have|bonus points|what.*stand out|bonus skills',line,re.I):preferred=True
            elif re.search(r'required|minimum|requirements|qualifications|what.*(?:bring|need|looking)|who you are|about you',line,re.I):preferred=False
        separators=list(re.finditer(r'(?<=[.!?])\s+(?=[A-Z])|[;,]|(?i:\bbut\b)',line))
        clauses=list(zip([0]+[part.end() for part in separators],[part.start() for part in separators]+[len(line)]))
        for m in YEARS.finditer(line):
            value=m[1].lower();minimum=float(WORDS[value]) if value in WORDS else float(value)
            if minimum<=3 or minimum>40:continue
            # Split sentences without splitting decimals such as 1.5 years.
            start,end=next((a,b) for a,b in clauses if a<=m.start()<b)
            quote=line[start:end].strip(' ,;')
            prefix=line[start:m.start()]
            explicit_required=bool(re.search(r'\b(?:require|requires|required|must)\b',prefix,re.I)) and not re.search(r'\bnot\s+required\b',prefix,re.I)
            if not explicit_required and (preferred or re.search(r'(?:\bpreferred\b|\bideally\b|nice.to.have|bonus points)[^,;]{0,35}$',prefix,re.I) or re.search(r'\bpreferred\s*[.;]?$|nice.to.have',quote,re.I)):continue
            if not re.search(r'experience|engineering|develop|building|running|operating|working|administer|hands.on',quote,re.I):continue
            # "12 years or more; Masters and 7 years" is not a lower-experience
            # alternative. Do not let "or more" waive the entire requirement.
            if re.search(r'\b(?:or equivalent|equivalent (?:experience|expertise)|or\s+(?!more\b)[^.;]{0,100}\b(?:degree|masters?|ph\.?d))',quote,re.I):continue
            broad_data=bool(re.search(r'\b(?:data|analytics|analysis|sql)\b',quote,re.I)) and not re.search(r'production|software|engineer|backend|full.stack|infrastructure|distributed|dbt|etl|security|machine learning',quote,re.I)
            if broad_data and minimum<=50/12:continue
            results.append({'minimum_years':minimum,'quote':quote[:1500],
                            'reason':f'Requires {minimum:g}+ years beyond your experience boundary: '+quote[:600]})
    return results

def exclusion(job):
    requirements=required_years(job)
    return requirements[0]['reason'] if requirements else None

def skip(store,job,reason,*,policy='experience'):
    from .store import dump,now
    fit={**job['fit'],'decision':'skip','summary':reason,policy+'_policy':{'experience':'required-years-v1','location':'office-areas-v1','role':'applied-ai-v1','salary':'base-pay-v1'}[policy]}
    with store.connect(True) as c:
        changed=c.execute("UPDATE job SET status='skipped',fit=?,updated_at=? WHERE id=? AND submission_state='none' AND archived=0 AND status IN ('review','matched','queued','needs_you','saved','discovered')",(dump(fit),now(),job['id'])).rowcount
        if not changed:return False
        c.execute("UPDATE run SET state='cancelled',updated_at=? WHERE job_id=? AND state='queued'",(now(),job['id']))
        c.execute("UPDATE research_run SET state='cancelled',updated_at=? WHERE job_id=? AND state IN ('queued','waiting')",(now(),job['id']))
        c.execute("UPDATE networking_job SET state='released',reason=?,released_at=?,updated_at=? WHERE job_id=? AND state NOT IN ('released','no_contact')",('Stopped because this job was skipped. '+reason,now(),now(),job['id']))
        c.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE job_id=? AND kind IN ('review','browser','networking') AND state='open'",(now(),now(),job['id']))
    store.event(policy+'_policy_skip',reason,job['id'])
    return True


def policy(store):
    return store.get('experience_policy',POLICY)
