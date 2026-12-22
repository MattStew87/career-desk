from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import os
import secrets
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from . import contact_email, sessions, saic_review
from .sessions.engine import dashboard
from . import networking, discovery, documents, workflow, intake, models, knowledge, clarification, usage, recovery, matching, company_policy
from .browser import BrowserRunner
from .browser_view import BrowserView
from .mail import Gmail, make_reply
from .net import canonical_url, description_html
from .notify import Telegram
from .profile import Preferences, Profile, readiness
from .providers import AI, ProviderUnavailable
from .store import Store, dump, now, uid
from .worker import Worker
from .answers import display_answers
from .answer_search import manual

ROOT=Path(__file__).resolve().parent.parent
STATUSES={'saved','discovered','review','matched','queued','applying','needs_you','uncertain','applied','interview','assessment','offer','rejected','withdrawn','skipped'}


def password_hash(password,salt):
    return hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex()


class Credentials(BaseModel):
    password:str=Field(min_length=12,max_length=256)


class JobInput(BaseModel):
    title:str=Field(min_length=1,max_length=300)
    company:str=Field(min_length=1,max_length=200)
    url:str=''
    apply_url:str=''
    description:str=Field('',max_length=100000)
    location:str=''
    salary_min:float|None=Field(None,ge=0)
    salary_max:float|None=Field(None,ge=0)
    currency:str='USD'
    salary_period:str='year'
    status:str='saved'
    applied_at:float|None=None
    notes:str=Field('',max_length=50000)


def clean_job(data):
    values=JobInput(**data).model_dump()
    if values['status'] not in STATUSES: raise ValueError('Choose a valid application status')
    for field in ('url','apply_url'):
        values[field]=canonical_url(values[field]) if values[field] else ''
    if not values['apply_url']: values['apply_url']=values['url']
    if values['salary_min'] and values['salary_max'] and values['salary_min']>values['salary_max']: raise ValueError('Salary minimum is greater than maximum')
    if values['applied_at'] and values['applied_at']>now()+86400: raise ValueError('Application date cannot be in the future')
    return values


def create_app(data_dir:Path|None=None,*,run_worker=True,bootstrap=True):
    store=Store(data_dir or ROOT/'data')
    if bootstrap:
        from .bootstrap import initialize
        initialize(store)
    ai=AI(store); gmail=Gmail(store); telegram=Telegram(store)
    browser=BrowserRunner(store,ai,gmail);worker=Worker(store,ai,browser,gmail,telegram)
    browser_view=BrowserView(browser)
    document_lock=asyncio.Lock()

    @asynccontextmanager
    async def lifespan(app):
        if run_worker: await worker.start()
        yield
        if run_worker: await worker.stop()
        else: await browser.close();await ai.codex.close()

    app=FastAPI(title='Career Desk',lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
    from fastapi.middleware.gzip import GZipMiddleware
    app.add_middleware(GZipMiddleware,minimum_size=1000,compresslevel=3)
    app.state.store=store;app.state.ai=ai;app.state.worker=worker;app.state.browser=browser;app.state.gmail=gmail

    def session(request):
        token=request.cookies.get('career_session','')
        row=store.one('SELECT * FROM session WHERE hash=? AND expires>?',(hashlib.sha256(token.encode()).hexdigest(),now())) if token else None
        return token if row else None

    from .networking_api import install as install_networking
    install_networking(app,store,worker,ai,session)
    from .portals import install as install_portals
    install_portals(app,store)

    def csrf(token): return hashlib.sha256(('csrf:'+token).encode()).hexdigest()

    @app.middleware('http')
    async def protection(request:Request,call_next):
        host=request.url.hostname
        if host not in ('localhost','127.0.0.1','[::1]','::1','testserver'): return JSONResponse({'detail':'Use the local dashboard address'},status_code=400)
        path=request.url.path
        public=path in ('/api/auth/status','/api/auth/register','/api/auth/login','/api/gmail/callback','/api/health')
        if path.startswith('/api/') and not public:
            token=session(request)
            if not token: return JSONResponse({'detail':'Please sign in'},status_code=401)
            if request.method not in ('GET','HEAD','OPTIONS') and not secrets.compare_digest(request.headers.get('X-Career-CSRF',''),csrf(token)):
                return JSONResponse({'detail':'Refresh the page and try again'},status_code=403)
        if request.method not in ('GET','HEAD','OPTIONS'):
            origin=request.headers.get('origin')
            if origin and origin.rstrip('/')!=str(request.base_url).rstrip('/'):
                return JSONResponse({'detail':'This request came from a different website'},status_code=403)
            if request.headers.get('sec-fetch-site')=='cross-site': return JSONResponse({'detail':'Cross-site request blocked'},status_code=403)
        response=await call_next(request)
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['X-Frame-Options']='DENY'
        if path.startswith('/api/'): response.headers['Cache-Control']='no-store'
        return response

    @app.exception_handler(ValueError)
    async def invalid(request,exc): return JSONResponse({'detail':str(exc)[:600]},status_code=400)

    @app.exception_handler(ProviderUnavailable)
    async def unavailable(request,exc): return JSONResponse({'detail':str(exc)[:600]},status_code=503)

    @app.get('/api/health')
    async def health(): return {'ok':True}

    @app.get('/api/auth/status')
    async def auth_status(request:Request):
        token=session(request)
        return {'registered':bool(store.secret('dashboard_password')),'authenticated':bool(token),'csrf':csrf(token) if token else None}

    def new_session():
        token=secrets.token_urlsafe(40)
        store.execute('DELETE FROM session WHERE expires<?',(now(),))
        store.execute('INSERT INTO session VALUES(?,?)',(hashlib.sha256(token.encode()).hexdigest(),now()+86400*14))
        response=JSONResponse({'authenticated':True,'csrf':csrf(token)})
        response.set_cookie('career_session',token,httponly=True,samesite='strict',max_age=86400*14,path='/')
        return response

    @app.post('/api/auth/register')
    async def register(body:Credentials):
        if store.secret('dashboard_password'): raise HTTPException(409,'This dashboard is already registered. Sign in.')
        salt=secrets.token_hex(16)
        store.secret('dashboard_password',{'salt':salt,'hash':password_hash(body.password,salt)})
        store.event('setup','Dashboard registered')
        return new_session()

    @app.post('/api/auth/login')
    async def login(body:Credentials):
        record=store.secret('dashboard_password')
        if not record: raise HTTPException(400,'Create your dashboard password first')
        if store.get('login_locked_until',0)>now(): raise HTTPException(429,'Too many attempts. Try again in a few minutes.')
        if not secrets.compare_digest(password_hash(body.password,record['salt']),record['hash']):
            attempts=store.get('login_attempts',0)+1;store.set('login_attempts',attempts)
            if attempts>=8: store.set('login_locked_until',now()+300);store.set('login_attempts',0)
            raise HTTPException(401,'Incorrect password')
        store.set('login_attempts',0)
        return new_session()

    @app.post('/api/auth/logout')
    async def logout(request:Request):
        token=session(request)
        store.execute('DELETE FROM session WHERE hash=?',(hashlib.sha256(token.encode()).hexdigest(),))
        response=JSONResponse({'ok':True});response.delete_cookie('career_session');return response

    @app.get('/api/state')
    def state(scope:str="full"):
        with store.read_snapshot():
            if scope not in ("full","today","applications","people","messages","settings/profile","settings/preferences","settings/sources","settings/answers","settings/documents","settings/models","settings/resume","settings/review","settings/networking","settings/connections","settings/usage"):
                scope="full"
            sources=scope in ("full","settings/sources")
            answers=scope in ('full','settings/answers')
            detailed=scope in ('full','messages')
            profile=Profile(**store.get('profile',{})).model_dump()
            preferences=Preferences(**store.get('preferences',{}))
            task_fields="""t.*,j.company,j.title role,j.status job_status,j.fit job_fit,
                json_extract(j.fit,'$.score') score,d.message_id draft_message""" if detailed else "t.kind,json_extract(t.details,'$.question') question"
            drafts="LEFT JOIN draft d ON d.id=json_extract(t.details,'$.draft_id')" if detailed else ''
            tasks=store.rows(f"""SELECT {task_fields} FROM task t LEFT JOIN job j ON j.id=t.job_id {drafts}
                WHERE t.state='open' AND NOT(t.kind='submission_uncertain' AND ({workflow.WATCHING_SQL}))
                AND NOT(t.kind='review' AND {workflow.EVALUATING_SQL})
                ORDER BY t.priority,coalesce(t.due,1e20),t.created_at DESC""")
            for t in tasks:
                if detailed:
                    t['details']=json.loads(t['details'])
                    fit=t.pop('job_fit')
                    if t['kind']=='review':
                        t['details']['concerns']=matching.review_blockers(json.loads(fit or '{}'),profile,preferences)
                    message=t.pop('draft_message')
                    if message:t['details']['message_id']=message
                else:
                    t['details']={'question':bool(t.pop('question'))}
                t['attention_group']=workflow.attention_group(t)
            batch=None
            if store.get('daily_sessions'):
                batch=dashboard(store) if scope in ('today','full') else store.one('SELECT id,state FROM daily_batch ORDER BY started DESC LIMIT 1') or {'state':'idle'}
            return {'batch':batch,'saic_last_success':store.get('saic_last_success'),
                'profile':profile,'preferences':preferences.model_dump(),
                'networking':networking.snapshot(store),
                'application_drain':{k:v for k,v in store.get('application_drain',{}).items() if k!='job_ids'},
                'posting_checks':store.one("SELECT count(*) n FROM posting_check p JOIN job j ON j.id=p.job_id WHERE p.state IN ('pending','unknown') AND j.archived=0 AND j.submission_state='none' AND j.status NOT IN ('skipped','rejected','withdrawn')")['n'],
                'provider_cooldown':store.get('provider_cooldown',{}),
                'readiness':readiness(store),'tasks':tasks,'counts':store.rows('SELECT status,archived,count(*) count FROM job GROUP BY archived,status'),
                # Classify once per job and group the two small columns instead of sorting full records.
                'groups':store.rows(f"""WITH stages AS MATERIALIZED (
                    SELECT {workflow.GROUP_SQL} name,j.archived FROM job j INDEXED BY jobs_dashboard
                ) SELECT name,archived,count(*) count FROM stages GROUP BY archived,name"""),
                'capacity':workflow.capacity(store),
                'documents':store.rows("SELECT id,name,kind,created_at,email,approved,parent_id FROM document WHERE purpose='resume' AND deleted_at IS NULL ORDER BY created_at DESC"),
                'sources':[{**source,'saic':saic_review.dedicated(source)} for source in store.rows('SELECT * FROM source ORDER BY name')] if sources else [],'answers':[{**a,'category':knowledge.answer_category(a['question'])} for a in store.rows("SELECT a.*,coalesce(r.state,'ready') review_state,coalesce(r.note,'') review_note FROM answer a LEFT JOIN answer_review r ON r.answer_id=a.id WHERE coalesce(r.state,'ready')<>'superseded' ORDER BY a.question")] if answers else [],
                'evidence':store.rows('SELECT * FROM evidence ORDER BY category,id') if answers else [],
                'base_resume_review_pending':store.get('base_resume_review_pending',False),
                'resume_pair':store.get('resume_pair'),
                'discovery_health':{'hn_checked_at':store.get('hn_checked_at'),'hn_error':store.get('hn_discovery_error')},
                'connections':{'hunter':contact_email.hunter_status(store),
                    'gmail':{'connected':bool(store.secret('gmail_tokens')),'email':store.get('gmail_email'),'client_configured':bool(store.secret('gmail_client')),'last_sync':store.get('gmail_synced'),'error':store.get('gmail_error'),'organization':gmail.organization_status()},'api':{'connected':bool(store.secret('openai_key'))},'codex':{'connected':store.get('codex_connected',False),'account':store.get('codex_account'),'limits':store.get('codex_limits'),'login':store.get('codex_login_result')},'telegram':{'connected':bool(store.get('telegram_chat')),'bot':store.get('telegram_bot'),'error':store.get('telegram_error')}},
                'worker':{'active':store.get('worker_active'),'lanes':store.get('worker_lanes',[]),'heartbeat':store.get('worker_heartbeat'),'error':store.get('worker_error'),'inbox_watch_until':store.get('submission_mail_watch_until',0),'remaining_today':worker.daily_remaining(),'queued':store.one("SELECT count(*) n FROM run WHERE state='queued'")['n']},
                'model_catalog':models.CATALOG,'price_date':models.PRICE_DATE,'model_sections':models.GROUPS,'recommended_routes':models.recommended_routes(),
                'activity':store.rows('SELECT e.id,e.job_id,e.kind,e.text,e.created_at,j.company,j.title role FROM event e LEFT JOIN job j ON j.id=e.job_id ORDER BY e.created_at DESC LIMIT 40')}

    @app.get('/api/usage')
    def usage_charts(days:int=30,bucket:str='day',provider:str='all'):
        return usage.charts(store,days,bucket,provider)

    @app.put('/api/profile')
    async def profile(body:Profile):
        if body.earliest_hour>=body.latest_hour: raise ValueError('The end of your work band must be later than its start')
        # Zero means the candidate has not set this amount.
        if body.salary_target_high and body.salary_target_low>body.salary_target_high:
            raise ValueError('Salary target minimum exceeds maximum')
        amounts=[v for v in (body.salary_min,body.salary_preferred_min,body.salary_target_low,body.salary_target_high) if v]
        if amounts!=sorted(amounts):
            raise ValueError('Keep the screening minimum at or below the preferred minimum, and both at or below the target range.')
        old=store.get('profile',{})
        updated=body.model_dump()
        changed=' '.join(k+' '+str(v) for k,v in updated.items() if old.get(k)!=v)
        if 'background' in old: updated['background']=old['background']
        store.set('profile',updated);store.event('profile','Profile updated')
        if changed: knowledge.refresh_reviews(store,changed)
        return {'ok':True}

    @app.put('/api/preferences')
    async def preferences(body:dict):
        if set(body)-Preferences.model_fields.keys(): raise ValueError('Unknown preference')
        if 'paused' in body: raise ValueError('Use the Pause or Resume control to change worker state')
        updated=Preferences(**{**store.get('preferences',{}),**body})
        if updated.api_session_budget and not models.prices(updated.model_api): raise ValueError('Choose a model with published rates before enabling an estimated spending cap')
        store.set('preferences',updated.model_dump())
        store.execute("UPDATE run SET available_at=? WHERE state='queued' AND kind IN ('evaluate','apply')",(now(),))
        return {'ok':True}

    @app.post('/api/batches/{action}')
    async def batch_action(action:str,body:dict):
        if action in ('approve','continue','approve_review'):
            missing=[x['label'] for x in readiness(store) if not x['ok']]
            if missing:raise ValueError('Finish setup first. '+', '.join(missing))
        return sessions.action(store,action,body)

    @app.post('/api/worker/{action}')
    async def worker_action(action:str):
        if store.get('daily_sessions') and action!='mail':
            raise ValueError('Use Today to start or pause your daily session')
        p=Preferences(**store.get('preferences',{}))
        if action=='start':
            missing=[x['label'] for x in readiness(store) if not x['ok']]
            if missing: raise ValueError('Finish setup: '+', '.join(missing))
            p.paused=False;store.set('preferences',p.model_dump());store.event('worker','Applications resumed')
        elif action=='pause': p.paused=True;store.set('preferences',p.model_dump());store.event('worker','Applications paused')
        elif action=='scan':
            if p.paused: raise ValueError('Resume the worker to run discovery')
            store.enqueue('scan')
        elif action=='mail': store.enqueue('mail')
        else: raise HTTPException(404)
        return {'ok':True}

    @app.get('/api/jobs')
    def jobs(q:str='',status:str='',archived:bool=False,group:str='',sort:str='newest',view:str='full',paged:bool=False,limit:int=50,offset:int=0,interview_stage:str=''):
        with store.read_snapshot():
            return read_jobs(q,status,archived,group,sort,view,paged,limit,offset,interview_stage)

    def read_jobs(q,status,archived,group,sort,view,paged,limit,offset,interview_stage=''):
        if limit<1 or limit>100 or offset<0:raise ValueError('Invalid page size or offset')
        if sort not in ('newest','score'): raise ValueError('Choose newest first or highest score')
        if view not in ('full','summary','choices'):raise ValueError('Unknown job list view')
        if view=='choices':return store.rows('SELECT id,company,title FROM job WHERE archived=? ORDER BY company,title,id',(int(archived),))
        fields='j.*' if view=='full' else "j.id,j.company,j.title,j.status,j.location,j.salary_min,j.salary_max,j.currency,j.salary_period,j.created_at,j.applied_at,j.source,j.archived,j.submission_state,json_extract(j.fit,'$.score') fit_score,json_extract(j.fit,'$.networking.score') networking_score"
        if view=='summary':
            fields+=f",{workflow.INTERVIEW_STAGE_SQL} interview_stage"
        if group=='saic_review' and view=='summary':
            fields+=',j.url,j.posted_at,j.description'
        select=f"SELECT {fields},(SELECT reason FROM networking_job n WHERE n.job_id=j.id) networking_reason,{workflow.GROUP_SQL} workflow_group,(SELECT coalesce(nullif(json_extract(t.details,'$.question'),''),t.body) FROM task t WHERE t.job_id=j.id AND t.state='open' AND t.kind IN ({workflow.BLOCKING_KINDS}) ORDER BY t.priority,t.updated_at DESC LIMIT 1) blocker"
        params=[int(archived)]
        where=" WHERE j.archived=?"
        if len(q)>500:raise ValueError('Search is too long')
        if q:
            term='%'+q.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
            where+=" AND (title LIKE ? ESCAPE '\\' OR company LIKE ? ESCAPE '\\' OR notes LIKE ? ESCAPE '\\')";params.extend([term]*3)
        if status: where+=' AND status=?';params.append(status)
        if group:
            if group not in workflow.GROUPS: raise ValueError('Unknown application group')
            if group=='applied':
                where+=" AND j.status IN ('applied','assessment','offer')"
            elif group=='interviews':
                where+=" AND j.status='interview'"
            elif group=='skipped':
                where+=f" AND ({workflow.GROUP_SQL})='skipped'"
            elif group in ('rejected','withdrawn'):
                where+=' AND j.status=?';params.append(group)
            else:
                # Narrow candidates before the full workflow checks. Queued jobs
                # can be applying, waiting for input or on a networking hold.
                if group=='review':where+=" AND j.status='review'"
                elif group=='ready':where+=" AND j.status='matched'"
                elif group=='applying':where+=" AND j.status IN ('applying','queued')"
                elif group in ('networking_hold','finding_contacts'):
                    where+=" AND j.id IN (SELECT job_id FROM networking_job)"
                elif group=='needs_input':
                    where+=" AND j.id IN (SELECT job_id FROM task WHERE state='open' AND kind IN ('browser','resume_review'))"
                elif group=='agent_issue':where+=" AND (j.status='needs_you' OR j.id IN (SELECT job_id FROM posting_check WHERE state IN ('pending','unknown')))"
                elif group=='unconfirmed':where+=" AND (j.status='uncertain' OR j.submission_state='pending')"
                elif group=='scoring':where+=" AND j.id IN (SELECT job_id FROM run WHERE kind='evaluate' AND state IN ('queued','running'))"
                where+=f' AND ({workflow.GROUP_SQL})=?';params.append(group)
        if interview_stage:
            if group!='interviews' or interview_stage not in workflow.INTERVIEW_STAGES:
                raise ValueError('Choose a valid interview stage')
            where+=f" AND ({workflow.INTERVIEW_STAGE_SQL})=?"
            params.append(interview_stage)
        order="coalesce(applied_at,created_at) DESC,created_at DESC,id"
        if group=='saic_review':
            order="json_extract(fit,'$.score') DESC,julianday(posted_at) DESC,"+order
        elif sort=='score': order="CASE WHEN json_type(fit,'$.score') IN ('integer','real') THEN json_extract(fit,'$.score') END DESC,"+order
        total=None
        source=" FROM job j"
        if paged:
            total=store.one('SELECT count(*) n'+source+where,params)['n']
            if offset>=total:
                return {'items':[],'total':total,'offset':offset,'has_more':False}
            # If all matches fit on one page, scan the narrow search
            # index instead of fetching full job records in date/score order.
            if q and total<=limit:
                source+=' INDEXED BY jobs_search'
        rows=store.rows(select+source+where+' ORDER BY '+order+' LIMIT ? OFFSET ?',params+[limit if paged else 1000,offset if paged else 0])
        reviews={}
        if group=='review' and view=='summary' and store.get('daily_sessions'):
            with store.snapshot_connection() as c:
                reviews=sessions.review_rows(c,[row['id'] for row in rows])
        evaluations=workflow.evaluations(store)
        for row in rows:
            if row['workflow_group']=='saic_review' and 'description' in row:
                from .saic_review import clearance
                row['clearance']=clearance(row['description'])
                if view=='summary':row.pop('description')
            if row['id'] in reviews:
                review=reviews[row['id']]
                row['review_version']=review['updated_at']
            if view=='full':
                for key in ('fit','requirements','answers'): row[key]=json.loads(row[key])
            else:
                score=row.pop('fit_score');row['fit']={'score':score} if score is not None else {}
                networking_score=row.pop('networking_score')
                if networking_score is not None:row['fit']['networking']={'score':networking_score}
            row['evaluation']=evaluations.get(row['id'])
        return {'items':rows,'total':total,'offset':offset,'has_more':offset+len(rows)<total} if paged else rows

    @app.post('/api/jobs')
    async def add_job(body:dict):
        values=clean_job(body);values['source']='manual'
        if values['url']: values['external_key']=discovery.job_key(values['url'])
        if values['status'] in ('applied','interview','assessment','offer','rejected'):
            values['applied_at']=values['applied_at'] or now();values['submission_state']='manual'
        from .saic_review import belongs
        if belongs(values) and not values.get('applied_at'):
            raise ValueError('SAIC jobs are graded from the official board in SAIC Review.')
        jid,new=store.upsert_job(values)
        if not new and values.get('submission_state')=='manual' and store.job(jid)['submission_state']=='none':
            # Recording an application already sent must stop a discovered copy.
            updates={k:values[k] for k in ('status','applied_at','submission_state')}
            if values['notes']: updates['notes']=values['notes']
            store.update_job(jid,**updates)
            store.execute("UPDATE run SET state='cancelled' WHERE job_id=? AND kind IN ('apply','evaluate') AND state='queued'",(jid,))
            store.event('status','Recorded an existing application',jid)
        current=store.job(jid)
        if new and current['status'] in ('saved','discovered') and current['submission_state']=='none':
            store.enqueue('evaluate',jid,priority=-10)
            return {'id':jid,'created':new,**workflow.queue_feedback(store,'evaluate')}
        return {'id':jid,'created':new}

    @app.post('/api/jobs/import')
    async def import_job(body:dict):
        job=await discovery.import_url(body.get('url',''))
        return job

    @app.post('/api/jobs/intake')
    async def job_intake(body:dict):
        result=await intake.draft_job(ai,body)
        if result['ready']: result['job']={**clean_job(result['job']),'applied_date':result['job'].get('applied_date','')}
        return result

    def require_job(jid):
        job=store.job(jid)
        if not job: raise HTTPException(404,'Job not found')
        return job

    @app.get('/api/jobs/{jid}')
    async def job_detail(jid:str):
        # Keep SQLite reads off the event loop. Only inspect the browser on its owner loop.
        job=await asyncio.to_thread(snapshot_job,jid)
        job['browser_view']=browser_view.status(jid)
        return job

    def snapshot_job(jid):
        with store.read_snapshot():
            return read_job_detail(jid)

    def read_job_detail(jid):
        job=require_job(jid)
        job['interview_stage']=workflow.interview_stage(job)
        job['networking']=networking.job_info(store,jid)
        job['answers']=display_answers(job['answers'])
        job['daily']=bool(store.get('daily_sessions'))
        if job['daily']:
            batch=store.one("SELECT id,state FROM daily_batch ORDER BY started DESC LIMIT 1")
            job['last_batch']=batch['id'] if batch else None
            job['in_batch']=bool(store.one(f"SELECT 1 WHERE ? IN ({sessions.MEMBERS})",(jid,)))
            job['can_continue']=not batch or batch['state']=='finished' or (
                batch['state']=='applying' and not store.get('preferences',{}).get('paused',True)
                and (job['status']=='review' or not job['in_batch']))
            job['previously_approved']=bool(store.one("SELECT 1 FROM batch_item WHERE job_id=? AND approved=1",(jid,)))
            contact_state=(job['networking']['research'] or {}).get('state')
            if contact_state=='held' or (job['status']!='review' and contact_state in ('pending','searching','blocked')):
                job['can_continue']=False
            elif job['can_continue'] and job['status']=='review':
                with store.snapshot_connection() as db:
                    job['can_continue']=jid in sessions.review_rows(db,[jid])
        from .saic_review import belongs,clearance
        if belongs(job):
            job['clearance']=clearance(job['description'])
            job['can_continue']=False
        job['recovery']=recovery.summary(store,jid)
        job['progress']=recovery.progress(store,job)
        job['review_blockers']=matching.review_blockers(job['fit'],Profile(**store.get('profile',{})).model_dump(),Preferences(**store.get('preferences',{})),job) if job['status']=='review' else []
        job['description_html']=description_html(job['description'])
        job['evaluation']=workflow.evaluations(store).get(jid)
        job['reported_manually']=manual.reported(store,jid)
        job['messages']=store.rows("""SELECT m.id,m.sender,m.subject,m.received_at FROM message m
            WHERE m.job_id=? OR m.id IN (
                SELECT json_extract(e.details,'$.message_id') FROM event e
                WHERE e.job_id=? AND e.kind='job_alert_import'
            ) ORDER BY m.received_at DESC""",(jid,jid))
        job['drafts']=store.rows('SELECT * FROM draft WHERE job_id=? ORDER BY created_at DESC',(jid,))
        job['posting_check']=store.one('SELECT state,reason,checked_at,next_check,evidence FROM posting_check WHERE job_id=?',(jid,))
        if job['posting_check']:job['posting_check']['evidence']=json.loads(job['posting_check']['evidence'])
        job['tasks']=store.rows("SELECT * FROM task WHERE job_id=? AND state='open' ORDER BY priority,created_at",(jid,))
        from .answer_search.groups import peers
        for task in job['tasks']:
            task['manualOnly']=job['daily']
            task['details']=json.loads(task['details'])
            if task['kind']=='browser' and task['details'].get('question'):
                task['related']=peers(store,task['id'])
        job['workflow_group']=store.one(f'SELECT {workflow.GROUP_SQL} name FROM job j WHERE j.id=?',(jid,))['name']
        with store.snapshot_connection() as db:
            job['can_retry']=workflow.retry_allowed(db,jid) and not browser.manual_active(jid)
            if job['daily'] and db.execute("SELECT 1 FROM daily_batch WHERE state IN ('searching','review')").fetchone():job['can_retry']=False
        job['retry_waits_for_resume']=bool(store.get('preferences',{}).get('paused',True) and (not job['daily'] or batch and batch['state']!='finished'))
        attempt=store.one("SELECT max(created_at) stamp FROM event WHERE job_id=? AND kind='submitting'",(jid,))
        job['receipt_watch_until']=(attempt['stamp'] or 0)+300 if job['submission_state']=='pending' else 0
        job['resume_variant']=store.one('SELECT * FROM job_document WHERE job_id=?',(jid,))
        if job['resume_variant']:job['resume_variant']['changes']=json.loads(job['resume_variant']['changes'])
        job['runs']=store.rows('SELECT id,kind,state,error,created_at,available_at FROM run WHERE job_id=? ORDER BY created_at DESC LIMIT 20',(jid,))
        pending=next((r for r in job['runs'] if r['kind'] in ('apply','evaluate') and r['state']=='queued'),None)
        job['queue']=job['evaluation'] or (workflow.queue_feedback(store,pending['kind'],job_id=jid) if pending else None)
        needs_pacing=job['workflow_group'] in ('ready','applying') or pending and pending['kind']=='apply'
        job['company_pacing']=company_policy.preview(store,jid) if needs_pacing and not job['archived'] and job['submission_state']=='none' else None
        if job['company_pacing'] and pending and pending['kind']=='apply' and pending['error'] and pending['available_at']>now() and job['queue']=={'message':'Application queued.'}:
            job['queue']={'message':job['company_pacing']['reason'] if not job['company_pacing']['allowed'] else 'Continuing automatically from saved form progress.' if pending['error']=='Continuing from saved form progress' else 'Temporary agent error. Retrying automatically; no answer needed.','resume_at':pending['available_at']}
        return job

    @app.put('/api/jobs/{jid}')
    async def edit_job(jid:str,body:dict):
        old=require_job(jid);values=clean_job(body)
        from .saic_review import belongs
        if belongs(old) and not belongs(values):
            raise ValueError('Keep the original SAIC employer and posting.')
        if old['status']=='applying': raise ValueError('Pause this application before editing it')
        if values['status'] in ('applied','interview','assessment','offer','rejected'):
            values['applied_at']=values['applied_at'] or old['applied_at'] or now()
            if old['submission_state']=='none': values['submission_state']='manual'
        store.update_job(jid,**values)
        if values['status']!=old['status']: store.event('status','Status changed to '+values['status'],jid)
        return {'ok':True}

    @app.put('/api/jobs/{jid}/interview')
    def update_interview(jid:str,body:dict):
        stage=body.get('stage')
        if stage not in workflow.INTERVIEW_STAGES:
            raise ValueError('Choose a valid interview stage')
        stamp=now()
        with store.connect(True) as con:
            row=con.execute("SELECT status,requirements FROM job WHERE id=?",(jid,)).fetchone()
            if not row or row['status']!='interview':
                raise ValueError('This role is not in Interviews')
            requirements=json.loads(row['requirements'])
            metadata=requirements.get('interview',{})
            requirements['interview']={**(metadata if isinstance(metadata,dict) else {}),'stage':stage}
            con.execute('UPDATE job SET requirements=?,updated_at=? WHERE id=?',(dump(requirements),stamp,jid))
            con.execute('INSERT INTO event VALUES(?,?,?,?,?,?)',(uid(),jid,'interview_stage','Interview stage updated',dump({'stage':stage}),stamp))
        return {'ok':True,'stage':stage}

    @app.post('/api/jobs/{jid}/screenshot')
    def upload_screenshot(jid:str,file:UploadFile,previous:str=Form('')):
        from .sessions import screenshots
        if not store.get('daily_sessions'):
            raise ValueError('Open an Agent Issue to add a screenshot.')
        return screenshots.save(store,jid,file.file.read(screenshots.MAX_BYTES+1),previous)

    @app.post('/api/jobs/{jid}/{action}')
    async def job_action(jid:str,action:str,body:dict={}):
        job=require_job(jid)
        from .saic_review import belongs
        if action=='saic_applied':
            return sessions.report(store,jid,{'outcome':'pending'},stage='saic_review')
        if belongs(job) and action in ('approve','resume','evaluate','reported'):
            raise ValueError('SAIC uses manual applications only.')
        if store.get('daily_sessions'):
            if action in ('draft-answer','record-answer'):
                return await manual.handle(store,ai,job,action,body)
            if action=='reported':
                return sessions.report(store,jid,body)
            if action in ('approve','resume','evaluate') and not store.one(f"SELECT 1 WHERE ? IN ({sessions.MEMBERS})",(jid,)):
                if action!='resume' or not store.one('SELECT 1 FROM batch_item WHERE job_id=? AND approved=1',(jid,)):
                    raise ValueError('This job is outside the active approved batch')
        if action=='evaluate':
            if job['archived'] or job['submission_state']!='none' or job['status'] not in ('saved','discovered','review','matched','needs_you'):
                raise ValueError('Only an unsubmitted, active job can be evaluated')
            if store.one(f"SELECT id FROM task WHERE job_id=? AND state='open' AND kind IN ({workflow.BLOCKING_KINDS})",(jid,)):
                raise ValueError('Resolve the active application question before requesting a new fit check')
            fit={k:v for k,v in job['fit'].items() if k not in ('manual_approved','approved_at')}
            store.update_job(jid,status='saved',fit=fit)
            store.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE job_id=? AND kind='review' AND state='open'",(now(),now(),jid))
            store.execute("UPDATE run SET state='cancelled' WHERE job_id=? AND kind='apply' AND state='queued'",(jid,))
            store.enqueue('evaluate',jid,priority=-10)
            store.event('evaluation_requested','Fit evaluation queued',jid)
            return {'ok':True,**workflow.queue_feedback(store,'evaluate')}
        elif action in ('approve','resume'):
            if action=='resume':
                if browser.manual_active(jid) or store.one("SELECT 1 FROM run WHERE job_id=? AND kind='apply' AND state='running'",(jid,)):
                    raise ValueError('Close the manual application or wait for its current attempt before retrying')
                if store.one("SELECT 1 FROM task WHERE job_id=? AND kind='browser' AND state='open' AND coalesce(json_extract(details,'$.question'),'')<>''",(jid,)):
                    raise ValueError('Answer the current question before retrying')
            feedback=workflow.queue_application(store,jid,continue_approved=action=='resume')
            store.event('approved','Application queued by you',jid)
            return {'ok':True,**feedback}
        elif action in ('skip','stop'):
            if job['submission_state']!='none' or job['status'] in ('applied','interview','assessment','offer','rejected','withdrawn','uncertain'):
                raise ValueError('This application was already submitted or is awaiting confirmation; it cannot be stopped here')
            store.update_job(jid,status='skipped');store.execute("UPDATE run SET state='cancelled' WHERE job_id=? AND state='queued'",(jid,))
            store.execute("UPDATE task SET state='done',resolved_at=?,updated_at=? WHERE job_id=? AND kind IN ('review','browser','resume_review') AND state='open'",(now(),now(),jid))
            store.execute("UPDATE research_run SET state='cancelled',updated_at=? WHERE job_id=? AND state IN ('queued','waiting')",(now(),jid))
            store.event('stopped' if action=='stop' else 'skipped','Application stopped by you' if action=='stop' else 'Job skipped by you',jid)
        elif action=='archive':
            raise ValueError('Archiving has been retired; historical records are retained')
        elif action=='check-confirmation':
            if job['submission_state']!='pending': raise ValueError('This application is not waiting for confirmation')
            live=browser.sessions.get(jid)
            if live and not live.get('busy') and not browser.manual_active(jid) and not live['page'].is_closed():
                if await browser.confirmed(jid,retained=True): return {'ok':True,'message':'The site confirms receipt.'}
            store.watch_submission_inbox();store.enqueue('mail')
            return {'ok':True,'message':'Checking for confirmation. No new application will be submitted.'}
        elif action=='reconcile':
            if job['submission_state']!='pending': raise ValueError('Only an unconfirmed submission can be reconciled')
            evidence=str(body.get('evidence','')).strip()
            if len(evidence)<10: raise ValueError('Describe the independent confirmation before changing the submission outcome')
            outcome=body.get('outcome')
            if outcome=='received': store.update_job(jid,status='applied',submission_state='confirmed_manual',applied_at=job['applied_at'] or now())
            elif outcome=='not_received': store.update_job(jid,status='skipped' if belongs(job) else 'review',submission_state='none')
            else: raise ValueError('Confirm whether the application was received')
            store.event('reconciled','User confirmed application '+('received' if outcome=='received' else 'not received'),jid,{'evidence':evidence[:4000]})
            store.execute("UPDATE task SET state='done',resolved_at=? WHERE job_id=? AND kind='submission_uncertain' AND state='open'",(now(),jid))
        else: raise HTTPException(404)
        return {'ok':True}

    @app.post('/api/answers/search')
    async def answer_search(body:dict):
        from .answer_search.ranking import rank
        query=str(body.get('query','')).strip()[:300]
        if not query:return []
        rows=store.rows("SELECT a.* FROM answer a LEFT JOIN answer_review r ON r.answer_id=a.id WHERE coalesce(r.state,'ready')<>'superseded'")
        facts=[{'text':r['question']+'\nAnswer: '+r['answer']} for r in rows]
        ranked=await asyncio.to_thread(rank,query,facts,[0]*len(rows),knowledge.terms(query))
        return [rows[i]['id'] for score,i,_ in ranked if score>=20]

    @app.post('/api/answers')
    async def answer(body:dict):
        question=str(body.get('question','')).strip();value=str(body.get('answer','')).strip()
        if not question or not value: raise ValueError('Enter a question and its approved answer')
        if len(question)>1000 or len(value)>10000:raise ValueError('Keep the question under 1,000 characters and answer under 10,000 characters')
        original=value
        value=await workflow.clean_answer(ai,question,value)
        from .answers import save_clean
        save_clean(store,question,value)
        store.event('answer_polished','Saved answer updated; original wording retained',details={'question':question,'original_answer':original,'answer':value})
        knowledge.refresh_reviews(store,question+' '+value)
        return {'ok':True}

    @app.get('/api/outcomes')
    async def outcomes():return usage.outcomes(store)

    @app.delete('/api/answers/{aid}')
    async def delete_answer(aid:str): store.execute('DELETE FROM answer WHERE id=?',(aid,));return {'ok':True}

    @app.post('/api/jobs/{jid}/browser/{action}')
    async def browser_action(jid:str,action:str,body:dict):
        require_job(jid)
        result=await browser_view.handle(jid,action,body)
        if action=='finish' and result.get('released'):
            current=store.job(jid)
            if current['submission_state']=='pending':
                store.watch_submission_inbox();store.enqueue('mail',priority=-10)
                result['message']='Checking for confirmation. Another submission remains held.'
            elif current['submission_state']=='confirmed': result['message']='The site confirms receipt.'
            elif current['status']=='needs_you' and not current['archived'] and not store.one("SELECT id FROM task WHERE job_id=? AND kind='browser' AND state='open' AND coalesce(json_extract(details,'$.question'),'')<>''",(jid,)):
                workflow.queue_application(store,jid)
                result['message']='Verification view closed; the agent is queued to continue under your existing limits.'
            else: result['message']='Browser view closed.'
        return result

    @app.get('/api/tasks/{tid}/answer-status')
    async def answer_status(tid:str):
        return {'finished':await worker.wait_for_answer(tid)}

    @app.post('/api/tasks/{tid}/answer')
    async def task_answer(tid:str,body:dict):
        return workflow.queue_answer(store,tid,body.get('answer',''),body.get('question',''),related=body.get('related',[]),
            preview_token=body.get('preview_token'),approve=body.get('approve',False))

    @app.post('/api/tasks/{tid}/clarify')
    async def task_clarify(tid:str,body:dict):
        return await clarification.explain(store,ai,tid,body)

    @app.post('/api/tasks/{tid}')
    async def task_action(tid:str,body:dict):
        task=store.one('SELECT * FROM task WHERE id=?',(tid,))
        if not task: raise HTTPException(404)
        if body.get('action')=='done':
            store.execute("UPDATE task SET state='done',updated_at=?,resolved_at=? WHERE id=?",(now(),now(),tid))
            store.event('reminder_dismissed','Reminder dismissed: '+task['title'],task['job_id'],{'task_id':tid})
        else: raise ValueError('Choose done')
        return {'ok':True}

    @app.post('/api/documents')
    async def upload_document(file:UploadFile):
        if store.get('resume_pair'): raise ValueError('Replace one of your two PDFs in Résumé settings')
        if Path(file.filename or '').suffix.lower()!='.docx': raise ValueError('Upload a DOCX résumé, then create its PDF here')
        content=await file.read(15_000_001)
        row=await asyncio.to_thread(documents.add_document,store,file.filename or '',content)
        return {'id':row['id']}

    @app.post('/api/resumes/{slot}')
    async def replace_resume(slot:str,file:UploadFile):
        from . import resume_policy
        if slot not in ('ai','general') or not store.get('resume_pair'): raise HTTPException(404)
        if Path(file.filename or '').suffix.lower()!='.pdf': raise ValueError('Choose a PDF résumé')
        content=await file.read(15_000_001)
        async with document_lock:
            pair=store.get('resume_pair')
            if store.one("SELECT 1 FROM run WHERE kind='apply' AND state='running' LIMIT 1"):
                raise ValueError('Wait for the active application to finish before replacing résumés')
            await asyncio.to_thread(store.backup)
            row=await asyncio.to_thread(documents.add_document,store,file.filename or '',content)
            try:
                pair[slot]=row['id']
                resume_policy.configure(store,pair['ai'],pair['general'])
            except Exception:
                store.execute("UPDATE document SET purpose='resume_archive' WHERE id=?",(row['id'],))
                raise
            for job in store.rows("SELECT id FROM job WHERE submission_state='none' AND archived=0 AND (document_id IS NOT NULL OR id IN (SELECT job_id FROM job_document))"):
                resume_policy.assign(store,job['id'])
            return {'ok':True,'id':row['id']}

    @app.get('/api/documents/{did}')
    async def document(did:str,download:bool=False):
        row=store.one('SELECT * FROM document WHERE id=?',(did,))
        if not row: raise HTTPException(404)
        return FileResponse(store.root/row['path'],media_type='application/pdf' if row['kind']=='pdf' else 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',filename=row['name'],content_disposition_type='attachment' if download or row['kind']!='pdf' else 'inline')

    @app.delete('/api/documents/{did}')
    async def delete_document(did:str):
        async with document_lock:
            return documents.delete_document(store,did)

    @app.post('/api/documents/{did}/{action}')
    async def document_action(did:str,action:str):
        async with document_lock:
            row=store.one('SELECT * FROM document WHERE id=?',(did,))
            if not row or row['deleted_at']: raise HTTPException(404)
            p=Profile(**store.get('profile',{}))
            if action=='create-pdf':
                pdf=await asyncio.to_thread(documents.create_pdf,store,did)
                return {'id':pdf['id']}
            if action=='approve':
                return await asyncio.to_thread(documents.approve_resume,store,did)
            raise HTTPException(404)

    @app.get('/api/evidence/{name}')
    async def evidence(name:str):
        if not name.endswith('.png') or Path(name).name!=name: raise HTTPException(404)
        path=store.root/'evidence'/name
        if not path.is_file(): raise HTTPException(404)
        return FileResponse(path,media_type='image/png')

    @app.post('/api/connections/hunter')
    async def connect_hunter(body:dict):
        from . import hunter
        key=body.get('key')
        if not isinstance(key,str) or not key.strip() or len(key)>256:
            raise ValueError('Enter a Hunter API key')
        try:
            await hunter.validate(key.strip())
        except hunter.HunterError as exc:
            raise ValueError(contact_email.HUNTER_ERRORS[exc.code]) from None
        store.secret('hunter_key',key.strip())
        store.set('hunter_block',{})
        return {'ok':True}

    @app.post('/api/connections/api')
    async def api_key(body:dict):
        key=str(body.get('key','')).strip()
        if not key: raise ValueError('Enter an API key')
        async with httpx.AsyncClient(timeout=30) as client:
            response=await client.get('https://api.openai.com/v1/models',headers={'Authorization':'Bearer '+key})
        if response.status_code!=200: raise ValueError('The API key could not be verified')
        store.secret('openai_key',key)
        p=Preferences(**store.get('preferences',{}));p.api_exhausted=False;store.set('preferences',p.model_dump())
        return {'models':sorted(x['id'] for x in response.json().get('data',[]))}

    @app.get('/api/models/{provider}')
    async def list_models(provider:str):
        if provider=='codex':
            result=await ai.codex.request('model/list',{'limit':100})
            return [{**x,'rates':models.prices(x.get('model') or x['id'])} for x in result.get('data',[]) if models.prices(x.get('model') or x['id'])]
        if provider=='api':
            key=store.secret('openai_key')
            if not key: return []
            async with httpx.AsyncClient(timeout=30) as client:
                r=await client.get('https://api.openai.com/v1/models',headers={'Authorization':'Bearer '+key})
            if r.status_code!=200: raise ValueError('API models could not be loaded')
            return [{'id':x['id'],'displayName':x['id'],'rates':models.prices(x['id'])} for x in sorted(r.json().get('data',[]),key=lambda x:x['id']) if models.prices(x['id'])]
        raise HTTPException(404)

    @app.post('/api/connections/codex/{action}')
    async def codex(action:str):
        if action=='status':
            result=await ai.codex.status();store.set('codex_account',{'email':result.get('email'),'plan':result.get('plan')});return result
        if action=='login':
            store.set('codex_login_result',None)
            return await ai.codex.request('account/login/start',{'type':'chatgptDeviceCode'})
        raise HTTPException(404)

    @app.post('/api/connections/gmail/client')
    async def gmail_client(body:dict):
        config=body.get('web') or body.get('installed') or body
        if not all(config.get(k) for k in ('client_id','client_secret')): raise ValueError('Upload the Google OAuth client JSON containing client_id and client_secret')
        store.secret('gmail_client',{'client_id':config['client_id'],'client_secret':config['client_secret']})
        return {'ok':True}

    @app.post('/api/connections/gmail/organize')
    async def organize_mail(body:dict):
        store.set('gmail_organize_enabled',bool(body.get('enabled',True)))
        store.enqueue('mail',priority=-10)
        return {'ok':True,**gmail.organization_status()}

    @app.post('/api/connections/gmail/workspace')
    async def workspace_gmail():
        result=await gmail.workspace.call('list_labels')
        if 'labels' not in result:raise ValueError('Google Workspace Gmail did not return labels')
        store.set('gmail_transport','workspace_cli');store.set('gmail_history',None)
        store.enqueue('mail');return {'ok':True}

    @app.post('/api/connections/gmail/login')
    async def gmail_login(request:Request):
        redirect=str(request.base_url).rstrip('/')+'/api/gmail/callback'
        return {'url':gmail.start(redirect),'redirect_uri':redirect}

    @app.get('/api/gmail/callback')
    async def gmail_callback(code:str='',state:str='',error:str=''):
        if error: store.set('gmail_error','Google sign-in was cancelled');return RedirectResponse('/#settings/connections')
        try: await gmail.exchange(code,state)
        except ValueError as e: store.set('gmail_error',str(e))
        return RedirectResponse('/#settings/connections')

    @app.post('/api/connections/telegram')
    async def telegram_connect(body:dict): return await telegram.connect(str(body.get('token','')))

    @app.post('/api/connections/telegram/test')
    async def telegram_test():
        await telegram.poll()
        if not store.get('telegram_chat'): raise ValueError('Open the bot link in Telegram and press Start first')
        telegram.queue('test:'+uid(),'Career Desk test notification. Your Telegram connection is working.');await telegram.tick();return {'ok':True}

    @app.delete('/api/connections/{provider}')
    async def disconnect(provider:str):
        if provider=='api': store.secret('openai_key',delete=True)
        elif provider=='hunter':
            store.secret('hunter_key',delete=True)
            store.set('hunter_block',{})
        elif provider=='gmail': store.secret('gmail_tokens',delete=True);store.set('gmail_email',None)
        elif provider=='telegram': store.secret('telegram_token',delete=True);store.set('telegram_chat',None)
        else: raise ValueError('Disconnect Codex from its own account settings on Pine')
        return {'ok':True}

    @app.post('/api/sources')
    async def add_source(body:dict):
        kind=body.get('kind','');locator=str(body.get('locator','')).strip();name=str(body.get('name','')).strip()
        if not name or not locator: raise ValueError('Enter a name and board URL or identifier')
        if kind=='auto': kind,locator=discovery.source_from_url(locator)
        if kind not in ('greenhouse','lever','lever_eu','ashby','rss','careers','remotive'): raise ValueError('Unsupported source type')
        if kind in ('careers','rss'): locator=canonical_url(locator)
        elif len(locator)>200 or not locator[0].isalnum() or not all(c.isascii() and (c.isalnum() or c in '._-') for c in locator): raise ValueError('Use the board identifier, or choose Detect from URL')
        if store.one('SELECT id FROM source WHERE kind=? AND locator=?',(kind,locator)): raise ValueError('This source already exists')
        store.execute('INSERT INTO source(id,kind,name,locator) VALUES(?,?,?,?)',(uid(),kind,name,locator));return {'ok':True}

    @app.put('/api/sources/{sid}')
    async def toggle_source(sid:str,body:dict): store.execute('UPDATE source SET enabled=? WHERE id=?',(int(bool(body.get('enabled'))),sid));return {'ok':True}

    @app.get('/api/tasks/{tid}/messages')
    async def task_messages(tid:str):
        task=store.one('SELECT details FROM task WHERE id=?',(tid,))
        if not task:raise HTTPException(404)
        details=json.loads(task['details'])
        ids=list(dict.fromkeys(mid for mid in [details.get('message_id'),*details.get('message_ids',[])] if isinstance(mid,str) and mid))[:500]
        if not ids:return []
        return store.rows(f"SELECT id,subject,sender,received_at FROM message WHERE id IN ({','.join('?' for _ in ids)}) ORDER BY received_at DESC,id",tuple(ids))

    @app.get('/api/messages')
    async def list_messages(q:str=''):
        return store.rows("SELECT m.id,m.sender,m.subject,m.category,m.received_at,m.job_id,j.company,j.title FROM message m LEFT JOIN job j ON j.id=m.job_id WHERE coalesce(m.category,'') NOT IN ('verification','job_alert','other') AND (m.subject LIKE ? OR m.sender LIKE ? OR j.company LIKE ?) ORDER BY m.received_at DESC LIMIT 200",tuple('%'+q[:200]+'%' for _ in range(3)))

    @app.get('/api/messages/{mid}')
    async def get_message(mid:str):
        msg=store.one('SELECT * FROM message WHERE id=?',(mid,))
        if not msg: raise HTTPException(404)
        msg['drafts']=store.rows('SELECT * FROM draft WHERE message_id=? ORDER BY created_at DESC',(mid,))
        return msg

    @app.post('/api/messages/{mid}/draft')
    async def draft_reply(mid:str,body:dict):
        did=await make_reply(store,ai,mid,str(body.get('instruction','')),direct_body=str(body.get('body',''))[:50000] or None)
        return store.one('SELECT * FROM draft WHERE id=?',(did,))

    @app.put('/api/drafts/{did}')
    async def edit_draft(did:str,body:dict):
        with store.connect(True) as c:
            changed=c.execute("UPDATE draft SET body=?,state='draft' WHERE id=? AND state IN ('draft','approved')",(str(body.get('body',''))[:50000],did)).rowcount
            if not changed: raise ValueError('This draft cannot be changed')
        return {'ok':True}

    @app.post('/api/drafts/{did}/send')
    async def send_draft(did:str):
        with store.connect(True) as c:
            changed=c.execute("UPDATE draft SET state='approved' WHERE id=? AND state='draft'",(did,)).rowcount
            if not changed: raise ValueError('This draft cannot be sent again without reconciliation')
        await gmail.send_draft(did)
        return {'ok':True}

    @app.post('/api/drafts/{did}/reconcile')
    async def reconcile_draft(did:str,body:dict):
        row=store.one('SELECT * FROM draft WHERE id=?',(did,))
        if not row or row['state']!='uncertain': raise ValueError('This reply does not need reconciliation')
        outcome=body.get('outcome')
        if outcome not in ('sent','not_sent'): raise ValueError('Check Sent mail and confirm whether the reply was sent')
        store.execute('UPDATE draft SET state=? WHERE id=?',('sent' if outcome=='sent' else 'draft',did))
        store.execute("UPDATE task SET state='done',resolved_at=? WHERE dedup_key=? AND state='open'",(now(),'draft:'+did))
        store.event('email_reconciled','User confirmed reply '+('sent' if outcome=='sent' else 'not sent'),row['job_id'],{'draft_id':did})
        return {'ok':True}

    @app.get('/api/export')
    async def export(format:str='json'):
        jobs=store.rows('SELECT * FROM job ORDER BY created_at')
        if format=='csv':
            output=io.StringIO();fields=['company','title','status','url','location','salary_min','salary_max','currency','applied_at','notes']
            writer=csv.DictWriter(output,fieldnames=fields,extrasaction='ignore');writer.writeheader()
            for j in jobs:
                safe={k:('\''+str(v) if isinstance(v,str) and v.startswith(('=','+','-','@')) else v) for k,v in j.items()}
                writer.writerow(safe)
            return Response(output.getvalue(),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="career-jobs.csv"'})
        data={'version':2,'people':networking.people(store),'networking':store.rows('SELECT * FROM networking_job'),'profile':store.get('profile'),'jobs':jobs,'answers':store.rows('SELECT * FROM answer'),'events':store.rows('SELECT * FROM event'),'tasks':store.rows('SELECT * FROM task')}
        return Response(dump(data),media_type='application/json',headers={'Content-Disposition':'attachment; filename="career-records.json"'})

    @app.post('/api/backup')
    async def backup():
        db=await asyncio.to_thread(store.backup)
        path=store.root/'backups'/f'career-{uid()}.zip'
        with zipfile.ZipFile(path,'w',zipfile.ZIP_DEFLATED) as z:
            z.write(db,'career.sqlite3');z.write(store.root/'vault.key','vault.key')
            for directory in ('documents','evidence'):
                for p in (store.root/directory).iterdir():
                    if p.is_file(): z.write(p,str(p.relative_to(store.root)))
        path.chmod(0o600)
        db.unlink(missing_ok=True)
        return FileResponse(path,media_type='application/zip',filename='career-private-backup.zip',background=BackgroundTask(path.unlink,missing_ok=True))

    frontend=Path(os.environ.get('CAREER_FRONTEND_DIR',str(ROOT/'dist'))).resolve()
    if frontend.exists(): app.mount('/',StaticFiles(directory=frontend,html=True),name='frontend')
    return app
