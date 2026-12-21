import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from app.browser import BrowserRunner
from app.knowledge import OPTIONAL_CONTACT, search
from app.mail import Gmail, MODIFY_SCOPE
from app.models import estimate, prices
from app.profile import Profile
from app.store import now,uid
from app.worker import Worker
from test_core import store
from test_application import application_site


def test_challenge_only_failure_requires_complete_known_site_evidence():
    from app.recovery import challenge_only_writes,unfinished_click
    challenge={'url':'https://www.google.com/recaptcha/enterprise/reload','method':'POST'}
    evidence={'url':'https://jobs.ashbyhq.com/example/role','page_text':'Select all squares with bicycles','network_request_count':5,'write_requests':[challenge],'responses':[{'url':challenge['url'],'status':200}]}
    assert challenge_only_writes(evidence)
    assert unfinished_click(evidence)
    telemetry={'url':'https://browser-intake-datadoghq.com/api/v2/rum','method':'POST'}
    assert challenge_only_writes({**evidence,'write_requests':[challenge,telemetry]})
    assert not challenge_only_writes({**evidence,'write_requests':[telemetry]})
    for change in (
        {'error':'TimeoutError'},
        {'url':'https://other.example/form'},
        {'page_text':'Application form'},
        {'write_requests':[]},
        {'write_requests':[challenge,{'url':'https://jobs.ashbyhq.com/api/application.submit','method':'POST'}]},
        {'write_requests':[{'url':'https://www.google.com/recaptcha/enterprise/userverify','method':'POST'}]},
    ):
        assert not challenge_only_writes({**evidence,**change})
    # A sent application with no response cannot fall back to response-only evidence.
    sent={**evidence,'write_requests':[challenge,{'url':'https://jobs.ashbyhq.com/api/application.submit','method':'POST'}]}
    assert unfinished_click(sent) is None


HCHALLENGE='https://api.hcaptcha.com/getcaptcha/00000000-0000-0000-0000-000000000001'
RELOAD='https://www.google.com/recaptcha/enterprise/reload'
ANALYTICS=['https://px.ads.linkedin.com/wa/']*2+['https://b.clarity.ms/collect']
HUMAN="Verifying you're human. If a checkbox appears, tick it, then submit again."


def test_unsent_requires_positive_live_evidence_and_a_complete_write_log():
    from app.recovery import live_submission_block,unfinished_click
    request={'url':HCHALLENGE,'method':'POST'}
    evidence={'stage':'click_returned','url':'https://jobs.lever.co/example/role/apply','page_text':'',
              'network_request_count':3,'write_requests':[request],'responses':[],
              'form_errors':['Please try again. ⚠️']}
    def classify(observation):
        return live_submission_block(observation,{'url':observation['url'],'page_text':'','form_errors':[]})
    assert classify(evidence)=='verification'
    assert live_submission_block(evidence,evidence) is None
    assert unfinished_click(evidence) is None  # No new historical retry rule.
    for change in (
        {'stage':'click_started'}, {'error':'TimeoutError'}, {'observation_error':'PageClosed'},
        {'unreadable_validation_frames':['TimeoutError']}, {'network_request_count':0},
        {'write_requests':None}, {'write_requests':[]}, {'write_requests':[dict(request,method='PUT')]},
        {'form_errors':[]}, {'url':'https://example.org/apply'},
        {'write_requests':[dict(request,url=HCHALLENGE+'/apply')]},
        {'responses':[{'url':'https://jobs.lever.co/submit','status':200}]},
        {'write_requests':[request,dict(request,url='https://jobs.lever.co/submit')]},
        {'page_text':'Thank you for applying!'},
    ):
        assert classify({**evidence,**change}) is None,change
    for field in ('network_request_count','responses','write_requests'):
        assert classify({k:v for k,v in evidence.items() if k!=field}) is None
    custom={**evidence,'url':'https://example.org/careers','form_errors':[],
        'write_requests':[dict(request,url=u) for u in ANALYTICS]}
    assert classify(custom) is None
    assert classify({**custom,'page_text':HUMAN,'write_requests':[]}) is None
    unchanged={**custom,'page_text':HUMAN}
    assert live_submission_block(unchanged,unchanged) is None
    assert live_submission_block(unchanged,{'url':'https://example.org/other'}) is None
    ashby={**custom,'url':'https://jobs.ashbyhq.com/fixture','page_text':'Select all images with bridges',
           'write_requests':[dict(request,url=u) for u in (RELOAD,RELOAD.replace('reload','replaceimage'),'https://browser-intake-datadoghq.com/api/v2/rum')]}
    assert classify(ashby)=='verification'
    assert classify({**ashby,'write_requests':ashby['write_requests']+[dict(request,url='https://jobs.ashbyhq.com/submit')],'network_request_count':4}) is None
    assert classify({**custom,'page_text':HUMAN.replace("'","’")})=='verification'
    assert classify({**custom,'page_text':HUMAN,'write_requests':[dict(request,url='https://b.clarity.ms/other')]}) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('site,message,posts,expected',[
    ('example.org/careers',HUMAN,ANALYTICS,'verification'),
    ('jobs.lever.co/example/role/apply','Please try again. ⚠️',[HCHALLENGE],'verification'),
    ('jobs.ashbyhq.com/fixture','Select all squares with bicycles',[RELOAD],'verification'),
    ('jobs.ashbyhq.com/fixture','Select all squares with bicycles',[RELOAD],'receipt'),
    ('jobs.lever.co/example/role/apply','Please try again. ⚠️',[HCHALLENGE,'/submit'],'uncertain'),
    ('job-boards.greenhouse.io/fixture','Invalid field',ANALYTICS,'retry'),
    ('job-boards.greenhouse.io/fixture','Invalid field',['/submit'],'uncertain'),
    ('jobs.lever.co/example/role/apply','Please try again. ⚠️',[HCHALLENGE,'/submit'],'receipt'),
    ('example.org/careers',HUMAN,ANALYTICS,'late-write'),
    ('example.org/careers','',['/submit'],'page-receipt'),
    ('example.org/careers','',[],'no-write-receipt'),
    ('example.org/careers','',[],'transient-receipt'),
    ('example.org/careers',HUMAN,ANALYTICS,'unclassified-get'),
],ids=['human','lever','ashby','receipt','ambiguous','field','possible-send','late-receipt','late-write','page-receipt','no-write-receipt','transient-receipt','unclassified-get'])
async def test_live_submission_outcome(tmp_path,application_site,monkeypatch,site,message,posts,expected):
    import asyncio
    from app import browser,captcha
    from test_application import prepared_store
    url,handler=application_site;store,jid,doc=prepared_store(tmp_path,url)
    runner=BrowserRunner(store,None,Gmail(store),allow_local=True)
    monkeypatch.setattr(browser,'asyncio',SimpleNamespace(**{**vars(asyncio),'sleep':lambda _:asyncio.sleep(.05)}))
    monkeypatch.setattr(captcha,'solve',AsyncMock(return_value='blocked'))
    runner.complete_email_verification=AsyncMock(return_value=False)
    original_evidence=runner.submission_evidence
    async def evidence_with_receipt(job_id,stage,**kwargs):
        if expected in ('page-receipt','no-write-receipt','transient-receipt') and stage=='click_returned':
            await page.set_content('<p>Thank you for applying!</p>')
        if expected=='unclassified-get' and stage=='click_returned':
            await page.evaluate("fetch('/submit').then(r=>r.status)")
        evidence=await original_evidence(job_id,stage,**kwargs)
        if expected=='transient-receipt' and stage=='click_returned':
            await page.set_content('<p>Home</p>')
        if expected=='receipt' and stage=='click_returned':store.update_job(jid,status='applied',submission_state='confirmed')
        return evidence
    runner.submission_evidence=evidence_with_receipt
    try:
        page=(await runner.session(jid))['page']
        form='<form method="post" action="/submit">' if expected=='page-receipt' else '<form>'
        html=f"""{form}<p role="alert"></p><button type="submit">Submit application</button></form>
            <script>document.querySelector('form').onsubmit=e=>{{
                e.preventDefault();
                for (const url of {json.dumps(posts)}) fetch(url,{{method:'POST'}});
                document.querySelector('p').textContent={json.dumps(message)};
            }}</script>"""
        await page.route('**/*',lambda route:route.fulfill(content_type='text/html',body=html)
                         if route.request.is_navigation_request() else route.fulfill(body='',headers={'Access-Control-Allow-Origin':'*'}))
        await page.goto('https://'+site)
        if expected=='late-write':
            screenshot=runner.record_screen
            async def late_submit(job_id):
                await page.evaluate("fetch('/submit',{method:'POST'}).then(r=>r.status)")
                return await screenshot(job_id)
            runner.record_screen=late_submit
        target=next(c['id'] for c in (await runner.observe(jid))['controls'] if c['tag']=='button')
        store.update_job(jid,document_id=doc['id'])
        result=await runner.action(jid,{'action':'submit','target':target})
        job=store.job(jid)
        if expected in ('uncertain','late-write','no-write-receipt','transient-receipt','unclassified-get'):
            if expected in ('uncertain','late-write'):
                observation=store.one("SELECT details FROM event WHERE kind='submission_observation' ORDER BY created_at DESC LIMIT 1")
                assert json.loads(observation['details'])['write_requests'][-1]['url'].endswith('/submit')
            assert result=='uncertain' and job['status']=='uncertain' and job['submission_state']=='pending'
            assert store.one("SELECT id FROM event WHERE kind='submitting'")
            return
        assert result==('confirmed' if expected=='page-receipt' else 'waiting')
        if expected in ('receipt','page-receipt'):
            assert job['status']=='applied' and job['submission_state']=='confirmed'
            assert not store.rows("SELECT * FROM task WHERE kind IN ('browser','submission_uncertain') AND state='open'")
            return
        assert job['status']=='needs_you' and job['submission_state']=='none'
        assert not handler.submissions
        assert not store.rows("SELECT * FROM event WHERE kind='submitting'")
        task=store.one("SELECT details FROM task WHERE kind='browser' AND state='open'")
        assert json.loads(task['details'])=={'question':'','intervention':expected}
    finally:await runner.close()


@pytest.mark.asyncio
async def test_greenhouse_interest_group_submits_selected_choices_and_preserves_consent(tmp_path,application_site):
    from test_application import prepared_store
    url,handler=application_site;store,jid,doc=prepared_store(tmp_path,url)
    runner=BrowserRunner(store,None,Gmail(store),allow_local=True)
    try:
        page=(await runner.session(jid))['page']
        await page.set_content('''<form method="post" action="/submit"><fieldset><legend>Which kinds of projects are you most excited about working on?</legend><label>Server<input name="question_123[]" value="server" type="checkbox" required checked></label><label>Desktop<input name="question_123[]" value="desktop" type="checkbox" required></label></fieldset><label>Required privacy consent<input name="consent" type="checkbox" required></label><button type="submit">Submit application</button></form>''')
        button=page.locator('button');await runner.repair_checkbox_group(button)
        assert not await page.locator('form').evaluate('e=>e.checkValidity()')
        assert await page.locator('[name=consent]').evaluate('e=>e.required')
        await page.locator('[name=consent]').check()
        target=next(c['id'] for c in (await runner.observe(jid))['controls'] if c['tag']=='button')
        store.update_job(jid,document_id=doc['id'])
        assert await runner.action(jid,{'action':'submit','target':target})=='confirmed'
        assert len(handler.submissions)==1 and b'server' in handler.submissions[0] and b'desktop' not in handler.submissions[0]
    finally:await runner.close()


@pytest.mark.asyncio
async def test_apply_header_is_navigation_even_when_visual_text_says_submit(store,application_site):
    url,_=application_site;jid,_=store.upsert_job({'company':'Fixture','title':'Engineer','url':url})
    runner=BrowserRunner(store,None,Gmail(store),allow_local=True)
    try:
        page=(await runner.session(jid))['page']
        await page.set_content('<button aria-label="Apply" type="button">Submit application</button><form><button type="submit">Submit application</button></form>')
        buttons=page.locator('button')
        assert not await runner.final_control(buttons.nth(0),'Submit application')
        assert await runner.final_control(buttons.nth(1),'Submit application')
    finally:await runner.close()


def test_active_final_verification_is_applying_until_outcome_is_known(store):
    from app import workflow,recovery
    jid,_=store.upsert_job({'company':'Example','title':'Engineer','status':'applying','submission_state':'pending'})
    assert store.one('SELECT '+workflow.GROUP_SQL+' grp FROM job j WHERE id=?',(jid,))['grp']=='applying'
    assert recovery.progress(store,store.job(jid))['summary']=='Completing final verification'
    store.update_job(jid,status='uncertain')
    assert store.one('SELECT '+workflow.GROUP_SQL+' grp FROM job j WHERE id=?',(jid,))['grp']=='unconfirmed'


def test_answer_display_groups_choices_without_changing_history():
    from app.answers import display_answers
    original={
        'Please share your rationale or evidence for the high school performance selections above.':{'value':'SAT 1350','at':1},
        'Rationale or evidence for high school performance selections':{'value':'SAT 1350','at':2,'field_key':'form#school'},
        'Project interests? *: Server':{'value':'true','at':3,'field_key':'form#interests[]_1'},
        'Project interests? *: Cloud':{'value':'Yes','at':4,'field_key':'form#interests[]_2'},
        'Project interests? *: Desktop':{'value':'false','at':5,'field_key':'form#interests[]_3'},
        'Current title':{'value':'Engineer'},'Previous title':{'value':'Engineer'},
        'No':{'value':'No','field_key':'old#unlabeled'},
    }
    result=display_answers(original)
    assert len(original)==8
    assert len(result)==4
    assert result['Project interests?']['value']=='Server; Cloud'
    assert 'Current title' in result and 'Previous title' in result


@pytest.mark.asyncio
async def test_question_options_cannot_come_from_a_different_control(store,application_site):
    url,_=application_site
    jid,_=store.upsert_job({'company':'Fixture','title':'Engineer','url':url})
    runner=BrowserRunner(store,None,Gmail(store),allow_local=True)
    try:
        page=(await runner.session(jid))['page']
        await page.set_content('''<label for="college">School</label><input id="college" role="combobox" aria-controls="colleges"><div id="colleges" role="listbox"><div role="option">Aalto University</div></div><label for="contact">Would you like to opt in to receive WhatsApp messages from Stripe Recruiting?</label><select id="contact"><option value="">Select</option><option>Yes</option><option>No</option></select><label for="unknown">Unknown</label><input id="unknown" role="combobox">''')
        ob=await runner.observe(jid);wrong=next(c['id'] for c in ob['controls'] if c['dom_id']=='college')
        choices=await runner.question_choices(jid,'Would you like to opt in to receive WhatsApp messages from Stripe Recruiting?',wrong)
        assert choices['options']==['Yes','No']
        assert await runner.question_choices(jid,'Unrelated question',wrong)=={}
        assert await runner.question_choices(jid,'Unknown',wrong)=={}
    finally:await runner.close()


@pytest.mark.asyncio
async def test_control_identity_survives_insertion_before_click(store,application_site):
    url,_=application_site;jid,_=store.upsert_job({'company':'Fixture','title':'Engineer','url':url})
    runner=BrowserRunner(store,None,Gmail(store),allow_local=True)
    try:
        page=(await runner.session(jid))['page']
        await page.set_content('<button onclick="window.chosen=true">Continue</button>')
        ob=await runner.observe(jid);target=ob['controls'][0]['id'];element=runner.target(runner.sessions[jid],target)
        await page.evaluate("document.body.insertAdjacentHTML('afterbegin','<input placeholder=New>')")
        await runner.observe(jid)
        await element.click()
        assert await page.evaluate('window.chosen') is True
    finally:await runner.close()


@pytest.mark.asyncio
async def test_optional_messaging_is_declined_without_model_or_user(store,application_site):
    url,_=application_site;jid,_=store.upsert_job({'company':'Stripe','title':'Engineer','url':url})
    store.execute('INSERT INTO answer VALUES(?,?,?,?,?)',(uid(),OPTIONAL_CONTACT,'No. Decline optional messaging subscriptions.','user',now()))
    runner=BrowserRunner(store,None,Gmail(store),allow_local=True)
    try:
        page=(await runner.session(jid))['page']
        await page.set_content('<label for="contact">Would you like to receive WhatsApp messages?</label><select id="contact"><option value="">Select</option><option>Yes</option><option>No</option></select><label><input id="marketing" type="checkbox" checked>Subscribe to marketing newsletters</label>')
        assert await runner.fill_known(jid,await runner.observe(jid),Profile(name='Example Candidate'))
        assert await page.locator('#contact').input_value()=='No'
        assert not await page.locator('#marketing').is_checked()
    finally:await runner.close()


def test_dismissed_followup_stays_dismissed(store):
    jid,_=store.upsert_job({'company':'Example','title':'Engineer','status':'applied','applied_at':now()-86400*20})
    worker=Worker(store,None,None,None,None)
    worker.schedule_followups(now()-86400*7,7)
    store.execute("UPDATE task SET state='done'")
    worker.schedule_followups(now()-86400*7,7)
    assert len(store.rows('SELECT * FROM task'))==1
    assert not store.rows("SELECT * FROM task WHERE state='open'")


def test_daily_cap_allows_continuing_a_role_already_counted(store):
    from app.workflow import queue_feedback
    store.set('preferences',{'paused':False,'daily_limit':1})
    prior,_=store.upsert_job({'company':'Earlier','title':'Engineer'})
    fresh,_=store.upsert_job({'company':'New','title':'Engineer'})
    store.event('submitting','Submission started',prior)
    worker=Worker(store,None,None,None,None)
    assert worker.daily_remaining(prior)>0
    assert worker.daily_remaining(fresh)==0
    assert 'already counts' in queue_feedback(store,'apply',job_id=prior)['message']
    assert 'limit reached' in queue_feedback(store,'apply',job_id=fresh)['message']


@pytest.mark.asyncio
async def test_gmail_labels_backfill_once_and_keep_every_category_in_inbox(store):
    from app.mail import MAIL_LABELS
    assert set(MAIL_LABELS.values())=={'Applications','Confirmation codes','Follow-ups','Rejections','Job alerts'}
    store.set('gmail_organize_enabled',True);store.set('gmail_email','candidate@example.com');store.set('profile',{'email':'candidate@example.com'})
    store.secret('gmail_tokens',{'scope':MODIFY_SCOPE,'access_token':'fixture','expires_at':now()+999})
    jid,_=store.upsert_job({'company':'Example','title':'Engineer'})
    for cat in (*MAIL_LABELS,'other'):
        store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',(cat,'same-thread','recruiter@example.com','Message','Body',now(),jid,cat,'{}',1))
    calls=[]
    def handle(request):
        body=json.loads(request.content) if request.content else {};calls.append((request.url.path,body))
        if request.method=='GET':return httpx.Response(200,json={'labels':[]})
        if request.url.path.endswith('/labels'):return httpx.Response(200,json={'id':body['name']})
        return httpx.Response(204)
    gmail=Gmail(store,httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    assert await gmail.organize()==7
    modifications=[b for p,b in calls if p.endswith('/batchModify')]
    assert {mid for b in modifications for mid in b['ids']}==set(MAIL_LABELS)
    assert all('INBOX' in b['addLabelIds'] and b['removeLabelIds']==[] for b in modifications)
    assert await gmail.organize()==0
    assert len(calls)==11


@pytest.mark.asyncio
async def test_gmail_organization_waits_for_modify_permission(store):
    store.set('gmail_organize_enabled',True)
    gmail=Gmail(store);gmail.request=AsyncMock(side_effect=AssertionError('Must reconnect first'))
    assert gmail.organization_status()['needs_reconnect']
    assert await gmail.organize()==0


@pytest.mark.asyncio
async def test_gmail_reclassification_restores_actionable_mail_to_inbox(store):
    from app.mail import MAIL_LABELS
    store.set('gmail_organize_enabled',True);store.set('gmail_email','candidate@example.com');store.set('profile',{'email':'candidate@example.com'})
    store.secret('gmail_tokens',{'scope':MODIFY_SCOPE,'access_token':'fixture','expires_at':now()+999})
    store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',('msg','thread','recruiter@example.com','Next step','Body',now()-3600,None,'interview',json.dumps({'gmail_label':MAIL_LABELS['receipt']}),1))
    calls=[]
    def handle(request):
        if request.method=='GET':return httpx.Response(200,json={'labels':[{'name':name,'id':name} for name in set(MAIL_LABELS.values())]})
        calls.append(json.loads(request.content));return httpx.Response(204)
    gmail=Gmail(store,httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    assert await gmail.organize()==1
    assert calls==[{'ids':['msg'],'addLabelIds':[MAIL_LABELS['interview'],'INBOX'],'removeLabelIds':[MAIL_LABELS['receipt']]}]


@pytest.mark.asyncio
async def test_source_growth_validates_boards_and_preserves_disabled_sources(store,monkeypatch):
    from app import discovery
    monkeypatch.setattr(discovery,'watchlist_candidates',AsyncMock(return_value=[]))
    store.execute('INSERT INTO source(id,kind,name,locator,enabled) VALUES(?,?,?,?,0)',('old','ashby','Existing','existing'))
    async def fetch(url,**kwargs):
        if '/search_' in url:return httpx.Response(200,json={'hits':[{'title':'Ask HN: Who is hiring?','objectID':'1'}]})
        return httpx.Response(200,json={'text':'https://jobs.ashbyhq.com/existing https:&#x2F;&#x2F;jobs.ashbyhq.com&#x2F;realnew https://jobs.ashbyhq.com/nojobs','children':[]})
    async def board(source):return [{'title':'Software Engineer'}] if source['locator']=='realnew' else []
    monkeypatch.setattr(discovery,'fetch',fetch);monkeypatch.setattr(discovery,'fetch_source',board)
    assert await discovery.expand_sources(store)==1
    assert store.one("SELECT enabled FROM source WHERE id='old'")['enabled']==0
    assert store.one("SELECT enabled FROM source WHERE locator='realnew'")['enabled']==1
    assert not store.one("SELECT id FROM source WHERE locator='nojobs'")
    assert await discovery.expand_sources(store)==0


def test_all_selectable_reasoning_models_have_explicit_prices():
    for model in ('gpt-6.2-astra','gpt-6.2-sol','gpt-6-astra','gpt-6.1-sol','gpt-6.1-terra','gpt-6-sol','gpt-6-luna'):
        assert prices(model) and estimate(model,1000,100)>0
    assert prices('gpt-6.1-sol-2026-10-01')==prices('gpt-6.1-sol')
    assert prices('gpt-6-future') is None
    assert estimate('gpt-4.1',300000,0)==.6
    assert estimate('gpt-6-luna',300000,0)==.06


def test_related_experience_retrieves_existing_linux_and_storage_answers(store):
    for question,answer in [('Standalone services on Linux','At Example Systems I built Python microservices to parse data and maintain our database.'),('Distributed storage experience','I used AWS S3 to hold document objects while PostgreSQL stored metadata, and to buffer data when the database was unavailable.')]:
        store.execute('INSERT INTO answer VALUES(?,?,?,?,?)',(uid(),question,answer,'user',now()))
    assert any('microservices' in f['text'] for f in search(store,'Tell us about your Linux development environments')['evidence'])
    assert any('AWS S3' in f['text'] for f in search(store,'What experience do you have with object storage?')['evidence'])


@pytest.mark.asyncio
async def test_ashby_boolean_buttons_retain_their_question_and_save_the_choice(store,application_site):
    url,_=application_site;jid,_=store.upsert_job({'company':'Fixture','title':'Engineer','url':url})
    runner=BrowserRunner(store,None,Gmail(store),allow_local=True)
    question='Do you require sponsorship?'
    try:
        page=(await runner.session(jid))['page']
        await page.set_content(f'''<div class="ashby-application-form-field-entry" data-field-path="sponsor"><label class="ashby-application-form-question-title">{question}</label><div><button aria-pressed="false" onclick="this.setAttribute('aria-pressed','true')">Yes</button><button aria-pressed="false" onclick="this.setAttribute('aria-pressed','true')">No</button></div></div>''')
        ob=await runner.observe(jid);control=next(c for c in ob['controls'] if c['label']=='No')
        assert control['group_label']==question
        assert (await runner.question_choices(jid,question,control['id']))['options']==['Yes','No']
        await runner.action(jid,{'action':'check','target':control['id'],'value':'true'})
        assert store.job(jid)['answers'][question]['value']=='No'
        assert not store.rows("SELECT * FROM event WHERE kind='submitting'")
    finally:await runner.close()


@pytest.mark.asyncio
async def test_waiting_questions_recheck_changed_facts_once_and_require_sources(store):
    from app.knowledge import revisit_waiting
    store.execute('INSERT INTO answer VALUES(?,?,?,?,?)',(uid(),'Your previous role?','Software Engineer at Example Systems','user',now()))
    jid,_=store.upsert_job({'company':'Example','title':'Engineer','status':'needs_you'})
    store.task('browser','Question','Title?',jid,details={'question':'What was your job title?'})
    ai=SimpleNamespace(decide=AsyncMock(return_value={'answerable':False,'answer':'','sources':[]}))
    assert await revisit_waiting(store,ai)==0
    assert await revisit_waiting(store,ai)==0
    assert ai.decide.await_count==1
    store.execute('INSERT INTO answer VALUES(?,?,?,?,?)',(uid(),'Pet preference','Cats','user',now()))
    assert await revisit_waiting(store,ai)==0
    assert ai.decide.await_count==1
    store.execute("UPDATE answer SET answer='Co-Founder and Software Engineer at Example Systems',updated_at=?",(now(),))
    async def decide(purpose,prompt,payload,*args):return {'answerable':True,'answer':'Co-Founder and Software Engineer','sources':[payload['candidate_evidence']['evidence'][0]['source']]}
    ai.decide=decide
    assert await revisit_waiting(store,ai)==1
    assert store.job(jid)['status']=='matched'
    assert not store.rows("SELECT * FROM task WHERE state='open'")

@pytest.mark.asyncio
@pytest.mark.parametrize('late_receipt,deliver', [(True,True),(True,False),(False,False)])
async def test_paused_one_off_waits_for_site_without_resubmitting(tmp_path,application_site,monkeypatch,late_receipt,deliver):
    from app import captcha
    from test_application import prepared_store
    url,handler=application_site
    db,jid,doc=prepared_store(tmp_path,url)
    db.set('preferences',{**db.get('preferences',{}),'paused':True})
    db.update_job(jid,document_id=doc['id'])
    runner=BrowserRunner(db,None,Gmail(db),allow_local=True)
    monkeypatch.setattr(captcha,'solve',AsyncMock(side_effect=AssertionError))
    try:
        page=(await runner.session(jid))['page']
        await page.set_content("""<form method="post" action="/submit" onsubmit="event.preventDefault();window.clicks=(window.clicks||0)+1">
            <button type="submit">Submit application</button></form>""")
        if deliver:
            await page.evaluate("""document.querySelector('form').addEventListener('submit', e =>
                fetch(e.target.action,{method:'POST',body:new FormData(e.target)}))""")
        target=next(c['id'] for c in (await runner.observe(jid))['controls'] if c['tag']=='button')
        original=runner.confirmed
        checks=[]
        async def observe_receipt(job_id):
            checks.append(job_id)
            if late_receipt and len(checks)==4:
                await page.set_content('<p>Thank you for applying</p>')
            return await original(job_id)
        runner.confirmed=observe_receipt
        result=await runner.action(jid,{'action':'submit','target':target},human=True)
        assert len(handler.submissions)==int(deliver)
        assert len(checks)==(4 if deliver else 9 if late_receipt else 8)
        assert await page.evaluate('window.clicks')==1
        assert db.get('preferences')['paused']
        assert result==('confirmed' if deliver else 'uncertain' if late_receipt else 'validation')
        if late_receipt and not deliver:assert db.job(jid)['submission_state']=='pending'
        captcha.solve.assert_not_awaited()
    finally:await runner.close()
