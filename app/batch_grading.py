"""Opt-in batch grading with the existing per-posting controller.

Callers must explicitly enable batch_grading_enabled in their store. The live
worker retains its single-job path until independent accuracy validation passes.
"""
import copy
import math
import json
from .store import dump, now
from .profile import Preferences
from . import matching
from .providers import object_schema


def validate_ids(rows, size):
    if not isinstance(rows, list) or len(rows) != size:
        raise ValueError('Wrong number of batch results')
    ids = [row.get('id') for row in rows if isinstance(row, dict)]
    if any(type(value) is not int for value in ids) or sorted(ids) != list(range(size)):
        raise ValueError('Missing, duplicate or foreign result IDs')
    return {row['id']: row['fit'] for row in rows}



def validate_fit(value, schema):
    expected = schema.get('type')
    kinds = expected if isinstance(expected, list) else [expected]
    checks = {'object': lambda: isinstance(value, dict),
              'array': lambda: isinstance(value, list),
              'string': lambda: isinstance(value, str),
              'integer': lambda: type(value) is int,
              'number': lambda: type(value) in (int, float),
              'boolean': lambda: type(value) is bool,
              'null': lambda: value is None}
    if not any(checks[kind]() for kind in kinds):
        raise ValueError('Invalid fit field type')
    if type(value) in (int, float) and (not math.isfinite(value) or
            ('minimum' in schema and value < schema['minimum']) or
            ('maximum' in schema and value > schema['maximum'])):
        raise ValueError('Invalid numeric fit value')
    if 'enum' in schema and value not in schema['enum']:
        raise ValueError('Invalid fit field value')
    if isinstance(value, dict):
        properties = schema['properties']
        if set(value) != set(properties):
            raise ValueError('Missing or unexpected fit fields')
        for key, item in value.items():
            validate_fit(item, properties[key])
    elif isinstance(value, list):
        for item in value:
            validate_fit(item, schema['items'])


async def grade_batch(store, ai, jobs, profile, *, defer_networking=True):
    if not store.get('batch_grading_enabled', False):
        raise ValueError('Batch grading is disabled')
    if not 1 <= len(jobs) <= 4:
        raise ValueError('Batch size must be between one and four')
    requests=[await matching.prepare_grade(store,job,profile,defer_networking=defer_networking) for job in jobs]
    first=requests[0]
    if any(request.prompt!=first.prompt or request.schema!=first.schema for request in requests):
        raise ValueError('Batch requests have incompatible policies')
    fits={}
    pending=[]
    for index,request in enumerate(requests):
        cached=store.one('SELECT value FROM result_cache WHERE key=? AND created_at>?',
                         (request.cache_key,now()-30*86400))
        if cached:
            fits[index]=json.loads(cached['value'])
        else:
            pending.append(index)
    if pending:
        payload={'profile':first.context['profile'],
                 'jobs':[{'id':offset,'context':{key:value for key,value in requests[index].context.items()
                                                if key!='profile'}}
                         for offset,index in enumerate(pending)]}
        response_schema=object_schema({'results':{'type':'array','items':object_schema({
            'id':{'type':'integer'},'fit':first.schema})}})
        result=await ai.decide('match',first.prompt+
            '\nUse the shared profile and evaluate each job independently. Return each ID exactly once.',
            payload,response_schema,evaluation_ids=[jobs[index]['id'] for index in pending] if all(jobs[index].get('id') for index in pending) else None)
        returned=validate_ids(result['results'],len(pending))
        for fit in returned.values():
            validate_fit(fit,first.schema)
        for offset,index in enumerate(pending):
            fits[index]=returned[offset]
        latest=[await matching.prepare_grade(store,job,profile,defer_networking=defer_networking) for job in jobs]
        if any(old.cache_key!=current.cache_key for old,current in zip(requests,latest,strict=True)):
            raise matching.GradeContextChanged('Candidate evidence changed during evaluation; retry with current evidence.')
        for request in requests:
            if request.cache_key!=matching._match_key(request.prompt,request.context,request.schema,Preferences(**store.get('preferences',{})),store.get('grading_decision_only_enabled',False)):
                raise matching.GradeContextChanged('Grading settings changed during evaluation; retry with current settings.')
        with store.connect(True) as con:
            for index in pending:
                con.execute('INSERT OR REPLACE INTO result_cache VALUES(?,?,?)',
                            (requests[index].cache_key,dump(fits[index]),now()))
    return [matching.finish_grade(store,copy.deepcopy(fits[index]),job,profile,requests[index],job_id=job.get('id'))
            for index,job in enumerate(jobs)]
