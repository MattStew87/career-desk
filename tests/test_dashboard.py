import json
from datetime import datetime, timedelta
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest

from app import notify, usage
from app.notify import Telegram
from app.store import dump, now, uid
from test_core import client, store


def test_clarifying_is_separate_from_answering_and_survives_reload(client):
    s=client.app.state.store
    jid,_=s.upsert_job({'company':'Example','title':'Engineer','status':'needs_you'})
    tid=s.task('browser','Answer needed','Employer asks for your notice period.',jid,details={'question':'Notice period?','options':['Immediately','Two weeks']})
    client.app.state.ai.decide=AsyncMock(return_value={'explanation':'They are asking how long you need before starting a new job.'})
    r=client.post(f'/api/tasks/{tid}/clarify',json={'question':'Notice period?','message':'Do they mean how much notice they give me?'})
    assert r.status_code==200,r.text
    assert r.json()['messages'][1]['text'].startswith('They are asking')
    task=next(t for t in client.get('/api/state').json()['tasks'] if t['id']==tid)
    assert task['state']=='open' and task['details']['options']==['Immediately','Two weeks']
    assert task['details']['clarifications']==r.json()['messages']
    assert s.job(jid)['status']=='needs_you'
    assert not s.rows('SELECT * FROM answer') and not s.rows('SELECT * FROM run')
    args=client.app.state.ai.decide.call_args.args
    assert args[0]=='clarification' and args[2]['options']==['Immediately','Two weeks']
    assert client.post(f'/api/tasks/{tid}/clarify',json={'question':'Other?','message':'Help'}).status_code==400
    assert client.post(f'/api/tasks/{tid}/clarify',json={'question':'Notice period?','message':'x'*3001}).status_code==400
    assert client.app.state.ai.decide.await_count==1


def test_stale_clarification_does_not_overwrite_a_new_question(client):
    s=client.app.state.store
    jid,_=s.upsert_job({'company':'Example','title':'Engineer','status':'needs_you'})
    tid=s.task('browser','Answer needed','Context',jid,details={'question':'Old?'})
    async def change(*args,**kwargs):
        s.execute('UPDATE task SET details=? WHERE id=?',(dump({'question':'New?'}),tid))
        return {'explanation':'This answer belongs to the old question.'}
    client.app.state.ai.decide=AsyncMock(side_effect=change)
    assert client.post(f'/api/tasks/{tid}/clarify',json={'question':'Old?','message':'What does that mean?'}).status_code==400
    assert json.loads(s.one('SELECT details FROM task WHERE id=?',(tid,))['details'])=={'question':'New?'}


def test_clarification_retrieves_existing_application_answers(client,monkeypatch):
    s=client.app.state.store
    monkeypatch.setattr('app.knowledge.approved_resumes',lambda store,email:[{'id':'1','text':'Experience building mobile apps.'}])
    jid,_=s.upsert_job({'company':'Example','title':'Engineer','status':'needs_you'})
    s.update_job(jid,answers={
        'Current job title':{'value':'Co-Founder & Software Engineer','sources':['resume:1']},
        'Previous job title':{'value':'Obsolete title','sources':['resume:2']},
    })
    question='What is your current or previous job title?'
    tid=s.task('browser','Answer needed','No title was supplied',jid,details={'question':question})
    client.app.state.ai.decide=AsyncMock(return_value={'explanation':'Your application already records Co-Founder & Software Engineer.'})
    result=client.post(f'/api/tasks/{tid}/clarify',json={'question':question,'message':'Is this in my resume?'})
    assert result.status_code==200,result.text
    facts=client.app.state.ai.decide.call_args.args[2]['relevant_facts']
    assert 'Co-Founder & Software Engineer' in json.dumps(facts)
    assert 'Obsolete title' not in json.dumps(facts)


@pytest.mark.parametrize('message,explicit',[
    ('Can you give me an answer that would sound good?',False),
    ('Give me a finalized answer based on my experience',False),
    ('',True),
])
def test_draft_is_separate_from_advice_and_never_approves(client,message,explicit):
    s=client.app.state.store
    jid,_=s.upsert_job({'company':'Example','title':'Engineer','status':'needs_you'})
    question='What feedback improved your code review practice? Use three sentences.'
    s.update_job(jid,answers={'Review example':{'value':'My teammate gave feedback on our report handoff.'}})
    tid=s.task('browser','Question','Stale advice asking for a missing example.',jid,details={
        'question':question,'clarifications':[{'role':'user','text':'I started checking requirements earlier.'},
        {'role':'assistant','text':'You still need an example.'}]})
    draft='I check the requirements. A teammate gave feedback on our report handoff. I began checking earlier.'
    ai=client.app.state.ai
    ai.decide=AsyncMock(return_value={'draft':draft,'explanation':''})
    path=f'/api/tasks/{tid}/clarify'
    result=client.post(path,json={'question':question,'message':message,'draft':explicit})
    assert result.is_success,result.text
    item=result.json()['messages'][-1]
    assert item=={'role':'assistant','text':'','draft':draft}
    _,prompt,payload,schema,_=ai.decide.call_args.args
    assert 'first person' in prompt and 'draft' in schema['required']
    assert payload['question']==question and payload['draft_requested']==explicit
    assert 'Stale advice' not in json.dumps(payload)
    assert 'report handoff' in json.dumps(payload['relevant_facts'])
    assert 'checking requirements earlier' in json.dumps(payload['conversation'])
    ai.decide.return_value={'draft':'','explanation':'The deadline is optional.'}
    assert client.post(path,json={'question':question,'message':'Do I need a deadline?'}).is_success
    ai.decide.return_value={'draft':'I check requirements early.','explanation':'Confirm the deadline before adding it.'}
    follow=client.post(path,json={'question':question,'message':'Shorten that and include a deadline.'})
    assert follow.is_success
    assert draft in json.dumps(ai.decide.call_args.args[2]['conversation'])
    task=json.loads(s.one("SELECT details FROM task WHERE id=? AND state='open'",(tid,))['details'])
    assert task['clarifications'][-1]=={'role':'assistant','draft':'I check requirements early.',
                                      'text':'Confirm the deadline before adding it.'}
    assert s.job(jid)['status']=='needs_you' and not s.get('question_resolution:'+jid)
    assert not s.rows('SELECT * FROM answer') and not s.rows('SELECT * FROM run')


def record(s,stamp,*,provider='api',purpose='application',model='gpt-6-luna',legacy=False):
    key=uid();s.execute('INSERT INTO usage VALUES(?,?,?,?,?,?,?,?,?)',(key,provider,model,purpose,10000,1000,0,None,stamp))
    if not legacy: s.execute('INSERT INTO usage_detail VALUES(?,?,?,?,?,?)',(key,5000,200,.00105 if model=='gpt-6-luna' else None,'success','{}'))


def test_usage_calendar_buckets_filters_and_no_double_count(store):
    tz=ZoneInfo('America/New_York');end=datetime(2026,11,21,20,tzinfo=tz)
    record(store,datetime(2026,11,15,23,59,tzinfo=tz).timestamp()) # outside 6-day lookback
    record(store,datetime(2026,11,16,0,1,tzinfo=tz).timestamp())
    record(store,datetime(2026,11,20,19,tzinfo=tz).timestamp(),provider='codex',purpose='clarification')
    result=usage.charts(store,days=6,stamp=end.timestamp())
    assert len(result['timeline'])==6 and result['timeline'][0]['key']=='2026-11-16'
    assert result['total']['calls']==2 and result['total']['input_tokens']==20000
    assert result['total']['output_tokens']==2000 and result['total']['reasoning_tokens']==400
    assert result['total']['cost']==pytest.approx(.0021)
    assert result['timeline'][1]['calls']==0 and result['sections'][0]['label']=='Applications'
    week=usage.charts(store,days=6,bucket='week',stamp=end.timestamp())
    assert len(week['timeline'])==1 and week['timeline'][0]['calls']==2
    assert usage.charts(store,days=6,provider='api',stamp=end.timestamp())['total']['calls']==1
    assert usage.charts(store,days=6,provider='codex',stamp=end.timestamp())['total']['calls']==1


def test_usage_dst_day_unknown_and_legacy_prices(store):
    end=datetime(2026,11,2,12,tzinfo=usage.TZ)
    # Both occurrences of 1:30 AM on the 25-hour fall-back day must share one bucket.
    for fold in (0,1): record(store,datetime(2026,11,1,1,30,tzinfo=usage.TZ,fold=fold).timestamp(),model='unknown')
    record(store,end.timestamp(),legacy=True)
    r=usage.charts(store,days=2,stamp=end.timestamp())
    assert r['timeline'][0]['calls']==2 and r['timeline'][1]['calls']==1
    assert r['total']['unpriced_calls']==2 and r['total']['legacy_calls']==1
    assert r['total']['cost']==pytest.approx(.0015)


def test_usage_api_rejects_unbounded_inputs(client):
    for params in ({'days':0},{'days':10000},{'bucket':'year'},{'provider':'other'}):
        assert client.get('/api/usage',params=params).status_code==400
    assert client.get('/api/usage').json()['total']['calls']==0


@pytest.mark.asyncio
async def test_daily_telegram_suppresses_backlog_and_sends_one_summary(store,monkeypatch):
    class Clock(datetime):
        current=datetime(2026,11,21,17,59,tzinfo=usage.TZ)
        @classmethod
        def now(cls,tz=None): return cls.current
    monkeypatch.setattr(notify,'datetime',Clock)
    store.secret('telegram_token','fixture');store.set('telegram_chat',42)
    store.set('preferences',{'telegram_enabled':True,'telegram_mode':'daily','telegram_digest':False})
    bot=Telegram(store);sent=[]
    async def request(method,payload=None):
        if method=='getUpdates': return []
        assert method=='sendMessage';sent.append(payload);return {'message_id':1}
    bot.request=request
    tid=store.task('browser','Question','A required answer',details={'question':'Start date?'})
    bot.queue('task:'+tid,'Old queued notification',tid);bot.queue('digest:2026-11-20','Old summary')
    await bot.tick();assert not sent
    Clock.current+=timedelta(minutes=2)
    await bot.tick();await bot.tick()
    assert len(sent)==1 and 'Career Desk · Nov 21' in sent[0]['text']
    assert 'reply_markup' not in sent[0]
    assert store.one("SELECT state FROM delivery WHERE dedup_key=?",('task:'+tid,))['state']=='suppressed'
    assert store.one("SELECT state FROM delivery WHERE dedup_key='digest:2026-11-20'")['state']=='suppressed'
    Clock.current+=timedelta(days=1);await bot.tick();assert len(sent)==2
    # Opting back into alerts still works, without replaying the suppressed backlog.
    store.set('preferences',{'telegram_enabled':True,'telegram_mode':'alerts','telegram_digest':True})
    store.task('question','New recruiter question','New message',key='new')
    await bot.tick();assert len(sent)==3 and 'reply_markup' not in sent[-1]


def test_telegram_mode_validation(client):
    assert client.put('/api/preferences',json={'telegram_mode':'daily'}).status_code==200
    assert client.get('/api/state').json()['preferences']['telegram_mode']=='daily'
    assert client.put('/api/preferences',json={'telegram_mode':'forever'}).status_code==400


def test_usage_partial_weeks_keep_midnights_and_exclude_future_calls(store):
    monday=datetime(2026,3,9,tzinfo=usage.TZ)
    for offset in (-86400,-82800,-1,0,1):
        record(store,monday.timestamp()+offset)
    # The spring-forward Sunday is only 23 hours. Monday is included up to stamp.
    weekly=usage.charts(store,days=2,bucket='week',stamp=monday.timestamp())
    assert [(d['key'],d['calls']) for d in weekly['timeline']]==[('2026-03-02',2),('2026-03-09',1)]
    assert len(usage.charts(store,days=366,stamp=monday.timestamp())['timeline'])==366


def test_usage_prices_before_grouping_and_counts_unpriced_and_failed_calls(store):
    job,_=store.upsert_job({'company':'Example','title':'Engineer','source':'example:1',
                            'status':'applied','submission_state':'confirmed'})
    stamp=datetime(2026,3,9,11,tzinfo=usage.TZ).timestamp()+0.0000004
    for key,model,tokens in [('small','gpt-6-luna',10000),('long','gpt-6-luna',300000),
                             ('stored','unknown',0),('unpriced','unknown',0)]:
        store.execute("INSERT INTO usage VALUES(?,?,?,?,?,?,?,?,?)",
                      (key,'api',model,'application',tokens,0,0,job,stamp))
    store.execute("INSERT INTO usage_detail VALUES('stored',0,0,.5,'failed','{}')")
    result=usage.charts(store,stamp=stamp)
    for metrics in (result['total'],result['providers'][0],result['sections'][0],result['timeline'][-1]):
        assert metrics['calls']==4 and metrics['failures']==1 and metrics['legacy_calls']==3
        assert metrics['unpriced_calls']==1 and metrics['cost']==pytest.approx(.561)
    groups=usage.outcomes(store)
    assert {g['kind'] for g in groups}=={'source','family'}
    for group in groups:
        assert group['jobs']==group['confirmed']==group['unpriced']==1
        assert group['cost_per_confirmed']==pytest.approx(.561)
