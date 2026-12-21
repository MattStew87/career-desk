from __future__ import annotations

import asyncio
import fcntl
import json
from contextlib import nullcontext
from datetime import datetime,timedelta
from zoneinfo import ZoneInfo

from playwright.async_api import TimeoutError as BrowserTimeout

from . import networking, discovery, matching, recovery, knowledge, company_policy, compensation
from .browser import ApplicationStepLimit
from .mail import classify_pending, classify_known_mail
from .profile import Profile, Preferences, readiness
from .providers import ProviderUnavailable, DailyLimitReached, TemporaryProviderError, ProviderCooldown, provider_cooldown
from .store import now
from .research_access import ResearchUnavailable


class Worker:
    def __init__(self,store,ai,browser,gmail,telegram):
        self.store,self.ai,self.browser,self.gmail,self.telegram=store,ai,browser,gmail,telegram
        self.runner=None;self.scheduler=None;self.lockfile=None;self.active=None;self.background=None;self.extra_workers=[]
        self.mail_watch=None;self.mail_lock=asyncio.Lock();self.grading_lock=asyncio.Lock()
        self.actives={}
        self.answer_waiters={}
        from .research import Research
        self.research=Research(store,ai,telegram)
        from .proactive.sessions import Engine
        self.proactive=Engine(store,ai,self.research)

    def recover(self):
        if self.store.get('daily_sessions'):
            from .sessions import _pause
            with self.store.connect(True) as c:
                _pause(c,True)
        from .mail import merge_booking_reminders
        merge_booking_reminders(self.store)
        company_policy.migrate_daily_policy(self.store)
        company_policy.seed_history(self.store)
        for job in self.store.rows("SELECT id FROM job WHERE submission_state='pending'"):
            self.store.update_job(job['id'],status='uncertain')
            self.store.task('submission_uncertain','Submission not confirmed','Pine restarted before confirmation arrived. No answer is needed from you. Gmail monitoring continues; saved submission evidence is in application details.',job['id'],priority=1)
        for run in self.store.rows("SELECT * FROM run WHERE state='running'"):
            job=self.store.job(run['job_id']) if run['job_id'] else None
            if run['kind']=='apply' and job and job['submission_state']!='none': self.store.finish(run['id'],'waiting','Previous submission needs reconciliation')
            else: self.store.execute("UPDATE run SET state='queued',available_at=?,updated_at=? WHERE id=?",(now(),now(),run['id']))
        self.store.execute("UPDATE draft SET state='uncertain' WHERE state='sending'")
        for row in self.store.rows("SELECT id,job_id,message_id FROM draft WHERE state='uncertain'"):
            self.store.task('email_uncertain','Check whether an email was sent','Check Sent mail before sending this reply again.',row['job_id'],key='draft:'+row['id'],details={'draft_id':row['id'],'message_id':row['message_id']},priority=1)

    async def start(self):
        self.lockfile=open(self.store.root/'worker.lock','a')
        try: fcntl.flock(self.lockfile,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError: raise RuntimeError('Another Career Desk worker is already using this data directory')
        self.recover()
        await self.research.start()
        self.proactive.start()
        self.runner=asyncio.create_task(self.loop(('apply',)))
        self.background=asyncio.create_task(self.loop(('scan','posting_check','company_board','contact_email')))
        self.extra_workers=[asyncio.create_task(self.loop(kinds)) for kinds in [('apply',),('import',),('mail',),('answer','questions'),('reader_repair',),*[('evaluate','network_score')]*3]]
        from .saic_review import clock
        self.extra_workers.append(asyncio.create_task(clock(self.store,self.ai)))
        self.scheduler=asyncio.create_task(self.schedule())

    async def schedule(self):
        last_telegram=0
        while True:
            try:
                p=Preferences(**self.store.get('preferences',{})); stamp=now()
                daily=self.store.get('daily_sessions')
                if (not daily or not p.paused) and stamp-self.store.get('posting_checks_scheduled',0)>=300:
                    from . import posting_health, company_boards
                    posting_health.schedule(self.store)
                    await asyncio.to_thread(company_boards.schedule,self.store)
                    from .contact_email import schedule as schedule_emails
                    schedule_emails(self.store)
                    self.store.set('posting_checks_scheduled',stamp)
                self.store.set('worker_heartbeat',stamp)
                drain=self.store.get('application_drain',{})
                if daily:
                    from .sessions.engine import tick
                    tick(self.store)
                elif drain.get('enabled') and not p.paused:
                    from .overnight import finish_if_idle
                    finish_if_idle(self.store)
                if self.store.secret('gmail_tokens'):
                    watching=self.store.get('submission_mail_watch_until',0)>stamp
                    if watching and (self.mail_watch is None or self.mail_watch.done()):
                        self.mail_watch=asyncio.create_task(self.watch_submission_mail())
                    elif not watching and stamp-self.store.get('mail_scheduled',0)>=p.mail_minutes*60:
                        self.store.enqueue('mail');self.store.set('mail_scheduled',stamp)
                if stamp-self.store.get('reader_repairs_scheduled',0)>=3600:
                    from .reader_repairs import schedule as schedule_reader_repairs
                    schedule_reader_repairs(self.store);self.store.set('reader_repairs_scheduled',stamp)
                if stamp-last_telegram>=30:
                    try:
                        await self.telegram.tick();self.store.set('telegram_error',None)
                    except Exception: self.store.set('telegram_error','Telegram connection needs attention')
                    last_telegram=stamp
                cutoff=stamp-p.followup_days*86400
                self.schedule_followups(cutoff,p.followup_days)
                if stamp-self.store.get('portals_scheduled',0)>=60:
                    from .portals import schedule as schedule_portals
                    schedule_portals(self.store);self.store.set('portals_scheduled',stamp)
            except asyncio.CancelledError: raise
            except Exception:
                self.store.set('worker_error','A scheduled check failed. The worker will retry.')
            await asyncio.sleep(5)

    def daily_remaining(self,job_id=None):
        if Preferences(**self.store.get('preferences',{})).daily_volume_uncapped:return None
        start=datetime.now(ZoneInfo('America/New_York')).replace(hour=0,minute=0,second=0,microsecond=0).timestamp()
        # Uncertain attempts count too: do not outrun the daily cap by losing receipts.
        count=self.store.one("SELECT count(DISTINCT job_id) n FROM event WHERE kind='submitting' AND created_at>=?",(start,))['n']
        if job_id and self.store.one("SELECT id FROM event WHERE kind='submitting' AND job_id=? AND created_at>=? LIMIT 1",(job_id,start)):
            return max(1,Preferences(**self.store.get('preferences',{})).daily_limit-count)
        return Preferences(**self.store.get('preferences',{})).daily_limit-count

    def schedule_followups(self,cutoff,days):
        self.store.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE kind='followup' AND state='open' AND job_id IN (SELECT id FROM job WHERE status<>'applied' OR archived=1 OR submission_state='pending')",(now(),now()))
        for job in self.store.rows("SELECT id,company FROM job WHERE status='applied' AND submission_state<>'pending' AND applied_at<? AND archived=0 AND NOT EXISTS(SELECT 1 FROM task WHERE dedup_key='followup:'||job.id)",(cutoff,)):
            self.store.task('followup','Optional check-in',f'It has been {days} days since applying to {job["company"]} without a recorded status change. This is a reminder to consider contacting recruiting, not a request from the employer. Dismiss it if you do not want to follow up.',job['id'],key='followup:'+job['id'],priority=3)

    async def wait_for_answer(self,tid,timeout=20):
        # Subscribe before reading the row. Completion before the browser
        # connects is just as valid as a notification during the wait.
        event=asyncio.Event()
        listeners=self.answer_waiters.setdefault(tid,set())
        listeners.add(event)
        try:
            task=self.store.one("SELECT state,details FROM task WHERE id=? AND kind='browser'",(tid,))
            if not task or task['state']!='open' or json.loads(task['details']).get('answer_submission',{}).get('state')!='queued':
                return True
            try:
                await asyncio.wait_for(event.wait(),timeout)
                return True
            except asyncio.TimeoutError:
                return False
        finally:
            listeners.discard(event)
            if not listeners:self.answer_waiters.pop(tid,None)

    async def perform(self,run):
        kind=run['kind'];payload=json.loads(run['payload']);job_id=run['job_id']
        if kind=='scan':
            await discovery.scan(self.store)
        elif kind=='posting_check':
            from .posting_health import check
            await check(self.store,job_id)
        elif kind=='contact_email':
            from .contact_email import check
            await check(self.store,payload['person_id'],public_checked=payload.get('public_checked',False))
        elif kind=='reader_repair':
            from .reader_repairs import repair
            await repair(self.store,payload['source_id'])
        elif kind=='company_board':
            from .company_boards import discover
            await discover(self.store,payload['company'])
        elif kind=='import':
            from .job_import import import_posting
            async with asyncio.timeout(45):
                await import_posting(self.store,self.research,payload)
        elif kind=='answer':
            from .workflow import process_saved_answer
            await process_saved_answer(self.store,self.ai,payload)
            for listener in self.answer_waiters.get(payload['task_id'],()):
                listener.set()
        elif kind=='evaluate':
            if self.store.get('batch_grading_enabled',False) and run['attempts']==0:
                await self.evaluate_group(run)
            else:
                await matching.evaluate(self.store,self.ai,job_id)
        elif kind=='network_score':
            from .networking_score import backfill
            await backfill(self.store,self.ai,job_id)
            networking.ensure(self.store,job_id)
        elif kind=='apply':
            await self.browser.run(job_id)
        elif kind=='mail': await self.check_mail()
        elif kind=='questions': await knowledge.revisit_waiting(self.store,self.ai)
        else: raise ValueError('Unknown worker task')

    async def evaluate_group(self,first):
        from .batch_grading import grade_batch
        from . import roles,saic_review
        from .workflow import capacity
        p=Preferences(**self.store.get('preferences',{}))
        gate=nullcontext() if p.daily_volume_uncapped and not p.daily_model_call_limit else self.grading_lock
        async with gate:
            p=Preferences(**self.store.get('preferences',{}))
            if p.paused:
                self.store.execute("UPDATE run SET state='queued',available_at=?,attempts=max(0,attempts-1) WHERE id=?",(now()+60,first['id']))
                raise discovery.ScanPaused()
            profile=Profile(**self.store.get('profile',{})).model_dump()
            names=('preferences','application_drain','daily_sessions','batch_grading_enabled','grading_decision_only_enabled')
            def controls():
                values={name:self.store.get(name) for name in names}
                values['batch']=self.store.one("SELECT id,state FROM daily_batch WHERE state!='finished'")
                return values
            control_snapshot=controls()
            def unchanged():return control_snapshot==controls()
            job=self.store.job(first['job_id'])
            staged=bool(job and job['archived'] and self.store.one('SELECT 1 FROM batch_item WHERE job_id=? AND position IS NULL',(job['id'],)))
            remaining=capacity(self.store)
            size=4 if p.daily_volume_uncapped else min(4,max(1,p.daily_match_limit-remaining['evaluations']))
            runs=[first]
            for _ in range(size-1):
                extra=self.store.claim(('evaluate',),evaluation_staged=staged,first_attempt_only=True)
                if not extra:break
                runs.append(extra)
                current=self.store.job(extra['job_id'])
                self.actives[extra['id']]={'kind':'evaluate','job_id':extra['job_id'],
                    'company':current['company'] if current else None,'started_at':now()}
            self.publish_activity()
            try:
                eligible=[];jobs=[]
                for run in runs:
                    current=self.store.job(run['job_id'])
                    if current and company_policy.excluded(profile,current):
                        self.store.finish(run['id'],'cancelled','Employer excluded from job bot')
                        continue
                    compatible=(current and current['submission_state']=='none' and
                        current['status'] in ('saved','discovered','review','matched') and
                        not saic_review.belongs(current) and (not current['archived'] or staged))
                    reason=matching.hard_exclusion(current,profile) if compatible else None
                    if compatible and staged and not roles.plausible(current):
                        reason=reason or 'Outside applied automation and data engineering.'
                    if not compatible or reason:
                        await matching.evaluate(self.store,self.ai,run['job_id'],graded_result=None)
                        if run!=first:self.store.finish(run['id'])
                        continue
                    eligible.append(run);jobs.append(current)
                if eligible:
                    owner=self
                    class Guarded:
                        async def decide(self,*args,**kwargs):
                            if (not unchanged() or owner.store.get('preferences',{}).get('paused',True)
                                    or Profile(**owner.store.get('profile',{})).model_dump()!=profile):
                                raise discovery.ScanPaused()
                            return await owner.ai.decide(*args,**kwargs)
                    results=await grade_batch(self.store,Guarded(),jobs,profile,defer_networking=staged)
                    current_profile=Profile(**self.store.get('profile',{})).model_dump()
                    if not unchanged() or self.store.get('preferences',{}).get('paused',True) or current_profile!=profile:
                        raise discovery.ScanPaused()
                    for run,result in zip(eligible,results,strict=True):
                        if not unchanged():raise discovery.ScanPaused()
                        await matching.evaluate(self.store,self.ai,run['job_id'],graded_result=result)
                        if run!=first:self.store.finish(run['id'])
            except BaseException as error:
                for extra in runs[1:]:
                    state=self.store.one('SELECT state FROM run WHERE id=?',(extra['id'],))
                    if not state or state['state']!='running':continue
                    if isinstance(error,ProviderCooldown):
                        self.defer_provider(extra,error)
                    else:
                        if isinstance(error,DailyLimitReached):
                            retry=(datetime.now(ZoneInfo('America/New_York'))+timedelta(days=1)).replace(hour=0,minute=1,second=0,microsecond=0).timestamp()
                        else:
                            retry=now()+(0 if isinstance(error,asyncio.CancelledError) else 60)
                        self.store.execute("UPDATE run SET state='queued',available_at=?,error=?,updated_at=? WHERE id=?",
                            (retry,'Worker stopped' if isinstance(error,asyncio.CancelledError) else str(error)[:400],now(),extra['id']))
                raise
            finally:
                for extra in runs[1:]:self.actives.pop(extra['id'],None)
                self.publish_activity()

    async def check_mail(self):
        async with self.mail_lock:
            # Read delayed receipts from retained pages; never refresh or submit.
            for job_id, session in list(getattr(self.browser,'sessions',{}).items()):
                job=self.store.job(job_id)
                if not job or job['submission_state']!='pending' or session.get('busy') or self.browser.manual_active(job_id) or session['page'].is_closed(): continue
                try:
                    confirmed=await asyncio.wait_for(self.browser.confirmed(job_id,retained=True),8)
                    if not confirmed and hasattr(self.browser,'complete_email_verification'):
                        from .sessions import authorize
                        with self.store.connect() as c:
                            authorize(c,job_id)
                        attempt=self.store.one("SELECT max(created_at) stamp FROM event WHERE job_id=? AND kind='submitting'",(job_id,))
                        if attempt['stamp'] and now()-attempt['stamp']<600:
                            session['busy']=True
                            try: await asyncio.wait_for(self.browser.complete_email_verification(job_id,attempt['stamp']),40)
                            finally: session['busy']=False
                except asyncio.CancelledError: raise
                except Exception:
                    pass  # A closed/evicted page must not interrupt mailbox checks.
            await self.gmail.sync()
            recovery.confirm_saved_receipts(self.store)
            classify_known_mail(self.store)
            if self.ai_ready():
                try: await classify_pending(self.store,self.ai)
                except ProviderUnavailable: pass
            if not self.store.get('daily_sessions'):
                recovery.recover_verification_blocks(self.store)
            try: await self.gmail.organize()
            except Exception: self.store.set('gmail_label_error','Email monitoring is working, but filing messages failed. The next inbox check will retry.')
            if not self.store.get('daily_sessions') and not Preferences(**self.store.get('preferences',{})).paused:
                for job in self.store.rows("SELECT id FROM job WHERE submission_state='pending' AND archived=0"):
                    session=getattr(self.browser,'sessions',{}).get(job['id'])
                    if session and (session.get('busy') or self.browser.manual_active(job['id'])): continue
                    recovery.schedule_restart(self.store,job['id'],'Retrying a confirmed unfinished application after checking the inbox.')
            for message in self.store.rows('SELECT id,subject,sender,job_id FROM message WHERE processed=0 ORDER BY received_at DESC LIMIT 50'):
                self.store.task('mail_unclassified','Review an incoming email',message['subject']+' — '+message['sender'],message['job_id'],key='mail_unclassified:'+message['id'],details={'message_id':message['id']},priority=2)

    async def watch_submission_mail(self):
        # Separate from the application queue so a long form does not delay receipts.
        while self.store.get('submission_mail_watch_until',0)>now():
            try:
                await self.check_mail()
                self.store.set('mail_scheduled',now())
            except asyncio.CancelledError: raise
            except Exception:
                self.store.set('gmail_error','The follow-up inbox check failed; it will retry shortly.')
            remaining=self.store.get('submission_mail_watch_until',0)-now()
            if remaining>0: await asyncio.sleep(min(30,remaining))

    def ai_ready(self):
        if provider_cooldown(self.store):return False
        p=Preferences(**self.store.get('preferences',{}))
        return bool((p.provider!='codex_only' and p.model_api and self.store.secret('openai_key') and not p.api_exhausted) or (p.provider!='api_only' and p.model_codex and self.store.get('codex_connected')))

    def retry_application(self,run,error):
        if run['kind']!='apply' or not isinstance(error,(TemporaryProviderError,TimeoutError,BrowserTimeout,ApplicationStepLimit)): return False
        job=self.store.job(run['job_id'])
        # claim() returns the attempt count before incrementing it. Two retries max.
        if run['attempts']>=2 or not job or job['submission_state']!='none' or job['archived'] or job['status'] not in ('matched','queued','applying','needs_you'): return False
        continuing=isinstance(error,ApplicationStepLimit)
        message='Continuing from saved form progress' if continuing else str(error) if isinstance(error,TemporaryProviderError) else 'An AI or browser step timed out'
        retry_at=now()+(1 if continuing else 30*2**run['attempts'])
        self.store.update_job(job['id'],status='queued')
        self.store.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE job_id=? AND kind='browser' AND state='open' AND coalesce(json_extract(details,'$.question'),'')=''",(now(),now(),job['id']))
        self.store.execute("UPDATE run SET state='queued',available_at=?,error=?,updated_at=? WHERE id=?",(retry_at,message,now(),run['id']))
        self.store.event('application_retry','Continuing the application automatically from saved progress.' if continuing else 'Temporary agent error; retrying automatically. No answer needed.',job['id'],{'reason':message,'retry_at':retry_at})
        return True

    def defer_provider(self,run,error):
        if run['kind']=='apply':
            job=self.store.job(run['job_id'])
            if not job or job['submission_state']!='none' or job['archived'] or job['status'] in ('applied','interview','assessment','offer','rejected','withdrawn','skipped','uncertain'):
                self.store.finish(run['id'],'waiting','AI service paused; submission evidence must be reconciled.')
                return
            self.store.update_job(job['id'],status='queued')
        self.store.execute("UPDATE run SET state='queued',attempts=max(0,attempts-1),available_at=?,updated_at=?,error=? WHERE id=?",(error.retry_at,now(),str(error),run['id']))

    async def loop(self,kinds=None):
        while True:
            run=None
            try:
                run=self.store.claim(kinds)
                if not run:
                    await asyncio.sleep(1);continue
                p=Preferences(**self.store.get('preferences',{}))
                if run['job_id'] and run['kind'] in ('apply','evaluate','network_score','import'):
                    excluded_job=self.store.job(run['job_id'])
                    if excluded_job and company_policy.excluded(self.store.get('profile',{}),excluded_job):
                        self.store.finish(run['id'],'cancelled','Employer excluded from job bot');continue
                delayed=(p.paused and run['kind'] in ('scan','company_board','contact_email','reader_repair','evaluate','network_score','apply','questions')) or (run['kind'] in ('evaluate','network_score','answer','questions') and not self.ai_ready())
                if run['kind']=='apply':
                    job=self.store.job(run['job_id'])
                    from .experience_policy import exclusion,skip
                    from .location_policy import blocker
                    resolution=knowledge.question_resolution(self.store,job['id']) or {}
                    question=resolution.get('question','') if resolution.get('answer','').lower()=='no' else ''
                    profile=self.store.get('profile',{})
                    if not delayed and compensation.band(job,profile)=='below_minimum' and skip(self.store,job,compensation.EXCLUDED,policy='salary'):
                        self.store.finish(run['id'],'cancelled',compensation.EXCLUDED);continue
                    reason=blocker(job,profile,question)
                    if reason and not delayed and skip(self.store,job,reason,policy='location'):
                        self.store.finish(run['id'],'cancelled',reason);continue
                    from .roles import ml_exclusion
                    ml_reason=ml_exclusion(job)
                    if ml_reason and skip(self.store,job,ml_reason,policy='role'):
                        self.store.finish(run['id'],'cancelled',ml_reason);continue
                    experience_reason=exclusion(job)
                    if experience_reason and skip(self.store,job,experience_reason):
                        self.store.finish(run['id'],'cancelled',experience_reason);continue
                    if job['archived'] or job['status'] in ('skipped','withdrawn','applied','interview','offer','rejected','uncertain'):
                        self.store.finish(run['id'],'cancelled');continue
                    remaining=self.daily_remaining(job['id'])
                    delayed=delayed or not networking.ensure(self.store,job['id']) or self.browser.manual_active(job['id']) or (remaining is not None and remaining<=0) or not all(x['ok'] for x in readiness(self.store))
                    if not delayed:
                        gate=company_policy.check(self.store,job['id'])
                        if not gate['allowed']:
                            self.store.execute("UPDATE run SET state='queued',attempts=attempts-1,available_at=?,error=? WHERE id=?",(gate['until'] or now()+3600,gate['reason'],run['id']))
                            continue
                if delayed:
                    self.store.execute("UPDATE run SET state='queued',attempts=attempts-1,available_at=? WHERE id=?",(now()+60,run['id']))
                    await asyncio.sleep(.1);continue
                if run['kind']=='apply' and self.store.get('daily_sessions'):
                    from .sessions import authorize
                    with self.store.connect() as c:
                        authorize(c,run['job_id'])
                self.active=run
                active_job=self.store.one('SELECT company FROM job WHERE id=?',(run['job_id'],)) if run['job_id'] else None
                self.actives[run['id']]={'kind':run['kind'],'job_id':run['job_id'],'company':active_job['company'] if active_job else None,'started_at':now()}
                self.publish_activity()
                await self.perform(run)
                if run['kind']=='scan' and self.store.get('daily_sessions') and self.store.get('preferences',{}).get('paused'):
                    self.store.finish(run['id'],'queued')
                    continue
                if run['kind']!='evaluate' or self.store.one('SELECT state FROM run WHERE id=?',(run['id'],))['state']=='running':
                    self.store.finish(run['id'])
                if run['kind']=='apply':
                    job=self.store.job(run['job_id'])
                    if job and job['status']=='needs_you':
                        task=self.store.one("SELECT body,details FROM task WHERE job_id=? AND kind='browser' AND state='open' ORDER BY updated_at DESC LIMIT 1",(job['id'],))
                        if task and not json.loads(task['details']).get('question'): recovery.schedule_restart(self.store,job['id'],task['body'])
                self.store.set('worker_error',None)
            except asyncio.CancelledError:
                if run: self.store.finish(run['id'],'queued','Worker stopped')
                raise
            except discovery.ScanPaused:
                self.store.finish(run['id'],'queued')
            except ResearchUnavailable as e:
                if run and run['kind'] in ('import','apply'):
                    if run['kind']=='import':
                        from .job_import import recoverable_import_site
                        if not recoverable_import_site(json.loads(run['payload']),str(e),run['attempts']+1):
                            self.store.finish(run['id'],'failed','Posting import: '+str(e)[:350])
                            continue
                    message='Research access: '+str(e)[:350]
                    self.store.finish(run['id'],'waiting',message)
                    payload=json.loads(run['payload']);mid=payload.get('message_id')
                    self.store.task('worker','Application needs browser access' if run['kind']=='apply' else 'Job alert needs browser access',str(e),job_id=run['job_id'],key='run:'+run['id'],details={'message_id':mid,'import_run_id':run['id']},priority=2)
                    if run['kind']=='apply' and self.store.job(run['job_id'])['submission_state']=='none':self.store.update_job(run['job_id'],status='needs_you')
                    if now()-self.store.get('research_checked_at',0)>900:
                        self.store.set('research_checked_at',0)
                else:raise
            except DailyLimitReached as e:
                next_day=(datetime.now(ZoneInfo('America/New_York'))+timedelta(days=1)).replace(hour=0,minute=1,second=0,microsecond=0).timestamp()
                self.store.execute("UPDATE run SET state='queued',available_at=?,attempts=attempts-1,error=? WHERE id=?",(next_day,str(e),run['id']))
                self.store.set('worker_error',str(e))
            except ProviderCooldown as e:
                if run:self.defer_provider(run,e)
            except Exception as e:
                if run:
                    if self.retry_application(run,e):
                        self.store.set('worker_error',None)
                        continue
                    message=str(e)[:400] if isinstance(e,(ValueError,ProviderUnavailable,ApplicationStepLimit)) else f'{type(e).__name__}: task failed'
                    if run['kind']=='apply':
                        self.store.finish(run['id'],'waiting',message)
                        job=self.store.job(run['job_id'])
                        if job and job['submission_state']=='none' and job['status'] not in ('skipped','withdrawn','applied','interview','offer','rejected'):
                            self.store.update_job(job['id'],status='needs_you')
                            route_issue=isinstance(e,discovery.PostingReviewRequired)
                            title='Employer form unavailable' if route_issue else 'Agent needs attention'
                            body=message if route_issue else message+' No application answer is missing. Retry with the agent; if it repeats, the integration needs fixing.'
                            self.store.task('browser',title,body,job['id'],details={'intervention':'retry','question':''},priority=2)
                    elif run['kind']=='import' and run['attempts']+1+json.loads(run['payload']).get('previous_attempts',0)>=3:
                        self.store.finish(run['id'],'failed','Posting import: '+message)
                        continue
                    elif run['attempts']<3:
                        self.store.execute("UPDATE run SET state='queued',available_at=?,error=?,updated_at=? WHERE id=?",(now()+min(1800,60*2**run['attempts']),message,now(),run['id']))
                    else:
                        self.store.finish(run['id'],'failed',message)
                        self.store.task('worker','Review a failed task',message,run['job_id'],key='run:'+run['id'],priority=2)
                    if run['kind']=='apply' and recovery.schedule_restart(self.store,run['job_id'],message):self.store.set('worker_error',None)
                    else:self.store.set('worker_error',message)
                await asyncio.sleep(1)
            finally:
                if run:self.actives.pop(run['id'],None)
                self.active=None;self.publish_activity()

    def publish_activity(self):
        active=sorted(self.actives.values(),key=lambda r:r['kind']!='apply')
        self.store.set('worker_active',active[0] if active else None)
        self.store.set('worker_lanes',active)

    async def stop(self):
        await self.proactive.stop()
        await self.research.stop()
        for task in (self.runner,self.scheduler,self.mail_watch,self.background,*self.extra_workers):
            if task: task.cancel()
        await asyncio.gather(*(t for t in (self.runner,self.scheduler,self.mail_watch,self.background,*self.extra_workers) if t),return_exceptions=True)
        await self.browser.close()
        await self.ai.codex.close()
        if self.lockfile:
            fcntl.flock(self.lockfile,fcntl.LOCK_UN);self.lockfile.close()
