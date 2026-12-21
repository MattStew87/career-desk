"""Bounded fresh attempts, with evidence required before releasing a submission hold."""
import json
import re
from collections import Counter
from urllib.parse import urlsplit,parse_qs,unquote
from .store import now

MAX_RESTARTS=2
CODE_GATE=re.compile(r'to submit your application[,\s]+enter the [\w-]+ code',re.I)
SITE_REJECTED=re.compile(r"we (?:couldn['’]t|could not) submit your application",re.I)
CONFIRMED=re.compile(r"\b(?:(?:thank you|thanks) for (?:applying|your application)|application (?:has been |was )?(?:successfully )?(?:received|submitted|sent)|we(?: have|’ve|'ve)? received your application|successfully applied)\b",re.I)
_CONTRADICTION=re.compile(
    r"\b(?:failed|failure|error|unsuccessful|unable to|could not|couldn['’]t|did not|didn['’]t|"
    r"(?:complete|finish|continue|submit) (?:your|the|this) (?:application|form)|"
    r"application (?:is )?(?:incomplete|in progress|pending submission)|"
    r"not (?:yet |been )?(?:received|submitted|sent|created)|no application|try again|something went wrong)\b",re.I)
_GUIDANCE=re.compile(r'\b(?:help|FAQ|you will see|(?:example|sample|preview)'
                     r'(?=\s*[:.!]|$|\s+(?:of|message|confirmation|receipt|status|response)\b))\b',re.I)


def receipt_phrases(text):
    return {m.group().casefold() for m in CONFIRMED.finditer(text)}


def new_receipt_phrases(text, before):
    prior=before.get('receipt_phrases')
    if prior is None:prior=receipt_phrases(before.get('page_text',''))
    return receipt_phrases(text).difference(prior)


def receipt_conflict(job, url, text, traffic):
    """A valid form POST cannot confirm a different opening or a non-application request."""
    destination=urlsplit(url)
    path=unquote(destination.path)
    if re.search(r'/(?:help|support|contact|feedback|newsletter|subscribe)(?:[-_/]|$)',path,re.I):return True
    if re.search(r'\b(?:your|the) (?:contact request|support ticket|feedback|subscription)\b',text,re.I):return True
    origins={urlsplit(r['url'])[:2] for r in traffic.get('responses',[]) if r.get('form_post')}
    if origins and destination[:2] not in origins and destination[:2]!=urlsplit(job['apply_url'] or job['url'])[:2]:return True
    routes=[url,job['apply_url'] or job['url']]
    routes.extend(r['url'] for r in traffic.get('responses',[]) if r.get('form_post'))
    # Hosted forms also use opaque posting IDs. Keep identity across redirects.
    provider, _, expected = (job['external_key'] or '').partition(':')
    hosted = None
    for route in routes:
        parts = urlsplit(route)
        if provider in ('ashby','lever') or parts.hostname in ('jobs.ashbyhq.com','jobs.lever.co','jobs.eu.lever.co'):
            identity = re.match(r'^/([^/]+)/([a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12})(?:/|$)',
                                unquote(parts.path),re.I)
            if not identity:continue
            current = (identity[1].casefold(),identity[2].casefold())
            if provider in ('ashby','lever') and expected and current[1] != expected.casefold():return True
            if hosted and current != hosted:return True
            hosted = current
    ids={value for route in routes for value in re.findall(r'/jobs?/(\d+)(?:/|$)',unquote(urlsplit(route).path),re.I)}
    key=re.fullmatch(r'greenhouse:(\d+)',job['external_key'] or '')
    if key:
        ids.add(key[1])
        if path.startswith('/embed/job_app/'):ids.update(parse_qs(destination.query).get('token',[]))
    if len(ids)>1:return True
    for title in re.findall(r'\b(?:applying|your application) for (?:the |our )?([^.!?;\n]{1,200})',text,re.I):
        role=re.split(r'\s+(?:position|role|opening|at|with)\b',title,1,flags=re.I)[0]
        if ' '.join(role.casefold().split())!=' '.join(job['title'].casefold().split()):return True
    return False


def receipt_match(text, before, traffic, *, corroborated=False):
    """Require a fresh receipt and independent evidence of the same submission."""
    if before.get('observation_error') or traffic.get('navigation_error'):return None
    if _CONTRADICTION.search(text) or CODE_GATE.search(text):return None
    writes=traffic.get('write_requests') or []
    responses=traffic.get('responses') or []
    if not corroborated and not any(r.get('form_post') and 200<=r.get('status',0)<400 for r in responses):return None
    for response in responses:
        if 200<=response.get('status',0)<400:continue
        if not (corroborated and response.get('empty_followup')):return None
    if writes:
        if Counter(r.get('url') for r in writes)!=Counter(r.get('url') for r in responses):return None
        if all(r.get('url') in _TELEMETRY for r in writes):return None
    fresh=new_receipt_phrases(text,before)
    for match in CONFIRMED.finditer(text):
        if match.group().casefold() not in fresh:continue
        lead,_,prefix=text[:match.start()].rpartition('\n')
        if prefix.strip() and not re.fullmatch(r"your|you(?: have|[’']ve)?",prefix.strip(),re.I):continue
        tail=text[match.end():].strip()
        line=tail.split('\n',1)[0]
        if _GUIDANCE.search(lead.rstrip().split('\n')[-1]) or _GUIDANCE.search(line):continue
        if re.match(r"(?:is|means|will|would|should|may|when|if)\b",line,re.I):continue
        if '?' not in line.split('.',1)[0]:return match


def recover_provider_failures(store):
    """Operator repair of legacy unsent applications mislabeled after AI throttling."""
    repaired=[]
    for row in store.rows("SELECT DISTINCT j.id FROM job j JOIN task t ON t.job_id=j.id WHERE j.status='needs_you' AND j.submission_state='none' AND j.archived=0 AND t.state='open' AND t.kind='browser' AND (t.body LIKE '%429 Too Many Requests%' OR t.body LIKE '%Selected model is at capacity.%')"):
        jid=row['id']
        if not restart_reason(store,jid):continue
        with store.connect(True) as c:
            if c.execute("SELECT id FROM run WHERE job_id=? AND state='running'",(jid,)).fetchone():continue
            changed=c.execute("UPDATE job SET status='matched',updated_at=? WHERE id=? AND status='needs_you' AND submission_state='none' AND archived=0",(now(),jid)).rowcount
            if not changed:continue
            c.execute("UPDATE task SET state='done',updated_at=?,resolved_at=? WHERE job_id=? AND state='open' AND kind='browser' AND (body LIKE '%429 Too Many Requests%' OR body LIKE '%Selected model is at capacity.%') AND coalesce(json_extract(details,'$.question'),'')=''",(now(),now(),jid))
        store.enqueue('apply',jid)
        store.event('application_repair','AI rate-limit failure repaired; the unsent application is queued to continue.',jid)
        repaired.append(jid)
    return repaired

def confirm_saved_receipts(store):
    """Recover exact ATS receipt pages saved by a pending attempt."""
    confirmed=[]
    for job in store.rows("SELECT * FROM job WHERE submission_state='pending' AND status='uncertain' AND archived=0"):
        source=re.fullmatch(r'greenhouse:([A-Za-z0-9_-]+)',job['source'] or '')
        key=re.fullmatch(r'greenhouse:(\d+)',job['external_key'] or '')
        event=store.one("SELECT * FROM event WHERE job_id=? AND kind='submission_observation' ORDER BY created_at DESC LIMIT 1",(job['id'],))
        if not event:continue
        evidence=json.loads(event['details']);url=urlsplit(evidence.get('url',''));query=parse_qs(url.query)
        exact=bool(source and key and url.hostname=='job-boards.greenhouse.io' and (url.path==f'/{source[1]}/jobs/{key[1]}/confirmation' or
            url.path=='/embed/job_app/confirmation' and query.get('for')==[source[1]] and query.get('token')==[key[1]]))
        ashby_source=re.fullmatch(r'ashby:([A-Za-z0-9_-]+)',job['source'] or '')
        ashby_key=re.fullmatch(r'ashby:([a-f0-9-]{36})',job['external_key'] or '')
        if ashby_source and ashby_key and url.hostname=='jobs.ashbyhq.com':
            path=url.path.rstrip('/').casefold()
            expected=f'/{ashby_source[1]}/{ashby_key[1]}'.casefold()
            exact=(path in (expected,expected+'/application') and bool(re.search(r'(?:^|\n)Success(?:\n|$)',evidence.get('page_text','')))
                and any(r.get('url')=='https://jobs.ashbyhq.com/api/non-user-graphql' and 200<=r.get('status',0)<300 for r in evidence.get('responses',[])))
        attempt=store.one("SELECT max(created_at) stamp FROM event WHERE job_id=? AND kind='submitting'",(job['id'],))['stamp']
        if (url.scheme!='https' or not exact
                or evidence.get('stage')!='click_returned' or evidence.get('error') or evidence.get('observation_error')
                or evidence.get('form_errors') or evidence.get('network_request_count')==0
                or not attempt or event['created_at']<attempt):continue
        prior=store.one("""SELECT details FROM event WHERE job_id=? AND kind='submission_observation'
                           AND created_at BETWEEN ? AND ? AND json_extract(details,'$.stage')='before_click'
                           ORDER BY created_at DESC LIMIT 1""",(job['id'],attempt,event['created_at']))
        # Older logs predate form_post. Ashby already required its API response above.
        endpoint=f'https://job-boards.greenhouse.io/{source[1]}/jobs/{key[1]}' if source and key else None
        delivered=bool(ashby_source or endpoint and any(
            w.get('method')=='POST' and w.get('url')==endpoint for w in evidence.get('write_requests') or []))
        if not receipt_match(evidence.get('page_text',''),json.loads(prior['details']) if prior else {},evidence,corroborated=delivered):continue
        if receipt_conflict(job,evidence['url'],evidence['page_text'],evidence):continue
        with store.connect(True) as c:
            changed=c.execute("UPDATE job SET status='applied',submission_state='confirmed',applied_at=coalesce(applied_at,?),updated_at=? WHERE id=? AND status='uncertain' AND submission_state='pending' AND archived=0",(event['created_at'],now(),job['id'])).rowcount
            if not changed:continue
            c.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE job_id=? AND state='open' AND kind IN ('browser','submission_uncertain')",(now(),now(),job['id']))
        store.event('submitted','Application confirmed from its saved employer receipt page',job['id'],{'url':evidence['url'],'page_text':evidence['page_text'],'source_event_id':event['id'],'confirmed_at':event['created_at'],'document_id':job['document_id'],'answers':json.loads(job['answers'])})
        confirmed.append(job['id'])
    return confirmed

def rejected_submission(evidence):
    errors=' '.join(evidence.get('form_errors') or [])
    return bool(SITE_REJECTED.search(errors) and 'flagged as possible spam' in errors.lower() and 'submit your application again' in errors.lower())

def validation_rejected(evidence):
    errors=' '.join(evidence.get('form_errors') or [])
    # Explicit server rejection, not a generic error, CAPTCHA, or a still-visible
    # application form. This wording identifies required answers not accepted.
    return bool(re.search(r'your form needs corrections',errors,re.I) and re.search(r'missing entry for required field:',errors,re.I))

def employer_application_limit(evidence):
    errors=' '.join(evidence.get('form_errors') or [])
    return bool(SITE_REJECTED.search(errors) and re.search(r'has a \d+ days cooling time after \w+ applications',errors,re.I))

def confirmation_step(evidence):
    """PostHog's first Submit opens a confirmation; only telemetry was sent."""
    url=urlsplit(evidence.get('url',''));text=evidence.get('page_text','')
    writes=evidence.get('write_requests')
    return bool(not evidence.get('error') and not evidence.get('form_errors')
        and url.hostname=='posthog.com' and url.path.startswith('/careers/')
        and 'Submit your application?' in text
        and 'You cannot edit your answers after you submit. Check them before you continue.' in text
        and re.search(r'Keep editing\s+Submit application\s*$',text)
        and isinstance(writes,list)
        and all(urlsplit(r.get('url','')).hostname=='internal-c.posthog.com'
            and urlsplit(r.get('url','')).path in ('/i/v0/e/','/s/') for r in writes))

def challenge_only_writes(evidence,*,include_verification=False):
    if evidence.get('possible_receipt') or evidence.get('unclassified_get'):return False
    writes=evidence.get('write_requests')
    def challenge(request):
        url=urlsplit(request.get('url',''))
        operations='reload|replaceimage|userverify|clr' if include_verification else 'reload|replaceimage'
        return url.hostname in ('www.recaptcha.net','www.google.com') and bool(re.fullmatch(r'/recaptcha/(?:enterprise|api2)/(?:'+operations+')',url.path))
    def telemetry(request):
        url=urlsplit(request.get('url',''))
        return url.hostname=='browser-intake-datadoghq.com' and url.path in ('/api/v2/rum','/api/v2/replay')
    error=evidence.get('error','')
    provider_stopped=include_verification and error=='ProviderUnavailable: Selected model is at capacity. Please try a different model.'
    return bool((not error or provider_stopped) and urlsplit(evidence.get('url','')).hostname=='jobs.ashbyhq.com' and isinstance(writes,list) and writes
        and re.search(r'select all (?:images|squares) with',evidence.get('page_text',''),re.I)
        and any(challenge(r) for r in writes) and all(challenge(r) or telemetry(r) for r in writes))

_TELEMETRY={
    'https://px.ads.linkedin.com/wa/',
    'https://b.clarity.ms/collect',
    'https://browser-intake-datadoghq.com/api/v2/rum',
    'https://browser-intake-datadoghq.com/api/v2/replay',
}
_HUMAN_CHECK=re.compile(r"verifying you['’]re human\.\s*if a checkbox appears, tick it, then submit again\.",re.I)
_HCAPTCHA_LOAD=re.compile(r'https://api\.hcaptcha\.com/getcaptcha/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',re.I)


def live_submission_block(evidence,before):
    """Only a positive blocker plus a complete, known-safe write log releases a live hold."""
    writes=evidence.get('write_requests')
    responses=evidence.get('responses')
    count=evidence.get('network_request_count')
    text=evidence.get('page_text','')
    if (evidence.get('stage')!='click_returned' or evidence.get('error') or new_receipt_phrases(text,before)
            or evidence.get('observation_error') or evidence.get('unreadable_validation_frames')
            or not isinstance(writes,list) or not isinstance(responses,list)
            or type(count) is not int or count<len(writes) or len(responses)>len(writes)
            or evidence.get('unclassified_get') or (count and not writes)
            or any(r.get('method')!='POST' or not r.get('url','').startswith('https://') for r in writes)):
        return None
    urls={r['url'] for r in writes}
    if any(r.get('url') not in urls or not 200<=r.get('status',0)<300 for r in responses):return None
    if challenge_only_writes(evidence):return 'verification'

    page=urlsplit(evidence.get('url',''))
    if page.scheme!='https' or before.get('observation_error') or before.get('unreadable_validation_frames'):return None
    if not page.hostname or before.get('url')!=evidence.get('url'):return None
    errors=set(evidence.get('form_errors',[]))-set(before.get('form_errors',[]))
    other=urls-_TELEMETRY
    if page.hostname=='jobs.lever.co' and page.path.rstrip('/').endswith('/apply'):
        if (other and all(_HCAPTCHA_LOAD.fullmatch(url) for url in other)
                and any(re.fullmatch(r'Please try again\.\s*(?:⚠️?)?',e,re.I) for e in errors)):
            return 'verification'
    if other:return None
    if (_HUMAN_CHECK.search(text)
            and not _HUMAN_CHECK.search(before.get('page_text',''))):
        return 'verification'
    if page.hostname in ('boards.greenhouse.io','job-boards.greenhouse.io') and any(
            re.search(r'(?:^|: )Invalid field$',error,re.I) for error in errors):
        return 'validation'


def recover_verification_blocks(store):
    """Aged complete request logs can prove verification never sent a form."""
    resolved=[]
    for job in store.rows("SELECT * FROM job WHERE status='uncertain' AND submission_state='pending' AND archived=0"):
        event=store.one("SELECT * FROM event WHERE job_id=? AND kind='submission_observation' ORDER BY created_at DESC LIMIT 1",(job['id'],))
        if not event:continue
        evidence=json.loads(event['details'])
        if (evidence.get('stage')!='click_returned' or not challenge_only_writes(evidence,include_verification=True)
                or now()-event['created_at']<120 or store.get('gmail_synced',0)<event['created_at']+60):continue
        ambiguous_mail=False
        for message in store.rows("SELECT job_id,subject,body,processed,category FROM message WHERE received_at>? AND (category='receipt' OR processed=0)",(event['created_at']-60,)):
            related=message['job_id']==job['id'] or not message['job_id'] and job['company'].casefold() in (message['subject']+' '+message['body']).casefold()
            if related:ambiguous_mail=True;break
        if ambiguous_mail:continue
        with store.connect(True) as c:
            if c.execute("SELECT 1 FROM run WHERE job_id=? AND state='running'",(job['id'],)).fetchone():continue
            if c.execute("SELECT 1 FROM event WHERE job_id=? AND created_at>? AND kind IN ('submitted','email_receipt','manual_verification','captcha_action','submitting','submission_observation')",(job['id'],event['created_at'])).fetchone():continue
            changed=c.execute("UPDATE job SET status='needs_you',submission_state='none',updated_at=? WHERE id=? AND status='uncertain' AND submission_state='pending' AND archived=0",(now(),job['id'])).rowcount
            if not changed:continue
            c.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE job_id=? AND state='open' AND kind IN ('browser','submission_uncertain')",(now(),now(),job['id']))
        store.task('browser','Site verification did not finish','The complete saved request log shows only verification requests, with no application request. No receipt was found after checking Gmail. The application was not sent.',job['id'],details={'question':'','intervention':'verification'},priority=2)
        store.event('submission_audit','Verified unfinished CAPTCHA attempt; removed from Unconfirmed.',job['id'],{'source_event_id':event['id'],'gmail_checked_at':store.get('gmail_synced')})
        resolved.append(job['id'])
    return resolved

def unfinished_click(evidence):
    if evidence.get('error') or evidence.get('possible_receipt') or evidence.get('unclassified_get'):return None
    if evidence.get('network_request_count')==0 and not evidence.get('responses'):
        return 'The submit click generated no network requests, and no later completion or receipt exists after checking Gmail.'
    # A visible challenge alone is ambiguous. This known ATS pattern also
    # requires bounded network evidence showing only challenge loading/image
    # replacement, never verification or an application endpoint response.
    responses=evidence.get('responses') or []
    writes=evidence.get('write_requests')
    if challenge_only_writes(evidence):
        return 'Verification was unfinished. The complete network record contains only challenge loading or page telemetry, with no application submission request.'
    if isinstance(writes,list):return None  # A complete record overrides the older response-only heuristic.
    if (urlsplit(evidence.get('url','')).hostname=='jobs.ashbyhq.com'
            and isinstance(evidence.get('network_request_count'),int)
            and 0<len(responses)<8
            and re.search(r'select all (?:images|squares) with',evidence.get('page_text',''),re.I)):
        for response in responses:
            u=urlsplit(response.get('url',''))
            if u.hostname not in ('www.recaptcha.net','www.google.com') or not re.fullmatch(r'/recaptcha/(?:enterprise|api2)/(?:reload|replaceimage)',u.path):return None
        return 'The recorded final step was an unfinished verification challenge; only challenge-loading responses were recorded, with no later completion or receipt after checking Gmail.'
    return None

def state(store,jid):
    return store.get('recovery:'+jid,{'restarts':0,'fresh':False,'reason':'','retry_at':None})

def summary(store,jid):
    result=state(store,jid)
    result['attempts']=store.one("SELECT coalesce(sum(attempts),0) n FROM run WHERE job_id=? AND kind='apply'",(jid,))['n']
    result['max_restarts']=MAX_RESTARTS
    return result

def progress(store,job):
    jid=job['id']
    event=store.one("SELECT * FROM event WHERE job_id=? AND kind IN ('submission_observation','submitted','email_receipt','reconciled','submission_rejected','submission_blocked') ORDER BY created_at DESC LIMIT 1",(jid,))
    evidence=json.loads(event['details']) if event else {}
    result={'submit_clicks':store.one("SELECT count(*) n FROM event WHERE job_id=? AND kind='submission_click'",(jid,))['n'],
            'fresh_restarts':store.one("SELECT count(*) n FROM event WHERE job_id=? AND kind='application_restart'",(jid,))['n']}
    receipt=store.one("SELECT details FROM event WHERE job_id=? AND kind='submitted' ORDER BY created_at DESC LIMIT 1",(jid,))
    result['receipt_image']=json.loads(receipt['details']).get('screenshot') if receipt else None
    result['last_screen']=store.get('last_screen:'+jid)
    from .sessions.screenshots import latest
    with store.snapshot_connection() as c:
        result['manual_screen']=latest(c,jid)
    status=job['status']
    if job['submission_state'] in ('confirmed','confirmed_manual','manual'):
        result.update(summary='Application received' if job['submission_state']=='confirmed' else 'Application recorded as submitted',detail='Receipt was confirmed on the employer’s site or by email.' if job['submission_state']=='confirmed' else 'Recorded from your confirmation. Recruiter emails continue to be monitored.')
    elif status=='applying':
        result.update(summary='Completing final verification' if job['submission_state']=='pending' else 'Completing the application',detail='The agent is checking the site response and any emailed code.' if job['submission_state']=='pending' else 'The agent is working through the employer’s form.')
    elif job['submission_state']=='pending':
        known=rejected_submission(evidence) or validation_rejected(evidence) or unfinished_click(evidence) or CODE_GATE.search(evidence.get('page_text',''))
        result.update(summary='Final step did not finish' if known else 'Receipt not yet established',detail='The saved site evidence shows an unfinished or rejected attempt. Recovery checks the inbox before deciding whether to retry.' if known else 'The old attempt lacks enough evidence to prove success or failure. Inbox monitoring continues; another submission is held.')
    elif status=='needs_you':
        task=store.one("SELECT details,body FROM task WHERE job_id=? AND kind='browser' AND state='open' ORDER BY updated_at DESC LIMIT 1",(jid,))
        question=json.loads(task['details']).get('question') if task else None
        result.update(summary='Waiting for an answer' if question else 'Stopped before submission',detail=question or (task['body'] if task else 'The agent needs a technical repair before continuing.'))
    elif status in ('matched','queued'):
        result.update(summary='Queued to continue',detail='No confirmed submission. The next work session will complete or restart the form as needed.')
    else:result.update(summary='Application has not been submitted',detail='')
    return result

def restart_reason(store,jid):
    job=store.job(jid)
    if not job or job['archived'] or job['status'] in ('skipped','withdrawn','rejected','applied','interview','assessment','offer','applying'): return None
    if store.one("SELECT id FROM task WHERE job_id=? AND state='open' AND json_extract(details,'$.employer_application_limit')=1",(jid,)):return None
    if store.one("SELECT id FROM task WHERE job_id=? AND kind='browser' AND state='open' AND coalesce(json_extract(details,'$.question'),'')<>''",(jid,)): return None
    # Stuck verification retains its evidence without repeated automatic restarts.
    if store.one("SELECT id FROM task WHERE job_id=? AND kind='browser' AND state='open' AND json_extract(details,'$.intervention')='verification'",(jid,)):return None
    if job['submission_state']=='none':
        rejected=store.one("SELECT details FROM event WHERE job_id=? AND kind='submission_rejected' ORDER BY created_at DESC LIMIT 1",(jid,))
        if rejected and rejected_submission(json.loads(rejected['details'])):
            return 'The site explicitly rejected this submission as possible spam and invited another attempt.'
        return 'The previous attempt stopped before submission.'
    if job['submission_state']!='pending': return None
    event=store.one("SELECT * FROM event WHERE job_id=? AND kind='submission_observation' ORDER BY created_at DESC LIMIT 1",(jid,))
    if not event: return None
    latest=store.one("SELECT max(created_at) stamp FROM event WHERE job_id=? AND kind='submitting'",(jid,))
    if latest['stamp'] and event['created_at']<latest['stamp']: return None
    evidence=json.loads(event['details'])
    if evidence.get('possible_receipt') or evidence.get('unclassified_get'):return None
    rejected=rejected_submission(evidence)
    invalid=validation_rejected(evidence)
    unfinished=unfinished_click(evidence)
    if evidence.get('stage')!='click_returned' or not (rejected or invalid or unfinished or CODE_GATE.search(evidence.get('page_text',''))): return None
    # An explicit unfinished email-code gate is stronger evidence than absent mail.
    if now()-event['created_at']<120 or store.get('gmail_synced',0)<event['created_at']+60: return None
    if store.one("SELECT id FROM event WHERE job_id=? AND created_at>? AND kind IN ('submitted','email_receipt','manual_verification','captcha_action')",(jid,event['created_at'])): return None
    if store.one("SELECT id FROM event WHERE job_id=? AND created_at>=? AND kind='verification' AND text NOT LIKE 'Checking Gmail%'",(jid,latest['stamp'] or event['created_at'])): return None
    for msg in store.rows('SELECT job_id,subject,body,processed,category FROM message WHERE received_at>?',(event['created_at']-60,)):
        # A receipt already linked to another role at the same employer must
        # not hold this unfinished application. Unlinked employer mail remains
        # conservative until it can be matched to a particular role.
        related=msg['job_id']==jid or not msg['job_id'] and job['company'].casefold() in (msg['subject']+' '+msg['body']).casefold()
        if related and (msg['category']=='receipt' or not msg['processed'] and not re.search(r'security code|verification code',msg['subject'],re.I)): return None
    if rejected:return 'The site explicitly rejected this submission as possible spam and invited another attempt; no receipt exists after checking Gmail.'
    if invalid:return 'The site explicitly rejected the form because required fields were missing; no later completion or receipt exists after checking Gmail.'
    if unfinished:return unfinished
    return 'The site explicitly required an emailed code before submission, and no later code-entry or receipt evidence exists.'

def schedule_restart(store,jid,reason,*,delay=60):
    if store.get('daily_sessions'):return False
    eligible=restart_reason(store,jid)
    if not eligible: return False
    if 'explicitly rejected this submission' in eligible:
        delay=max(delay,900)
        reason='The site reported that submission failed its spam check. Retrying after a 15-minute cooldown.'
    with store.connect(True) as c:
        row=c.execute('SELECT value FROM setting WHERE key=?',('recovery:'+jid,)).fetchone()
        old=json.loads(row[0]) if row else {'restarts':0}
        if old.get('fresh') or old.get('restarts',0)>=MAX_RESTARTS: return False
        current=c.execute('SELECT status,submission_state FROM job WHERE id=?',(jid,)).fetchone()
        if current['submission_state'] not in ('none','pending') or current['status'] in ('applied','interview','assessment','offer','rejected','withdrawn','skipped','applying'): return False
        updated={**old,'restarts':old.get('restarts',0)+1,'fresh':True,'reason':reason[:500],'retry_at':now()+delay}
        if needs_visible_retry(store,jid):updated['browser_mode']='visible'
        c.execute('INSERT OR REPLACE INTO setting VALUES(?,?)',('recovery:'+jid,json.dumps(updated)))
        c.execute("UPDATE job SET status='matched',submission_state='none',updated_at=? WHERE id=?",(now(),jid))
        c.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE job_id=? AND state='open' AND kind IN ('browser','submission_uncertain')",(now(),now(),jid))
        c.execute("UPDATE run SET state='cancelled' WHERE job_id=? AND kind='apply' AND state='queued'",(jid,))
    store.event('application_restart',f'Fresh attempt {updated["restarts"]}/{MAX_RESTARTS} queued: {reason}',jid,{'evidence':eligible,'retry_at':updated['retry_at']})
    # Called after the current run finishes; enqueue also deduplicates repeated checks.
    store.enqueue('apply',jid,delay=delay,priority=-5)
    return True


def restart_after_repair(store,jid,reason):
    """Explicit operator repair, separate from the bounded automatic allowance.

    Call only for a user-requested repair. Submission evidence is still required;
    this cannot release an ambiguous send or an unanswered candidate question.
    """
    eligible=restart_reason(store,jid)
    if not eligible:return False
    delay=900 if 'explicitly rejected this submission' in eligible else 0
    with store.connect(True) as c:
        job=c.execute('SELECT status,submission_state,archived FROM job WHERE id=?',(jid,)).fetchone()
        if not job or job['archived'] or job['status'] not in ('needs_you','uncertain','matched','queued'):return False
        if c.execute("SELECT id FROM run WHERE job_id=? AND kind='apply' AND state='running'",(jid,)).fetchone():return False
        row=c.execute('SELECT value FROM setting WHERE key=?',('recovery:'+jid,)).fetchone()
        old=json.loads(row[0]) if row else {'restarts':0}
        if old.get('fresh') and c.execute("SELECT id FROM run WHERE job_id=? AND kind='apply' AND state IN ('queued','running')",(jid,)).fetchone():return False
        updated={**old,'fresh':True,'reason':reason[:500],'retry_at':now()+delay,'operator_retries':old.get('operator_retries',0)+1}
        if needs_visible_retry(store,jid):updated['browser_mode']='visible'
        c.execute('INSERT OR REPLACE INTO setting VALUES(?,?)',('recovery:'+jid,json.dumps(updated)))
        c.execute("UPDATE job SET status='matched',submission_state='none',updated_at=? WHERE id=?",(now(),jid))
        c.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE job_id=? AND state='open' AND kind IN ('browser','submission_uncertain')",(now(),now(),jid))
        c.execute("UPDATE run SET state='cancelled' WHERE job_id=? AND kind='apply' AND state='queued'",(jid,))
    store.event('application_restart','Application queued after a verified repair: '+reason,jid,{'automatic':False,'evidence':eligible,'retry_at':updated['retry_at']})
    store.enqueue('apply',jid,delay=delay,priority=-10)
    return True


def needs_visible_retry(store,jid):
    """Only explicit rejection/verification evidence selects this browser fallback.

    Callers must first establish restart eligibility; this never releases a
    submission reservation or provides additional automatic retry attempts.
    """
    job=store.job(jid)
    if urlsplit(job['apply_url'] or job['url']).hostname!='jobs.ashbyhq.com':return False
    event=store.one("SELECT details FROM event WHERE job_id=? AND kind='submission_observation' ORDER BY created_at DESC LIMIT 1",(jid,))
    if not event:return False
    evidence=json.loads(event['details'])
    return bool(rejected_submission(evidence) or challenge_only_writes(evidence,include_verification=True))
