import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app import captcha, recovery
from app.browser import BrowserRunner, actual_option
from app.mail import Gmail, classify_known_mail
from app.profile import Preferences, Profile
from app.knowledge import SOURCE_DEFAULT
from app.providers import AI, DailyLimitReached
from app.store import now, uid
from app.worker import Worker
from test_core import store
from test_application import application_site, prepared_store, Planner


def test_non_disclosure_maps_only_to_an_actual_unambiguous_option():
    assert actual_option('Prefer not to disclose',['Yes','No',"I don't wish to answer"])=="I don't wish to answer"
    assert actual_option('Prefer not to say',['Decline To Self Identify'])=='Decline To Self Identify'
    assert actual_option("I don't wish to answer",['Yes','No','I do not want to answer'])=='I do not want to answer'
    assert actual_option('yes',['Yes','No'])=='Yes'
    assert actual_option('Prefer not to disclose',['Male','Female'])=='Prefer not to disclose'
    assert actual_option('Yes',['Acknowledge/Confirm'])=='Yes'
    assert actual_option('United States',['Canada +1','United States +1'])=='United States +1'
    assert actual_option('United States',['Canada','United States of America'])=='United States of America'
    assert actual_option('United States',['United States - California','United States - Massachusetts'])=='United States'


@pytest.mark.asyncio
async def test_premature_done_continues_without_creating_a_user_task(store):
    jid,_=store.upsert_job({'company':'Example','title':'Engineer','status':'applying'})
    browser=BrowserRunner(store,None,Gmail(store),allow_local=True)
    browser.session=AsyncMock(return_value={'page':None})
    browser.confirmed=AsyncMock(return_value=False)
    result=await browser.action(jid,{'action':'done'})
    assert result.startswith('No submission has been recorded.')
    assert store.job(jid)['status']=='applying'
    assert not store.rows("SELECT * FROM task WHERE state='open'")


@pytest.mark.asyncio
async def test_pause_during_a_decision_stays_ready_without_spending_a_restart(tmp_path,application_site):
    url,handler=application_site;store,jid,_=prepared_store(tmp_path,url)
    async def decide(*args,**kwargs):
        settings=store.get('preferences');settings['paused']=True;store.set('preferences',settings)
        return {'action':'done','question':'','reason':'fixture'}
    browser=BrowserRunner(store,SimpleNamespace(decide=decide),Gmail(store),allow_local=True)
    try:
        await browser.run(jid)
        assert store.job(jid)['status']=='matched'
        assert store.job(jid)['submission_state']=='none'
        assert not store.rows("SELECT * FROM task WHERE state='open'")
        assert recovery.state(store,jid)['restarts']==0
        assert not handler.submissions
    finally:await browser.close()


@pytest.mark.asyncio
async def test_autofill_commits_referral_dropdown_and_preserves_an_open_menu(store,application_site):
    url,_=application_site
    jid,_=store.upsert_job({'company':'Fixture','title':'Engineer','url':url})
    store.execute('INSERT INTO answer VALUES(?,?,?,?,?)',(uid(),SOURCE_DEFAULT,'LinkedIn','user',now()))
    browser=BrowserRunner(store,None,Gmail(store),allow_local=True)
    try:
        page=(await browser.session(jid))['page']
        await page.set_content('''<label for="source">How did you hear about us?</label><div class="select__value-container"><span class="select__single-value"></span><input id="source" role="combobox" aria-controls="sources" aria-expanded="false" onclick="this.setAttribute('aria-expanded','true');document.querySelector('#sources').hidden=false"></div><div id="sources" role="listbox" hidden><div role="option" onclick="document.querySelector('.select__single-value').textContent='LinkedIn';document.querySelector('#sources').hidden=true;document.querySelector('#source').setAttribute('aria-expanded','false')">LinkedIn</div></div><label>First name<input id="first" onfocus="document.querySelector('#privacy').hidden=true"></label><label>Privacy consent<input id="consent" role="combobox" aria-controls="privacy" aria-expanded="false" onclick="this.setAttribute('aria-expanded','true');document.querySelector('#privacy').hidden=false"></label><div id="privacy" role="listbox" hidden><div role="option">Acknowledge/Confirm</div></div>''')
        profile=Profile(name='Example Candidate')
        assert await browser.fill_known(jid,await browser.observe(jid),profile)
        ob=await browser.observe(jid)
        assert next(c for c in ob['controls'] if c['dom_id']=='source')['value']=='LinkedIn'
        assert store.job(jid)['answers']['How did you hear about us?']['value']=='LinkedIn'
        await page.locator('#first').fill('')
        target=next(c['id'] for c in ob['controls'] if c['dom_id']=='consent')
        assert await browser.action(jid,{'action':'select','target':target,'value':'Yes'})=='options_needed'
        assert not await browser.fill_known(jid,await browser.observe(jid),profile)
        assert await page.get_by_role('option',name='Acknowledge/Confirm').is_visible()
        assert await page.locator('#first').input_value()==''
    finally:await browser.close()


def message(store, subject, body, *, sender='no-reply@us.greenhouse-mail.io', stamp=None):
    mid=uid()
    store.execute('INSERT INTO message VALUES(?,?,?,?,?,?,?,?,?,?)',(mid,'thread',sender,subject,body,stamp or now(),None,None,'{}',0))
    return mid


def unfinished(store):
    jid,_=store.upsert_job({'company':'Example Corp','title':'Backend Engineer','status':'uncertain','submission_state':'pending'})
    store.event('submitting','Final submission started',jid)
    store.event('submission_observation','Observed',jid,{'stage':'click_returned','page_text':'To submit your application, enter the 8-character code to confirm you are human.'})
    store.execute('UPDATE event SET created_at=created_at-300 WHERE job_id=?',(jid,))
    store.set('gmail_synced',now())
    return jid


@pytest.mark.parametrize('blocker',['receipt','ambiguous_mail','code_entered','later_attempt','stale_inbox','question','ambiguous_page'])
def test_pending_recovery_requires_positive_current_evidence(store,blocker):
    jid=unfinished(store)
    assert recovery.restart_reason(store,jid)
    if blocker=='receipt':
        mid=message(store,'We’ve received your application for Backend Engineer at Example Corp','Example Corp received your application.')
        classify_known_mail(store)
        assert store.one('SELECT category FROM message WHERE id=?',(mid,))['category']=='receipt'
    elif blocker=='ambiguous_mail':message(store,'Example Corp update','Please check your application.')
    elif blocker=='code_entered':
        store.event('verification','Filled the emailed security code',jid)
        # A later screenshot still showing the form cannot erase an earlier code action.
        store.execute("UPDATE event SET created_at=created_at-301 WHERE kind='verification'")
        store.execute("UPDATE event SET created_at=created_at-5 WHERE kind='submitting'")
    elif blocker=='later_attempt':store.event('submitting','Newer attempt',jid)
    elif blocker=='stale_inbox':store.set('gmail_synced',0)
    elif blocker=='question':store.task('browser','Question','Answer needed',jid,details={'question':'When can you start?'})
    else:store.execute("UPDATE event SET details=? WHERE kind='submission_observation'",(json.dumps({'stage':'click_returned','page_text':'Something went wrong'}),))
    assert recovery.restart_reason(store,jid) is None
    assert not recovery.schedule_restart(store,jid,'Test')


def test_other_role_receipt_does_not_block_verified_unfinished_application(store):
    jid=unfinished(store)
    other,_=store.upsert_job({'company':'Example Corp','title':'Different Engineer','status':'applied'})
    mid=message(store,'Example Corp application received','Receipt for a different role')
    store.execute("UPDATE message SET job_id=?,category='receipt',processed=1 WHERE id=?",(other,mid))
    assert recovery.restart_reason(store,jid)
    assert recovery.restart_after_repair(store,jid,'Verified fix')
    assert store.job(jid)['submission_state']=='none'
    assert recovery.state(store,jid)['operator_retries']==1


def test_recovery_counts_fresh_attempts_and_stops_after_two(store):
    jid=unfinished(store)
    for count in (1,2):
        assert recovery.schedule_restart(store,jid,'Verification never finished',delay=0)
        assert recovery.state(store,jid)['restarts']==count
        assert store.job(jid)['submission_state']=='none'
        assert len(store.rows("SELECT * FROM run WHERE state='queued' AND job_id=?",(jid,)))==1
        assert not recovery.schedule_restart(store,jid,'Repeated poll')
        state=recovery.state(store,jid);state['fresh']=False;store.set('recovery:'+jid,state)
        store.update_job(jid,status='needs_you')
    assert not recovery.schedule_restart(store,jid,'No infinite retries')
    assert len(store.rows("SELECT * FROM event WHERE kind='application_restart'"))==2


def test_explicit_rejection_can_retry_with_cooldown_but_captcha_alone_cannot(store):
    jid=unfinished(store)
    def observation(errors):
        store.execute("UPDATE event SET details=? WHERE job_id=? AND kind='submission_observation'",(json.dumps({'stage':'click_returned','page_text':'Select all images with a fire hydrant','form_errors':errors}),jid))
    observation([])
    assert not recovery.restart_reason(store,jid)
    observation(["We couldn't submit your application. Your application submission was flagged as possible spam. If you believe this was a mistake, please submit your application again."])
    assert recovery.schedule_restart(store,jid,'Retry failed submission',delay=0)
    assert recovery.state(store,jid)['retry_at']>=now()+895
    assert store.job(jid)['status']=='matched' and store.job(jid)['submission_state']=='none'
    # An already received receipt always wins over the rejection snapshot.
    state=recovery.state(store,jid);state['fresh']=False;store.set('recovery:'+jid,state)
    store.update_job(jid,submission_state='pending',status='uncertain')
    message(store,'Example Corp: Thank you for applying for Backend Engineer','Received.')
    classify_known_mail(store)
    assert not recovery.schedule_restart(store,jid,'Do not duplicate')


def test_explicit_required_field_rejection_allows_bounded_retry_after_mail_check(store):
    jid=unfinished(store)
    evidence={'stage':'click_returned','page_text':'Application form','form_errors':['Your form needs corrections. Missing entry for required field: Location'],'network_request_count':11}
    store.execute("UPDATE event SET details=? WHERE kind='submission_observation'",(json.dumps(evidence),))
    assert 'required fields were missing' in recovery.restart_reason(store,jid)
    store.set('gmail_synced',0)
    assert not recovery.restart_reason(store,jid)
    store.set('gmail_synced',now())
    assert recovery.schedule_restart(store,jid,'Correct rejected fields',delay=0)
    assert store.job(jid)['submission_state']=='none'
    assert recovery.state(store,jid)['restarts']==1
    assert not recovery.validation_rejected({'form_errors':['Location: Invalid field']})
    assert not recovery.validation_rejected({'page_text':evidence['form_errors'][0]})


@pytest.mark.parametrize('kind',['zero_requests','challenge'])
def test_unfinished_click_recovery_requires_recorded_network_evidence(store,kind):
    jid=unfinished(store)
    evidence={'stage':'click_returned','url':'https://jobs.ashbyhq.com/example/job/application','network_request_count':0,'responses':[]}
    if kind=='challenge':evidence.update(network_request_count=6,page_text='Select all images with buses',responses=[{'url':'https://www.recaptcha.net/recaptcha/enterprise/reload','status':200}])
    def save():store.execute("UPDATE event SET details=? WHERE kind='submission_observation'",(json.dumps(evidence),))
    save();assert recovery.restart_reason(store,jid)
    evidence['error']='Click timed out';save();assert not recovery.restart_reason(store,jid)
    evidence.pop('error');evidence.pop('network_request_count');save();assert not recovery.restart_reason(store,jid)
    evidence['network_request_count']=6
    evidence['responses']=[{'url':'https://jobs.ashbyhq.com/api/non-user-graphql','status':200}]
    save();assert not recovery.restart_reason(store,jid)
    evidence['responses']=[{'url':'https://www.recaptcha.net/recaptcha/enterprise/userverify','status':200}]
    save();assert not recovery.restart_reason(store,jid)


@pytest.mark.asyncio
async def test_text_action_on_dropdown_commits_option_and_reports_actual_error(store,application_site):
    url,_=application_site
    jid,_=store.upsert_job({'company':'Fixture','title':'Engineer','url':url})
    browser=BrowserRunner(store,None,Gmail(store),allow_local=True)
    try:
        page=(await browser.session(jid))['page']
        await page.set_content('''<label for="country">Country</label><div class="select__value-container"><span class="select__single-value"></span><input id="country" role="combobox" aria-invalid="true" aria-errormessage="country-error" aria-controls="countries" aria-expanded="false" onclick="this.setAttribute('aria-expanded','true');document.querySelector('#countries').hidden=false"></div><p id="country-error">Select a country from the list.</p><div id="countries" role="listbox" hidden><div role="option" onclick="document.querySelector('.select__single-value').textContent='United States +1';document.querySelector('#countries').hidden=true;document.querySelector('#country').setAttribute('aria-expanded','false')">United States +1</div></div>''')
        ob=await browser.observe(jid)
        country=next(c for c in ob['controls'] if c['dom_id']=='country')
        assert country['validation_error']=='Select a country from the list.'
        assert ob['validation_errors'][0]['message']=='Select a country from the list.'
        assert await browser.action(jid,{'action':'fill','target':country['id'],'value':'United States'})=='continue'
        ob=await browser.observe(jid)
        assert next(c for c in ob['controls'] if c['dom_id']=='country')['value']=='United States +1'
        assert store.job(jid)['answers']['Country']['value']=='United States +1'
        evidence=await browser.submission_evidence(jid,'before_click')
        assert 'Country: Select a country from the list.' in evidence['form_errors']
    finally:await browser.close()


def test_search_box_does_not_hide_the_apply_link_from_the_planner(store):
    b=BrowserRunner(store,None,Gmail(store))
    controls=[{'id':'0:c0','tag':'input','label':'Search'}, {'id':'0:c1','tag':'a','label':'Apply now'}, {'id':'0:c2','tag':'a','label':'Other jobs'}]
    result=b.decision_context({'url':'https://example.com/job','text':'A posting','controls':controls},Profile())
    assert [c['id'] for c in result['controls']]==['0:c0','0:c1']


@pytest.mark.asyncio
async def test_phone_country_is_committed_before_phone_fill_and_only_once(store,application_site):
    url,_=application_site
    jid,_=store.upsert_job({'company':'Fixture','title':'Engineer','url':url})
    browser=BrowserRunner(store,None,Gmail(store),allow_local=True)
    try:
        page=(await browser.session(jid))['page']
        await page.set_content('''<fieldset><legend>Phone</legend><label for="country">Country</label><div class="select__value-container"><span class="select__single-value"></span><input id="country" role="combobox" aria-controls="countries" aria-expanded="false" onclick="this.setAttribute('aria-expanded','true');document.querySelector('#countries').hidden=false"></div><div id="countries" role="listbox" hidden><div role="option" onclick="document.querySelector('.select__single-value').textContent='United States +1';document.querySelector('#countries').hidden=true;document.querySelector('#country').setAttribute('aria-expanded','false')">United States +1</div></div><label>Phone<input id="phone" type="tel"></label></fieldset>''')
        p=Profile(phone='2025550123',country='United States')
        assert await browser.fill_known(jid,await browser.observe(jid),p)
        assert browser.sessions[jid]['phone_country_committed']
        assert await page.locator('#phone').input_value()==''
        assert await browser.fill_known(jid,await browser.observe(jid),p)
        assert await page.locator('#phone').input_value()=='2025550123'
        assert not await browser.fill_known(jid,await browser.observe(jid),p)
    finally:await browser.close()


def test_known_mail_classifies_only_exact_receipts_and_surfaces_followups(store):
    jid=unfinished(store)
    unrelated,_=store.upsert_job({'company':'Example Cor','title':'Backend Engineer','status':'uncertain','submission_state':'pending'})
    code=message(store,'Security code for your application to Example Corp','Code 12345678')
    receipt=message(store,'Example Corp: Thank you for applying for Backend Engineer','Your application was received by Example Corp.')
    followup=message(store,'Example Corp interview availability','When can we speak?')
    forged=message(store,'Example Corp: Thank you for applying for Backend Engineer','Thanks',sender='mail@greenhouse-mail.io.attacker.test')
    classify_known_mail(store)
    assert store.one('SELECT category FROM message WHERE id=?',(code,))['category']=='verification'
    assert store.one('SELECT category FROM message WHERE id=?',(receipt,))['category']=='receipt'
    assert store.job(jid)['submission_state']=='confirmed'
    assert store.job(unrelated)['submission_state']=='pending'
    assert all(not store.one('SELECT processed FROM message WHERE id=?',(mid,))['processed'] for mid in (followup,forged))


def test_identical_titles_at_same_company_need_disambiguation(store):
    for url in ('https://example.com/one','https://example.com/two'):
        store.upsert_job({'company':'Example','title':'Engineer','url':url,'status':'uncertain','submission_state':'pending'})
    mid=message(store,'Example: Thank you for applying for Engineer','Received.')
    classify_known_mail(store)
    assert not store.one('SELECT processed FROM message WHERE id=?',(mid,))['processed']


@pytest.mark.asyncio
async def test_zero_call_cap_allows_calls_but_keeps_evaluation_limit(store):
    store.set('preferences',Preferences(provider='api_only',model_api='fixture',daily_model_call_limit=0,daily_match_limit=1).model_dump())
    store.secret('openai_key','fixture')
    ai=AI(store);ai.api=AsyncMock(return_value=({'ok':True},{'input_tokens':1,'output_tokens':1}))
    for purpose in ('application','email','match','captcha'):
        assert await ai.decide(purpose,'',{}, {})=={'ok':True}
    with pytest.raises(DailyLimitReached):await ai.decide('match','',{}, {})
    assert ai.api.await_count==4


@pytest.mark.asyncio
async def test_delayed_inbox_watch_finishes_existing_code_gate(store):
    jid=unfinished(store)
    browser=SimpleNamespace(sessions={jid:{'page':SimpleNamespace(is_closed=lambda:False)}},manual_active=lambda _:False,
        confirmed=AsyncMock(return_value=False),complete_email_verification=AsyncMock(return_value=True))
    async def complete(*args):
        assert browser.sessions[jid]['busy']
        store.update_job(jid,submission_state='confirmed',status='applied')
        return True
    browser.complete_email_verification.side_effect=complete
    worker=Worker(store,None,browser,SimpleNamespace(sync=AsyncMock()),None)
    await worker.check_mail()
    browser.complete_email_verification.assert_awaited_once()
    assert browser.sessions[jid]['busy'] is False
    assert not store.rows("SELECT * FROM run WHERE kind='apply'")


@pytest.mark.asyncio
async def test_cropped_challenge_then_email_code_finishes_one_submission(tmp_path,application_site):
    url,handler=application_site;handler.verify_email=True
    handler.verify_prompt='A verification code was sent to candidate@example.com. To submit your application, enter the 8-character code.'
    store,jid,_=prepared_store(tmp_path,url)
    class VisualPlanner(Planner):
        async def decide(self,purpose,instructions,payload,schema,*args,**kwargs):
            if purpose=='captcha':
                assert kwargs['image'].startswith(b'\x89PNG')
                assert payload['width']<400 and payload['height']<200
                return {'action':'click','points':[{'x':40,'y':70}],'reason':'Select matching tile and continue'}
            return await super().decide(purpose,instructions,payload,schema,*args,**kwargs)
    gmail=SimpleNamespace(verification_code=AsyncMock(return_value='12345678'))
    browser=BrowserRunner(store,VisualPlanner(),gmail,allow_local=True)
    try:
        session=await browser.session(jid);page=session['page']
        await page.route('https://www.google.com/recaptcha/**',lambda route:route.fulfill(content_type='text/html',body='<p>Select all matching tiles</p><button style="width:100px;height:70px" onclick="parent.postMessage(\'solved\',\'*\')">Verify</button>'))
        original_submit=await page.locator('form').get_attribute('action')
        # The fixture presents a real cross-origin frame after the original Submit.
        await page.evaluate('''action=>{
          const f=document.querySelector('form');f.onsubmit=e=>{e.preventDefault();window.savedForm=new FormData(f);
          document.body.innerHTML='<iframe id="challenge" src="https://www.google.com/recaptcha/api2/bframe" style="width:320px;height:150px;border:0"></iframe>'};
          window.addEventListener('message',async e=>{if(e.origin!=='https://www.google.com'||e.data!=='solved')return;
          const r=await fetch(action,{method:'POST',body:window.savedForm});document.body.innerHTML=await r.text()})
        }''',original_submit)
        await browser.run(jid)
        assert store.job(jid)['submission_state']=='confirmed'
        assert len(handler.submissions)==1 and len(handler.verifications)==1
        assert store.one("SELECT count(*) n FROM event WHERE kind='submitting'")['n']==1
        assert store.one("SELECT count(*) n FROM event WHERE kind='captcha_action'")['n']==1
        assert gmail.verification_code.await_count==1
    finally:await browser.close()


@pytest.mark.asyncio
async def test_challenge_overlay_disappearing_cannot_click_employer_submit(store,application_site):
    url,handler=application_site
    jid,_=store.upsert_job({'company':'Test','title':'Engineer','url':url})
    ai=SimpleNamespace(decide=AsyncMock(return_value={'action':'click','points':[{'x':40,'y':70},{'x':40,'y':70}],'reason':'fixture'}))
    browser=BrowserRunner(store,ai,Gmail(store),allow_local=True)
    try:
        session=await browser.session(jid);page=session['page']
        await page.route('https://www.google.com/recaptcha/**',lambda route:route.fulfill(content_type='text/html',body='<p>Select all matching tiles</p><button style="width:100px;height:70px" onclick="parent.postMessage(\'solved\',\'*\')">Verify</button>'))
        await page.set_content('''<button style="position:absolute;left:0;top:0;width:320px;height:150px" onclick="window.unwanted=true">Submit application</button><iframe id="challenge" src="https://www.google.com/recaptcha/api2/bframe" style="position:absolute;left:0;top:0;width:320px;height:150px;border:0"></iframe><script>addEventListener('message',e=>document.querySelector('iframe').remove())</script>''')
        await page.frame_locator('iframe').get_by_role('button',name='Verify').wait_for()
        assert await captcha.solve(browser,jid)=='solved'
        assert not await page.evaluate('Boolean(window.unwanted)')
        assert not handler.submissions
    finally:await browser.close()
