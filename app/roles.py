"""Shared search wording and inexpensive role prioritization."""
import re


_CATALOG = (
    'Data Engineer; Data Pipeline Engineer; ETL Engineer; '
    'Backend Engineer; Backend Software Engineer; Software Engineer—Backend; '
    'Software Engineer—Data Platform; Software Engineer—Data Infrastructure; '
    'Data Platform Engineer; Data Infrastructure Engineer; '
    'Developer Tools Engineer; Developer Productivity Engineer; Developer Experience Engineer; '
    'Internal Tools Engineer; Database Engineer; PostgreSQL Engineer; '
    'Platform Engineer; DevOps Engineer; Site Reliability Engineer; Database Reliability Engineer; '
    'Applied AI Engineer; AI Engineer; AI Product Engineer; AI Application Engineer; LLM Application Engineer; '
    'AI Agent Engineer; AI Integration Engineer; AI Operations Engineer; AI Automation Engineer; AI Workflow Engineer; AI Implementation Engineer; '
    'AI Deployment Engineer; AI Data Engineer; Data Engineer—AI; Forward Deployed Engineer—AI; '
    'Agentic Systems Engineer; AI Enablement Engineer; '
    'AI Acceleration Engineer; AI Solutions Engineer; AI Technical Consultant; '
    'AI Solutions Architect; AI Systems Architect; AI Systems Design Architect; '
    'AI Automation Architect; Internal Tools Engineer—AI; Business Systems Engineer—AI; '
    'Blockchain Data Engineer; Onchain Data Engineer; Crypto Data Engineer; Blockchain Infrastructure Engineer; '
    'Crypto Backend Engineer; Blockchain Indexing Engineer; Protocol Data Engineer; '
    'Blockchain Parser Developer; Data Ingestion Engineer—Blockchain; Onchain Analytics Engineer'
)
PRIORITIES = (
    'Priority 1 is applied AI product engineering. Favor shipping features that connect existing models to '
    'company data, search, APIs and tools, with testing and reliability in production. '
    'Skip machine learning roles, including ML platforms, training, fine-tuning, model research and inference optimization, '
    'even under AI or generic software titles. Using a hosted model, evaluating application outputs or working '
    'alongside ML teams is fine. Judge the duties assigned to the applicant. '
    'Priority 2 is data engineering and adjacent data infrastructure, platforms, ingestion, pipelines, ETL and storage. '
    'Priority 3 is general software engineering, including backend and full stack. '
    'Give the first two families substantially more weight than general software when grading role fit. '
    'Other specialties are lower priority unless their actual responsibilities put them in a higher family. '
    'Preserve qualification, eligibility and seniority requirements.'
)
EXCLUSIONS = (
    'Explicit Senior, Staff, Principal, Lead and engineering management; sales, pitching, '
    'presales or advisory-only roles; training/adoption-only AI enablement; '
    'general Analytics Engineer unless relevant AI or blockchain data infrastructure; '
    'Data Analyst; BI/reporting; frontend-focused; machine learning engineering, MLOps, model development, training and optimization'
)
ROLE_GUIDANCE = PRIORITIES + ' ' + (
    'Prefer hands-on software, data and AI implementation: skills, plugins, MCP servers, '
    'reusable workflow automation, data feeds into/out of AI and useful downstream actions. '
    'Highest interest: hands-on AI engineering and adjacent AI automation/agent implementation. '
    'Prioritize roles like ClickHouse AI Operations Engineer and Phantom AI Engineer: build internal AI tools, '
    'agents, MCP/API integrations, knowledge search and reliable AI applications across teams. '
    'AI Engineer is an explicit target title; judge the actual work, not the company branding. '
    'Search broadly by responsibilities, not exact titles. '
    'Software and data engineering remain eligible, including general roles across industries: ingestion, ETL/ELT, '
    'pipelines, orchestration, warehousing and data quality, plus AI and crypto data workflows. '
    'Customer collaboration is fine when building; '
    'Solutions, Consultant, Enablement and Architect titles must involve implementation, not sales or pitching. '
    'Architect alone is not a seniority exclusion; actual scope must fit. Include associate, Engineer I/II '
    'and suitable mid-level roles; consider Platform Engineer, DevOps, SRE and Database Reliability Engineer. '
    'These are work preferences, not claims of experience.'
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
    return not ml_exclusion(job) and _ai_implementation(job)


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


def title_candidate(title):
    if ML_TITLE.search(title):return False
    return bool(re.search(
        r'engineer|developer|software|backend|database|postgres|platform|infrastructure|internal tools|\bsre\b|devops|full[- ]?stack',
        title, re.I,
    ) or (AI_TITLE.search(title) and re.search(r'\b(?:architect|consultant)\b', title, re.I)))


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
    if _ai_implementation(job):return 'ai'
    if DATA_TITLE.search(title) or DATA_WORK.search(job.get('description') or ''):return 'data'
    if SOFTWARE_TITLE.search(title):return 'software'
    return 'other'


def evaluation_priority(job):
    """Rank families first and prefer remote arrangements within each family."""
    from .location_policy import priority
    return {'ai':0,'data':100,'software':200,'other':300}[family(job)]+priority(job)


def split_titles(titles):
    groups={key:[] for key in ('ai','data','software','other')}
    for title in dict.fromkeys(titles):
        if title:groups[family({'title':title})].append(title)
    return groups


TITLES=split_titles(_CATALOG.split('; ')+['Software Engineer','Full Stack Engineer'])
TARGETS='; '.join(TITLES['ai']+TITLES['data'])
SECONDARY='; '.join(TITLES['software']+TITLES['other'])


def search_focus(slot):
    """Rotate independently through each family without increasing search volume."""
    cycle=('ai','data','ai','data','ai','software','data','ai','data','ai')
    turns,offset=divmod(slot,len(cycle))
    key=cycle[offset]
    index=turns*cycle.count(key)+cycle[:offset].count(key)
    return TITLES[key][index%len(TITLES[key])]
