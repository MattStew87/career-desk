"""Google's supported agent CLI behind the existing Gmail transport boundary.

Discover flags and response fields at runtime. No shell, no automatic approval
responses, and no fallback to REST after a CLI action may have taken effect.
"""
import asyncio
import base64
import json
import os
import re
from datetime import datetime,timezone
from email import policy,message_from_bytes
from pathlib import Path
import httpx


class WorkspaceGmail:
    def __init__(self,store,token):
        self.store,self.token=store,token
        self.binary=Path(__file__).resolve().parents[1]/'tools/google-workspace/gwscli'
        self.contracts={}

    async def process(self,args,*,token=None):
        root=self.store.root/'google-workspace';root.mkdir(exist_ok=True,mode=0o700)
        env={k:v for k,v in os.environ.items() if not k.endswith(('_TOKEN','_API_KEY'))}
        env.update(TMPDIR=str(root),XDG_CONFIG_HOME=str(root),GWSCLI_TELEMETRY_ENABLED='0')
        cmd=[str(self.binary),*(['--oauth_token='+token] if token else []),'gmail',*args]
        proc=await asyncio.create_subprocess_exec(*cmd,env=env,cwd=root,stdin=asyncio.subprocess.DEVNULL,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,limit=8_000_000)
        try:out,err=await asyncio.wait_for(proc.communicate(),40)
        except (asyncio.TimeoutError,asyncio.CancelledError):
            proc.kill();await proc.wait();raise
        if proc.returncode:
            # Never include tokens, message content, or raw CLI diagnostics in UI.
            raise ValueError('Google Workspace access needs attention. Enable Gmail MCP API and the AI-powered-agent option on your OAuth client; reconnect Gmail. A sensitive action may also require Google approval.')
        if len(out)>8_000_000:raise ValueError('Google Workspace returned too much data')
        return out.decode()

    async def call(self,action,**params):
        if action not in self.contracts:
            help_text=await self.process([action,'--help'])
            schema=json.loads(await self.process([action,'--schema']))
            self.contracts[action]=(set(re.findall(r'--([A-Za-z]\w*)',help_text)),schema)
        flags,schema=self.contracts[action]
        if not set(params)<=flags:raise ValueError('Google changed this Gmail command. The adapter must be updated before continuing.')
        args=[action]
        for key,value in params.items():
            for item in value if isinstance(value,list) else [value]:args.append('--'+key+'='+str(item))
        result=json.loads(await self.process(args,token=await self.token()))
        if not isinstance(result,dict):raise ValueError('Google returned an unexpected Gmail response')
        if result.get('omittedContent'):self.store.set('gmail_workspace_omissions',True)
        return result

    @staticmethod
    def message(data):
        body=data.get('plaintextBody','')
        if not isinstance(body,str) or not data.get('id'):raise ValueError('Google message schema changed')
        timestamp=data.get('internalDate')
        if not timestamp and data.get('date'):timestamp=int(datetime.fromisoformat(data['date'].replace('Z','+00:00')).timestamp()*1000)
        return {'id':data['id'],'threadId':data.get('threadId'),'internalDate':timestamp or 0,'labelIds':data.get('labelIds',[]),
                'payload':{'mimeType':'text/plain','body':{'data':base64.urlsafe_b64encode(body.encode()).decode()},'headers':[{'name':k,'value':str(v)} for k,v in [('From',data.get('sender','')),('Subject',data.get('subject','')),('Message-ID',data.get('originalMessageId',''))]]}}

    async def request(self,method,path,**kwargs):
        params=kwargs.get('params',{});payload=kwargs.get('json',{})
        if path=='/history':return self.response({},404)
        if path=='/profile':return self.response({})  # CLI uses overlapping time windows, not REST history cursors.
        if path=='/messages':
            query=params.get('q','newer_than:30d -in:sent -in:trash')
            if query=='newer_than:30d -in:spam -in:trash -in:sent' and self.store.get('gmail_synced'):
                since=datetime.fromtimestamp(self.store.get('gmail_synced')-86400,timezone.utc).strftime('%Y/%m/%d')
                query='after:'+since+' -in:sent -in:trash'
            args={'query':query,'pageSize':str(params.get('maxResults',100)),'view':'THREAD_VIEW_IDS_ONLY'}
            if params.get('pageToken'):args['pageToken']=params['pageToken']
            data=await self.call('search_threads',**args);messages=[]
            for thread in data.get('threads',[]):
                detail=await self.call('get_thread',threadId=thread['id'],messageFormat='METADATA_ONLY')
                messages.extend({'id':m['id']} for m in detail.get('messages',[]) if m.get('id'))
            return self.response({'messages':messages,'nextPageToken':data.get('nextPageToken')})
        if path=='/labels' and method=='GET':
            data=await self.call('list_labels')
            return self.response({'labels':[{**x,'id':x['labelId']} for x in data.get('labels',[])]})
        if path=='/labels' and method=='POST':
            data=await self.call('create_label',name=payload['name'])
            return self.response({**data,'id':data['labelId']})
        if path=='/messages/batchModify':
            for mid in payload['ids']:
                await self.call('update_message_labels',messageId=mid,addLabelIds=payload.get('addLabelIds',[]),removeLabelIds=payload.get('removeLabelIds',[]))
            return self.response({})
        if path=='/messages/send':
            raw=base64.urlsafe_b64decode(payload['raw']);msg=message_from_bytes(raw,policy=policy.default)
            args={'to':[str(msg['To'])],'subject':str(msg['Subject']),'body':msg.get_content()}
            if payload.get('threadId'):args['replyThreadId']=payload['threadId']
            return self.response(await self.call('send_message',**args))
        if method=='GET' and path.startswith('/messages/'):
            return self.response(self.message(await self.call('get_message',messageId=path.rsplit('/',1)[1],messageFormat='PLAIN_TEXT')))
        raise ValueError('Unsupported Gmail operation')

    @staticmethod
    def response(data,status=200):
        return httpx.Response(status,json=data,request=httpx.Request('GET','https://gmailmcp.googleapis.com/'))
