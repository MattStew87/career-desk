import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import contact_email, hunter, openenrich
from app.proactive.ranking import Targets
from app.proactive.research import Pipeline, _linkedin_method
from app.research_access import ResearchUnavailable
from app.store import Store

PROFILE = 'https://www.linkedin.com/in/ada-example'
PERSON = {'url':PROFILE,'name':'Ada Example','company':'Delta','role':'Applied AI Engineer'}
WORK = 'I built a retrieval service that routes support tickets to reliable documents.'
EDU = 'Graduated from Coastal College. Member of River Club at Coastal College.'
TEXT = f"Ada Example\n2nd\nApplied AI Engineer at Delta\nConnect\nAbout\n{WORK}\n{EDU}"
DRAFT = {
    'work_quote':WORK,'topic':'support tickets',
    'initial':'Hi Ada, how do you decide which support tickets can safely use retrieval? Could we talk for 15 minutes?',
    'linkedin':'Hi Ada, curious how you ground support tickets. Could we chat for 15 minutes?',
    'followup':'Hi Ada, still curious how you handle support tickets. No worries if this week is busy.',
    'subject':'Grounding support tickets',
    'why':'Learn how to choose retrieval safeguards when grounding support tickets.'
}
PREFS = {'fraternity':'River Club','regions':['Sampletown'],'years_experience':3}
TARGETS = Targets('Coastal College',PREFS,{},('delta',))


@pytest.mark.parametrize('text,badges',[
    ('Coastal College',[]),
    ('School fan of Coastal College and River Club',[]),
    ('My spouse is an alumnus of Coastal College.',[]),
    ('Volunteered with alumni of Coastal College and River Club.',[]),
    ('Education\nCoastal College\nActivities and societies: River Club',['Coastal College','River Club · same chapter']),
    ('Never attended Coastal College. Not a member of River Club.',[]),
    ('Coastal College alumnus, supporter of River Club',['Coastal College']),
    ('Education\nCoastal College\nBachelor of Science',['Coastal College']),
    ('Joined River Club at Other University.',['River Club']),
    ('Graduated from Coastal College. Joined River Club at Other University.',['Coastal College','River Club']),
    (EDU,['Coastal College','River Club · same chapter']),
    ('Spent 3 years near Coastal College. 4 mutual connections',['Mutual connections']),
])
def test_affiliations_require_actual_evidence(text,badges):
    assert TARGETS.links(text)[0]==badges


@pytest.mark.parametrize('role,company,work,expected',[
    ('Data Infrastructure Engineer','Newco','Built data pipelines','Data engineering'),
    ('Applied AI Engineer','Newco',WORK,'Applied AI'),
    ('Technical Lead','Newco','Led a data platform migration','Engineering leads'),
    ('Co-founder','Newco','Developed AI integrations for medical teams','Technical founders & leaders'),
    ('Software Engineer','Delta','Created a recruiting product','Software engineering'),
    ('Marketing Manager','Delta',WORK,None),
    ('ML Engineer','Delta','Model training',None),
    ('Machine Learning Researcher','Delta',WORK,None),
    ('AI Engineer','Newco','Training foundation models',None),
    ('Software Engineer','Newco','Created a recruiting product',None),
])
def test_alignment_required_even_for_alumni(role,company,work,expected):
    grade = TARGETS.grade(dict(PERSON,role=role,company=company),work+' '+EDU,'email',verified=True)
    assert (grade or {}).get('category')==expected


def test_weights_insight_and_contact_priority():
    best = TARGETS.grade(PERSON,TEXT+' 8 years of experience in Sampletown','email',verified=True)
    assert best['score']==100 and best['points']==dict(professional=30,shared=25,company=15,insight=15,access=10,location=5)
    assert best['audience']=='opportunity'
    other = dict(PERSON,company='Other')
    scores = [TARGETS.grade(other,WORK,m,verified=True) for m in ('email','direct','connect','premium','')]
    assert scores[0]['audience']=='relationship'
    assert scores[0]['score']>scores[1]['score']>scores[2]['score']>55
    assert scores[-2:]==[None,None]
    assert TARGETS.grade(other,WORK+' 29 years of experience','connect')['score']==scores[2]['score']


@pytest.mark.parametrize('text,expected',[
    ('1st\nMessage','direct'),('2nd\nMessage',''),('Connect\nMessage','connect'),
    ('Message for free','direct'),('InMail','premium'),('Message with Premium','premium'),
    ('Pending\nExperience\nConnect',''),('About\nSend InMail',''),
])
def test_linkedin_access_needs_a_visible_action(text,expected):
    assert _linkedin_method(text)==expected


def search(url):
    return {'url':url,'text':'Ada Example\n2nd\nApplied AI Engineer at Delta\nOther Person\nMarketing at Other',
            'links':[{'url':PROFILE+'?tracking=123','label':'Ada Example'},{'url':PROFILE,'label':'Ada Example'},
                     {'url':'https://linkedin.com/in/other','label':'Other Person'}]}


@pytest.fixture
def pipeline(tmp_path,monkeypatch):
    store = Store(tmp_path)
    store.set('networking_settings',{'alumni_school':'Coastal College'})
    store.set('proactive_preferences',PREFS)
    store.set('research_browser_mode','research')
    store.execute("INSERT INTO research_connection(site,state) VALUES('linkedin','connected')")
    store.secret('hunter_key','fixture-only')
    calls = []
    async def browser(action,url):
        assert action=='read'
        calls.append(url)
        if 'search/results' in url:
            return search(url)
        assert url==PROFILE
        return {'url':url,'text':TEXT,'links':[]}
    async def decide(purpose,instructions,payload,schema):
        if purpose=='networking_score':
            assert len(payload['results'])==1
            assert 'Other Person' not in payload['results'][0]['text']
            return {'people':[dict(PERSON,index=0)]}
        assert purpose=='networking_draft'
        return DRAFT.copy()
    research = SimpleNamespace(client=SimpleNamespace(call=AsyncMock(side_effect=browser)),lock=asyncio.Lock())
    pipe = Pipeline(store,SimpleNamespace(decide=AsyncMock(side_effect=decide)),research)
    monkeypatch.setattr(hunter,'_get',AsyncMock(side_effect=AssertionError('No Hunter requests allowed')))
    monkeypatch.setattr(contact_email,'public_read',AsyncMock(return_value={'url':'https://www.bing.com/','text':'','links':[]}))
    monkeypatch.setattr(openenrich,'find',AsyncMock(return_value=None))
    monkeypatch.setattr('app.proactive.research.asyncio.sleep',AsyncMock())
    return pipe


@pytest.mark.asyncio
async def test_discovery_to_ready_and_regeneration(pipeline):
    assert len(set(map(pipeline._query,range(pipeline.pages))))>=24
    candidate, = await pipeline.discover(0)
    assert candidate['url']==PROFILE and candidate['score']>0
    assert pipeline.discovered_on_page==1
    assert await pipeline.discover(1)==[]
    assert pipeline.discovered_on_page==0
    assert pipeline.ai.decide.await_count==1
    ready = await pipeline.prepare(candidate)
    assert pipeline.reachable=={PROFILE}
    assert ready['method']==ready['linkedin_method']=='connect' and ready['score']>candidate['score']
    assert ready['affiliations']==['Coastal College','River Club · same chapter']
    assert ready['sources'][0]['quote']==WORK
    assert [s['quote'] for s in ready['sources'][1:]]==['Graduated from Coastal College','Member of River Club at Coastal College']
    assert ready['why']==DRAFT['why'] and ready['subject']==DRAFT['subject']
    assert (await pipeline.regenerate(ready))['followup']==DRAFT['followup']
    assert pipeline.research.client.call.await_count==3
    hunter._get.assert_not_awaited()


@pytest.mark.asyncio
async def test_public_email_first_and_no_credits(pipeline):
    pipeline.research.client.call.side_effect=None
    pipeline.research.client.call.return_value={'url':PROFILE,'text':TEXT+'\nAda Example at Delta ada.example@delta.test','links':[]}
    ready = await pipeline.prepare(PERSON)
    assert ready['method']=='email' and ready['email_contact']['address']=='ada.example@delta.test'
    assert ready['email_contact']['source_url']==PROFILE
    assert ready['linkedin_method']=='connect'
    openenrich.find.assert_not_awaited()
    hunter._get.assert_not_awaited()


@pytest.mark.asyncio
async def test_employer_site_hit_uses_published_address(pipeline):
    openenrich.find.return_value={'address':'ada.example@delta.test','source_url':'https://delta.test/team','quote':'OpenEnrich · Public'}
    ready = await pipeline.prepare(PERSON)
    assert ready['method']=='email' and ready['email_contact']['source_url']=='https://delta.test/team'
    assert ready['linkedin_method']=='connect'
    hunter._get.assert_not_awaited()


@pytest.mark.asyncio
async def test_browser_backoff_and_public_discovery(pipeline):
    pipeline.research.client.call.side_effect=ResearchUnavailable('Rate limited')
    assert await pipeline.discover(0)==[]
    page = search('https://www.bing.com/search')
    contact_email.public_read.return_value=page
    assert await pipeline.discover(2)==[]
    page['links'][0]['url']='https://delta.test/team/ada'
    page['links']=page['links'][:1]
    page['text']=page['text'].split('Other Person')[0]
    contact_email.public_read.return_value=page
    candidate, = await pipeline.discover(1)
    assert candidate['url']=='https://delta.test/team/ada'
    pipeline.research.client.call.assert_awaited_once()
    with pytest.raises(ResearchUnavailable):
        await pipeline._read('https://api.hunter.io/v2/email-finder')
    assert contact_email.public_read.await_count==3


@pytest.mark.asyncio
@pytest.mark.parametrize('bad',[
    {'work_quote':'An unsupported anecdote about support tickets.'},
    {'work_quote':'Applied AI Engineer at Delta'},
    {'linkedin':'support tickets '*14},
    {'initial':'Give me a referral for support tickets in 15 minutes?'},
    {'followup':'Hope you have time sometime.'},
    {'subject':'Hi\nCc: mail'},
])
async def test_unsupported_work_and_unsafe_drafts_are_never_ready(pipeline,bad):
    pipeline.ai.decide.side_effect=None
    pipeline.ai.decide.return_value={**DRAFT,**bad}
    with pytest.raises(ValueError):
        await pipeline.prepare(PERSON)


@pytest.mark.asyncio
@pytest.mark.parametrize('text',[
    TEXT.replace('Ada Example','Another Person'),
    TEXT.replace('Connect','Pending'),
    TEXT.replace('Applied AI Engineer','Recruiter'),
])
async def test_no_draft_for_unknown_identity_or_access(pipeline,text):
    pipeline.research.client.call.side_effect=None
    pipeline.research.client.call.return_value={'url':PROFILE,'text':text,'links':[]}
    with pytest.raises(ValueError):
        await pipeline.prepare(PERSON)
    pipeline.ai.decide.assert_not_awaited()
    hunter._get.assert_not_awaited()


@pytest.mark.asyncio
async def test_sparse_headline_reuses_real_profile_before_drafting(pipeline):
    page = search('https://www.linkedin.com/search/results/people/')
    page['text']='Ada Example\nApplied AI Engineer'
    page['links']=page['links'][:1]
    client=pipeline.research.client.call
    client.side_effect=[page,{'url':PROFILE,'text':TEXT,'links':[]}]
    candidate, = await pipeline.discover(0)
    assert (await pipeline.prepare(candidate))['company']=='Delta'
    assert client.await_count==2


@pytest.mark.asyncio
async def test_deduplication_before_model_extraction(pipeline):
    pipeline.store.execute("INSERT INTO person(id,name,company,url,created_at,updated_at) VALUES('ada','Ada','Delta',?,1,1)",(PROFILE,))
    assert await pipeline.discover(0)==[]
    pipeline.ai.decide.assert_not_awaited()


@pytest.mark.asyncio
async def test_real_session_from_search_card_to_saved_contact(pipeline):
    from app.proactive import api, sessions
    store=pipeline.store
    store.set('preferences',{'paused':True})
    engine=sessions.Engine(store,pipeline.ai,pipeline.research)
    sessions.change(store,'start')
    pipeline.pages=1
    for _ in range(3):
        await engine.run(pipeline,sessions.latest(store))
    results=api.overview(store)
    assert results['session']['state']=='finished'
    assert results['session']['prepared']==1 and results['analytics']['weekly']==0
    detail=api.detail(store,results['items'][0]['id'])
    assert detail['status']=='ready' and detail['linkedin_method']=='connect'
    assert detail['initial']==DRAFT['initial'] and detail['followup']==DRAFT['followup']
    assert any(s['kind']=='affiliation' for s in detail['sources'])
    assert store.get('preferences')['paused'] and not store.one('SELECT 1 FROM job_person')
    hunter._get.assert_not_awaited()
