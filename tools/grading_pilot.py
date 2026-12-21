"""Explicit signed-in-only grading pilot using synthetic data and a temporary store."""
import argparse
import asyncio
import json
from tempfile import TemporaryDirectory
from app import matching
from app.providers import CodexClient, complete_usage
from tools.replay.opportunities import configure, examples


def measured_total(usage):
    values = [usage.get(key) for key in ('input_tokens', 'output_tokens')]
    if not complete_usage(usage):
        raise ValueError('Complete provider usage is required')
    return sum(values)




def token_scorecard(calls):
    identifiers=set();total=0;complete=bool(calls)
    for call in calls:
        details=call.get('details') or {}
        if isinstance(details,str):details=json.loads(details)
        ids=details.get('evaluation_ids',[])
        count=details.get('evaluations',1)
        attributed=(isinstance(ids,list) and len(ids)==count and
                    all(isinstance(value,str) and value for value in ids) and len(set(ids))==len(ids))
        complete=complete and bool(details.get('usage_complete')) and attributed
        if attributed:identifiers.update(ids)
        for field in ('input_tokens','output_tokens'):
            value=call.get(field)
            if type(value) is not int or value<0:
                complete=False
            else:total+=value
    average=total/len(identifiers) if complete and identifiers else None
    return {'provider_calls':len(calls),'ai_evaluated_jobs':len(identifiers),
            'known_tokens_lower_bound':total,'usage_complete':bool(complete),
            'tokens_per_ai_evaluation':average,'token_target_met':average is not None and average<5000}


def unreachable_target(rows, positive_population):
    misses = sum(row['expected'] and not row['observed'] for row in rows)
    false_positives = sum(not row['expected'] and row['observed'] for row in rows)
    maximum_true = positive_population - misses
    if maximum_true / positive_population < .95:
        return 'recall', maximum_true / positive_population
    if false_positives and maximum_true / (maximum_true + false_positives) < .95:
        return 'precision', maximum_true / (maximum_true + false_positives)
    return None


async def pilot(limit, split, offset=0, quiet=False):
    with TemporaryDirectory(prefix='career-grading-') as folder:
        store = configure(folder)
        # Explicit fictional candidate evidence, separate from expected job labels.
        evidence = ('Synthetic benchmark candidate. Two years of professional Python and SQL '
                    'development building API ingestion, ETL pipelines and production backend services. '
                    'Implemented LLM orchestration using hosted models, evaluation tests and approval gates. '
                    'Hands-on AWS experience for these services. No senior leadership, model training, '
                    'security clearance or additional years of experience are established.')
        store.execute(
            'INSERT INTO document(id,name,kind,path,text,sha256,created_at,email,approved,purpose) '
            'VALUES(?,?,?,?,?,?,?,?,?,?)',
            ('synthetic-candidate', 'synthetic.pdf', 'pdf', 'documents/synthetic.pdf',
             evidence, 'synthetic-only', 1, '', 1, 'resume'))

        client = CodexClient(store)
        from app.batch_grading import grade_batch
        candidates = [(case, job) for case, job in examples(split)
                      if not matching.hard_exclusion(job, store.get('profile'))]
        positives = [pair for pair in candidates if pair[0]['eligible']]
        negatives = [pair for pair in candidates if not pair[0]['eligible']]
        ordered = []
        for index in range(max(len(positives), len(negatives))):
            for group in (positives, negatives):
                if index < len(group):
                    ordered.append(group[index])
        selected = ordered[offset:offset + limit]
        if not selected:
            raise ValueError('No examples selected')
        store.set('batch_grading_enabled', True)
        class Measured:
            async def decide(self, purpose, prompt, payload, schema, job_id=None,**kwargs):
                self.result, self.usage = await asyncio.wait_for(client.decide(
                    'gpt-6.2-sol', prompt, payload, schema, effort='low'), 90)
                return self.result
        measured = Measured()
        try:
            fits = await grade_batch(store, measured, [job for _, job in selected], store.get('profile'))
            usage = measured.usage
            total = measured_total(usage)
            correct = sum((fit['decision'] in ('match', 'review') and fit['score'] >= 60)
                          == case['eligible'] for (case, _), fit in zip(selected, fits))
            summary = {'jobs': len(selected), 'correct': correct, 'usage': usage,
                              'tokens_per_job': total / len(selected),
                              'production_activation': False,
                              'limitation': 'Production gates applied. Full precision/recall remain required.',
                              'rows': [{'id': case['id'], 'expected': case['eligible'], 'observed': fit['decision'] in ('match', 'review') and fit['score'] >= 60, 'automatic_match': fit['decision'] == 'match', 'decision': fit['decision'], 'score': fit['score'], 'eligibility': fit.get('eligibility', [])}
                                       for (case, _), fit in zip(selected, fits)]}
            if not quiet:
                print(json.dumps(summary, indent=2))
            return summary
        except Exception as error:
            summary = {'blocked': type(error).__name__, 'production_activation': False}
            if not quiet:
                print(json.dumps(summary))
            return summary
        finally:
            await client.close()



async def benchmark(splits):
    from tools.replay.metrics import classification
    results = []
    rows = []
    tokens = 0
    graded = 0
    positive_population = sum(case['eligible'] for split in splits
                              for case, _ in examples(split))
    for split in splits:
        total = 0
        with TemporaryDirectory() as folder:
            profile = configure(folder).get('profile')
        for case, job in examples(split):
            if matching.hard_exclusion(job, profile):
                rows.append({'expected': case['eligible'], 'observed': False})
            else:
                total += 1
        for offset in range(0, total, 4):
            result = await pilot(min(4, total - offset), split, offset, quiet=True)
            results.append(result)
            if result.get('blocked'):
                print(json.dumps({'blocked': result['blocked'], 'completed_batches': len(results)-1}), flush=True)
                return
            rows.extend(result['rows'])
            graded += result['jobs']
            tokens += measured_total(result['usage'])
            print(json.dumps({'split': split, 'completed_jobs': graded,
                              'tokens_per_job': tokens / graded,
                              'accuracy': classification(rows), 'batch': result}), flush=True)
            failure = unreachable_target(rows, positive_population)
            if failure:
                print(json.dumps({'stopped': 'Qualification target is unreachable',
                                  'metric': failure[0], 'best_possible_rate': failure[1],
                                  'positive_population': positive_population,
                                  'evaluated_population': len(rows), 'graded': graded,
                                  'tokens_per_job': tokens / graded,
                                  'production_activation': False}), flush=True)
                return
    print(json.dumps({'complete_population': len(rows), 'graded': graded,
                      'tokens_per_job': tokens / graded,
                      'accuracy': classification(rows), 'production_activation': False}), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--benchmark', action='store_true')
    parser.add_argument('--benchmark-split', choices=('all', 'development', 'validation', 'heldout'), default='all')
    parser.add_argument('--jobs', type=int, choices=range(1,5), default=4)
    parser.add_argument('--offset', type=int, default=0)
    parser.add_argument('--split', choices=('development', 'validation', 'heldout'), default='development')
    args = parser.parse_args()
    asyncio.run(benchmark(('development', 'validation', 'heldout') if args.benchmark_split == 'all' else (args.benchmark_split,)) if args.benchmark else pilot(args.jobs, args.split, args.offset))
