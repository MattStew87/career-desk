"""Shared search wording and inexpensive role prioritization."""
import re


VERSION = 2
TITLES = {
    'ai': [
        'Applied AI Engineer','AI Engineer','Workflow Automation Engineer','AI Application Engineer',
        'AI Product Engineer','LLM Engineer','AI Agent Engineer','Agentic Systems Engineer',
        'AI Automation Engineer','AI Workflow Engineer','AI Integration Engineer',
        'Business Systems Engineer','Integrations Engineer','GTM Engineer','Support Engineer (AI & Automations)',
        'Internal Tools Engineer','AI Operations Engineer','AI Enablement Engineer','AI Acceleration Engineer',
        'AI Platform Engineer','Agent Infrastructure Engineer','AI Productivity Engineer',
        'Developer Productivity Engineer','Developer Tools Engineer','Developer Experience Engineer',
        'Forward Deployed Engineer','AI Implementation Engineer','AI Deployment Engineer',
        'AI Solutions Engineer','AI Technical Consultant','AI Solutions Architect','AI Automation Architect',
    ],
    'data': [
        'Data Engineer','Data Infrastructure Engineer','Data Platform Engineer','Data Pipeline Engineer',
        'ETL Engineer','Data Integration Engineer','Streaming Data Engineer',
        'Software Engineer, Data Platform','Software Engineer, Data Infrastructure',
        'Analytics Engineer','Data Analytics Engineer','FinOps Data Engineer','AI Data Engineer',
    ],
}
TARGETS = '; '.join(TITLES['ai'])
SECONDARY = '; '.join(TITLES['data'])
PRIORITIES = (
    'Priority 1 is applied AI and workflow automation. Prefer internal business processes, enterprise API '
    'integrations and tools with or without AI. Customer implementations and software using existing models '
    'also qualify. Priority 2 is production data pipelines and shared data infrastructure, equally. '
    'Judge primary deliverables. Generic software, platform, consulting and developer tools require evidence '
    'of one of these two responsibilities. Skip work outside them, regardless of title or employer.'
)
EXCLUSIONS = (
    'Senior, staff, principal, lead or management. Model training, predictive modeling, ML research, GPU '
    'infrastructure, QA automation, industrial controls, routine support, administration, sales, presales, '
    'advisory work or training. Reporting, dashboards, standalone databases and database product development.'
)
ROLE_GUIDANCE = (
    'Favor identifying bottlenecks, automating internal tasks, integrating tools, trusted agent data feeds, '
    'retrieval, context and memory, orchestration, function calling, model routing, structured outputs, '
    'permissions, approvals, MCP, skills, evaluation, tracing, production reliability, caching and cost. '
    'Building ticket resolution workflows qualifies. Answering tickets or just using coding assistants does not. '
    'Include ingestion, batch and streaming ETL, shared datasets, warehouses, lakes, orchestration, retries, '
    'backfills, validation, reconciliation, distributed processing and storage optimization. Analytics and '
    'FinOps qualify when building production pipelines. Prefer eligible new graduates, entry, junior and '
    'associate roles after checking requirements. Consider Engineer II and mid-level for strong fits only.'
)

AI_TITLE = re.compile(r'\b(?:ai|artificial intelligence|agentic|llm|generative ai)\b', re.I)
CRYPTO_DOMAIN = re.compile(r'\b(?:crypto(?:currency|currencies)?|blockchain|on[- ]?chain|web3|defi|solana|ethereum|bitcoin)\b', re.I)


ML_TITLE = re.compile(
    r'\b(?:machine[-\s]+learning|ml|mle|ml[- ]?ops|deep learning|reinforcement learning|'
    r'pre[- ]?training|post[- ]?training|fine[- ]?tuning|model (?:training|optimization|development|research)|'
    r'(?:ai|llm|gpu) inference|inference (?:engineer|systems|optimization)|'
    r'(?:ai|llm) research (?:engineer|scientist))\b', re.I)
MODEL_DUTY = re.compile(
    r'\b(?:train(?:ing)?|pre[- ]?train(?:ing)?|fine[- ]?tun(?:e|ing)|post[- ]?train(?:ing)?|'
    r'(?:build|develop|design)(?:ing)?(?: and train)?)\s+(?:(?:our|new|custom|large|production|predictive|'
    r'generative|ranking|recommendation|foundation|state-of-the-art|language|neural|deep|learning|'
    r'machine|ml|ai|transformer|multimodal|vision|audio|speech|the|a|your own)\s+){0,6}'
    r'(?:llms?|neural networks?|models?)\b(?![- ](?:based|powered|integrations?|apis?|tools?|applications?|workflows?))', re.I)


def ml_exclusion(job):
    """Reject ML positions and explicit model-building duties, not incidental references."""
    from html import unescape
    if ML_TITLE.search(job.get('title') or ''):
        return 'Machine learning roles are excluded from the applied AI search.'
    text=unescape(re.sub(r'<[^>]+>', '\n', job.get('description') or ''))
    for line in re.split(r'[.!?\n]', text):
        match=MODEL_DUTY.search(line)
        if not match:continue
        before=line[:match.start()].strip(' •-*').lower()
        if re.search(r'\b(?:not|never|without|no|optional|preferred|nice to have|collaborate with|partner with)\b',before):continue
        if before and not re.search(r"\b(?:you|you’ll|you'll|responsibilities|responsible for|expected to|own|will|must)\b",before):continue
        if re.match(r'(build|develop|design)\w* (?:a |the )?models?$',match.group(),re.I):continue
        return 'This position requires building or training models.'
    return None


def is_ai_role(job):
    """AI in the role title or concrete AI implementation duties, not employer branding."""
    if ml_exclusion(job):return False
    fit=job.get('fit')
    if isinstance(fit,dict) and fit.get('role_track') in ('ai','data'):
        return fit['role_track']=='ai'
    return _ai_implementation(job)


def _ai_implementation(job):
    title = job.get('title') or ''
    if AI_TITLE.search(title) or re.search(r'\b(?:MCP|RAG)\b', title, re.I):
        return True
    # A generic backend/FDE/internal-tools title can still build AI systems.
    # Require an implementation verb and a specific AI deliverable in one clause.
    from html import unescape
    description = unescape(re.sub(r'<[^>]+>', '\n', job.get('description') or ''))
    return bool(re.search(
        r'\b(?:build|building|develop|developing|deploy|deploying|implement|implementing|integrate|integrating|maintain|maintaining|design|designing)\b'
        r'[^.!?\n]{0,100}\b(?:AI[- ](?:powered|driven|enabled)\s+(?:tools|agents|applications|workflows|solutions)|'
        r'AI\s+(?:agents|applications|workflows|integrations|automation|solutions)|LLM(?:s|[- ](?:powered|based))?|'
        r'MCP\s+(?:servers|integrations)|agentic\s+(?:systems|workflows)|RAG (?:systems|pipelines|applications)|retrieval[- ]augmented generation)\b',
        description, re.I))


_ADJACENT = re.compile(
    r'\b(?:data (?:systems|services|operations|integration|automation|infrastructure)|technical operations|enterprise applications|'
    r'business (?:systems|process)|integrations?|automation|workflows?)\b', re.I)


def title_candidate(title, *, adjacent=True):
    if ML_TITLE.search(title):return False
    return bool(re.search(
        r'engineer|developer|software|backend|database|postgres|platform|infrastructure|internal tools|\bsre\b|devops|full[- ]?stack',
        title, re.I,
    ) or (re.search(r'\b(?:AI|data|automation|integration)\b',title,re.I) and re.search(r'\b(?:architect|consultant)\b', title, re.I))
        or (adjacent and _ADJACENT.search(title) and re.search(
            r'\b(?:analyst|associate|specialist|consultant|architect|programmer|new grad(?:uate)?)\b',title,re.I)))


def crypto_related(job):
    # Employer/job evidence only: candidate history must not boost every posting.
    return any(CRYPTO_DOMAIN.search(job.get(field) or '') for field in ('title', 'company', 'description'))


DATA_TITLE = re.compile(
    r'\b(?:data[- ](?:engineer\w*|pipeline\w*|ingestion|platform\w*|infrastructure|infra|warehous\w*|'
    r'integration\w*|storage|systems?|processing|streaming|quality|lake\w*)|big data|databases?|'
    r'postgres(?:ql)?|etl|elt|blockchain (?:indexing|parser)|onchain analytics)\b',re.I)
DATA_WORK = re.compile(
    r'\b(?:build|design|develop|maintain|own|operat|implement|scal)\w*\b[^.!?\n]{0,85}'
    r'\b(?:data (?:pipelines?|infrastructure|platforms?|warehouses?|ingestion|lakes?)|'
    r'(?:etl|elt|streaming|ingestion) pipelines?)\b',re.I)
SOFTWARE_TITLE = re.compile(r'\b(?:software|back[- ]?end|full[- ]?stack|developer (?:tools|productivity|experience)|internal tools|forward[- ]deployed)\b',re.I)


def family(job):
    title=job.get('title') or ''
    if ml_exclusion(job):return 'other'
    fit=job.get('fit')
    if isinstance(fit,dict) and fit.get('role_track') in ('ai','data'):return fit['role_track']
    if title.strip() in TITLES['data']:return 'data'
    if _ai_implementation(job) or WORKFLOW.search(job.get('description') or ''):return 'ai'
    if DATA_TITLE.search(title) or DATA_WORK.search(job.get('description') or ''):return 'data'
    if SOFTWARE_TITLE.search(title):return 'software'
    return 'other'


def evaluation_priority(job):
    """Rank families first and prefer remote arrangements within each family."""
    from .location_policy import priority
    return {'ai':0,'data':100,'software':200,'other':300}[family(job)]+priority(job)



def search_focus(slot):
    # Rotate each catalog independently. A batch can choose any mix of the two.
    track = 'ai' if slot%2==0 else 'data'
    return TITLES[track][(slot//2)%len(TITLES[track])]


WORKFLOW = re.compile(
    r'\b(?:automat\w{1,6} (?:\w+ ){0,4}(?:operations|tasks|processes|workflows|tickets|resolution|work)|'
    r'(?:workflow|business process|support|ticket|sales|internal) automation|'
    r'(?:build|develop|implement|own|integrate)\w* [^.!?\n]{0,70}(?:internal tools|enterprise integrations|'
    r'agent workflows|MCP servers|knowledge retrieval|business systems|AI applications))\b',re.I)


_BUILD = re.compile(
    r'\b(?:build|writ|implement|create|connect|integrat|automat|wire|wirin|develop|own|design|'
    r'maintain|fix|repair|instrument|operat|improv|orchestrat|publish|deploy|monitor|ship|'
    r'deliver|engineer(?!s\b|ing\b)|validat|reconcil|replay|sync|replac|programm|configur|'
    r'add\b|extend|advance|produc|collect|transform)\w*\b', re.I)
_WORK_PRODUCT = re.compile(
    r'\b(?:ingest(?:ion)?|importers?|batch (?:jobs?|runners?|processing)|backfills?|'
    r'schema (?:validation|evolution|changes?|versioning)|change data capture|partitions?|'
    r'data (?:contracts?|feeds?|flows?|quality|movement|reliability|files?)|'
    r'warehouse (?:staging|tables?|change feeds?)|event streams?|stream(?:ing)? (?:jobs?|consumers?|processing)|'
    r'connectors?|webhooks?|APIs? (?:adapters?|integrations?)|workflows?|dispatchers?|'
    r'(?:pull|push|transfer|transform|exchange|import|export)\w* (?:\w+ ){0,3}(?:data|records|files)|'
    r'(?:adapters?|workers?|state machines?) (?:that|to|for) (?:\w+ ){0,9}'
    r'(?:service[s]?|data|records|approvals?|authori[sz]ation|access|identity|requests?|systems?)|'
    r'(?:approval|onboarding|expense|finance|HR|billing|business) (?:requests?|systems?|tools?)|'
    r'(?:approval|handoff|routing) logic|(?:account|access|user) provisioning|'
    r'(?:sync|reconcil)\w* (?:orders?|invoices?|records?|accounts?)|'
    r'(?:language models?|hosted models?|model (?:APIs?|gateway|routing|integrations?)|'
    r'tool calls?|retrieval|embeddings?|search assistants?|agent (?:memory|tools?|evaluation|orchestration)))\b', re.I)
_RELATED_TITLE = re.compile(
    r'\b(?:data (?:reliability|systems|services|operations)|workflow automation|enterprise applications?|'
    r'workflow platform|batch processing|data migration|business (?:process|systems?))\b', re.I)
_IMPLEMENTATION = re.compile(
    r'\b(?:automation|automate|python|scripting|APIs?|SQL|deploy\w*|webhooks?|programming|'
    r'production|code|orchestrat\w*|integration[s]?|pipelines?|retries)\b', re.I)


def builds_systems(job):
    """Admit plausible implementation duties. Deciding the primary work belongs to grading."""
    text = job.get('description') or ''
    if re.search(r'\b(?:assembly line|PLC|industrial automation)\b', text, re.I):
        return False
    related = _RELATED_TITLE.search(job.get('title') or '')
    for sentence in re.split(r'[.!?\n]', text):
        action = _BUILD.search(sentence)
        if not action:
            continue
        subject = sentence[:action.start()]
        if re.search(r"\b(?:not|never|don['’]t|will not|teams?|engineers|developers)\s*$", subject, re.I):
            continue
        if _WORK_PRODUCT.search(sentence, action.start(), action.end()+175):
            return True
        if related and _IMPLEMENTATION.search(sentence) and not re.search(r'\b(?:preferred|optional)\b',sentence,re.I):
            return True
    return False


def plausible(job, *, adjacent=True):
    """Cheap screen for costly grading. Ambiguous titles still need duty evidence."""
    title=job.get('title','')
    text=job.get('description') or ''
    if ml_exclusion(job) or re.search(r'\b(?:industrial controls|QA automation|test automation|database administrator|GPU infrastructure)\b',title,re.I):
        return False
    return bool(AI_TITLE.search(title) or any(t.lower() in title.lower() for t in TITLES['ai']+TITLES['data'])
                or re.search(r'\b(?:data (?:platform|warehous\w*|infrastructure|pipelines?|processing|streaming)|ETL|analytics engineering)\b',title,re.I)
                or WORKFLOW.search(text) or DATA_WORK.search(text) or _ai_implementation(job)
                or re.search(r'\b(?:data (?:pipelines?|platform|warehouse|infrastructure)|retrieval.augmented|RAG|LLMs?|MCP|agentic|dbt|Airflow|data lake|Kafka|AI agents?)\b',text,re.I)
                or (adjacent and builds_systems(job)))
