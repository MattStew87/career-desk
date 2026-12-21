"""Task routing and dated Standard API price estimates (USD / million tokens)."""
# Standard global API rates. Source: https://developers.openai.com/api/docs/pricing
# Keep this explicit: model aliases do not imply the same price.
CATALOG={}
for model,inp,out,cached,write in [
    ('gpt-6.2-astra',8,40,.4,10),('gpt-6.2-sol',2,10,.1,2.5),
    ('gpt-6-astra',10,50,1,12.5),('gpt-6.1-sol',2,10,.1,2.5),
    ('gpt-6.1-terra',1,5,.05,1.25),('gpt-6-luna',.1,.5,.01,.125),
    ('gpt-6-sol',2,10,.2,2.5),('gpt-5.6-sol',4,20,.4,5),
    ('gpt-5.6-terra',2,12,.2,2.5),('gpt-5.6-luna',.2,1.2,.02,.25),
    ('gpt-5.5',5,30,.5,None),('gpt-5.5-pro',30,180,None,None),
    ('gpt-5.4',2.5,15,.25,None),('gpt-5.4-pro',30,180,None,None),
    ('gpt-5.4-mini',.75,4.5,.075,None),('gpt-5.4-nano',.2,1.25,.02,None),
    ('gpt-5.3-codex',1.75,14,.175,None),('gpt-5.2',1.75,14,.175,None),
    ('gpt-5.2-pro',21,168,None,None),('gpt-5.1',1.25,10,.125,None),
    ('gpt-5',1.25,10,.125,None),('gpt-5-mini',.25,2,.025,None),
    ('gpt-5-nano',.05,.4,.005,None),('gpt-5-pro',15,120,None,None),
    ('gpt-4.1',2,8,.5,None),('gpt-4.1-mini',.4,1.6,.1,None),
    ('gpt-4o',2.5,10,1.25,None),('gpt-4o-mini',.15,.6,.075,None),
    ('o3',2,8,.5,None),('o3-pro',20,80,None,None),
]:
    long_context=model.startswith(('gpt-6','gpt-5.6')) or model in ('gpt-5.5','gpt-5.5-pro','gpt-5.4','gpt-5.4-pro')
    CATALOG[model]={'name':'GPT-'+model[4:].replace('-', ' ').title() if model.startswith('gpt-') else model,
                    'input':inp,'output':out,'cached_input':cached,'cache_write':write,
                    'long_context_threshold':272000 if long_context else None}
PRICE_DATE='2026-11-22'
GROUPS={'match':('Scoring','Role relevance and employment requirements'),'application':('Applications','Form decisions and factual answers'),'writing':('Writing','Cover letters and reply drafts'),'email':('Inbox','Classifying and linking new email'),'intake':('Imported jobs','Turning your description into a job record')}
PURPOSE_GROUP={'match':'match','match_check':'match','application':'application','answer_check':'application','cover_letter':'writing','reply':'writing','draft':'writing','email':'email','job_intake':'intake'}
GROUPS['research']=('Research','Finding people and grounded conversation drafts')
PURPOSE_GROUP['research']='research'
PURPOSE_GROUP['networking_draft']='research'
PURPOSE_GROUP['networking_score']='research'
CHECKS={'answer_check','match_check'}
PURPOSE_GROUP['clarification']='application'
PURPOSE_GROUP['answer_cleanup']='application'
PURPOSE_GROUP['captcha']='application'
LIMITS={'match':2200,'match_check':2200,'application':1600,'answer_check':2200,'email':900,'job_intake':2400,'cover_letter':2200,'reply':1800}
LIMITS['clarification']=1200
LIMITS['answer_cleanup']=2200


def recommended_routes():
    return {key:{'api':'gpt-6-luna','codex':'gpt-6.1-sol','effort':'low'} for key in GROUPS}


def route(p,purpose,provider,*,escalate=False):
    chosen=p.model_routes.get(PURPOSE_GROUP.get(purpose,purpose))
    fallback=p.model_api if provider=='api' else p.model_codex
    if chosen and not escalate and purpose not in CHECKS:
        return getattr(chosen,provider) or fallback,chosen.effort,LIMITS.get(purpose,2200)
    return fallback,'low',max(2400,LIMITS.get(purpose,2200))


def prices(model):
    if model in CATALOG:
        return CATALOG[model]
    for name,rates in CATALOG.items():
        if model.startswith(name+'-20'): return rates
    return None


def estimate(model,inputs,outputs,cached=0,writes=0):
    rates=prices(model)
    if not rates: return None
    cached=min(max(cached,0),inputs);writes=min(max(writes,0),inputs-cached)
    long=bool(rates.get('long_context_threshold') and inputs>rates['long_context_threshold'])
    multiplier=2 if long else 1
    return ((inputs-cached-writes)*rates['input']*multiplier+cached*(rates['cached_input'] if rates['cached_input'] is not None else rates['input'])*multiplier+writes*(rates['cache_write'] if rates['cache_write'] is not None else rates['input'])*multiplier+outputs*rates['output']*(1.5 if long else 1))/1_000_000


def usage_summary(store):
    rows=store.rows('SELECT u.*,d.cached_tokens,d.reasoning_tokens,d.estimated_cost,d.outcome FROM usage u LEFT JOIN usage_detail d ON d.usage_id=u.id ORDER BY u.created_at')
    groups={}
    for row in rows:
        key=(row['provider'],row['model'],row['purpose'])
        if key not in groups: groups[key]={**dict(zip(('provider','model','purpose'),key)),'calls':0,'input_tokens':0,'output_tokens':0,'cached_tokens':0,'reasoning_tokens':0,'failures':0,'cost':0,'unpriced_calls':0,'legacy_calls':0}
        group=groups[key]
        for field in ('input_tokens','output_tokens','cached_tokens','reasoning_tokens'): group[field]+=row.get(field) or 0
        group['calls']+=1;group['failures']+=row.get('outcome')=='failed'
        if row['outcome'] is None: group['legacy_calls']+=1
        cost=row['estimated_cost'] if row['estimated_cost'] is not None else estimate(row['model'],row['input_tokens'],row['output_tokens'],row.get('cached_tokens') or 0)
        if cost is None: group['unpriced_calls']+=1
        else: group['cost']+=cost
    return list(groups.values())
