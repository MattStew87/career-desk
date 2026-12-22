from unittest.mock import AsyncMock

import httpx
import pytest

from app import discovery
from app.browser import BrowserRunner
from app.mail import Gmail
from app.providers import TemporaryProviderError
from test_core import store
from test_application import application_site, prepared_store, submit_without_receipt


@pytest.mark.asyncio
async def test_searchable_dropdown_searches_even_with_initial_options(store, application_site):
    url, handler = application_site
    jid, _ = store.upsert_job({'company':'Fixture','title':'Engineer','url':url})
    runner = BrowserRunner(store, None, Gmail(store), allow_local=True)
    try:
        page = (await runner.session(jid))['page']
        await page.set_content('''<label for="school">School</label>
          <input id="school" role="combobox" aria-expanded="true" aria-controls="schools"
            oninput="setTimeout(()=>{document.querySelector('#schools').innerHTML='<div role=option onclick=pick(this)>Example University</div>'},300)">
          <div id="schools" role="listbox"><div role="option">Aalto University</div></div>
          <script>function pick(e){window.selected=e.textContent;document.querySelector('#school').value=e.textContent;document.querySelector('#schools').remove()}</script>''')
        target = next(c['id'] for c in (await runner.observe(jid))['controls'] if c['dom_id']=='school')
        assert await runner.action(jid, {'action':'select','target':target,'value':'Example University'})=='continue'
        assert await page.evaluate('window.selected')=='Example University'
        assert not handler.submissions
    finally:
        await runner.close()


def greenhouse_job(store):
    return store.upsert_job({'company':'Example','title':'Engineer','status':'matched',
        'source':'greenhouse:example','external_key':'greenhouse:123','url':'https://example.com/careers/123'})[0]


@pytest.mark.asyncio
@pytest.mark.parametrize('status',[404,403,429,503])
async def test_only_authoritative_missing_posting_is_skipped(store,monkeypatch,status):
    jid=greenhouse_job(store)
    endpoint='https://boards-api.greenhouse.io/v1/boards/example/jobs/123'
    response=httpx.Response(status,request=httpx.Request('GET',endpoint))
    monkeypatch.setattr(discovery,'fetch',AsyncMock(side_effect=httpx.HTTPStatusError('HTTP error',request=response.request,response=response)))
    if status==404:
        assert not await discovery.refresh_application_route(store,jid)
        assert store.job(jid)['status']=='skipped'
        assert store.job(jid)['fit']['posting_available'] is False
    else:
        with pytest.raises(TemporaryProviderError):await discovery.refresh_application_route(store,jid)
        assert store.job(jid)['status']=='matched'


@pytest.mark.asyncio
async def test_verified_route_and_pending_submission_protection(store,monkeypatch):
    jid=greenhouse_job(store)
    fetch=AsyncMock(return_value=httpx.Response(200,json={'id':123,'title':'Engineer'}))
    monkeypatch.setattr(discovery,'fetch',fetch)
    assert await discovery.refresh_application_route(store,jid)
    assert store.job(jid)['apply_url']=='https://job-boards.greenhouse.io/embed/job_app?for=example&token=123'
    store.update_job(jid,submission_state='pending')
    fetch.reset_mock()
    assert await discovery.refresh_application_route(store,jid)
    fetch.assert_not_called()


@pytest.mark.asyncio
async def test_posting_identity_mismatch_never_changes_route(store,monkeypatch):
    jid=greenhouse_job(store);old=store.job(jid)['apply_url']
    monkeypatch.setattr(discovery,'fetch',AsyncMock(return_value=httpx.Response(200,json={'id':456,'title':'Different role'})))
    with pytest.raises(discovery.PostingReviewRequired):await discovery.refresh_application_route(store,jid)
    assert store.job(jid)['apply_url']==old


@pytest.mark.asyncio
async def test_repeated_dom_actions_use_screenshot_before_stopping(tmp_path,application_site):
    url,handler=application_site
    store,jid,_=prepared_store(tmp_path,url)
    images=[]
    class Planner:
        async def decide(self,purpose,prompt,payload,schema,*args,**kwargs):
            if kwargs.get('image'):
                images.append(kwargs['image'])
                return {'action':'ask','target':'','value':'','question':'','reason':'The custom control needs repair.'}
            return {'action':'fill','target':payload['page']['controls'][0]['id'],'value':'unchanged','reason':'Fill the control'}
    runner=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        page=(await runner.session(jid))['page']
        await page.set_content('<label for="custom">Custom field</label><input id="custom" value="unchanged">')
        await runner.run(jid)
        assert images and not handler.submissions
        assert store.one("SELECT id FROM event WHERE kind='visual_fallback'")
    finally:await runner.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('case',['closed','unlisted_open','listed_404','blocked','bad_feed','pending_race'])
async def test_ashby_closed_requires_missing_page_and_board_evidence(store,monkeypatch,case):
    number='ce3d5a59-fb8c-482b-bc3f-60e44576c5e0'
    endpoint=f'https://jobs.ashbyhq.com/Example/{number}'
    jid=store.upsert_job({'company':'Example','title':'Engineer','status':'matched',
        'source':'ashby:example','external_key':'ashby:'+number,'url':endpoint})[0]
    store.task('browser','Issue','Job not found',jid)
    store.enqueue('apply',jid)
    async def fetch(url,**kwargs):
        if url==endpoint:
            if case=='unlisted_open':return httpx.Response(200,text='Application form')
            response=httpx.Response(403 if case=='blocked' else 404,request=httpx.Request('GET',url))
            raise httpx.HTTPStatusError('HTTP error',request=response.request,response=response)
        assert url=='https://api.ashbyhq.com/posting-api/job-board/Example'
        if case=='pending_race':store.update_job(jid,submission_state='pending')
        return httpx.Response(200,json={'error':'unavailable'} if case=='bad_feed' else {'jobs':[{'id':number}] if case=='listed_404' else []})
    monkeypatch.setattr(discovery,'fetch',fetch)
    if case in ('blocked','listed_404','bad_feed'):
        with pytest.raises(discovery.PostingReviewRequired if case=='listed_404' else TemporaryProviderError):await discovery.refresh_application_route(store,jid)
    else:
        assert await discovery.refresh_application_route(store,jid)==(case=='unlisted_open')
    if case=='closed':
        assert store.job(jid)['status']=='skipped'
        assert store.job(jid)['fit']['posting_available'] is False
        assert not store.one("SELECT id FROM task WHERE job_id=? AND state='open'",(jid,))
        assert not store.one("SELECT id FROM run WHERE job_id=? AND state='queued'",(jid,))
    else:
        assert store.job(jid)['status']=='matched'
        assert store.one("SELECT id FROM task WHERE job_id=? AND state='open'",(jid,))
        assert store.job(jid)['submission_state']==('pending' if case=='pending_race' else 'none')


def test_saved_greenhouse_receipt_requires_exact_job_and_current_attempt(store):
    from app import recovery
    from app.store import now
    jid=greenhouse_job(store)
    store.update_job(jid,status='uncertain',submission_state='pending')
    store.event('submitting','Started',jid)
    endpoint='https://job-boards.greenhouse.io/example/jobs/123'
    delivery={'write_requests':[{'url':endpoint,'method':'POST'}],'responses':[{'url':endpoint,'status':200}]}
    for url in ['https://example.org/example/jobs/123/confirmation','https://job-boards.greenhouse.io/example/jobs/456/confirmation','https://job-boards.greenhouse.io/example/jobs/123']:
        store.event('submission_observation','Observed',jid,{'stage':'click_returned','url':url,'page_text':'Thanks for applying!','form_errors':[],**delivery})
        assert not recovery.confirm_saved_receipts(store)
    receipt={'stage':'click_returned','url':'https://job-boards.greenhouse.io/embed/job_app/confirmation?for=example&token=123','page_text':'Thanks for applying!','form_errors':[]}
    store.event('submission_observation','Observed',jid,receipt)
    assert not recovery.confirm_saved_receipts(store)
    assert store.job(jid)['submission_state']=='pending'
    store.event('submission_observation','Observed',jid,{**receipt,**delivery})
    assert recovery.confirm_saved_receipts(store)==[jid]
    assert store.job(jid)['submission_state']=='confirmed'
    assert not recovery.confirm_saved_receipts(store)


@pytest.mark.asyncio
@pytest.mark.parametrize('text,pending,expected',[('We received your application.',True,True),('We have received your application.',True,True),('We received your message.',True,False),('Thanks for applying!',True,True),('Thanks for visiting!',True,False),('Thanks for applying!',False,False)])
async def test_receipt_wording_requires_a_submission(tmp_path,application_site,text,pending,expected,monkeypatch):
    url,handler=application_site
    store,jid,doc=prepared_store(tmp_path,url)
    store.update_job(jid,document_id=doc['id'])
    runner=BrowserRunner(store,None,Gmail(store),allow_local=True)
    try:
        page=(await runner.session(jid))['page']
        if pending:await submit_without_receipt(runner,jid,handler,monkeypatch)
        assert len(handler.submissions)==int(pending)
        await page.set_content('<h1>'+text+'</h1>')
        assert await runner.confirmed(jid)==expected
    finally:await runner.close()


@pytest.mark.asyncio
async def test_renamed_posting_requires_identical_full_description(store,monkeypatch):
 jid=greenhouse_job(store);store.update_job(jid,description='<p>Same complete role description.</p>')
 monkeypatch.setattr(discovery,'fetch',AsyncMock(return_value=httpx.Response(200,json={'id':123,'title':'Renamed Engineer','content':'<div>Same complete role description.</div>'})))
 assert await discovery.refresh_application_route(store,jid)
 assert store.job(jid)['title']=='Renamed Engineer'
 monkeypatch.setattr(discovery,'fetch',AsyncMock(return_value=httpx.Response(200,json={'id':123,'title':'Another role','content':'Different responsibilities.'})))
 with pytest.raises(discovery.PostingReviewRequired):await discovery.refresh_application_route(store,jid)
 assert store.job(jid)['title']=='Renamed Engineer'


@pytest.mark.asyncio
async def test_long_answer_observation_preserves_word_count(store,application_site):
 url,_=application_site;jid,_=store.upsert_job({'company':'Fixture','title':'Engineer','url':url})
 runner=BrowserRunner(store,None,Gmail(store),allow_local=True)
 try:
  page=(await runner.session(jid))['page'];await page.set_content('<label>Motivation<textarea></textarea></label>')
  answer=' '.join('experience'+str(i) for i in range(250))
  await page.locator('textarea').fill(answer)
  control=next(c for c in (await runner.observe(jid))['controls'] if c['tag']=='textarea')
  assert control['value']==answer and control['word_count']==250 and control['value_length']==len(answer)
 finally:await runner.close()


@pytest.mark.parametrize('invalid',[None,'wrong_job','wrong_board','no_success','no_write','newer_attempt','form_error'])
def test_saved_ashby_receipt_requires_exact_job_success_and_write(store,invalid):
 from app import recovery
 from app.store import now
 jid,_=store.upsert_job({'company':'Example','title':'Engineer','source':'ashby:example','external_key':'ashby:12345678-1234-1234-1234-123456789abc','status':'uncertain','submission_state':'pending'})
 store.event('submitting','Started',jid)
 evidence={'stage':'click_returned','url':'https://jobs.ashbyhq.com/example/12345678-1234-1234-1234-123456789abc/application','page_text':'Overview\nApplication\nSuccess\nWe received your application.','form_errors':[], 'responses':[{'url':'https://jobs.ashbyhq.com/api/non-user-graphql','status':200}]}
 if invalid=='wrong_job':evidence['url']=evidence['url'].replace('789abc','789abd')
 if invalid=='wrong_board':evidence['url']=evidence['url'].replace('/example/','/other/')
 if invalid=='no_success':evidence['page_text']='We received your application.'
 if invalid=='no_write':evidence['responses']=[]
 if invalid=='form_error':evidence['form_errors']=['Required field']
 store.event('submission_observation','Observed',jid,evidence)
 if invalid=='newer_attempt':store.execute("UPDATE event SET created_at=? WHERE kind='submitting' AND job_id=?",(now()+60,jid))
 assert recovery.confirm_saved_receipts(store)==([] if invalid else [jid])
 assert store.job(jid)['submission_state']==('pending' if invalid else 'confirmed')


@pytest.mark.asyncio
async def test_visible_retry_has_private_display_isolated_contexts_and_cleanup(store):
 from app.application_display import ApplicationDisplay
 from playwright.async_api import async_playwright
 display=ApplicationDisplay(store.root/'browsers');browser=None
 async with async_playwright() as p:
  try:
   env=await display.start();directory=display.directory
   assert await display.start()==env
   browser=await p.chromium.launch(executable_path='/usr/bin/google-chrome',headless=False,chromium_sandbox=True,env=env)
   first=await browser.new_context();second=await browser.new_context()
   await first.add_cookies([{'name':'applicant','value':'one','url':'https://example.com'}])
   assert not await second.cookies()
   page=await first.new_page();await page.set_content('<h1>Success</h1>')
   assert await page.locator('h1').inner_text()=='Success'
  finally:
   if browser:await browser.close()
   process=display.process
   await display.close()
   assert process.returncode is not None
   assert not directory.exists()


@pytest.mark.asyncio
async def test_observation_ignores_hidden_challenge_frames(store,application_site):
 url,_=application_site;jid,_=store.upsert_job({'company':'Fixture','title':'Engineer','url':url})
 runner=BrowserRunner(store,None,Gmail(store),allow_local=True)
 try:
  page=(await runner.session(jid))['page']
  await page.set_content('<h1>Application</h1><iframe hidden srcdoc="<body>Hidden challenge payload</body>"></iframe><iframe srcdoc="<label>Visible answer<input></label>"></iframe>')
  await page.wait_for_timeout(100)
  observation=await runner.observe(jid)
  assert 'Hidden challenge payload' not in observation['text']
  assert 'Visible answer' in observation['text']
  assert any(c['label']=='Visible answer' for c in observation['controls'])
 finally:await runner.close()


def test_visible_fallback_requires_unsent_evidence_and_keeps_retry_cap(store):
 from app import recovery
 jid,_=store.upsert_job({'company':'Example','title':'Engineer','url':'https://jobs.ashbyhq.com/example/id','status':'needs_you'})
 evidence={'stage':'click_returned','form_errors':["We couldn't submit your application. Your application submission was flagged as possible spam. If you believe this was a mistake, please submit your application again."]}
 store.event('submission_observation','Observed',jid,evidence)
 assert recovery.schedule_restart(store,jid,'Recover')
 assert recovery.state(store,jid)['browser_mode']=='visible'
 state=recovery.state(store,jid);state.update(fresh=False,restarts=recovery.MAX_RESTARTS);store.set('recovery:'+jid,state)
 store.update_job(jid,status='needs_you')
 assert not recovery.schedule_restart(store,jid,'No extra attempts')
 store.update_job(jid,status='uncertain',submission_state='pending')
 store.event('submission_observation','Ambiguous response',jid,{'stage':'click_returned','page_text':'Application form'})
 assert not recovery.restart_after_repair(store,jid,'Never bypass an ambiguous submission')


@pytest.mark.asyncio
async def test_account_consent_is_not_an_application_submission(store,application_site):
 url,_=application_site;jid,_=store.upsert_job({'company':'Fixture','title':'Engineer','url':url})
 runner=BrowserRunner(store,None,Gmail(store),allow_local=True)
 try:
  page=(await runner.session(jid))['page']
  await page.set_content('<div class="candidateAuthV2Modal-example"><button aria-label="Close candidate authentication modal"></button><button id="consent">Submit</button><button id="application">Submit application</button></div><button id="outside">Submit</button>')
  assert not await runner.final_control(page.locator('#consent'),'Submit')
  assert await runner.final_control(page.locator('#application'),'Submit application')
  assert await runner.final_control(page.locator('#outside'),'Submit')
  await page.route('https://apply.aarp.org/careers/apply',lambda route:route.fulfill(content_type='text/html',body='<h1>Profile Bootstrapping</h1><div role="dialog">Create your profile<button>Submit</button></div>'))
  await page.goto('https://apply.aarp.org/careers/apply')
  assert not await runner.final_control(page.locator('button'),'Submit')
  await page.locator('h1').evaluate('e=>e.textContent="Engineer application"')
  assert await runner.final_control(page.locator('button'),'Submit')
 finally:await runner.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('sender,domain,company,expected',[
 ('AARP Careers <confirm@eightfold.ai>','apply.aarp.org','AARP','123456'),
 ('Other Careers <confirm@eightfold.ai>','apply.aarp.org','AARP',None),
 ('AARP Careers <confirm@eightfold.ai.attacker.test>','apply.aarp.org','AARP',None),
 ('AARP Careers <confirm@eightfold.ai>','other.example','AARP',None),
 ('Lumen Technologies Careers <confirm@eightfold.ai>','careers.lumen.com','Lumen Technologies','123456'),
 ('Other Careers <confirm@eightfold.ai>','careers.lumen.com','Lumen Technologies',None),
 ('Lumen Technologies Careers <confirm@eightfold.ai.attacker.test>','careers.lumen.com','Lumen Technologies',None),
 ('Lumen Technologies Careers <confirm@eightfold.ai>','other.example','Lumen Technologies',None)])
async def test_branded_portal_verification_requires_exact_issuer_and_employer(store,sender,domain,company,expected):
 from app.store import now
 gmail=Gmail(store);gmail.sync=AsyncMock()
 store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',('code','thread',sender,'Verify your email','Email Verification: 123456',now(),None,'verification','{}',1))
 assert await gmail.verification_code(domain,now()-60,company)==expected


@pytest.mark.asyncio
async def test_otp_action_fills_split_account_code_without_application_reservation(store,application_site):
 url,_=application_site;jid,_=store.upsert_job({'company':'Fixture','title':'Engineer','url':url})
 gmail=Gmail(store);gmail.verification_code=AsyncMock(return_value='123456')
 runner=BrowserRunner(store,None,gmail,allow_local=True)
 try:
  page=(await runner.session(jid))['page']
  await page.set_content('<p>Check your email. Enter the code below.</p>'+''.join(f'<input maxlength="1" aria-label="Please enter OTP character {i}">' for i in range(1,7)))
  target=(await runner.observe(jid))['controls'][0]['id']
  assert await runner.action(jid,{'action':'otp','target':target})=='continue'
  assert await page.locator('input').evaluate_all('(es)=>es.map(e=>e.value).join(\"\")')=='123456'
  assert all(c['value']=='[redacted]' for c in (await runner.observe(jid))['controls'])
  assert store.job(jid)['submission_state']=='none'
  assert not store.rows("SELECT id FROM event WHERE kind='submitting'")
 finally:await runner.close()


@pytest.mark.asyncio
async def test_explicit_server_validation_continues_same_form_with_bounded_corrections(tmp_path,application_site,monkeypatch):
 from app import captcha
 url,_=application_site;store,jid,doc=prepared_store(tmp_path,url)
 runner=BrowserRunner(store,None,Gmail(store),allow_local=True)
 monkeypatch.setattr(captcha,'solve',AsyncMock(return_value='blocked'))
 runner.complete_email_verification=AsyncMock(return_value=False)
 try:
  page=(await runner.session(jid))['page'];store.update_job(jid,document_id=doc['id'])
  await page.route('**/validate',lambda route:route.fulfill(status=400,body='Rejected'))
  await page.set_content('''<form onsubmit="event.preventDefault();fetch('/validate',{method:'POST'});document.querySelector('[role=alert]').textContent='Your form needs corrections. Missing entry for required field: Sponsorship'"><p role="alert"></p><button>Submit application</button></form>''')
  target=(await runner.observe(jid))['controls'][0]['id']
  for expected in ('validation','validation','waiting'):
   assert await runner.action(jid,{'action':'submit','target':target})==expected
   assert store.job(jid)['submission_state']=='none'
  assert runner.sessions[jid]['server_corrections']==3
  assert store.job(jid)['status']=='needs_you'
  assert len(store.rows("SELECT id FROM event WHERE kind='submission_rejected'"))==3
 finally:await runner.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('main_hangs',[True,False])
async def test_hung_frame_cannot_stall_an_application_indefinitely(store,main_hangs):
 import asyncio
 from types import SimpleNamespace
 from app.browser import BrowserTimeout
 async def hangs(*args):await asyncio.Event().wait()
 main=SimpleNamespace(evaluate=AsyncMock(side_effect=hangs) if main_hangs else AsyncMock(side_effect=[{'text':'Application','controls':[]},[]]))
 child=SimpleNamespace(frame_element=AsyncMock(return_value=SimpleNamespace(is_visible=AsyncMock(return_value=True))),evaluate=AsyncMock(side_effect=hangs))
 page=SimpleNamespace(main_frame=main,frames=[main] if main_hangs else [main,child],url='https://example.com/apply',is_closed=lambda:False)
 runner=BrowserRunner(store,None,Gmail(store));runner.session=AsyncMock(return_value={'page':page})
 if main_hangs:
  with pytest.raises(BrowserTimeout):await asyncio.wait_for(runner.observe('fixture'),10)
 else:
  assert (await asyncio.wait_for(runner.observe('fixture'),10))['text']=='Application'


@pytest.mark.asyncio
async def test_employer_application_limit_is_not_uncertain_or_retried(tmp_path,application_site,monkeypatch):
 from app import captcha,recovery
 url,_=application_site;store,jid,doc=prepared_store(tmp_path,url)
 runner=BrowserRunner(store,None,Gmail(store),allow_local=True)
 monkeypatch.setattr(captcha,'solve',AsyncMock(return_value='blocked'))
 runner.complete_email_verification=AsyncMock(return_value=False)
 try:
  page=(await runner.session(jid))['page'];store.update_job(jid,document_id=doc['id'])
  await page.route('**/validate',lambda route:route.fulfill(status=400,body='Rejected'))
  await page.set_content('''<form onsubmit="event.preventDefault();fetch('/validate',{method:'POST'});document.querySelector('[role=alert]').textContent=&quot;We couldn't submit your application. ElevenLabs has a 90 days cooling time after two applications.&quot;"><p role="alert"></p><button>Submit application</button></form>''')
  target=(await runner.observe(jid))['controls'][0]['id']
  assert await runner.action(jid,{'action':'submit','target':target})=='waiting'
  assert store.job(jid)['submission_state']=='none'
  assert store.job(jid)['status']=='needs_you'
  assert store.one("SELECT title FROM task WHERE job_id=? AND state='open'",(jid,))['title']=='Employer application limit'
  assert recovery.schedule_restart(store,jid,'Retry') is False
  assert recovery.restart_after_repair(store,jid,'Retry') is False
  assert not recovery.employer_application_limit({'form_errors':['Please review our 90 days cooling time after two applications']})
 finally:await runner.close()


@pytest.mark.asyncio
async def test_radio_answers_without_group_labels_keep_the_actual_question(store,application_site):
 url,_=application_site;jid,_=store.upsert_job({'company':'Fixture','title':'Engineer','url':url})
 runner=BrowserRunner(store,None,Gmail(store),allow_local=True)
 try:
  page=(await runner.session(jid))['page']
  await page.set_content('<label>Yes<input type="radio" name="age"></label><label>Yes<input type="radio" name="authorization"></label>')
  controls=(await runner.observe(jid))['controls']
  for c,q in zip(controls,['Are you 18 or older?','Are you authorized to work?']):
   await runner.action(jid,{'action':'check','target':c['id'],'value':'true','question':q,'fact_sources':['profile']})
  answers=store.job(jid)['answers']
  assert answers['Are you 18 or older?']['value']=='Yes'
  assert answers['Are you authorized to work?']['value']=='Yes'
  assert 'Yes' not in answers
 finally:await runner.close()


@pytest.mark.asyncio
async def test_submission_evidence_survives_a_hung_child_frame(store):
 import asyncio
 from types import SimpleNamespace
 async def hangs(*args):await asyncio.Event().wait()
 main=SimpleNamespace(evaluate=AsyncMock(return_value=['Required answer missing']))
 child=SimpleNamespace(frame_element=AsyncMock(return_value=SimpleNamespace(is_visible=AsyncMock(return_value=True))),evaluate=AsyncMock(side_effect=hangs))
 runner=BrowserRunner(store,None,Gmail(store))
 jid=greenhouse_job(store)
 runner.sessions[jid]={'page':SimpleNamespace(main_frame=main,frames=[main,child])}
 runner.observe=AsyncMock(return_value={'url':'https://example.com/apply','text':'Application'})
 evidence=await asyncio.wait_for(runner.submission_evidence(jid,'before_click'),6)
 assert evidence['form_errors']==['Required answer missing']
 assert evidence['unreadable_validation_frames']==['TimeoutError']
 assert store.one("SELECT id FROM event WHERE job_id=? AND kind='submission_observation'",(jid,))


def test_only_complete_aged_verification_log_can_release_pending(store):
 from app import recovery
 from app.store import now,dump
 jid=greenhouse_job(store);store.update_job(jid,status='uncertain',submission_state='pending')
 evidence={'stage':'click_returned','error':'','url':'https://jobs.ashbyhq.com/example/posting/application','page_text':'Select all images with buses','write_requests':[{'url':'https://www.recaptcha.net/recaptcha/enterprise/reload','method':'POST'},{'url':'https://www.recaptcha.net/recaptcha/enterprise/userverify','method':'POST'}]}
 store.event('submission_observation','Observed',jid,evidence)
 event=store.one("SELECT * FROM event WHERE kind='submission_observation'")
 store.set('gmail_synced',now())
 assert not recovery.recover_verification_blocks(store)  # Too fresh.
 store.execute('UPDATE event SET created_at=? WHERE id=?',(now()-180,event['id']))
 unsafe={**evidence,'write_requests':evidence['write_requests']+[{'url':'https://jobs.ashbyhq.com/api/non-user-graphql','method':'POST'}]}
 store.execute('UPDATE event SET details=? WHERE id=?',(dump(unsafe),event['id']))
 assert not recovery.recover_verification_blocks(store)
 store.execute('UPDATE event SET details=? WHERE id=?',(dump(evidence),event['id']))
 assert recovery.recover_verification_blocks(store)==[jid]
 assert store.job(jid)['submission_state']=='none' and store.job(jid)['status']=='needs_you'
 assert store.one("SELECT id FROM task WHERE kind='browser' AND state='open'")


@pytest.mark.parametrize('error',['','ProviderUnavailable: Selected model is at capacity. Please try a different model.'])
def test_verification_only_log_allows_known_replay_telemetry_and_capacity_error(error):
 from app import recovery
 evidence={'error':error,'url':'https://jobs.ashbyhq.com/example/job/application','page_text':'Select all squares with stairs','write_requests':[{'url':'https://www.recaptcha.net/recaptcha/enterprise/userverify','method':'POST'},{'url':'https://browser-intake-datadoghq.com/api/v2/replay','method':'POST'}]}
 assert recovery.challenge_only_writes(evidence,include_verification=True)
 assert not recovery.challenge_only_writes({**evidence,'error':'TimeoutError: request timed out'},include_verification=True)
 assert not recovery.challenge_only_writes({**evidence,'write_requests':evidence['write_requests']+[{'url':'https://jobs.ashbyhq.com/api/non-user-graphql','method':'POST'}]},include_verification=True)
 assert not recovery.challenge_only_writes({**evidence,'write_requests':evidence['write_requests']+[{'url':'https://browser-intake-datadoghq.com/unknown','method':'POST'}]},include_verification=True)


@pytest.mark.asyncio
@pytest.mark.parametrize('same_posting',[True,False])
async def test_prime_route_uses_only_the_published_same_posting_link(store,monkeypatch,same_posting):
 number='5366fc55-df00-4c2c-b389-8850a9393840'
 original='https://primeintellect.one/careers/'+number
 target='https://jobs.ashbyhq.com/PrimeIntellect/'+(number if same_posting else '07f6f7bc-5f5b-4565-8897-9876763198dd')+'/application'
 jid,_=store.upsert_job({'company':'Prime Intellect','title':'Engineer','url':original,'apply_url':original,'status':'matched'})
 response=httpx.Response(200,text=f'<a href="{target}">Continue on Ashby</a>',request=httpx.Request('GET',original))
 monkeypatch.setattr(discovery,'fetch',AsyncMock(return_value=response))
 assert await discovery.refresh_application_route(store,jid)
 assert store.job(jid)['apply_url']==(target if same_posting else original)


def test_review_dialog_cannot_release_an_actual_submission():
 from app import recovery
 evidence={'url':'https://posthog.com/careers/sample-role','error':'','form_errors':[],
  'page_text':'Submit your application?\nYou cannot edit your answers after you submit. Check them before you continue.\nKeep editing\nSubmit application',
  'write_requests':[{'url':'https://internal-c.posthog.com/i/v0/e/','method':'POST'}]}
 assert recovery.confirmation_step(evidence)
 assert not recovery.confirmation_step({**evidence,'write_requests':evidence['write_requests']+[{'url':'https://posthog.com/api/apply','method':'POST'}]})
 assert not recovery.confirmation_step({**evidence,'write_requests':None})
 assert not recovery.confirmation_step({**evidence,'error':'TimeoutError'})
 assert not recovery.confirmation_step({**evidence,'url':'https://example.com/careers/engineer'})


@pytest.mark.asyncio
@pytest.mark.parametrize('recipient,expected',[('candidate@example.test','123456'),('other@example.test',None)])
async def test_branded_code_requires_the_application_recipient(store,recipient,expected):
 import json
 from app.store import now
 store.set('profile',{'email':'candidate@example.test'})
 gmail=Gmail(store);gmail.sync=AsyncMock();gmail.request=AsyncMock()
 details=json.dumps({'to':recipient})
 store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',('code','thread','Lumen Technologies Careers <confirm@eightfold.ai>','Verify your email','Email Verification: 123456',now(),None,'verification',details,1))
 assert await gmail.verification_code('careers.lumen.com',now()-60,'Lumen Technologies')==expected
 gmail.request.assert_not_awaited()
 assert await gmail.verification_code('careers.lumen.com',now()+1,'Lumen Technologies') is None


@pytest.mark.asyncio
async def test_branded_code_reads_recipient_header_when_old_mail_lacks_it(store):
 from app.store import now
 store.set('profile',{'email':'candidate@example.test'})
 gmail=Gmail(store);gmail.sync=AsyncMock()
 gmail.request=AsyncMock(return_value=httpx.Response(200,json={'payload':{'headers':[{'name':'To','value':'candidate@example.test'}]}},request=httpx.Request('GET','https://gmail.googleapis.com/messages/code')))
 store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',('code','thread','Lumen Technologies Careers <confirm@eightfold.ai>','Verify your email','Email Verification: 123456',now(),None,'verification','{}',1))
 assert await gmail.verification_code('careers.lumen.com',now()-60,'Lumen Technologies')=='123456'
 assert await gmail.verification_code('careers.lumen.com',now()-60,'Lumen Technologies')=='123456'
 gmail.request.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('repeated',[False,True])
async def test_invalid_fact_source_gets_one_replan_without_invalid_field_write(tmp_path,monkeypatch,repeated):
 from app.browser import FactSourceRejected
 from test_quick_apply import fixture_browser,NativePlanner,LINKEDIN
 class SourcePlanner(NativePlanner):
  def __init__(self):super().__init__();self.rejected=0;self.saw_refresh=False
  async def decide(self,purpose,instructions,payload,schema,*args,**kwargs):
   controls=payload['page']['controls']
   self.saw_refresh|=any(v['action']=='refresh_evidence' for v in payload['recent_actions'])
   if not any(c['label']=='Easy Apply' for c in controls):
    field=next((c for c in controls if c['tag']=='input' and c['type'] not in ('file','checkbox') and not c['value']),None)
    if field:
     values={'first':('Example','profile:name'),'last':('Candidate','profile:name'),'email':('candidate@example.com','profile:email')}
     value,source=values[field['name']]
     if self.rejected<(2 if repeated else 1):source='answer:not-current';self.rejected+=1
     return {'action':'fill','target':field['id'],'value':value,'question':field['label'],'reason':'Use supported identity','fact_sources':[source],'x':0,'y':0}
   return await super().decide(purpose,instructions,payload,schema,*args,**kwargs)
 store,jid,runner,requests=await fixture_browser(tmp_path,monkeypatch,LINKEDIN)
 planner=SourcePlanner();runner.ai=planner;runner.fill_known=AsyncMock(return_value=False)
 try:
  if repeated:
   with pytest.raises(FactSourceRejected):await runner.run(jid)
   assert store.job(jid)['submission_state']=='none'
   assert not any(method=='POST' for method,_,_ in requests)
   assert await runner.sessions[jid]['page'].locator('input[name=first]').input_value()==''
  else:
   await runner.run(jid)
   assert store.job(jid)['submission_state']=='confirmed'
   assert sum(method=='POST' for method,_,_ in requests)==1
  assert planner.saw_refresh and planner.rejected==(2 if repeated else 1)
 finally:await runner.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('host,expected',[('www.paycomonline.net',{'legal','email','continue'}),('other.example',set())])
async def test_paycom_visible_modal_ignores_only_contradictory_aria_hidden(store,host,expected):
 from app.browser import OBSERVE_JS
 runner=BrowserRunner(store,None,Gmail(store));await runner.start()
 try:
  context=await runner.browser.new_context();page=await context.new_page()
  html='''<input id="background" aria-hidden="true"><div role="dialog" aria-modal="true" style="position:fixed;top:80px;left:100px;width:500px;padding:20px;background:white"><div aria-hidden="true"><label>Legal First Name<input id="legal"></label><label>Email<input id="email"></label><button id="continue">Continue</button><input id="disabled" disabled><div inert><input id="inert"></div><input id="offscreen" style="position:absolute;left:-4000px"><input id="hidden" style="display:none"><div style="position:relative;width:240px;height:40px"><input id="covered" style="width:220px;height:35px"><div style="position:absolute;inset:0;z-index:10">Overlay</div></div></div></div><div role="dialog" aria-modal="true" aria-hidden="true" style="position:fixed;left:800px"><input id="inactive"></div>'''
  await page.route('**/*',lambda route:route.fulfill(content_type='text/html',body=html))
  await page.goto('https://'+host+'/form')
  observation=await page.evaluate(OBSERVE_JS)
  assert {c['dom_id'] for c in observation['controls']}==expected
 finally:await runner.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('case',['confirmed','condition_label','other_job','no','extra_terms','missing','uncited','stale'])
async def test_duties_attestation_reuses_only_current_same_job_user_confirmation(store,case):
 from app.browser import validate_reuse,DUTIES_ATTESTATION,QuestionReviewRequired,FactSourceRejected
 from app.answers import save_clean
 from types import SimpleNamespace
 jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example'})
 question='Have you reviewed the job description for the Backend Engineer role and can you perform its essential duties with or without reasonable accommodation?'
 answer='No' if case=='no' else 'Yes';aid=save_clean(store,question,answer)
 resolution={'question':question,'answer':answer,'sources':['answer:'+aid]}
 store.set('question_resolution:'+jid,{} if case=='missing' else resolution)
 if case=='other_job':
  jid,_=store.upsert_job({'title':'Other role','company':'Other'})
  store.set('question_resolution:'+jid,resolution)
 control={'tag':'button','type':'button','label':answer,'group_label':DUTIES_ATTESTATION,'conditions':['I authorize a background check.'] if case=='extra_terms' else []}
 if case=='condition_label':control.update(group_label='',conditions=[DUTIES_ATTESTATION])
 element=SimpleNamespace(evaluate=AsyncMock(return_value=control))
 source='profile:name' if case=='uncited' else 'answer:not-current' if case=='stale' else 'answer:'+aid
 action={'fact_sources':[source]}
 if case in ('confirmed','condition_label'):await validate_reuse(store,element,action,answer,job_id=jid)
 else:
  error=FactSourceRejected if case in ('uncited','stale') else QuestionReviewRequired
  with pytest.raises(error) as caught:await validate_reuse(store,element,action,answer,job_id=jid)
  if case=='extra_terms':assert 'background check' in caught.value.question


@pytest.mark.asyncio
async def test_question_review_is_exposed_as_an_answer_instead_of_agent_issue(tmp_path,monkeypatch):
 from app.browser import QuestionReviewRequired
 from test_quick_apply import fixture_browser,LINKEDIN
 store,jid,runner,requests=await fixture_browser(tmp_path,monkeypatch,LINKEDIN)
 original=runner.action
 async def action(job_id,value,**kwargs):
  if value['action']=='upload':raise QuestionReviewRequired('Confirm the exact personal statement for this role.')
  return await original(job_id,value,**kwargs)
 runner.action=action
 try:
  await runner.run(jid)
  task=store.one("SELECT details FROM task WHERE kind='browser' AND state='open'")
  import json
  assert json.loads(task['details'])['question']=='Confirm the exact personal statement for this role.'
  assert store.job(jid)['submission_state']=='none'
  assert not any(method=='POST' for method,_,_ in requests)
 finally:await runner.close()


@pytest.mark.asyncio
async def test_ashby_yes_description_uses_exact_saved_resolution_once(store):
 from app.browser import BrowserRunner,DUTIES_ATTESTATION
 from app.answers import save_clean
 from app.profile import Profile
 jid,_=store.upsert_job({'title':'Backend Engineer','company':'Example'})
 aid=save_clean(store,DUTIES_ATTESTATION,'Yes')
 store.set('question_resolution:'+jid,{'question':'Yes\n'+DUTIES_ATTESTATION,'answer':'Yes','sources':['answer:'+aid]})
 runner=BrowserRunner(store,None,None)
 runner.sessions[jid]={'busy':True}
 runner.action=AsyncMock(return_value='continue')
 control={'tag':'button','type':'button','label':'Yes','group_label':'','conditions':[DUTIES_ATTESTATION],'id':'0:c1','value':'','disabled':False}
 for _ in range(2):
  await runner.fill_known(jid,{'controls':[control]},Profile())
 runner.action.assert_awaited_once_with(jid,{'action':'click','target':'0:c1','value':'Yes','fact_sources':['answer:'+aid]})
