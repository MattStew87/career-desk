"""Bounded, calendar-aware chart aggregates. No model calls or raw record payloads."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import models


# Legacy prices depend on individual context lengths, so price before summing.
COSTS = """
    coalesce(sum(coalesce(d.estimated_cost, estimate(u.model, u.input_tokens, u.output_tokens,
        coalesce(d.cached_tokens, 0)))), 0) cost,
    count(*) FILTER (WHERE d.estimated_cost IS NULL AND NOT priced(u.model)) unpriced_calls
"""


def aggregate(store, sql, params=()):
    with store.connect() as con:
        con.create_function('estimate', 4, models.estimate)
        con.create_function('priced', 1, lambda model: models.prices(model) is not None)
        return con.execute(sql, params).fetchall()


def outcomes(store):
    groups={}
    rows=aggregate(store,f"""WITH costs AS (
        SELECT u.job_id,{COSTS} FROM usage u LEFT JOIN usage_detail d ON d.usage_id=u.id
        WHERE u.job_id IS NOT NULL GROUP BY u.job_id
    )
    SELECT j.source,j.submission_state,j.status,json_extract(j.fit,'$.role_track') track,
        coalesce(c.cost,0) cost,coalesce(c.unpriced_calls,0) unpriced
    FROM job j LEFT JOIN costs c ON c.job_id=j.id
    WHERE j.archived=0 OR j.id NOT IN (SELECT job_id FROM batch_item)""")
    for job in rows:
        family={'ai':'Applied AI and automation','data':'Data engineering and infrastructure'}.get(job['track'],'Earlier or unclassified roles')
        source=job['source'].split(':')[0]
        for kind,key in [('source',source),('family',family)]:
            g=groups.setdefault((kind,key),{'kind':kind,'name':key,'jobs':0,'confirmed':0,'interviews':0,'rejected':0,'cost':0,'unpriced':0})
            g['jobs']+=1;g['confirmed']+=job['submission_state'] in ('confirmed','confirmed_manual');g['interviews']+=job['status'] in ('interview','assessment','offer');g['rejected']+=job['status']=='rejected';g['cost']+=job['cost'];g['unpriced']+=job['unpriced']
    return [{**g,'cost_per_confirmed':g['cost']/g['confirmed'] if g['confirmed'] else None} for g in groups.values()]

TZ=ZoneInfo('America/New_York')
FIELDS=('calls','input_tokens','output_tokens','cached_tokens','reasoning_tokens','cost','unpriced_calls','legacy_calls','failures')


def empty(): return dict.fromkeys(FIELDS,0)


def charts(store, days=30, bucket='day', provider='all', *, stamp=None):
    if not 1<=days<=366 or bucket not in ('day','week') or provider not in ('all','api','codex'):
        raise ValueError('Choose 1–366 days, day or week, and a valid provider')
    current=datetime.fromtimestamp(stamp,TZ) if stamp is not None else datetime.now(TZ)
    start=current.replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=days-1)
    # Compute local boundaries once so 23/25-hour days and partial weeks stay exact.
    timeline={}
    params=[]
    day=start
    while day<=current:
        first=day-timedelta(days=day.weekday()) if bucket=='week' else day
        end=first+timedelta(days=7 if bucket=='week' else 1)
        key=first.date().isoformat()
        timeline[key]=empty()
        params.extend((key,day.timestamp(),end.timestamp()))
        day=end
    ranges=','.join(['(?,?,?)']*len(timeline))
    sql=f"""WITH periods(label,lo,hi) AS (VALUES {ranges})
        SELECT p.label,u.model,u.purpose,u.provider,count(*) calls,
            coalesce(sum(u.input_tokens),0) input_tokens,coalesce(sum(u.output_tokens),0) output_tokens,
            coalesce(sum(d.cached_tokens),0) cached_tokens,coalesce(sum(d.reasoning_tokens),0) reasoning_tokens,
            count(*) FILTER (WHERE d.outcome IS NULL) legacy_calls,
            count(*) FILTER (WHERE d.outcome='failed') failures,{COSTS}
        FROM periods p JOIN usage u ON u.created_at>=p.lo AND u.created_at<p.hi
        LEFT JOIN usage_detail d ON d.usage_id=u.id
        WHERE u.created_at<=?"""
    params.append(current.timestamp() if stamp is None else stamp)
    if provider!='all':
        sql+=' AND u.provider=?'
        params.append(provider)
    sql+=' GROUP BY p.label,u.model,u.purpose,u.provider ORDER BY min(u.created_at),min(u.rowid)'
    groups={'models':{},'sections':{},'providers':{}};total=empty()
    for row in aggregate(store,sql,params):
        section=models.PURPOSE_GROUP.get(row['purpose'],row['purpose'])
        bins=[total,timeline[row['label']]]
        for kind,key in [('models',row['model']),('sections',section),('providers',row['provider'])]:
            bins.append(groups[kind].setdefault(key,empty()))
        for target in bins:
            for field in FIELDS:target[field]+=row[field]
    result={kind:[{'key':key,'label':models.GROUPS.get(key,(key,))[0] if kind=='sections' else models.CATALOG.get(key,{}).get('name',key),**values} for key,values in rows.items()] for kind,rows in groups.items()}
    return {**result,'timeline':[{'key':key,**values} for key,values in timeline.items()],'total':total,
            'start':start.date().isoformat(),'end':current.date().isoformat(),'bucket':bucket,'timezone':'America/New_York','provider':provider}
