from __future__ import annotations

import json
import secrets
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from .store import dump, now, uid
from .workflow import GROUP_SQL


class Telegram:
    def __init__(self,store,client=None): self.store,self.client=store,client

    async def request(self,method,payload=None):
        token=self.store.secret('telegram_token')
        if not token: raise ValueError('Add your Telegram bot token first')
        async with httpx.AsyncClient(timeout=20) as default:
            try:
                response=await (self.client or default).post('https://api.telegram.org/bot'+token+'/'+method,json=payload or {})
                result=response.json()
            except Exception:
                raise ValueError('Telegram could not be reached. Check the connection and try again.') from None
        if not result.get('ok'): raise ValueError('Telegram rejected the request. Check the bot token and chat connection.')
        return result['result']

    async def connect(self,token):
        old=self.store.secret('telegram_token')
        self.store.secret('telegram_token',token.strip())
        try: bot=await self.request('getMe')
        except Exception:
            if old: self.store.secret('telegram_token',old)
            else: self.store.secret('telegram_token',delete=True)
            raise
        code=secrets.token_urlsafe(12)
        self.store.secret('telegram_pair',{'code':code,'expires':now()+1800})
        self.store.set('telegram_chat',None)
        self.store.set('telegram_bot',bot['username'])
        self.store.set('telegram_offset',0)
        return {'url':f'https://t.me/{bot["username"]}?start={code}'}

    async def poll(self):
        if not self.store.secret('telegram_token'): return
        updates=await self.request('getUpdates',{'offset':self.store.get('telegram_offset',0),'timeout':0,'allowed_updates':['message','callback_query']})
        for update in updates:
            msg=update.get('message',{})
            chat=msg.get('chat',{})
            pair=self.store.secret('telegram_pair')
            if pair and pair['expires']>now() and chat.get('type')=='private' and msg.get('text')=='/start '+pair['code']:
                self.store.set('telegram_chat',chat['id']); self.store.secret('telegram_pair',delete=True)
                self.queue('connected','Career Desk is connected. Notification frequency is controlled in Settings → Connections.')
            callback=update.get('callback_query',{})
            cid=callback.get('message',{}).get('chat',{}).get('id')
            if callback and cid==self.store.get('telegram_chat'):
                # Legacy buttons are inert; Telegram is notification-only.
                await self.request('answerCallbackQuery',{'callback_query_id':callback['id'],'text':'Notifications only. Use Career Desk for controls.'})
                message_id=callback.get('message',{}).get('message_id')
                if message_id:
                    try:
                        await self.request('editMessageReplyMarkup',{'chat_id':cid,'message_id':message_id,'reply_markup':{'inline_keyboard':[]}})
                    except ValueError:
                        # Already-cleared or unavailable old messages must not block alerts.
                        pass
            self.store.set('telegram_offset',update['update_id']+1)

    def queue(self,key,text,task_id=None):
        payload={'text':text[:4000]}
        self.store.execute("INSERT OR IGNORE INTO delivery(id,channel,dedup_key,payload,state,created_at) VALUES(?,?,?,?,?,?)",(uid(),'telegram',key,dump(payload),'queued',now()))

    def queue_research(self,key,text):
        self.queue(key,text)

    async def tick(self):
        p=self.store.get('preferences',{})
        if not self.store.secret('telegram_token') or not p.get('telegram_enabled',True): return
        await self.poll()
        chat=self.store.get('telegram_chat')
        if not chat: return
        daily=p.get('telegram_mode','alerts')=='daily'
        if daily:
            # Cancel existing alert backlog too, so changing modes is immediate.
            self.store.execute("UPDATE delivery SET state='suppressed' WHERE channel='telegram' AND state='queued' AND dedup_key LIKE 'task:%'")
        else:
            for task in self.store.rows("SELECT t.*,j.company,j.title role FROM task t LEFT JOIN job j ON j.id=t.job_id WHERE t.state='open' AND t.priority<=2 AND (t.due IS NULL OR t.due<=?)",(now()+86400,)):
                title=f"{task['company']} · {task['role']}\n" if task['company'] else ''
                self.queue('task:'+task['id'],title+task['title']+'\n'+task['body'],None if task['kind']=='networking' else task['id'])
        current=datetime.now(ZoneInfo('America/New_York'))
        today=current.date().isoformat()
        # Never deliver yesterday's delayed summary alongside today's.
        self.store.execute("UPDATE delivery SET state='suppressed' WHERE channel='telegram' AND state='queued' AND dedup_key LIKE 'digest:%' AND dedup_key<>?",('digest:'+today,))
        if (daily or p.get('telegram_digest',True)) and current.hour>=18:
            start=current.replace(hour=0,minute=0,second=0,microsecond=0).timestamp()
            applied=self.store.one("SELECT count(*) n FROM job WHERE applied_at>=? AND applied_at<=?",(start,current.timestamp()))['n']
            groups={r['name']:r['n'] for r in self.store.rows(f'SELECT {GROUP_SQL} name,count(*) n FROM job j WHERE archived=0 GROUP BY name')}
            replies=self.store.one("SELECT count(*) n FROM task WHERE state='open' AND kind IN ('interview','assessment','question','email_conflict','mail_unclassified')")['n']
            text=(f'Career Desk · {current.strftime("%b %d")}\n'
                  f'{applied} applications recorded today\n'
                  f'{groups.get("needs_input",0)} applications need your answer · {groups.get("review",0)} jobs need review\n'
                  f'{replies} recruiter follow-ups need attention\n'
                  f'{groups.get("agent_issue",0)} agent issues · {groups.get("unconfirmed",0)} submissions unconfirmed\n'
                  'Open the dashboard for details.')
            from .networking import settings
            issues=self.store.rows("SELECT site FROM research_connection WHERE state IN ('sign_in_needed','verification_needed','unavailable','access_denied','rate_limited')")
            holds=self.store.one("SELECT count(*) n FROM networking_job WHERE state='held'")['n']
            text+=f'\n{holds} applications on referral hold'
            if issues:text+='\nResearch access needs attention: '+', '.join(x['site'] for x in issues)
            self.queue('digest:'+today,text)
        for delivery in self.store.rows("SELECT * FROM delivery WHERE channel='telegram' AND state='queued' AND attempts<5 ORDER BY created_at LIMIT 10"):
            self.store.execute('UPDATE delivery SET attempts=attempts+1 WHERE id=?',(delivery['id'],))
            try:
                payload=json.loads(delivery['payload']);payload.pop('reply_markup',None)
                result=await self.request('sendMessage',{'chat_id':chat,**payload})
                if isinstance(result,dict) and result.get('message_id'):
                    self.store.set('telegram_message:'+delivery['id'],result['message_id'])
                self.store.execute("UPDATE delivery SET state='sent',sent_at=?,error=NULL WHERE id=?",(now(),delivery['id']))
            except ValueError as e:
                self.store.execute('UPDATE delivery SET error=? WHERE id=?',(str(e),delivery['id']))
                break
