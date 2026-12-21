"""Opt-in batch grading with the existing per-posting controller.

Callers must explicitly enable batch_grading_enabled in their store. The live
worker retains its single-job path until independent accuracy validation passes.
"""
import copy
import math
from . import matching
from .providers import object_schema


class RequestCaptured(Exception):
    pass


class Capture:
    async def decide(self, purpose, prompt, context, schema, job_id=None):
        self.request = prompt, context, schema
        raise RequestCaptured()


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


async def grade_batch(store, ai, jobs, profile):
    if not store.get('batch_grading_enabled', False):
        raise ValueError('Batch grading is disabled')
    if not 1 <= len(jobs) <= 4:
        raise ValueError('Batch size must be between one and four')
    requests = []
    for job in jobs:
        capture = Capture()
        try:
            result = await matching.grade(store, capture, job, profile, defer_networking=True)
        except RequestCaptured:
            requests.append(capture.request)
        else:
            # Keep cached and uncached jobs separate so cache hits cost no calls.
            raise ValueError('Batch contains a cached result; use the single-job path')
    prompt, _, schema = requests[0]
    if any(request[0] != prompt or request[2] != schema for request in requests):
        raise ValueError('Batch requests have incompatible policies')
    payload = {'profile': requests[0][1]['profile'],
               'jobs': [{'id': index, 'context': {key: value for key, value in request[1].items()
                                                if key != 'profile'}}
                        for index, request in enumerate(requests)]}
    response_schema = object_schema({'results': {'type': 'array', 'items': object_schema({
        'id': {'type': 'integer'}, 'fit': schema})}})
    result = await ai.decide('match', prompt +
        '\nUse the shared profile and evaluate each job independently. Return each ID exactly once.',
        payload, response_schema)
    fits = validate_ids(result['results'], len(jobs))
    for fit in fits.values():
        validate_fit(fit, schema)
    outputs = []
    for index, job in enumerate(jobs):
        class Replay:
            async def decide(self, *args, **kwargs):
                return copy.deepcopy(fits[index])
        # Reuse every posting quote, candidate evidence, salary and location gate.
        outputs.append(await matching.grade(store, Replay(), job, profile, defer_networking=True))
    return outputs
