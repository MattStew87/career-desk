import asyncio
import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import httpx

from app import discovery, matching
from app.browser import BrowserRunner
from app.mail import Gmail, body_text
from app.profile import Profile
from app.providers import DailyLimitReached
from app.store import Store, now, dump
from app.documents import add_document
from app.worker import Worker
from test_application import application_site, prepared_store, Planner
from test_core import client, store


@pytest.mark.parametrize('title,location',[
    ('Marketing Specialist','Remote US'),('Sales Engineer','Remote US'),
    ('Developer Advocate','Remote US'),('Mechanical Engineer','Boston'),
    ('Senior Backend Engineer','Remote US'),('Software Engineer Intern','Remote US'),
    ('Software Engineer (Contract)','Remote US'),('Senior Data Engineer','Remote US'),
    ('Software Engineer','Boston, MA (Hybrid)'),('Backend Engineer','Remote Canada'),
    ('Backend Engineer (UK)','Remote'),('Software Engineer','Remote EMEA'),
])
def test_free_filters_exclude_obvious_mismatches(title,location):
    assert matching.hard_exclusion({'title':title,'location':location,'company':'Example'},Profile(country='United States').model_dump())


@pytest.mark.parametrize('title,location',[
    ('Backend Engineer','Remote US'),('Software Engineer, Marketing Platform','Remote US'),
    ('Software Engineer, Product Marketing Infrastructure','Remote US'),
    ('Software Engineer, Customer Success Tools','Remote US'),
    ('Database Engineer','Remote United States and Canada'),('PostgreSQL Engineer','Worldwide'),
    ('Forward Deployed Engineer','Remote North America'),('Full Stack Developer','Remote'),
    ('SRE','Remote US'),('Software Engineer','Boston / Remote optional'),
    ('Platform Engineer II',''),('Software Engineer, AWS','Remote'),
    ('Data Engineer','Remote US'), ('Data Pipeline Engineer','Remote US'),
])
def test_free_filters_preserve_plausible_roles(title,location):
    assert not matching.hard_exclusion({'title':title,'location':location,'company':'Example'},Profile(country='United States').model_dump())
    assert discovery.title_candidate(title)


@pytest.mark.asyncio
async def test_scan_filters_deduplicates_and_prioritizes_without_models(store,monkeypatch):
    store.set('source_expansion_at',now())
    store.set('preferences',{'paused':False});store.set('profile',Profile().model_dump())
    for i in range(6): store.execute('INSERT INTO source(id,kind,name,locator) VALUES(?,?,?,?)',(str(i),'ashby','Example '+str(i),'example'+str(i)))
    active=0;maximum=0
    async def feed(source):
        nonlocal active,maximum
        active+=1;maximum=max(maximum,active);await asyncio.sleep(.01);active-=1
        return [dict(title=t,company='Example',location='Remote US',external_key=t,source='ashby:'+source['locator']) for t in ['SRE','Software Engineer','Backend Engineer','Sales Engineer','Marketing Manager']]
    monkeypatch.setattr(discovery,'fetch_source',feed)
    assert await discovery.scan(store)==3
    assert 1<maximum<=4
    assert await discovery.scan(store)==0
    # General software precedes unrelated infrastructure operations.
    titles=[store.job(store.claim()['job_id'])['title'] for _ in range(3)]
    assert set(titles[:2])=={'Backend Engineer','Software Engineer'}
    assert titles[2]=='SRE'
    assert not store.rows('SELECT * FROM usage')


def test_catalog_upgrade_preserves_disabled_sources_and_is_idempotent(store):
    store.execute('INSERT INTO source(id,kind,name,locator,enabled) VALUES(?,?,?,?,?)',('old','ashby','Supabase','supabase',0))
    store.set('sources_seeded',True)
    discovery.seed_sources(store);discovery.seed_sources(store)
    assert store.one('SELECT count(*) n FROM source')['n']==len(discovery.SEED_SOURCES)
    assert store.one("SELECT enabled FROM source WHERE id='old'")['enabled']==0
    store.execute("UPDATE source SET enabled=0 WHERE locator='clickhouse'")
    discovery.seed_sources(store)
    assert not store.one("SELECT enabled FROM source WHERE locator='clickhouse'")['enabled']


@pytest.mark.asyncio
async def test_email_import_queues_one_priority_evaluation(store,monkeypatch):
    monkeypatch.setattr(discovery,'import_url',AsyncMock(return_value={'title':'Backend Engineer','company':'Example','url':'https://example.com/job','location':'Remote US'}))
    worker=Worker(store,None,None,None,None)
    run={'kind':'import','job_id':None,'payload':dump({'url':'https://example.com/job'})}
    await worker.perform(run);await worker.perform(run)
    assert len(store.rows('SELECT * FROM run'))==1
    assert store.claim()['priority']==matching.evaluation_priority({'title':'Backend Engineer','location':'Remote US'})


def test_html_job_alert_preserves_link_targets():
    html='<p>New jobs: <a href="https://jobs.ashbyhq.com/example/123">Backend Engineer</a></p>'
    text=body_text({'mimeType':'text/html','body':{'data':base64.urlsafe_b64encode(html.encode()).decode()}})
    assert 'Backend Engineer' in text and 'https://jobs.ashbyhq.com/example/123' in text


@pytest.mark.asyncio
@pytest.mark.parametrize('workplace,employment,excluded',[('Remote','FullTime',False),('Hybrid','FullTime',True),('OnSite','FullTime',True),('Remote','Contract',True)])
async def test_ashby_preserves_work_arrangement_and_secondary_hiring_locations(monkeypatch,workplace,employment,excluded):
    job={'title':'Backend Engineer','location':'Toronto, Canada','secondaryLocations':[{'location':'Boston','address':{'addressCountry':'USA'}}],'isRemote':True,'workplaceType':workplace,'employmentType':employment,'descriptionPlain':'Python services','jobUrl':'https://jobs.ashbyhq.com/example/123','applyUrl':'https://jobs.ashbyhq.com/example/123/application','compensation':{'compensationTierSummary':'$120,000 - $140,000 USD'}}
    monkeypatch.setattr(discovery,'fetch',AsyncMock(return_value=httpx.Response(200,json={'jobs':[job]})))
    result=(await discovery.fetch_source({'name':'Example','kind':'ashby','locator':'example'}))[0]
    assert 'Boston' in result['location'] and 'USA' in result['location']
    assert '$120,000' in result['description']
    assert bool(matching.hard_exclusion(result,Profile().model_dump()))==excluded


def test_recording_existing_discovery_as_applied_cancels_automation(client):
    store=client.app.state.store
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example','url':'https://example.com/job','status':'matched'})
    store.enqueue('apply',jid)
    response=client.post('/api/jobs',json={'title':'Backend Engineer','company':'Example','url':'https://example.com/job','status':'applied'})
    assert response.status_code==200,response.text
    assert store.job(jid)['submission_state']=='manual'
    assert store.one('SELECT state FROM run')['state']=='cancelled'


def test_source_identifiers_allow_dots_but_not_paths(client):
    assert client.post('/api/sources',json={'kind':'ashby','name':'Example','locator':'example.dev'}).status_code==200
    assert client.post('/api/sources',json={'kind':'ashby','name':'Invalid','locator':'../example'}).status_code==400


@pytest.mark.asyncio
async def test_application_navigation_and_dom_ids(tmp_path,application_site):
    url,handler=application_site;store,jid,doc=prepared_store(tmp_path,url)
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        page=(await browser.session(jid))['page']
        await page.set_content(f'<button id="old">Hidden next time</button><a href="{url}">Apply now</a>')
        await browser.observe(jid)
        await page.locator('#old').evaluate("e=>e.style.display='none'")
        controls=(await browser.observe(jid))['controls']
        assert await page.locator('[data-career-id="c0"]').count()==1
        await browser.action(jid,{'action':'click','target':controls[0]['id']})
        assert store.job(jid)['submission_state']=='none'
        await browser.run(jid)
        assert len(handler.submissions)==1 and store.job(jid)['submission_state']=='confirmed'
    finally: await browser.close()


@pytest.mark.asyncio
async def test_native_validation_does_not_consume_submission_and_cap_is_rechecked(tmp_path,application_site):
    url,handler=application_site;store,jid,doc=prepared_store(tmp_path,url)
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        store.update_job(jid,status='applying',document_id=doc['id'])
        controls=(await browser.observe(jid))['controls'];submit=next(c['id'] for c in controls if c['tag']=='button')
        assert await browser.action(jid,{'action':'submit','target':submit})=='validation'
        assert not store.rows("SELECT * FROM event WHERE kind='submitting'")
        await browser.fill_known(jid,{'controls':controls},Profile(**store.get('profile')))
        await browser.action(jid,{'action':'upload','target':next(c['id'] for c in controls if c['type']=='file'),'value':'resume'})
        prefs=store.get('preferences');prefs['daily_limit']=1;store.set('preferences',prefs)
        other,_=store.upsert_job({'title':'Backend Engineer','company':'Other'})
        store.event('submitting','Earlier application',other)
        with pytest.raises(DailyLimitReached): await browser.action(jid,{'action':'submit','target':submit})
        assert not handler.submissions and store.job(jid)['submission_state']=='none'
    finally: await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('stop',['pause','skip'])
async def test_inflight_model_action_respects_pause_and_skip(tmp_path,application_site,stop):
    url,handler=application_site;store,jid,_=prepared_store(tmp_path,url)
    class InterruptingPlanner(Planner):
        async def decide(self,*args,**kwargs):
            action=await super().decide(*args,**kwargs)
            if stop=='pause': store.set('preferences',{**store.get('preferences'),'paused':True})
            else: store.update_job(jid,status='skipped')
            return action
    browser=BrowserRunner(store,InterruptingPlanner(),Gmail(store),allow_local=True)
    try:
        await browser.run(jid)
        assert not handler.submissions
        assert not store.rows("SELECT * FROM event WHERE kind='document'")
        assert store.job(jid)['status']==('matched' if stop=='pause' else 'skipped')
        assert not store.rows("SELECT * FROM task WHERE kind='browser' AND state='open'")
    finally: await browser.close()


@pytest.mark.asyncio
async def test_embedded_submit_cannot_bypass_journal_and_cover_letter_permission(tmp_path,application_site):
    url,handler=application_site;store,jid,_=prepared_store(tmp_path,url)
    store.set('profile',{**store.get('profile'),'cover_letters':False})
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        page=(await browser.session(jid))['page']
        await page.set_content('<iframe srcdoc="<button>Submit application</button>"></iframe><label>Cover letter<textarea name="cover_letter"></textarea></label><form><input type="password"><button>Submit</button></form>')
        target=page.frame_locator('iframe').get_by_role('button')
        await target.wait_for();box=await target.bounding_box()
        with pytest.raises(ValueError,match='submit action'):
            await browser.action(jid,{'action':'click_xy','x':box['x']+5,'y':box['y']+5},human=True)
        controls=(await browser.observe(jid))['controls']
        letter=next(c for c in controls if c['tag']=='textarea')
        with pytest.raises(ValueError,match='Cover letters are disabled'):
            await browser.action(jid,{'action':'fill','target':letter['id'],'value':'A letter'})
        assert not await browser.final_control(page.locator('form button'),'Submit')
        assert store.job(jid)['submission_state']=='none'
    finally: await browser.close()


@pytest.mark.asyncio
async def test_invalid_unrelated_form_after_post_does_not_allow_retry(tmp_path,application_site):
    url,handler=application_site;handler.confirm=False;handler.invalid_after_submit=True
    store,jid,_=prepared_store(tmp_path,url);browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        await browser.run(jid)
        assert store.job(jid)['submission_state']=='pending' and store.job(jid)['status']=='uncertain'
        with pytest.raises(ValueError,match='previous submission'): await browser.run(jid)
        assert len(handler.submissions)==1
    finally: await browser.close()


@pytest.mark.asyncio
async def test_docx_only_site_ignores_retired_tailored_variant(tmp_path,application_site):
    url,handler=application_site;handler.accept='.docx';store,jid,pdf=prepared_store(tmp_path,url)
    source=store.one('SELECT * FROM document WHERE id=?',(pdf['parent_id'],))
    editable=add_document(store,'Tailored.docx',(store.root/source['path']).read_bytes(),parent=source['id'],purpose='variant')
    variant=add_document(store,'Tailored.pdf',(store.root/pdf['path']).read_bytes(),parent=editable['id'],purpose='variant')
    store.execute('INSERT INTO job_document VALUES(?,?,?,?,?,?)',(jid,variant['id'],source['id'],'approved','[]',now()))
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        await browser.run(jid)
        assert store.job(jid)['submission_state']=='confirmed'
        assert store.job(jid)['document_id']==source['id']
        assert len(handler.submissions)==1
    finally: await browser.close()


@pytest.mark.asyncio
async def test_match_result_cannot_overwrite_manual_application(store):
    store.set('profile',Profile().model_dump())
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example','status':'discovered'})
    async def interrupted(*args):
        store.update_job(jid,status='applied',submission_state='manual')
        return {}
    await matching.evaluate(store,SimpleNamespace(decide=interrupted),jid)
    assert store.job(jid)['status']=='applied'
    assert not store.rows('SELECT * FROM run')


def test_submission_reservation_is_atomic(tmp_path,application_site):
    from concurrent.futures import ThreadPoolExecutor
    url,_=application_site;store,jid,pdf=prepared_store(tmp_path,url)
    store.update_job(jid,document_id=pdf['id'])
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    def reserve():
        try: browser.reserve_submission(jid,url);return True
        except ValueError: return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(lambda _:reserve(),range(2)))==1
    assert len(store.rows("SELECT * FROM event WHERE kind='submitting'"))==1


def test_run_priority_migration_preserves_existing_queue(tmp_path):
    store=Store(tmp_path/'migration')
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example'})
    store.enqueue('evaluate',jid)
    store.execute('ALTER TABLE run DROP COLUMN priority')
    upgraded=Store(store.root)
    assert upgraded.claim()['job_id']==jid


def test_email_send_cannot_be_approved_twice_while_inflight(client,monkeypatch):
    import threading
    store=client.app.state.store
    store.execute('INSERT INTO draft VALUES(?,?,?,?,?,?,?,?,?)',('d1',None,None,'test@example.com','Test','Reviewed text','draft',now(),None))
    started=threading.Event();release=threading.Event();calls=[];responses=[]
    async def sending(self,did):
        calls.append(did);store.execute("UPDATE draft SET state='sending' WHERE id=?",(did,));started.set()
        await asyncio.to_thread(release.wait,3)
        store.execute("UPDATE draft SET state='sent' WHERE id=?",(did,))
    monkeypatch.setattr(Gmail,'send_draft',sending)
    first=threading.Thread(target=lambda:responses.append(client.post('/api/drafts/d1/send')))
    first.start()
    try:
        assert started.wait(3)
        assert client.post('/api/drafts/d1/send').status_code==400
        assert client.put('/api/drafts/d1',json={'body':'Changed'}).status_code==400
    finally: release.set();first.join(5)
    assert calls==['d1'] and responses[0].status_code==200


@pytest.mark.asyncio
async def test_credit_fallback_preserves_pause_during_api_call(store):
    from app.providers import AI,object_schema,STR
    from app.profile import Preferences
    from test_core import FakeCodex
    store.secret('openai_key','test-key')
    store.set('preferences',Preferences(paused=False,model_api='fixture',model_codex='fixture').model_dump())
    def exhausted(request):
        store.set('preferences',{**store.get('preferences'),'paused':True,'daily_limit':2})
        return httpx.Response(429,json={'error':{'code':'credit_balance_exhausted'}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(exhausted)) as http:
        await AI(store,codex=FakeCodex(),client=http).decide('test','test',{},object_schema({'answer':STR}))
    assert store.get('preferences')['paused'] and store.get('preferences')['daily_limit']==2


@pytest.mark.asyncio
async def test_custom_dropdown_options_are_visible_and_selectable(tmp_path,application_site):
    url,_=application_site;store,jid,_=prepared_store(tmp_path,url)
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        page=(await browser.session(jid))['page']
        await page.set_content('''<button role="combobox" aria-label="Country" onclick="document.querySelector('[role=listbox]').hidden=false">Choose country</button><div role="listbox" hidden><div role="option" onclick="document.querySelector('[role=combobox]').textContent=this.textContent;this.parentElement.hidden=true">United States</div></div>''')
        control=next(c for c in (await browser.observe(jid))['controls'] if c['role']=='combobox')
        await browser.action(jid,{'action':'select','target':control['id'],'value':'United States'})
        assert await page.get_by_role('combobox').inner_text()=='United States'
        await page.get_by_role('combobox').click()
        assert any(c['role']=='combobox' and any(o['label']=='United States' for o in c['options']) for c in (await browser.observe(jid))['controls'])
        assert store.job(jid)['answers']['Country']['value']=='United States'
    finally: await browser.close()
