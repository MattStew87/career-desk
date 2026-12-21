import asyncio
import json
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

import pytest
from docx import Document

from app.browser import BrowserRunner
from app.documents import add_document,delete_document,to_pdf
from app.mail import Gmail
from app.profile import Preferences,Profile
from app.providers import TemporaryProviderError
from app.store import Store,uid,now


@pytest.fixture
def application_site():
    class Handler(BaseHTTPRequestHandler):
        submissions=[]
        confirm=True
        invalid_after_submit=False
        accept=""
        verify_email=False
        verify_prompt="A verification code was sent to your email."
        verify_before_apply=False
        verifications=[]
        logins=[]
        def log_message(self,*args): pass
        def do_GET(self):
            page='''<!doctype html><html><body><h1>Backend Engineer application</h1><form method="post" action="/submit" enctype="multipart/form-data"><label>First name<input name="first" required></label><label>Last name<input name="last" required></label><label>Email<input type="email" name="email" required></label><label>Resume<input type="file" name="resume" required></label><button type="submit">Submit application</button></form></body></html>'''
            page=page.replace('name="resume" required',f'name="resume" accept="{self.accept}" required')
            if self.verify_before_apply and self.path=='/apply':
                page='<p>We emailed you a sign-in code. Check your inbox.</p><form method="post" action="/login"><label>Code<input name="code" autocomplete="one-time-code"></label><button type="submit">Verify email</button></form>'
            self.send_response(200);self.send_header('Content-Type','text/html');self.end_headers();self.wfile.write(page.encode())
        def do_POST(self):
            if self.path=='/login':
                self.logins.append(self.rfile.read(int(self.headers['Content-Length'])))
                self.send_response(303);self.send_header('Location','/verified');self.end_headers();return
            if self.path=='/verify':
                self.verifications.append(self.rfile.read(int(self.headers['Content-Length'])))
                self.send_response(200);self.send_header('Content-Type','text/html');self.end_headers()
                self.wfile.write(b'<h1>Your application has been received.</h1>');return
            self.submissions.append(self.rfile.read(int(self.headers['Content-Length'])))
            self.send_response(200);self.send_header('Content-Type','text/html');self.end_headers()
            if self.verify_email:
                fields=''.join(f'<input aria-label="{("Security code" if n==0 else "security-input-"+str(n))}" name="digit{n}" maxlength="1">' for n in range(8))
                self.wfile.write(('<p>'+self.verify_prompt+'</p><form action="/verify" method="post">'+fields+'<button type="submit">Submit application</button></form>').encode());return
            self.wfile.write(b'<h1>Thank you for applying. Your application has been received.</h1>' if self.confirm else b'<h1>We encountered an unexpected problem. Check back later.</h1>')
            if self.invalid_after_submit: self.wfile.write(b'<form><input required placeholder="Unrelated newsletter signup"></form>')
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    yield f'http://127.0.0.1:{server.server_port}/apply',Handler
    server.shutdown();server.server_close();thread.join()


class Planner:
    def __init__(self): self.calls=0
    async def decide(self,purpose,instructions,payload,schema,*args,**kwargs):
        self.calls+=1
        controls=payload['page']['controls']
        upload=next(c for c in controls if c['type']=='file')
        target=upload if not upload['value'] else next(c for c in controls if c['tag']=='button')
        return {'action':'upload' if not upload['value'] else 'submit','target':target['id'],'value':'resume','reason':'Use approved document' if not upload['value'] else 'Submit completed application','question':'','fact_sources':['approved resume'],'x':0,'y':0}


def prepared_store(tmp_path,url):
    store=Store(tmp_path/'application-data')
    profile=Profile(name='Example Candidate',email='candidate@example.com',phone='555-0100',start_date='Two weeks',pine_current=False,hours_confirmed=True,auto_submit=True)
    store.set('profile',profile.model_dump());store.set('preferences',Preferences(paused=False,provider='codex_only',model_codex='fixture-model').model_dump())
    store.set('codex_connected',True);store.set('gmail_email',profile.email);store.secret('gmail_tokens',{'test':True})
    doc=Document();doc.add_paragraph('Example Candidate');doc.add_paragraph(profile.email);doc.add_paragraph('Backend engineering experience.');path=tmp_path/'resume.docx';doc.save(path)
    editable=add_document(store,'Resume.docx',path.read_bytes(),approved=True)
    row=add_document(store,'Resume.pdf',to_pdf(store,path),parent=editable['id'],approved=True)
    jid,_=store.upsert_job({'title':'Backend Engineer','company':'Test employer','url':url,'apply_url':url,'status':'matched','fit':'{"decision":"match"}'})
    return store,jid,row


async def submit_without_receipt(runner,jid,handler,monkeypatch):
    """Leave a real loopback POST pending so a later page check can confirm it."""
    from app import browser,captcha
    handler.confirm=False
    page=(await runner.session(jid))['page']
    await page.set_content('<form method="post" action="/submit"><button>Submit application</button></form>')
    target=(await runner.observe(jid))['controls'][0]['id']
    with monkeypatch.context() as patch:
        patch.setattr(browser,'asyncio',SimpleNamespace(**{**vars(asyncio),'sleep':lambda _:asyncio.sleep(.05)}))
        patch.setattr(captcha,'solve',AsyncMock(return_value='blocked'))
        assert await runner.action(jid,{'action':'submit','target':target})=='uncertain'
    assert len(handler.submissions)==1


@pytest.mark.asyncio
@pytest.mark.parametrize('accept,expected_kind',[('', 'pdf'),('.docx', 'docx')])
async def test_browser_fills_uploads_and_verifies_receipt(tmp_path,application_site,accept,expected_kind):
    url,handler=application_site;handler.accept=accept;store,jid,document=prepared_store(tmp_path,url);planner=Planner()
    expected=store.one('SELECT * FROM document WHERE kind=?',(expected_kind,))
    browser=BrowserRunner(store,planner,Gmail(store),allow_local=True)
    try:
        await browser.run(jid)
        job=store.job(jid)
        assert job['status']=='applied' and job['submission_state']=='confirmed'
        assert job['document_id']==expected['id'] and job['applied_at']
        assert len(handler.submissions)==1
        body=handler.submissions[0]
        assert b'candidate@example.com' in body and b'Example' in body and b'Candidate' in body and (b'%PDF' if expected_kind=='pdf' else b'PK\x03\x04') in body
        assert planner.calls==2  # Known identity fields did not spend model calls.
        assert store.one("SELECT details FROM event WHERE kind='submitted'")
        with pytest.raises(ValueError,match='previous submission'): await browser.run(jid)
        assert len(handler.submissions)==1
    finally: await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('prompt',[
    'A verification code was sent to your email.',
    "A verification code was sent to candidate@example.com. To submit your application, enter the 8-character code to confirm you're a human.",
])
async def test_post_submit_email_code_completes_same_attempt_without_saving_code(tmp_path,application_site,prompt):
    url,handler=application_site;handler.verify_email=True;handler.verify_prompt=prompt
    store,jid,_=prepared_store(tmp_path,url)
    gmail=SimpleNamespace(verification_code=AsyncMock(return_value='12345678'))
    browser=BrowserRunner(store,Planner(),gmail,allow_local=True)
    try:
        await browser.run(jid)
        assert store.job(jid)['submission_state']=='confirmed'
        assert len(handler.submissions)==1 and len(handler.verifications)==1
        assert b'digit7=8' in handler.verifications[0]
        assert store.one("SELECT count(*) n FROM event WHERE kind='submitting'")['n']==1
        assert not any('security' in k.lower() for k in store.job(jid)['answers'])
        assert store.get('submission_mail_watch_until')>__import__('time').time()+290
        assert gmail.verification_code.call_args.kwargs['company']=='Test employer'
    finally: await browser.close()


@pytest.mark.asyncio
async def test_sign_in_code_checks_mail_before_planning_or_submitting(tmp_path,application_site):
    url,handler=application_site;handler.verify_before_apply=True
    store,jid,_=prepared_store(tmp_path,url)
    gmail=SimpleNamespace(verification_code=AsyncMock(side_effect=[None,'123456']))
    class LoginPlanner(Planner):
        async def decide(self,purpose,instructions,payload,schema,*args,**kwargs):
            field=next((c for c in payload['page']['controls'] if c.get('autocomplete')=='one-time-code'),None)
            if field:
                assert gmail.verification_code.await_count==2
                assert field['value']=='[redacted]'
                assert not handler.submissions
                button=next(c for c in payload['page']['controls'] if c['tag']=='button')
                return {'action':'click','target':button['id'],'value':'','reason':'Verify sign-in','question':'','fact_sources':[],'x':0,'y':0}
            return await super().decide(purpose,instructions,payload,schema,*args,**kwargs)
    browser=BrowserRunner(store,LoginPlanner(),gmail,allow_local=True)
    try:
        await browser.run(jid)
        assert store.job(jid)['submission_state']=='confirmed'
        assert handler.logins==[b'code=123456'] and len(handler.submissions)==1
        assert '123456' not in str(store.job(jid)['answers'])
        assert not store.rows('SELECT * FROM answer')
    finally: await browser.close()


@pytest.mark.asyncio
async def test_question_handoff_captures_only_the_current_controls_real_choices(tmp_path,application_site):
    url,_=application_site;store,jid,_=prepared_store(tmp_path,url)
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        session=await browser.session(jid)
        await session['page'].set_content('''<label>Work authorization<select><option value="">Choose</option><option>Authorized</option><option>Needs sponsorship</option><option disabled>Unavailable</option></select></label>
        <fieldset><legend>Worked here before?</legend><label><input type="radio" name="prior" value="yes">Yes</label><label><input type="radio" name="prior" value="no">No</label></fieldset>
        <fieldset><legend>Languages used</legend><label><input type="checkbox" name="language" value="py">Python</label><label><input type="checkbox" name="language" value="sql">SQL</label></fieldset>
        <label>Experience<textarea></textarea></label>''')
        observation=await browser.observe(jid)
        select=next(c for c in observation['controls'] if c['tag']=='select')
        await browser.action(jid,{'action':'ask','target':select['id'],'question':'Work authorization','reason':'Your answer is needed'})
        task=store.one("SELECT details FROM task WHERE job_id=? AND state='open'",(jid,))
        details=__import__('json').loads(task['details'])
        assert details['options']==['Authorized','Needs sponsorship'] and details['multiple'] is False
        assert await browser.question_choices(jid,'Worked here before?')=={'options':['Yes','No'],'multiple':False}
        assert await browser.question_choices(jid,'Languages used')=={'options':['Python','SQL'],'multiple':True}
        assert await browser.question_choices(jid,'Experience')=={}
        assert not store.one("SELECT count(*) n FROM event WHERE kind='submitting'")['n']
        await browser.action(jid,{'action':'ask','target':'invalid','question':'A new question','reason':'Missing fact'})
        details=__import__('json').loads(store.one("SELECT details FROM task WHERE job_id=? AND state='open'",(jid,))['details'])
        assert details['question']=='A new question' and 'options' not in details
    finally: await browser.close()


@pytest.mark.asyncio
async def test_approved_filename_upload_is_resolved_without_allowing_arbitrary_files(tmp_path,application_site):
    url,handler=application_site
    store,jid,pdf=prepared_store(tmp_path,url)
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        store.update_job(jid,status='applying',document_id=pdf['id'])
        upload=next(c for c in (await browser.observe(jid))['controls'] if c['type']=='file')
        await browser.action(jid,{'action':'upload','target':upload['id'],'value':pdf['name']})
        assert store.one("SELECT count(*) n FROM event WHERE kind='document'")['n']==1
        with pytest.raises(ValueError,match='document type'):
            await browser.action(jid,{'action':'upload','target':upload['id'],'value':'/etc/passwd'})
        assert not handler.submissions
    finally: await browser.close()


@pytest.mark.asyncio
async def test_removed_attachment_cannot_be_submitted_after_another_pair_is_approved(tmp_path,application_site):
    url,handler=application_site
    store,jid,pdf=prepared_store(tmp_path,url)
    source=store.one('SELECT * FROM document WHERE id=?',(pdf['parent_id'],))
    source_bytes=(store.root/source['path']).read_bytes();pdf_bytes=(store.root/pdf['path']).read_bytes()
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        store.update_job(jid,status='applying',document_id=pdf['id'])
        controls=(await browser.observe(jid))['controls']
        upload=next(c for c in controls if c['type']=='file')
        submit=next(c for c in controls if c['tag']=='button')
        await browser.action(jid,{'action':'upload','target':upload['id'],'value':'resume'})
        assert delete_document(store,source['id'])['retained_for_history']
        replacement=add_document(store,'Updated.docx',source_bytes,approved=True)
        add_document(store,'Updated.pdf',pdf_bytes,parent=replacement['id'],approved=True)
        with pytest.raises(ValueError,match='attached résumé was removed'):
            await browser.action(jid,{'action':'submit','target':submit['id']})
        assert not handler.submissions
        assert store.job(jid)['submission_state']=='none'
    finally: await browser.close()


@pytest.mark.asyncio
async def test_uncertain_application_is_not_retried(tmp_path,application_site):
    url,handler=application_site;handler.confirm=False
    store,jid,_=prepared_store(tmp_path,url);browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        await browser.run(jid)
        assert store.job(jid)['status']=='uncertain'
        assert store.job(jid)['submission_state']=='pending'
        assert store.one("SELECT kind FROM task WHERE job_id=?",(jid,))['kind']=='submission_uncertain'
        with pytest.raises(ValueError): await browser.run(jid)
        assert len(handler.submissions)==1
    finally: await browser.close()


@pytest.mark.asyncio
async def test_temporary_model_failure_does_not_create_a_candidate_question(tmp_path,application_site):
    url,handler=application_site;store,jid,_=prepared_store(tmp_path,url)
    ai=SimpleNamespace(decide=AsyncMock(side_effect=TemporaryProviderError('Incomplete AI response')))
    browser=BrowserRunner(store,ai,Gmail(store),allow_local=True)
    try:
        with pytest.raises(TemporaryProviderError): await browser.run(jid)
        assert store.job(jid)['status']=='queued'
        assert not store.rows("SELECT * FROM task WHERE state='open'")
        assert not handler.submissions
    finally: await browser.close()


@pytest.mark.asyncio
async def test_custom_dropdown_exposes_real_labels_instead_of_timing_out(tmp_path,application_site):
    url,_=application_site;store,jid,_=prepared_store(tmp_path,url)
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        session=await browser.session(jid)
        options=''.join(f'<div role="option">Country {n}</div>' for n in range(200))
        options+='<div role="option">United States of America - Massachusetts</div>'
        await session['page'].set_content('''<label>Work location<input role="combobox" aria-controls="countries" aria-expanded="false" onclick="this.setAttribute('aria-expanded','true');document.querySelector('#countries').hidden=false"></label><div id="countries" role="listbox" hidden>'''+options+'''</div><label>Next field<input name="next"></label><script>document.querySelectorAll('[role=option]').forEach(o=>o.onclick=()=>{document.querySelector('[role=combobox]').value=o.textContent;document.querySelector('#countries').hidden=true})</script>''')
        observation=await browser.observe(jid);target=observation['controls'][0]['id']
        action={'action':'select','target':target,'value':'United States','fact_sources':['profile.country']}
        assert await browser.action(jid,action)=='options_needed'
        assert 'Work location' not in store.job(jid)['answers']
        observation=await browser.observe(jid)
        combo=next(c for c in observation['controls'] if c['role']=='combobox')
        assert len(combo['options'])==201
        assert combo['options'][-1]['label']=='United States of America - Massachusetts'
        assert any(c['name']=='next' for c in observation['controls'])
        action.update(target=combo['id'],value='United States of America - Massachusetts')
        assert await browser.action(jid,action)=='continue'
        assert store.job(jid)['answers']['Work location']['value']=='United States of America - Massachusetts'
    finally: await browser.close()


@pytest.mark.asyncio
async def test_form_redraw_preserves_control_target_by_employer_id(tmp_path,application_site):
    url,_=application_site;store,jid,_=prepared_store(tmp_path,url)
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        session=await browser.session(jid)
        await session['page'].set_content('<label>First name<input id="first_name" name="first"></label>')
        target=(await browser.observe(jid))['controls'][0]['id']
        await session['page'].evaluate('document.querySelector("input").outerHTML=\'<input id="first_name" name="first">\'')
        await browser.action(jid,{'action':'fill','target':target,'value':'Example','fact_sources':['profile.name']})
        assert await session['page'].locator('#first_name').input_value()=='Example'
    finally: await browser.close()


@pytest.mark.asyncio
async def test_custom_dropdown_selected_value_and_required_state_are_observed(tmp_path,application_site):
    url,_=application_site;store,jid,_=prepared_store(tmp_path,url)
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        page=(await browser.session(jid))['page']
        await page.set_content('<label for="location">Location</label><div class="select__value-container"><div class="select__single-value">United States of America - Massachusetts</div><div><input id="location" role="combobox" aria-required="true" value=""></div></div>')
        control=(await browser.observe(jid))['controls'][0]
        assert control['value']=='United States of America - Massachusetts'
        assert control['required'] is True
    finally: await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('known',[True,False])
async def test_question_recheck_reuses_sources_or_asks_only_for_missing_facts(tmp_path,application_site,known):
    from app.store import uid,now
    url,handler=application_site;store,jid,_=prepared_store(tmp_path,url)
    profile=store.get('profile');profile['background']='Built and maintained database ingestion services.';store.set('profile',profile)
    store.execute('INSERT INTO answer VALUES(?,?,?,?,?)',(uid(),'Where do you work from?','Boston, Massachusetts','user',now()))
    store.update_job(jid,answers={'Earlier employer question':{'value':'Example Systems','sources':['resume']}})
    class SourcePlanner(Planner):
        checked=False
        async def decide(self,purpose,instructions,payload,schema,*args,**kwargs):
            question='What city and state are you located in?' if known else 'What is your unprovided test result?'
            if not self.checked and purpose=='application':
                return {'action':'ask','target':'','question':question,'reason':'Check this fact'}
            if purpose=='answer_check':
                self.checked=True
                assert 'background' not in payload['profile']
                assert 'answer_bank' not in payload and 'latest_approved_resume' not in payload
                assert payload['candidate_evidence']['context_characters']<=6500
                if known: assert 'Boston, Massachusetts' in json.dumps(payload['candidate_evidence'])
                if known:
                    target=next(c['id'] for c in payload['page']['controls'] if c['name']=='location')
                    return {'action':'fill','target':target,'value':'Boston, Massachusetts','question':question,'reason':'Use the existing saved answer','fact_sources':['answer_bank: Where do you work from?']}
                return {'action':'ask','target':'','question':question,'reason':'No supplied fact establishes this result'}
            return await super().decide(purpose,instructions,payload,schema,*args,**kwargs)
    browser=BrowserRunner(store,SourcePlanner(),Gmail(store),allow_local=True)
    try:
        session=await browser.session(jid)
        await session['page'].evaluate('''() => {const label=document.createElement('label');label.textContent='What city and state are you located in?';const input=document.createElement('input');input.name='location';label.append(input);document.querySelector('form').prepend(label);}''')
        await browser.run(jid)
        if known:
            assert len(handler.submissions)==1 and b'Boston, Massachusetts' in handler.submissions[0]
            assert not store.rows("SELECT * FROM task WHERE state='open'")
        else:
            assert not handler.submissions and store.job(jid)['status']=='needs_you'
            assert store.one("SELECT body FROM task WHERE state='open'")['body']=='No supplied fact establishes this result'
    finally: await browser.close()


@pytest.mark.asyncio
async def test_takeover_answers_password_permission_and_session_survive_restart(tmp_path,application_site):
    url,_=application_site;store,jid,_=prepared_store(tmp_path,url)
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        session=await browser.session(jid)
        await session['page'].set_content('''<label>Work authorization<select><option>Choose</option><option>Authorized</option></select></label><label>Consent<input type="checkbox"></label><label>Password<input type="password"></label><button type="button">Create account</button>''')
        controls=(await browser.observe(jid))['controls']
        target=lambda label:next(c['id'] for c in controls if c['label']==label)
        await browser.action(jid,{'action':'select','target':target('Work authorization'),'value':'Authorized','fact_sources':['profile.authorized_us']})
        await browser.action(jid,{'action':'check','target':target('Consent'),'value':'true'},human=True)
        assert store.job(jid)['answers']['Work authorization']['value']=='Authorized'
        assert store.job(jid)['answers']['Consent']['value']=='Yes'
        with pytest.raises(ValueError,match='account creation'):
            await browser.action(jid,{'action':'click','target':target('Create account')})
        with pytest.raises(ValueError,match='No saved password'):
            await browser.action(jid,{'action':'password','target':target('Password'),'value':'create'})
        profile=store.get('profile');profile['auto_create_accounts']=True;store.set('profile',profile)
        await browser.action(jid,{'action':'password','target':target('Password'),'value':'create'})
        observed=await browser.observe(jid)
        assert next(c for c in observed['controls'] if c['type']=='password')['value']=='[redacted]'
        await browser.action(jid,{'action':'visual'})
        assert session['visual'].startswith(b'\x89PNG')
        await session['context'].add_cookies([{'name':'fixture_login','value':'signed-in','url':url}])
        await browser.wait_for_user(jid,'Need a fact','Confirm an application answer','What is your notice period?')
        assert store.job(jid)['status']=='needs_you'
        assert store.one('SELECT kind FROM task')['kind']=='browser'
    finally:await browser.close()
    assert store.one('SELECT state FROM browser_session')['state']=='waiting'
    reopened=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        session=await reopened.session(jid)
        cookies=await session['context'].cookies()
        assert next(c['value'] for c in cookies if c['name']=='fixture_login')=='signed-in'
        store.update_job(jid,archived=True)
        with pytest.raises(ValueError,match='archived'):reopened.preflight(jid,human=True)
    finally:await reopened.close()

@pytest.mark.asyncio
async def test_uncertain_submission_retains_click_and_site_response(tmp_path,application_site):
    url,handler=application_site;handler.confirm=False
    store,jid,_=prepared_store(tmp_path,url)
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        await browser.run(jid)
        evidence=store.one("SELECT details FROM event WHERE job_id=? AND kind='submission_observation' ORDER BY created_at DESC LIMIT 1",(jid,))
        details=json.loads(evidence['details'])
        assert details['stage']=='click_returned'
        assert 'unexpected problem' in details['page_text']
        assert details['responses'] and details['responses'][0]['status']==200
        assert len(handler.submissions)==1
        assert store.job(jid)['submission_state']=='pending'
    finally: await browser.close()


@pytest.mark.asyncio
async def test_referral_default_matches_employer_variations_without_ai(tmp_path,application_site):
    from app.knowledge import SOURCE_DEFAULT,is_source_question
    url,_=application_site;store,jid,_=prepared_store(tmp_path,url)
    store.update_job(jid,company='Resend')
    store.execute('INSERT INTO answer VALUES(?,?,?,?,?)',(uid(),SOURCE_DEFAULT,'LinkedIn','user',now()))
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        session=await browser.session(jid)
        await session['page'].set_content('<label>How did you hear about Resend?<input></label><label>Where did you find this opportunity?<select><option value="">Choose</option><option>LinkedIn Jobs</option><option>Other</option></select></label>')
        assert await browser.fill_known(jid,await browser.observe(jid),Profile(**store.get('profile')))
        assert await session['page'].locator('input').input_value()=='LinkedIn'
        assert await session['page'].locator('select').input_value()=='LinkedIn Jobs'
        assert not is_source_question('Who referred you? Enter the name of the employee.','Resend')
    finally: await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('kind',['select','checkbox','radio'])
async def test_standing_ai_notice_permission_handles_reworded_controls_without_ai(tmp_path,application_site,kind):
    from app.knowledge import AI_NOTICE_PERMISSION
    url,_=application_site;store,jid,_=prepared_store(tmp_path,url)
    planner=Planner();browser=BrowserRunner(store,planner,Gmail(store),allow_local=True)
    store.execute('INSERT INTO answer VALUES(?,?,?,?,?)',(uid(),AI_NOTICE_PERMISSION,'Yes. Proceed with these notices; keep facts accurate.','user',now()))
    question='Applicants must use their own words. AI-generated responses disqualify this application. Do you agree?'
    html=f'<label>{question}<select><option value="">Choose</option><option>I agree</option><option>No</option></select></label>' if kind=='select' else f'<label>{question}<input type="checkbox"></label>' if kind=='checkbox' else f'<fieldset><legend>{question}</legend><label>Yes<input type="radio" name="notice" value="yes"></label><label>No<input type="radio" name="notice" value="no"></label></fieldset>'
    try:
        session=await browser.session(jid);await session['page'].set_content(html)
        assert await browser.fill_known(jid,await browser.observe(jid),Profile(**store.get('profile')))
        if kind=='select': assert await session['page'].locator('select').input_value()=='I agree'
        else: assert await session['page'].locator('input').first.is_checked()
        assert planner.calls==0
    finally: await browser.close()


@pytest.mark.asyncio
async def test_saved_yes_no_answer_is_reused_without_a_model_call(tmp_path,application_site):
    url,_=application_site;store,jid,_=prepared_store(tmp_path,url)
    planner=Planner();browser=BrowserRunner(store,planner,Gmail(store),allow_local=True)
    question='Do you agree to this previously reviewed acknowledgment?'
    store.execute('INSERT INTO answer VALUES(?,?,?,?,?)',(uid(),question,'Yes','user',now()))
    try:
        session=await browser.session(jid)
        await session['page'].set_content(f'<label>{question} *<select><option value="">Choose</option><option>Yes</option><option>No</option></select></label>')
        assert await browser.fill_known(jid,await browser.observe(jid),Profile(**store.get('profile')))
        assert await session['page'].locator('select').input_value()=='Yes'
        assert planner.calls==0
    finally: await browser.close()


@pytest.mark.asyncio
async def test_local_validation_can_continue_but_wrong_submit_target_never_reserves(tmp_path,application_site):
    url,handler=application_site;store,jid,_=prepared_store(tmp_path,url)
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        session=await browser.session(jid)
        await session['page'].set_content('''<form novalidate onsubmit="event.preventDefault();document.querySelector('input').setAttribute('aria-invalid','true')"><label>Country<input name="country"></label><button type="submit">Submit application</button></form>''')
        controls=(await browser.observe(jid))['controls']
        field=next(c['id'] for c in controls if c['tag']=='input');button=next(c['id'] for c in controls if c['tag']=='button')
        doc=store.one("SELECT id FROM document WHERE kind='pdf' AND approved=1")
        store.update_job(jid,document_id=doc['id'])
        assert await browser.action(jid,{'action':'submit','target':field})=='not_submit_control'
        assert store.job(jid)['submission_state']=='none' and not store.rows("SELECT * FROM event WHERE kind='submitting'")
        assert await browser.action(jid,{'action':'submit','target':button})=='validation'
        assert store.job(jid)['submission_state']=='none' and not handler.submissions
        evidence=json.loads(store.one("SELECT details FROM event WHERE kind='submission_observation' ORDER BY created_at DESC LIMIT 1")['details'])
        assert evidence['network_request_count']==0 and evidence['form_errors']
    finally: await browser.close()


@pytest.mark.asyncio
@pytest.mark.parametrize('custom_handler,deliver',[(True,True),(True,False),(False,False)])
async def test_site_click_handler_can_validate_checkbox_groups_without_native_precheck(tmp_path,application_site,custom_handler,deliver):
    url,handler=application_site;store,jid,_=prepared_store(tmp_path,url)
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        page=(await browser.session(jid))['page']
        click='event.preventDefault();document.body.innerHTML="Thank you for applying"' if custom_handler else ''
        if deliver:
            click='event.preventDefault();fetch("/submit",{method:"POST",body:new FormData(this.form)}).then(r=>r.text()).then(html=>document.body.innerHTML=html)'
        await page.set_content(f'''<form method="post" action="/submit"><fieldset><legend>Interests</legend><label>Server<input name="interests" value="server" type="checkbox" required checked></label><label>Desktop<input name="interests" value="desktop" type="checkbox" required></label></fieldset><button type="submit" onclick='{click}'>Submit application</button></form>''')
        assert not await page.locator('form').evaluate('e=>e.checkValidity()')
        target=next(c['id'] for c in (await browser.observe(jid))['controls'] if c['tag']=='button')
        doc=store.one("SELECT id FROM document WHERE kind='pdf' AND approved=1")
        store.update_job(jid,document_id=doc['id'])
        result=await browser.action(jid,{'action':'submit','target':target})
        assert len(handler.submissions)==int(deliver)
        if custom_handler and not deliver:
            assert result=='uncertain' and store.job(jid)['submission_state']=='pending'
            return
        assert result==('confirmed' if custom_handler else 'validation')
        assert store.job(jid)['submission_state']==('confirmed' if custom_handler else 'none')
        if deliver:assert b'server' in handler.submissions[0] and b'desktop' not in handler.submissions[0]
    finally:await browser.close()


@pytest.mark.asyncio
async def test_click_timeout_is_preserved_and_never_treated_as_safe_retry(tmp_path,application_site,monkeypatch):
    from playwright.async_api import TimeoutError as BrowserTimeout
    url,handler=application_site;store,jid,_=prepared_store(tmp_path,url)
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        await browser.session(jid)
        observation=await browser.observe(jid)
        target=next(c['id'] for c in observation['controls'] if c['tag']=='button')
        actual=browser.target(browser.sessions[jid],target)
        element=SimpleNamespace(evaluate=actual.evaluate,get_attribute=actual.get_attribute,click=AsyncMock(side_effect=BrowserTimeout('Fixture click timed out')))
        monkeypatch.setattr(browser,'target',lambda *args:element)
        document=store.one("SELECT id FROM document WHERE kind='pdf' AND approved=1")
        store.update_job(jid,document_id=document['id'])
        assert await browser.action(jid,{'action':'submit','target':target})=='uncertain'
        details=json.loads(store.one("SELECT details FROM event WHERE kind='submission_observation' ORDER BY created_at DESC LIMIT 1")['details'])
        assert details['stage']=='click_started' and 'timed out' in details['error']
        assert not handler.submissions and store.job(jid)['submission_state']=='pending'
    finally: await browser.close()


@pytest.mark.asyncio
async def test_new_resume_replaces_file_already_uploaded_in_unsent_form(tmp_path,application_site):
    url,handler=application_site
    store,jid,old=prepared_store(tmp_path,url)
    browser=BrowserRunner(store,Planner(),Gmail(store),allow_local=True)
    try:
        store.update_job(jid,status='applying',document_id=old['id'])
        upload=next(c for c in (await browser.observe(jid))['controls'] if c['type']=='file')
        await browser.action(jid,{'action':'upload','target':upload['id'],'value':'resume'})
        original_page=browser.sessions[jid]['page']
        doc=Document();doc.add_paragraph('Example Candidate');doc.add_paragraph('candidate@example.com')
        doc.add_paragraph('Updated approved database and workflow experience.')
        path=tmp_path/'new.docx';doc.save(path)
        store.execute('UPDATE document SET approved=0')
        source=add_document(store,'New.docx',path.read_bytes(),approved=True)
        new=add_document(store,'New.pdf',to_pdf(store,path),parent=source['id'],approved=True)
        await browser.run(jid)
        assert original_page.is_closed()
        assert len(handler.submissions)==1
        assert (store.root/new['path']).read_bytes() in handler.submissions[0]
        assert (store.root/old['path']).read_bytes() not in handler.submissions[0]
        assert store.job(jid)['document_id']==new['id']
        assert store.job(jid)['submission_state']=='confirmed'
    finally: await browser.close()
