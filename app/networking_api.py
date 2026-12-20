"""Authenticated dashboard routes; website account actions are never exposed."""
import asyncio,json,hmac
from urllib.parse import urlsplit
from fastapi import Request,WebSocket,HTTPException
from fastapi.responses import Response
import httpx
from . import networking as n,knowledge,outreach
from .store import now,dump
from .providers import object_schema,STR

def install(app,store,worker,ai,session):
    from .proactive import api as proactive, conversations
    proactive.install(app,store,worker.proactive)
    draft_locks={}
    @app.get('/api/people')
    async def people(group:str='jobs',q:str='',job_id:str=''):
        if group not in ('jobs','history'):raise ValueError('Unknown people group')
        rows=n.people(store,group,job_id=job_id or None,compact=True)
        for p in rows:p['status']=p.pop('stage')
        return [p for p in rows if q.lower() in (p['name']+' '+p['role']+' '+p['company']).lower()]
    @app.post('/api/people')
    async def add(body:dict):
        if 'general' in body:raise ValueError('Choose a job contact')
        pid,_=n.add_person(store,body,body.get('job_id'))
        if body.get('job_id'):n.hold_for_contact(store,body['job_id'])
        store.event('person_added','You added a networking contact',details={'person_id':pid})
        return {'id':pid}
    def person(pid,*,conversation=False):
        p=next(iter(n.people(store,person_id=pid,conversation=conversation)),None)
        if not p:raise ValueError('Person not found')
        return p
    @app.get('/api/people/{pid}')
    async def detail(pid:str):
        with store.read_snapshot():
            contact=person(pid,conversation=True)
            saved=json.loads(contact.pop('saved'))
            stage=contact.pop('stage')
            return {**contact,'status':stage,'drafts':outreach.drafts(contact,saved),'proactive':bool(contact['proactive']),
                    'history':conversations.history(store,pid)}
    @app.post('/api/people/{pid}/email')
    @app.post('/api/people/{pid}/hunter',include_in_schema=False)
    async def find_email(pid:str):
        from .contact_email import check
        await check(store,pid,manual=True)
        return {'ok':True}

    @app.patch('/api/people/{pid}')
    async def update(pid:str,body:dict):
        person(pid)
        if set(body)-{'status','notes'}:raise ValueError('Unsupported contact change')
        if 'notes' in body and (not isinstance(body['notes'],str) or len(body['notes'])>10000):raise ValueError('Notes must be 10,000 characters or fewer')
        with store.connect(True) as db:
            if 'status' in body:conversations.record(db,pid,body['status'],channel='job')
            if 'notes' in body:db.execute('UPDATE person SET notes=?,updated_at=? WHERE id=?',(body['notes'],now(),pid))
            db.execute('UPDATE network_pick SET updated_at=? WHERE person_id=?',(now(),pid))
        store.event('person_progress','You updated conversation progress',details={'person_id':pid,**body})
        return {'ok':True}
    @app.post('/api/people/{pid}/link')
    async def link(pid:str,body:dict):
        if not store.one('SELECT 1 FROM network_pick WHERE person_id=?',(pid,)):person(pid)
        job=store.job(str(body.get('job_id','')))
        if not job:raise ValueError('Choose an existing job')
        store.execute('INSERT OR IGNORE INTO job_person(job_id,person_id,reason) VALUES(?,?,?)',(job['id'],pid,'Linked by you'))
        n.hold_for_contact(store,job['id'])
        return {'ok':True}
    @app.post('/api/people/{pid}/referral')
    async def referral(pid:str,body:dict):
        person(pid);jid=str(body.get('job_id',''));text=str(body.get('text','')).strip()
        if not text or len(text)>3000:raise ValueError('Describe the confirmed referral in 3,000 characters or fewer')
        if not store.one('SELECT 1 FROM job_person WHERE job_id=? AND person_id=?',(jid,pid)):raise ValueError('Link this person to the job first')
        store.execute('UPDATE job_person SET referral=? WHERE job_id=? AND person_id=?',(text,jid,pid))
        store.event('referral_confirmed','You recorded confirmed referral details',jid,{'person_id':pid,'details':text})
        return {'ok':True}
    @app.post('/api/people/{pid}/draft')
    async def draft(pid:str,body:dict):
        p=person(pid);jid=body.get('job_id');job=store.job(jid) if jid else None
        if not job or not any(j['id']==jid for j in p['jobs']):raise ValueError('Choose a linked job')
        async with draft_locks.setdefault((pid,jid),asyncio.Lock()):
            return await outreach.prepare(store,ai,worker.research,p,job,refresh=body.get('refresh') is True)
    @app.get('/api/research')
    async def research():return n.snapshot(store)
    @app.put('/api/research/settings')
    async def save(body:dict):
        if set(body)-n.NetworkingSettings.model_fields.keys():raise ValueError('Unknown networking setting')
        value=n.NetworkingSettings(**{**n.settings(store).model_dump(),**body})
        store.set('networking_settings',value.model_dump());return {'ok':True}
    @app.post('/api/research/check')
    async def check():return await worker.research.check(resume=True)
    @app.post('/api/research/manual')
    async def manual():await worker.research.manual();return {'url':'/api/research/viewer/'}
    @app.post('/api/jobs/{jid}/networking/{action}')
    async def job_action(jid:str,action:str,body:dict|None=None):
        expected=(body or {}).get('expected_state')
        if store.get('daily_sessions') and not isinstance(expected,str):
            raise ValueError('Refresh this application before making a contact decision.')
        if action=='release':result=n.release(store,jid,expected_state=expected)
        elif action=='retry':result=n.retry(store,jid,expected_state=expected)
        else:raise ValueError('Unknown networking action')
        if result:
            message='Application queued to continue.' if action=='release' else 'Contact research queued.'
            if result=='paused':message+=' Resume the paused batch on Today to continue.'
            if result=='waiting':message+=' This will run when the current session starts applying.'
            return {'ok':True,'message':message}
        return {'ok':True}
    @app.get('/api/research/viewer/{path:path}')
    async def viewer(path:str):
        if path and path!='connection' and not path.startswith(('viewer/','novnc/')):raise HTTPException(404)
        if '..' in path:raise HTTPException(400)
        token=(store.root/'research-browser/viewer-token').read_text().strip()
        async with httpx.AsyncClient(timeout=10) as c:
            r=await c.get('http://127.0.0.1:8766/'+path,cookies={'career_research_view':token})
        if r.status_code!=200:raise HTTPException(503,'Research viewer unavailable')
        content=r.content;typ=r.headers.get('content-type','application/octet-stream')
        if 'html' in typ or 'javascript' in typ:
            text=content.decode().replace('/viewer/','/api/research/viewer/viewer/').replace('/novnc/','/api/research/viewer/novnc/')
            text=text.replace("fetch('/connection')","fetch('/api/research/viewer/connection')").replace('${location.host}/screen','${location.host}/api/research/screen')
            content=text.encode()
        return Response(content,media_type=typ,headers={'Cache-Control':'no-store','Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'"})
    @app.websocket('/api/research/screen')
    async def screen(ws:WebSocket):
        origin=urlsplit(ws.headers.get('origin',''))
        if not session(ws) or origin.scheme not in ('http','https') or origin.netloc!=ws.headers.get('host'):
            await ws.close(code=1008);return
        # The interactive viewer is exclusively for human sign-in.
        if store.get('research_browser_mode','manual')!='manual':await ws.close(code=1008);return
        await ws.accept(subprotocol='binary' if 'binary' in ws.scope.get('subprotocols',[]) else None)
        reader,writer=await asyncio.open_connection('127.0.0.1',5904)
        async def upstream():
            while True:
                data=await ws.receive_bytes()
                if store.get('research_browser_mode','manual')!='manual':
                    await ws.close(code=1008);return
                writer.write(data);await writer.drain()
        async def downstream():
            while chunk:=await reader.read(65536):await ws.send_bytes(chunk)
        tasks=[asyncio.create_task(upstream()),asyncio.create_task(downstream())]
        try:await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:t.cancel()
            await asyncio.gather(*tasks,return_exceptions=True);writer.close();await writer.wait_closed()
