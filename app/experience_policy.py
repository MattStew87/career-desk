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


TENURE_TOOLS={name:re.compile(pattern,re.I) for name,pattern in {
    'Python':r'\bPython\b','warehouse SQL':r'\bwarehouse\s+SQL\b',
    'Kubernetes':r'\bKubernetes\b','Flink':r'\bFlink\b','Golang':r'\bGolang\b',
    'Rust':r'\bRust\b','Java':r'\bJava\b','JavaScript':r'\bJavaScript\b',
    'TypeScript':r'\bTypeScript\b','Snowflake':r'\bSnowflake\b',
    'BigQuery':r'\bBigQuery\b','Redshift':r'\bRedshift\b'}.items()}
DATED_RANGE=re.compile(r'\b([A-Za-z]{3,9})\s+(20\d{2})\s*[-–—]\s*([A-Za-z]{3,9})\s+(20\d{2})\b')
MONTHS={name:index for index,name in enumerate(('jan','feb','mar','apr','may','jun','jul','aug','sep','oct','nov','dec'),1)}


def source_proves_tenure(text,tool,minimum,professional=False):
    """Accept explicit scoped claims or one dated entry; never add unrelated jobs."""
    question,separator,answer=text.partition('\nAnswer: ')
    if (separator and tool.search(question) and re.search(r'how many.*years',question,re.I)
            and (not professional or re.search(r'professional|production|paid',question,re.I))):
        value=re.fullmatch(r'\s*('+NUMBER+r')\s*(?:years?)?\s*[.]?\s*',answer,re.I)
        if value:
            number=value[1].lower();return (WORDS[number] if number in WORDS else float(number))>=minimum
    for clause in re.split(r'[;\n]|(?<=[.!?])\s+',text):
        if professional and not re.search(r'professional|production|paid',clause,re.I):continue
        if not tool.search(clause) or re.search(r'\b(?:no|not|never|less than|under)\b',clause,re.I):continue
        for match in YEARS.finditer(clause):
            value=match[1].lower();number=WORDS[value] if value in WORDS else float(value)
            if number>=minimum and any(abs(named.start()-match.start())<100 for named in tool.finditer(clause)):
                return True
    dates=list(DATED_RANGE.finditer(text))
    for index,match in enumerate(dates):
        first,last=MONTHS.get(match[1][:3].lower()),MONTHS.get(match[3][:3].lower())
        if not first or not last:continue
        months=(int(match[4])-int(match[2]))*12+last-first
        if months<minimum*12:continue
        start=text.rfind('\n',0,match.start())+1
        end=text.rfind('\n',0,dates[index+1].start()) if index+1<len(dates) else len(text)
        entry=text[start:end]
        if professional and (re.search(r'\bprojects?\b',text[:match.start()],re.I) or not re.search(r'production|engineer|developer',entry,re.I)):continue
        if tool.search(entry) and not re.search(r'\b(?:not used|never used|no experience|only reading|reading only)\b',entry,re.I):return True
    return False



def named_primary_role_sources(quote,minimum,tools,evidence):
    """Bind an explicit user production duration to the same primary employer role."""
    if not tools or any(name!='Python' for name,_ in tools):return []
    year=next(YEARS.finditer(quote),None)
    if not year:return []
    scope=re.split(r'\bor\b|[.;]',quote[year.end():],maxsplit=1,flags=re.I)[0]
    words=set(re.findall(r'[a-z]+',scope.casefold()))
    allowed=set('of with in a an the working using writing developing building shipping professional production python sql api apis processing are welcome welcomed and data integration pipelines pipeline services service backend coding development role experience work required expected programming'.split())
    if not words<=allowed:return []
    for duration in evidence:
        if duration.get('user_confirmed_duration') is not True or not duration['source'].startswith('answer:'):continue
        answer=duration['text'].partition('\nAnswer: ')[2]
        if not re.search(r'\bprofessional\b',answer,re.I) or not re.search(r'\bproduction\b',answer,re.I):continue
        if re.search(r'\bnot\b|non[- ]company|personal',answer,re.I):continue
        amounts=list(YEARS.finditer(answer))
        if len(amounts)!=1:continue
        value=amounts[0][1].lower();amount=WORDS[value] if value in WORDS else float(value)
        if amount<minimum:continue
        for role in evidence:
            if not role['source'].startswith('resume:'):continue
            text=role['text'];dates=list(DATED_RANGE.finditer(text))
            for index,date in enumerate(dates):
                start=text.rfind('\n',0,date.start())+1
                employer=text[start:date.start()].strip()
                if len(employer)<3 or not re.search(r'\bat\s+'+re.escape(employer)+r'(?=[.,\s]|$)',answer,re.I):continue
                end=text.rfind('\n',0,dates[index+1].start()) if index+1<len(dates) else len(text)
                entry=text[start:end]
                if not re.search(r'\b(?:engineer|developer)\b',entry[:350],re.I):continue
                if not re.search(r'\b(?:built|developed|implemented|operated|maintained)\b[^.\n]{0,200}\bPython\b',entry,re.I):continue
                if not re.search(r'pipeline|services?|backend|ingestion|API|automation',entry,re.I):continue
                return [duration['source'],role['source']]
    return []


def core_tenure_sources(gate,evidence):
    if gate.get('kind') not in ('essential','level'):return []
    quote=gate.get('posting_quote','');matches=list(YEARS.finditer(quote))
    if len(matches)!=1 or re.search(r'\bmonths?|weeks?|days?\b',quote,re.I):return []
    value=matches[0][1].lower();minimum=WORDS[value] if value in WORDS else float(value)
    tools=[(name,pattern) for name,pattern in TENURE_TOOLS.items() if pattern.search(quote)]
    return named_primary_role_sources(quote,minimum,tools,evidence)


def unproven_employer_conflict(gate,evidence):
    if gate.get('kind') not in ('essential','level') or gate.get('status')!='conflict':return False
    quote=gate.get('posting_quote','')
    if not re.search(r"this (?:company|employer)|in[- ]house|proprietary",quote,re.I):return False
    words=set(re.findall(r'[a-z]{5,}',quote.casefold()))-set('least those company employer years production performing professional general experience'.split())
    for row in evidence:
        if row['source'] not in gate.get('candidate_sources',[]):continue
        text=row['text'];question,separator,answer=text.partition('\nAnswer: ')
        if separator and re.fullmatch(r'\s*(?:no|none|never)[.!]?\s*',answer,re.I) and words&set(re.findall(r'[a-z]{5,}',question.casefold())):return False
        for clause in re.split(r'[.\n]',text):
            if words&set(re.findall(r'[a-z]{5,}',clause.casefold())) and re.search(r"no experience|never (?:used|worked)|not (?:used|worked)|haven.t (?:used|worked)",clause,re.I):return False
    return True

def tool_tenure_gap(gate,evidence):
    if gate.get('kind') not in ('essential','level') or gate.get('status') not in ('supported','transferable'):return
    quote=gate.get('posting_quote','')
    if re.search(r'\bpreferred\b|desirable|ideally|nice.to.have|bonus',quote,re.I):return
    matches=list(YEARS.finditer(quote))
    if len(matches)!=1:return
    match=matches[0];value=match[1].lower();minimum=WORDS[value] if value in WORDS else float(value)
    tools=[(name,pattern) for name,pattern in TENURE_TOOLS.items() if pattern.search(quote)]
    if not tools or minimum<=0:return
    if re.search(r'\bmonths?|weeks?|days?\b',quote,re.I):return
    scoped=[(name,pattern) for name,pattern in tools if re.search(r'^\s*(?:(?:of|with|in|working|using|developing|building|writing|production|professional|hands.on|a|an|the)\s+){0,6}'+pattern.pattern,quote[match.end():],re.I)]
    if not scoped:return
    tools=scoped
    bound=named_primary_role_sources(quote,minimum,tools,evidence)
    if bound:
        gate['candidate_sources']=list(dict.fromkeys(gate.get('candidate_sources',[])+bound))
        gate['reason']='Supported by the user-confirmed approximate production duration and primary work of the same employer role; no broader specialty tenure is inferred.'
        return
    cited=[row['text'] for row in evidence if row['source'] in gate.get('candidate_sources',[])]
    # An explicit broad alternative remains an alternative, not a tool minimum.
    if re.search(r'\bor\s+(?:(?:equivalent|relevant) experience|(?:(?:a|an|the|similar|comparable|equivalent)\s+){0,3}(?:software|backend|application|programming)\b)',quote,re.I):return
    professional=bool(re.search(r'\bprofessional|production|paid\b',quote,re.I))
    if re.search(r'(?:\bor\s+SQL\b|\bPython\s*,\s*SQL\s+or\b)',quote,re.I) and any(source_proves_tenure(text,re.compile(r'\bSQL\b',re.I),minimum,professional) for text in cited):return
    proved=[any(source_proves_tenure(text,pattern,minimum,professional) for text in cited) for _,pattern in tools]
    alternative=bool(re.search(r'\bor\b',quote,re.I))
    if alternative and re.search(r'\bapprenticeship\b',quote,re.I) and any(source_proves_tenure(text,re.compile(r'\bapprentice(?:ship)?\b',re.I),minimum) for text in cited):return
    if (any(proved) if alternative else all(proved)):return
    return f'The cited evidence does not establish {minimum:g} years with '+', '.join(name for name,_ in tools)+'. General software tenure does not establish this tool-specific duration.'
