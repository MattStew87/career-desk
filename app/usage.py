"""Bounded, calendar-aware chart aggregates. No model calls or raw record payloads."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import models


def outcomes(store):
    groups={};costs={}
    for u in store.rows('SELECT u.*,d.estimated_cost,d.cached_tokens FROM usage u LEFT JOIN usage_detail d ON d.usage_id=u.id WHERE u.job_id IS NOT NULL'):
        estimate=u['estimated_cost'] if u['estimated_cost'] is not None else models.estimate(u['model'],u['input_tokens'],u['output_tokens'],u.get('cached_tokens') or 0)
        c=costs.setdefault(u['job_id'],{'cost':0,'unpriced':0})
        if estimate is None:c['unpriced']+=1
        else:c['cost']+=estimate
    for job in store.rows("""SELECT id,source,submission_state,status,json_extract(fit,'$.role_track') track
        FROM job WHERE archived=0 OR id NOT IN (SELECT job_id FROM batch_item)"""):
        family={'ai':'Applied AI and automation','data':'Data engineering and infrastructure'}.get(job['track'],'Earlier or unclassified roles')
        source=job['source'].split(':')[0]
        cost=costs.get(job['id'],{}).get('cost',0);unpriced=costs.get(job['id'],{}).get('unpriced',0)
        for kind,key in [('source',source),('family',family)]:
            g=groups.setdefault((kind,key),{'kind':kind,'name':key,'jobs':0,'confirmed':0,'interviews':0,'rejected':0,'cost':0,'unpriced':0})
            g['jobs']+=1;g['confirmed']+=job['submission_state'] in ('confirmed','confirmed_manual');g['interviews']+=job['status'] in ('interview','assessment','offer');g['rejected']+=job['status']=='rejected';g['cost']+=cost;g['unpriced']+=unpriced
    return [{**g,'cost_per_confirmed':g['cost']/g['confirmed'] if g['confirmed'] else None} for g in groups.values()]

TZ=ZoneInfo('America/New_York')
FIELDS=('calls','input_tokens','output_tokens','cached_tokens','reasoning_tokens','cost','unpriced_calls','legacy_calls','failures')


def empty(): return dict.fromkeys(FIELDS,0)


def charts(store, days=30, bucket='day', provider='all', *, stamp=None):
    if not 1<=days<=366 or bucket not in ('day','week') or provider not in ('all','api','codex'):
        raise ValueError('Choose 1–366 days, day or week, and a valid provider')
    current=datetime.fromtimestamp(stamp,TZ) if stamp is not None else datetime.now(TZ)
    start=current.replace(hour=0,minute=0,second=0,microsecond=0)-timedelta(days=days-1)
    def label(day):
        return (day-timedelta(days=day.weekday()) if bucket=='week' else day).date().isoformat()
    timeline={}
    for n in range(days): timeline.setdefault(label(start+timedelta(days=n)),empty())
    groups={'models':{},'sections':{},'providers':{}};total=empty()
    sql='SELECT u.*,d.cached_tokens,d.reasoning_tokens,d.estimated_cost,d.outcome FROM usage u LEFT JOIN usage_detail d ON d.usage_id=u.id WHERE u.created_at>=? AND u.created_at<=?'
    params=[start.timestamp(),current.timestamp()]
    if provider!='all': sql+=' AND u.provider=?';params.append(provider)
    with store.connect() as con:
        for record in con.execute(sql,params):
            row=dict(record); values=empty();values['calls']=1
            for field in ('input_tokens','output_tokens','cached_tokens','reasoning_tokens'): values[field]=row.get(field) or 0
            values['legacy_calls']=int(row['outcome'] is None);values['failures']=int(row['outcome']=='failed')
            cost=row['estimated_cost'] if row['estimated_cost'] is not None else models.estimate(row['model'],row['input_tokens'],row['output_tokens'],row.get('cached_tokens') or 0)
            values['unpriced_calls']=int(cost is None);values['cost']=cost or 0
            section=models.PURPOSE_GROUP.get(row['purpose'],row['purpose'])
            bins=[total,timeline[label(datetime.fromtimestamp(row['created_at'],TZ))]]
            for kind,key in [('models',row['model']),('sections',section),('providers',row['provider'])]: bins.append(groups[kind].setdefault(key,empty()))
            for target in bins:
                for field,value in values.items(): target[field]+=value
    result={kind:[{'key':key,'label':models.GROUPS.get(key,(key,))[0] if kind=='sections' else models.CATALOG.get(key,{}).get('name',key),**values} for key,values in rows.items()] for kind,rows in groups.items()}
    return {**result,'timeline':[{'key':key,**values} for key,values in timeline.items()],'total':total,
            'start':start.date().isoformat(),'end':current.date().isoformat(),'bucket':bucket,'timezone':'America/New_York','provider':provider}
