from unittest.mock import AsyncMock

import pytest

from app import contact_email, hunter, openenrich
from test_networking_api import client, contact


@pytest.mark.asyncio
@pytest.mark.parametrize('body,expected',[
 ('<a href="mailto:ada.lovelace%40delta.test">Contact</a>','ada.lovelace@delta.test'),
 ('Ada Lovelace alovelace@delta.test','alovelace@delta.test'),
 ('Different Person alovelace@delta.test',None),
 ('Ada ada@delta.test',None),
 ('Ada Lovelace ada.lovelace@other.test',None),
 ('Other Person other.person@delta.test',None),
 ('ada.lovelace@delta.test ada-lovelace@delta.test',None),
])
async def test_real_openenrich_uses_only_published_matches(body,expected):
    seen=[]
    async def page(url):
        seen.append(url)
        return url,{'/robots.txt':'User-agent: *\nDisallow: /staff',
                    '/':'<a href="/staff">Off limits</a><a href="/team">Team</a><a href="https://other.test/about">External</a>',
                    '/team':body}[openenrich.urlsplit(url).path]
    match=await openenrich.scan('Ada Lovelace','delta.test',page)
    assert seen==['https://delta.test/robots.txt','https://delta.test/','https://delta.test/team']
    assert match==({'address':expected,'source_url':seen[-1],'quote':'OpenEnrich · Public'} if expected else None)


def test_employer_host_is_unambiguous():
    urls=['https://boards.greenhouse.io/delta','https://linkedin.com/in/delta','https://delta.test.evil.org','https://deltajobs.com']
    assert not openenrich.employer_domain('Delta Inc.',urls)
    urls.append('https://jobs.delta.test/all')
    assert openenrich.employer_domain('Delta Inc.',urls)=='delta.test'
    assert not openenrich.employer_domain('Delta',urls+['https://delta.org/'])


@pytest.mark.parametrize('winner',['public','local','hunter','none'])
def test_manual_lookup_respects_order_and_holds(client,contact,monkeypatch,winner):
    s,pid=contact
    calls=[]
    def provider(name):
        async def find(*args):
            calls.append(name)
            if name==winner:return {'address':'ada@example.org','source_url':'https://example.org/team','quote':name}
        return find
    monkeypatch.setattr(contact_email,'lookup',provider('public'))
    monkeypatch.setattr(openenrich,'find',provider('local'))
    monkeypatch.setattr(hunter,'find',provider('hunter'))
    s.set('preferences',{'paused':True})
    path=f'/api/people/{pid}/email'
    assert client.post(path).is_success
    assert client.post(path).is_success
    assert calls==['public','local','hunter'][:{'public':1,'local':2}.get(winner,3)]
    assert s.get('preferences')['paused'] and s.one('SELECT state FROM networking_job')['state']=='held'


@pytest.mark.asyncio
async def test_local_stage_is_independent_of_hunter(contact,monkeypatch):
    s,pid=contact
    s.secret('hunter_key',delete=True)
    result={'address':'ada@example.org','source_url':'https://example.org/team','quote':'OpenEnrich · Public'}
    monkeypatch.setattr(openenrich,'find',AsyncMock(return_value=result))
    await contact_email.check(s,pid,public_checked=True)
    assert s.one('SELECT address,source_url,quote FROM contact_email')==result


@pytest.mark.asyncio
async def test_board_contact_without_hunter_uses_employer_evidence(client,monkeypatch):
    from app import networking
    s=client.app.state.store
    s.set('preferences',{'paused':False})
    jid,_=s.upsert_job({'company':'Delta','title':'Engineer','status':'matched',
                         'url':'https://jobs.ashbyhq.com/delta/example',
                         'description':'Contact our team at careers@delta.test.'})
    s.update_job(jid,fit={'decision':'match','score':90,'networking':{'score':85}})
    networking.ensure(s,jid)
    networking.complete(s,s.one('SELECT * FROM research_run'),[{
        'name':'Ada Lovelace','company':'Delta','url':'https://www.linkedin.com/in/ada-example','email_contact':None}])
    run=s.claim(('contact_email',))
    assert run and not s.secret('hunter_key')
    async def site(url):
        return url,{'/robots.txt':'','/':'<a href="/team">Team</a>','/team':'Ada Lovelace ada.lovelace@delta.test'}[openenrich.urlsplit(url).path]
    monkeypatch.setattr(openenrich,'site_read',site)
    monkeypatch.setattr(openenrich,'fetch',AsyncMock(side_effect=AssertionError('No search needed')))
    await client.app.state.worker.perform(run)
    assert s.one('SELECT address,source_url,quote FROM contact_email')=={
        'address':'ada.lovelace@delta.test','source_url':'https://delta.test/team','quote':'OpenEnrich · Public'}


@pytest.mark.asyncio
async def test_unavailable_reader_does_not_spend_credit(contact,monkeypatch):
    s,pid=contact
    monkeypatch.setattr(openenrich,'find',AsyncMock(side_effect=TimeoutError))
    finder=AsyncMock()
    monkeypatch.setattr(hunter,'find',finder)
    await contact_email.check(s,pid,public_checked=True)
    finder.assert_not_awaited()
    assert s.one('SELECT state FROM contact_email')['state']=='retry'


@pytest.mark.asyncio
@pytest.mark.parametrize('found',[False,True])
async def test_public_search_outage_only_allows_local_reader(contact,monkeypatch,found):
    s,pid=contact
    address={'address':'ada@example.org','source_url':'https://example.org/team','quote':'OpenEnrich · Public'}
    reader=AsyncMock(return_value=address if found else None)
    finder=AsyncMock()
    monkeypatch.setattr(openenrich,'find',reader)
    monkeypatch.setattr(hunter,'find',finder)
    await contact_email.check(s,pid,AsyncMock(side_effect=TimeoutError))
    reader.assert_awaited_once()
    finder.assert_not_awaited()
    assert s.one('SELECT state FROM contact_email')['state']==('found' if found else 'retry')


@pytest.mark.asyncio
@pytest.mark.parametrize('status,mode',[
    (429,'manual'),(503,'manual'),(403,'background'),(403,'search_down'),
    (403,'manual'),(401,'manual'),(403,'no_key'),
])
async def test_site_restriction_and_transient_errors(client,monkeypatch,status,mode):
    import httpx
    from app import networking
    s=client.app.state.store
    s.set('preferences',{'paused':False})
    s.secret('hunter_key','fixture')
    jid,_=s.upsert_job({'company':'Delta','title':'Engineer','status':'matched'})
    s.update_job(jid,fit={'decision':'match','score':90,'networking':{'score':85}})
    networking.ensure(s,jid)
    pid,_=networking.add_person(s,{'name':'Ada Lovelace','company':'Delta','url':'https://delta.test/ada'},jid)
    networking.hold_for_contact(s,jid)
    request=httpx.Request('GET','https://delta.test/robots.txt')
    read=AsyncMock(side_effect=httpx.HTTPStatusError('error',request=request,response=httpx.Response(status)))
    monkeypatch.setattr(openenrich,'fetch',read)
    finder=AsyncMock(return_value=None)
    monkeypatch.setattr(hunter,'find',finder)
    monkeypatch.setattr(contact_email,'lookup',AsyncMock(return_value=None,side_effect=TimeoutError if mode=='search_down' else None))
    if mode=='no_key':s.secret('hunter_key',delete=True)
    if mode=='background':
        await contact_email.check(s,pid,public_checked=True)
    else:
        response=client.post(f'/api/people/{pid}/email')
        if mode=='manual' and status in (401,403):
            assert response.is_success
        else:
            assert response.is_client_error
            assert ('employer' if mode=='no_key' else 'Hunter was skipped') in response.text
    read.assert_awaited_once()
    assert read.await_args.args[0]==str(request.url)
    if mode=='manual' and status in (401,403):
        finder.assert_awaited_once()
        assert s.one('SELECT state FROM contact_email')['state']=='hunter_miss'
    else:
        finder.assert_not_awaited()
        assert s.one('SELECT state FROM contact_email')['state']==('not_found' if mode=='no_key' else 'retry')


@pytest.mark.asyncio
async def test_follow_www_links_and_keep_actual_source():
    async def read(url):
        if url.endswith('robots.txt'):return None
        if url.endswith('/'):return 'https://www.delta.test/','<a href="https://www.delta.test/team">Our team</a>'
        return 'https://www.delta.test/team','ada.lovelace@delta.test'
    result=await openenrich.scan('Ada Lovelace','delta.test',read)
    assert result['source_url']=='https://www.delta.test/team'
