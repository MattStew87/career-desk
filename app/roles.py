"""Shared search wording and inexpensive role prioritization."""
import re


TARGETS = (
    'Data Engineer; Data Pipeline Engineer; ETL Engineer; '
    'Backend Engineer; Backend Software Engineer; Software Engineer—Backend; '
    'Software Engineer—Data Platform; Software Engineer—Data Infrastructure; '
    'Data Platform Engineer; Data Infrastructure Engineer; '
    'Developer Tools Engineer; Developer Productivity Engineer; Developer Experience Engineer; '
    'Internal Tools Engineer; Database Engineer; PostgreSQL Engineer; '
    'Platform Engineer; DevOps Engineer; Site Reliability Engineer; Database Reliability Engineer; '
    'AI Engineer; AI Operations Engineer; AI Automation Engineer; AI Workflow Engineer; AI Implementation Engineer; '
    'AI Deployment Engineer; AI Data Engineer; Data Engineer—AI; AI Integration Engineer; Forward Deployed Engineer—AI; '
    'Applied AI Engineer; AI Application Engineer; AI Product Engineer; '
    'AI Agent Engineer; Agentic Systems Engineer; AI Enablement Engineer; '
    'AI Acceleration Engineer; AI Solutions Engineer; AI Technical Consultant; '
    'AI Solutions Architect; AI Systems Architect; AI Systems Design Architect; '
    'AI Automation Architect; Internal Tools Engineer—AI; Business Systems Engineer—AI; '
    'Blockchain Data Engineer; Onchain Data Engineer; Crypto Data Engineer; Blockchain Infrastructure Engineer; '
    'Crypto Backend Engineer; Blockchain Indexing Engineer; Protocol Data Engineer; '
    'Blockchain Parser Developer; Data Ingestion Engineer—Blockchain; Onchain Analytics Engineer'
)
# Retained for saved profiles that add optional titles; all agreed families are primary.
SECONDARY = ''
EXCLUSIONS = (
    'Explicit Senior, Staff, Principal, Lead and engineering management; sales, pitching, '
    'presales or advisory-only roles; training/adoption-only AI enablement; '
    'general Analytics Engineer unless relevant AI or blockchain data infrastructure; '
    'Data Analyst; BI/reporting; frontend-focused; ML research/model training'
)
ROLE_GUIDANCE = (
    'Prefer hands-on software, data and AI implementation: skills, plugins, MCP servers, '
    'reusable workflow automation, data feeds into/out of AI and useful downstream actions. '
    'Highest interest: hands-on AI engineering and adjacent AI automation/agent implementation. '
    'Prioritize roles like ClickHouse AI Operations Engineer and Phantom AI Engineer: build internal AI tools, '
    'agents, MCP/API integrations, reusable workflows and reliable AI infrastructure across teams. '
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


def is_ai_role(job):
    """AI in the role title or concrete AI implementation duties, not employer branding."""
    title = job.get('title') or ''
    if AI_TITLE.search(title) or re.search(r'\b(?:machine learning|ML|MCP)\b', title, re.I):
        return True
    # A generic backend/FDE/internal-tools title can still build AI systems.
    # Require an implementation verb and a specific AI deliverable in one clause.
    from html import unescape
    description = unescape(re.sub(r'<[^>]+>', '\n', job.get('description') or ''))
    return bool(re.search(
        r'\b(?:build|building|develop|developing|deploy|deploying|implement|implementing|integrate|integrating|maintain|maintaining|design|designing)\b'
        r'[^.!?\n]{0,100}\b(?:AI[- ](?:powered|driven|enabled)\s+(?:tools|agents|applications|workflows|solutions)|'
        r'AI\s+(?:agents|applications|workflows|integrations|automation|solutions)|LLM(?:s|[- ](?:powered|based))?|'
        r'MCP\s+(?:servers|integrations)|agentic\s+(?:systems|workflows)|retrieval[- ]augmented generation)\b',
        description, re.I))


def title_candidate(title):
    return bool(re.search(
        r'engineer|developer|software|backend|database|postgres|platform|infrastructure|internal tools|\bsre\b|devops|full[- ]?stack',
        title, re.I,
    ) or (AI_TITLE.search(title) and re.search(r'\b(?:architect|consultant)\b', title, re.I)))


def crypto_related(job):
    # Employer/job evidence only: candidate history must not boost every posting.
    return any(CRYPTO_DOMAIN.search(job.get(field) or '') for field in ('title', 'company', 'description'))


def evaluation_priority(job):
    """Lower sorts first, within a queue stage; no model calls are needed."""
    from .location_policy import priority
    title = job['title']
    if is_ai_role(job):
        return -5 + priority(job)
    if (AI_TITLE.search(title) or (title_candidate(title) and crypto_related(job))
            or re.search(r'back[- ]?end|database|postgres|data (?:engineer|pipeline|ingestion|warehouse|platform|infrastructure)|\b(?:etl|elt)\b|protocol data|developer (?:tools|productivity|experience)|internal tools|forward[- ]deployed|\bplatform engineer\b|\bdevops\b|\bsre\b|site reliability', title, re.I)):
        rank = 0
    elif re.search(r'software|full[- ]?stack|platform|infrastructure', title, re.I):
        rank = 10
    else:
        rank = 20
    return rank + priority(job)
