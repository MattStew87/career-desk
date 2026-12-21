import {pay} from './pay';
import {DailySession,easternTime} from './DailySession';
import {ApplicationAnswers,ManualOutcome} from './ManualApplication';
import { ResumePairSettings } from './ResumePairSettings';
import {People,ResearchAccess,JobNetworking,NetworkingSettings} from './People';
import {ModelRoutes} from './ModelRoutes';
import React, {useEffect, useRef, useState, type ReactNode} from 'react';
import {createRoot} from 'react-dom/client';
import {Activity, ArrowUpRight, Bell, BriefcaseBusiness, Check, CheckCircle2, ChevronLeft, ChevronRight, Circle, Clock3, Download, ExternalLink, FileText, Inbox, LoaderCircle, LogOut, Menu, Image as ImageIcon, Plus, Search, Settings as SettingsIcon, ShieldCheck, SlidersHorizontal, Upload, X} from 'lucide-react';
import './style.css';
import './theme.css';
import './workspace.css';
import './answer-preview.css';
import './review.css';
import './people.css';
import './networking.css';
import './settings-panels.css';
import {Building2, Mail, MessagesSquare, PenLine} from 'lucide-react';
import {UsageCharts} from './UsageCharts';
import {BrowserView} from './BrowserView';
import {EmployerPortals} from './EmployerPortals';

type Row=Record<string,any>;
const Feedback=React.createContext({error:'',notice:'',clear:()=>{}});
let csrf='';
async function api(path:string,method='GET',body?:any,signal?:AbortSignal){
  const headers:Record<string,string>={};
  if(method!=='GET') headers['X-Career-CSRF']=csrf;
  if(body!==undefined&&!(body instanceof FormData)) headers['Content-Type']='application/json';
  const response=await fetch('/api'+path,{method,headers,signal,body:body===undefined?undefined:body instanceof FormData?body:JSON.stringify(body)});
  if(!response.ok){let data;try{data=await response.json()}catch{data={detail:'The request could not be completed'}};throw new Error(typeof data.detail==='string'?data.detail: data.detail?.map((x:Row)=>x.msg).join('; ')||'Please check the form')}
  return response.status===204?null:response.json();
}
const pick=(row:Row,keys:string[])=>Object.fromEntries(keys.map(k=>[k,row[k]]));
const pretty=(s:string)=>s?.replaceAll('_',' ').replace(/^./,x=>x.toUpperCase())||'';
const date=(t:number|null)=>t?new Date(t*1000).toLocaleDateString(undefined,{month:'short',day:'numeric',year:'numeric'}):'—';
const time=(t:number|null)=>t?new Date(t*1000).toLocaleString(): 'Not yet';
const manualStatuses:Row={saved:'Unscored',applied:'Submitted',interview:'Interview',assessment:'Assessment',offer:'Offer',rejected:'Rejected',withdrawn:'Withdrawn',skipped:'Skipped'};
function Empty({icon:Icon=Inbox,title,children}:{icon?:any,title:string,children?:ReactNode}){return <div className="empty"><Icon size={32}/><h3>{title}</h3><p>{children}</p></div>}
function Field({label,hint,children}:{label:string,hint?:string,children:ReactNode}){const id=React.useId();return <div className="field"><label htmlFor={id}>{label}</label>{React.isValidElement(children)?React.cloneElement(children as React.ReactElement<any>,{id,'aria-describedby':hint?id+'-hint':undefined}):children}{hint&&<small id={id+'-hint'}>{hint}</small>}</div>}
function Toggle({checked,onChange,children,hint}:{checked:boolean,onChange:(v:boolean)=>void,children:ReactNode,hint?:string}){return <label className="toggle-row"><span><strong>{children}</strong>{hint&&<small>{hint}</small>}</span><input type="checkbox" role="switch" checked={!!checked} onChange={e=>onChange(e.target.checked)}/></label>}
function Modal({title,children,onClose,wide=false}:{title:string,children:ReactNode,onClose:()=>void,wide?:boolean}){
  const ref=useRef<HTMLDialogElement>(null);const feedback=React.useContext(Feedback);
  useEffect(()=>{const el=ref.current!;el.showModal();const cancel=(e:Event)=>{e.preventDefault();onClose()};el.addEventListener('cancel',cancel);return()=>{el.removeEventListener('cancel',cancel);el.close()}},[]);
  const backdrop=useRef(false);
  function outside(e:React.MouseEvent<HTMLDialogElement>){
    if(e.target!==e.currentTarget)return false;
    const box=e.currentTarget.getBoundingClientRect();
    return e.clientX<box.left||e.clientX>=box.right||e.clientY<box.top||e.clientY>=box.bottom;
  }
  return <dialog ref={ref} className={'modal '+(wide?'wide':'')} aria-label={title}
    onPointerDown={e=>{backdrop.current=e.button===0&&outside(e)}}
    onPointerCancel={()=>{backdrop.current=false}}
    onClick={e=>{const close=backdrop.current&&outside(e);backdrop.current=false;if(close)onClose()}}>
    <div className="modal-head">
      <h2>{title}</h2><button className="icon" onClick={onClose} aria-label="Close"><X/></button>
      {feedback.error&&<div className="banner error" role="alert">{feedback.error}<button className="icon" aria-label="Dismiss error" onClick={feedback.clear}><X size={16}/></button></div>}
      {feedback.notice&&<div className="banner success" role="status">{feedback.notice}</div>}
    </div>
    {children}
  </dialog>
}

function App(){
  const [auth,setAuth]=useState<Row|null>(null),[state,setState]=useState<Row|null>(null),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const [route,setRoute]=useState(location.hash.slice(1)||'today'),[job,setJob]=useState<string|null>(null),[message,setMessage]=useState<string|null>(null),[busy,setBusy]=useState(false),[mobile,setMobile]=useState(false);
  const scope=route==='settings/review'?'settings/preferences':route.split('/')[0]==='messages'?'applications':route.startsWith('settings/')?route:route.split('/')[0];
  // Reopening a role must wait for its previous save, even if its dialog was closed.
  const jobWrites=useRef(new Map<string,Promise<unknown>>());
  const [refreshError,setRefreshError]=useState('');
  const stateRequest=useRef<AbortController|null>(null);
  const currentScope=useRef(scope);
  currentScope.current=scope;
  async function load(){
    stateRequest.current?.abort();
    const controller=new AbortController();
    stateRequest.current=controller;
    try{
      // Retry a stalled read once. Route changes and newer requests supersede both attempts.
      for(let attempt=0;attempt<2;attempt++){
        const timeout=AbortSignal.timeout(10000);
        const signal=AbortSignal.any([controller.signal,timeout]);
        try{
          const next=await api('/state?'+new URLSearchParams({scope:currentScope.current}),'GET',undefined,signal);
          if(!controller.signal.aborted){setState(next);setRefreshError('')}
          return;
        }catch(e){
          if(controller.signal.aborted)return;
          if(timeout.aborted&&!attempt)continue;
          setRefreshError(timeout.aborted?'Dashboard refresh delayed. Retrying automatically.':(e as Error).message);
          return;
        }
      }
    }finally{
      if(stateRequest.current===controller)stateRequest.current=null;
    }
  }
  useEffect(()=>{api('/auth/status').then(a=>{setAuth(a);csrf=a.csrf||''}).catch(e=>setError(e.message));const change=()=>{setRoute(location.hash.slice(1)||'today');setMobile(false)};window.addEventListener('hashchange',change);return()=>window.removeEventListener('hashchange',change)},[]);
  useEffect(()=>{if(!auth?.authenticated)return;load();const refresh=()=>{if(!document.hidden&&!stateRequest.current)void load()};const id=setInterval(refresh,scope==='today'&&state?.batch&&!state.preferences.paused?3000:12000);document.addEventListener('visibilitychange',refresh);return()=>{clearInterval(id);document.removeEventListener('visibilitychange',refresh);stateRequest.current?.abort();stateRequest.current=null}},[auth?.authenticated,scope,state?.preferences.paused]);
  useEffect(()=>{if(!notice)return;const id=setTimeout(()=>setNotice(''),5000);return()=>clearTimeout(id)},[notice]);
  async function act(fn:()=>Promise<any>,success='Saved'){setBusy(true);setError('');try{const result=await fn();await load();if(success)setNotice(result?.message?result.message+(result.resume_at?' Resumes '+time(result.resume_at)+'.':''):success);return result}catch(e){setError((e as Error).message);return null}finally{setBusy(false)}}
  if(!auth)return <div className="loading"><LoaderCircle className="spin"/> Loading Career Desk{error&&<p>{error}</p>}</div>;
  if(!auth.authenticated)return <Login registered={auth.registered} onLogin={a=>{csrf=a.csrf;setAuth(a)}}/>;
  if(!state)return <div className="loading">{(refreshError||error)?<><span role="alert">{refreshError||error}</span><button className="subtle" onClick={()=>{setError('');setRefreshError('');void load()}}>Retry</button></>:<><LoaderCircle className="spin"/> Opening your desk</>}</div>;
  const section=['today','applications','people','settings'].includes(scope.split('/')[0])?scope.split('/')[0]:'today',missing=state.readiness.filter((x:Row)=>!x.ok);
  return <Feedback.Provider value={{error,notice:'',clear:()=>setError('')}}><div className="shell">
    {mobile&&<button className="nav-scrim" aria-label="Close navigation" onClick={()=>setMobile(false)}/>}<aside className={mobile?'sidebar open':'sidebar'}><a href="#today" className="brand"><span className="brand-mark">c<span>·</span></span><div>Career Desk</div></a>
      <nav aria-label="Main navigation"><a href="#today" className={section==='today'?'selected':''}><Inbox size={19}/>Today</a><a href="#applications" className={section==='applications'&&!route.endsWith('/interviews')?'selected':''}><BriefcaseBusiness size={19}/>Applications</a><a href="#applications/interviews" className={route==='applications/interviews'?'selected':''}><Clock3 size={19}/>Interviews</a><a href="#people" className={section==='people'?'selected':''}><Search size={19}/>People</a></nav>
      <div className="workspace-tools">
        <a href="#settings/profile" aria-current={section==='settings'?'page':undefined}><SettingsIcon size={18}/>Settings</a>
        <button title="Sign out" aria-label="Sign out" onClick={async()=>{
          await api('/auth/logout','POST');
          setMobile(false);setMessage(null);setJob(null);setAuth({registered:true,authenticated:false});setState(null)
        }}><LogOut size={17}/></button>
      </div>
    </aside>
    <main><header className="topbar"><button className="icon mobile-toggle" aria-label="Toggle navigation" onClick={()=>setMobile(!mobile)}><Menu/></button><div className="breadcrumb">Career Desk <ChevronRight size={14}/><strong>{section==='settings'?'Settings':section==='applications'?'Applications':section==='people'?'People':'Today'}</strong></div><div className="top-actions">{state.worker.active&&<span className="working"><LoaderCircle className="spin" size={14}/>{pretty(state.worker.active.kind)}</span>}</div></header>
      {error&&<div role="alert" className="banner error">{error}<button className="icon" aria-label="Dismiss error" onClick={()=>setError('')}><X size={16}/></button></div>}
      {refreshError&&<div role="status" className="banner error">{refreshError}<button className="subtle" onClick={()=>void load()}>Retry</button></div>}
      {notice&&<div role="status" className="toast"><CheckCircle2 size={18}/>{notice}</div>}
      <div className="content">{section==='people'&&<ResearchAccess state={state} api={api} act={act}/>}
      {section==='today'&&<><h1 className="sr-only">Today</h1>
        {missing.length>0&&<p className="helper">{missing.length} setup checks remain. <a href={'#settings/'+missing[0].section}>Review settings</a></p>}
        <Today state={state} openJob={setJob} act={act} busy={busy}/></>}
      {section==='applications'&&<Jobs route={route} openJob={setJob} batch={state.batch} paused={state.preferences.paused} act={act} busy={busy} refreshKey={(state.activity[0]?.id||'')+JSON.stringify(state.groups)+JSON.stringify(state.worker.active)+state.capacity.evaluations} counts={state.groups} saicLastSuccess={state.saic_last_success}/>}
      {section==='people'&&<People key={route.startsWith('people/job/')?route.split('/').slice(0,3).join('/'):route.startsWith('people/history')?'history':'jobs'} route={route} state={state} api={api} act={act} openJob={setJob} ModalComponent={Modal}/>}
      {section==='settings'&&<Settings state={state} tab={route.split('/')[1]||'profile'} act={act} busy={busy}/>}
      </div>
    </main>

    {job&&<JobDetail key={job} id={job} onClose={()=>setJob(null)} refresh={load} writes={jobWrites.current} openMessage={setMessage}/>}
    {message&&<MessageView id={message} onClose={()=>setMessage(null)}/>}
  </div></Feedback.Provider>
}

function Login({registered,onLogin}:{registered:boolean,onLogin:(a:Row)=>void}){
  const [password,setPassword]=useState(''),[confirm,setConfirm]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  return <div className="login"><div className="login-art"><a className="brand" href="#"><span className="brand-mark">c<span>·</span></span>Career Desk</a><div><div className="eyebrow">A calmer job search</div><h1>More room for<br/>what comes next.</h1><p>A personal desk for opportunities, applications, and the conversations that matter.</p><div className="orbit"><div><BriefcaseBusiness size={30}/></div><span className="orbit-item one"><Check size={20}/></span><span className="orbit-item two"><Bell size={20}/></span><span className="orbit-item three"><FileText size={20}/></span></div></div><small>Private workspace · Running on Pine</small></div><div className="login-form"><div className="eyebrow">Welcome{registered?' back':''}</div><h2>{registered?'Open your desk':'Let’s set up your desk'}</h2><p>{registered?'Sign in to your personal workspace.':'Create a dashboard password. You’ll connect Gmail and your AI account in the next steps.'}</p><form onSubmit={async e=>{e.preventDefault();setError('');if(!registered&&password!==confirm){setError('The passwords don’t match');return}setBusy(true);try{onLogin(await api('/auth/'+(registered?'login':'register'),'POST',{password}))}catch(e){setError((e as Error).message)}finally{setBusy(false)}}}><Field label="Dashboard password" hint={registered?undefined:'Use at least 12 characters.'}><input type="password" autoComplete={registered?'current-password':'new-password'} value={password} minLength={12} required onChange={e=>setPassword(e.target.value)}/></Field>{!registered&&<Field label="Confirm password"><input type="password" autoComplete="new-password" value={confirm} minLength={12} required onChange={e=>setConfirm(e.target.value)}/></Field>}{error&&<p className="inline-error" role="alert">{error}</p>}<button className="primary full" disabled={busy}>{busy?<LoaderCircle className="spin" size={18}/>:null}{registered?'Sign in':'Create workspace'}</button></form><p className="login-note"><ShieldCheck size={16}/>This password protects this dashboard on Pine.</p></div></div>
}

const interviewStages:Row={needs_scheduling:'Needs scheduling',scheduled:'Scheduled',awaiting_outcome:'Awaiting outcome'};
const groupLabels:Row={interviews:'Interviews',saic_review:'SAIC Review',networking_hold:'Networking hold',finding_contacts:'Contact research',unscored:'Unscored',scoring:'Scoring',ready:'Ready',review:'Review',applying:'Applying',needs_input:'Needs answer',agent_issue:'Agent issue',unconfirmed:'Unconfirmed',applied:'Applied',skipped:'Skipped',rejected:'Rejected',withdrawn:'Withdrawn'};
const groupStages=[{label:'Pipeline',groups:['unscored','scoring','review','finding_contacts','networking_hold','saic_review','ready','applying']},{label:'Blocked',groups:['needs_input','agent_issue','unconfirmed']},{label:'Outcomes',groups:['interviews','applied','rejected','skipped','withdrawn']}];
const groupOrder=groupStages.flatMap(stage=>stage.groups);
const orderedGroups=(rows:Row[])=>{const groups=(rows||[]).filter(g=>!g.archived&&g.count>0);return groups.sort((a,b)=>groupOrder.indexOf(a.name)-groupOrder.indexOf(b.name))};
function GroupBadge({group,previousScore,status,evaluation,interviewStage}:any){const stage=interviewStages[interviewStage]?interviewStage:'needs_scheduling';return <span className={'badge '+group+(group==='interviews'?' interview-'+stage:'')}>{group==='interviews'?interviewStages[stage]:group==='scoring'&&evaluation?.state==='queued'?(typeof previousScore==='number'?'Re-score queued':'Scoring queued'):group==='scoring'&&typeof previousScore==='number'?'Re-scoring':group==='applied'&&['interview','assessment','offer'].includes(status)?pretty(status):groupLabels[group]||pretty(group)}</span>}

const activityLabels:Record<string,string>={
  apply:'Applying',evaluate:'Grading',scan:'Finding jobs',import:'Importing jobs',
  posting_check:'Checking postings',company_board:'Checking job boards',mail:'Checking email',
  contact_email:'Finding contact emails',network_score:'Reviewing contacts',
  questions:'Reviewing questions',answer:'Processing answers',portal:'Checking portals'
};

function RunningNow({worker,online}:{worker:Row,online:boolean}){
  const groups=new Map<string,Row[]>();
  const lanes:Row[]=worker.lanes||[];
  for(const lane of lanes){
    const group=groups.get(lane.kind)||[];
    group.push(lane);
    groups.set(lane.kind,group);
  }
  const icons:Record<string,typeof Activity>={apply:BriefcaseBusiness,evaluate:SlidersHorizontal,scan:Search,import:Download,mail:Inbox,posting_check:CheckCircle2,company_board:Search,answer:FileText};
  return <section className="panel overview-panel running-now">
    <div className="run-heading"><h3>Running now</h3>
      <span className={online?'run-live':''}><Activity size={15} aria-hidden/>{!online?'Unavailable':lanes.length?lanes.length+' active':'Worker online'}</span>
    </div>
    {online&&lanes.length?<ul>{Array.from(groups,([kind,items])=>{
      const Icon=icons[kind]||Activity;
      const names=new Map<string,number>();
      for(const item of items)if(item.company)names.set(item.company,(names.get(item.company)||0)+1);
      const details=Array.from(names,([name,n])=>n>1?name+' × '+n:name).join(', ');
      return <li key={kind}>
        <span className="run-icon"><Icon size={17} aria-hidden/></span>
        <strong>{activityLabels[kind]||pretty(kind)}</strong>
        <span className="run-detail">{details||({scan:'Job boards',mail:'Inbox',questions:'Saved answers',import:'Job listings'} as Record<string,string>)[kind]||'Background task'}</span>
        <span className="run-count">{items.length} {items.length===1?'task':'tasks'}</span>
      </li>
    })}</ul>:<p className="helper">{online?'No active tasks.':'Live activity unavailable.'}</p>}
  </section>
}

function Today({state,act,busy,openJob}:any){
  const online=Boolean(state.worker.heartbeat && Date.now()/1000-state.worker.heartbeat<90);
  const c=state.capacity;
  return <div className="overview">
    <h2 className="today-heading">{state.batch?.items?'Today':'Your search at a glance'}</h2>
    {state.batch?.items&&<DailySession key={state.batch.id??'start'} batch={state.batch} paused={state.preferences.paused} busy={busy} openJob={openJob}
      run={(name,options)=>act(()=>api('/batches/'+name,'POST',{id:state.batch.id,...options}), '')}/>}
    <RunningNow worker={state.worker} online={online}/>
    <section className="panel overview-panel today-usage"><div className="section-title"><h3>Today’s usage</h3><a className="button subtle" href="#settings/usage">Full usage <ArrowUpRight size={15}/></a></div>{c&&<dl className="overview-usage">{[['Grading',c.evaluations,c.evaluation_limit],['Application attempts',c.submissions,c.submission_limit],['Confirmed applications',c.confirmed,0]].map(([label,count,limit]:any)=><div key={label}><dt>{label}</dt><dd>{count||0}{limit===0?<span aria-label="out of unlimited"> / ∞</span>:limit>0?<span> / {limit}</span>:''}</dd></div>)}</dl>}<p className="helper">Attempts may still be awaiting confirmation. Daily totals reset at midnight Eastern.</p></section>
  </div>
}

type ChatMessage={role:'user'|'assistant',text:string,draft?:string};

function Clarification({task:t,act,onDraft}:{task:Row,act:(fn:()=>Promise<{messages:ChatMessage[]}>,success:string)=>Promise<{messages:ChatMessage[]}|null>,onDraft?:(draft:string)=>void}){
  const [message,setMessage]=useState(''),[messages,setMessages]=useState<ChatMessage[]>(t.details.clarifications||[]);
  const [pending,setPending]=useState<'ask'|'draft'|null>(null);
  const history=useRef<HTMLDivElement>(null);
  useEffect(()=>{setMessages(t.details.clarifications||[])},[JSON.stringify(t.details.clarifications)]);
  useEffect(()=>{
    const box=history.current;
    if(box?.lastElementChild)box.scrollTop=box.scrollHeight-box.lastElementChild.clientHeight;
  },[messages]);
  async function ask(draft=false){
    if(pending||(!draft&&!message.trim()))return;
    setPending(draft?'draft':'ask');
    try{
      const body={question:t.details.question,message:message.trim(),draft:draft||undefined};
      const result=await act(()=>api('/tasks/'+t.id+'/clarify','POST',body),'');
      if(result){setMessages(result.messages);setMessage('')}
    }finally{setPending(null)}
  }
  return <div className="clarification">
    <div className="job-conversation" ref={history} aria-live="polite">
      {messages.map((m,i)=>m.role==='assistant'&&m.draft?<div className="question-draft" key={i}>
        <div><strong>Your draft</strong>
          {onDraft&&<button type="button" className="text-button" disabled={!!pending} onClick={()=>onDraft(m.draft!)}>Use draft</button>}
        </div>
        <p>{m.draft}</p>
        {m.text&&<p className="draft-note">{m.text}</p>}
      </div>:<p className={m.role==='user'?'from-you':''} key={i}><small>{m.role==='user'?'You':'Career Desk'}</small>{m.text}</p>)}
    </div>
    <form className="answer-form" onSubmit={e=>{e.preventDefault();void ask()}}>
      <Field label="Ask about this question">
        <textarea rows={2} value={message} onChange={e=>setMessage(e.target.value)} maxLength={3000}
          disabled={!!pending} placeholder={onDraft?'Ask for help or give the draft some direction.':'What do these options mean?'}/>
      </Field>
      <div className="answer-buttons">
        {onDraft&&<button type="button" className="subtle small" disabled={!!pending} onClick={()=>ask(true)}>{pending==='draft'?'Drafting…':'Draft answer'}</button>}
        <button className="subtle small" disabled={!!pending||!message.trim()}>{pending==='ask'?'Thinking…':'Ask'}</button>
      </div>
      <small>Chat stays here. Only answers you approve can be used to apply.</small>
    </form>
  </div>
}

function TaskEmails({task,openMessage}:any){
  const trigger=useRef<HTMLButtonElement>(null),restoreFocus=useRef(false);
  const [opened,setOpened]=useState(false),[rows,setRows]=useState<Row[]|null>(null),[error,setError]=useState(''),[attempt,setAttempt]=useState(0);
  useEffect(()=>{if(!opened&&restoreFocus.current){restoreFocus.current=false;trigger.current?.focus()}},[opened]);
  function close(){restoreFocus.current=true;setOpened(false)}
  const ids=[...new Set([task.details?.message_id,...(task.details?.message_ids||[])].filter((id:any)=>typeof id==='string'&&id))];
  useEffect(()=>{
    if(!opened)return;
    let active=true;setRows(null);setError('');
    api('/tasks/'+task.id+'/messages').then(result=>{if(active)setRows(result)}).catch(e=>{if(active)setError(e.message)});
    return()=>{active=false};
  },[opened,task.id,JSON.stringify(ids),attempt]);
  if(!ids.length)return null;
  return <><button ref={trigger} className="text-button" aria-haspopup="dialog" onClick={()=>setOpened(true)}>Emails · {ids.length}</button>{opened&&<Modal title="Emails for this reminder" onClose={close}><div className="modal-body reminder-emails"><p className="helper">{task.title}</p>{error?<div role="alert"><p>{error}</p><button className="subtle" onClick={()=>setAttempt(n=>n+1)}>Try again</button></div>:rows===null?<p role="status">Loading emails…</p>:rows.length?<ul>{rows.map(m=><li key={m.id}><button onClick={()=>{setOpened(false);openMessage(m.id)}}><strong>{m.subject||'No subject'}</strong><span>{m.sender}</span><time dateTime={new Date(m.received_at*1000).toISOString()}>{time(m.received_at)}</time><ChevronRight size={18} aria-hidden="true"/></button></li>)}</ul>:<p>No saved emails are available for this reminder.</p>}</div></Modal>}</>;
}

function Task({task:t,openJob,openMessage,act,reload}:any){
  const question=t.kind==='browser'?t.details?.question:'';
  const options:string[]=t.details?.options||[],multiple=!!t.details?.multiple;
  const [answer,setAnswer]=useState(''),[selected,setSelected]=useState<string[]>([]),[saving,setSaving]=useState(false),[asking,setAsking]=useState(false);
  const [share,setShare]=useState(false);
  const submitted=t.details?.answer_submission,preparing=submitted?.state==='queued';
  const preview=submitted?.state==='preview',failed=submitted?.state==='failed';
  const direct=options.length>0||/^(?:(?:yes|no|none|n\/a|not applicable|linkedin)[.!]*|[0-9]{1,4})$/i.test(answer.trim())||/^[ABC]$/.test(answer.trim());
  useEffect(()=>{
    setShare(!!t.related?.length&&t.related.every((r:Row)=>submitted?.related?.includes(r.id)));
  },[t.id,question,JSON.stringify(t.related),submitted?.token]);
  async function send(approve:boolean){
    if(saving)return;
    setSaving(true);
    const payload={question,answer:multiple?selected:answer,related:share?t.related.map((r:Row)=>r.id):[],preview_token:submitted?.token,approve};
    try{
      await act(()=>api('/tasks/'+t.id+'/answer','POST',payload),approve||(!submitted&&direct)?'Answer saved':'');
    }finally{setSaving(false)}
  }

  useEffect(()=>{
    if(!preparing)return;
    const controller=new AbortController();
    const watch=async()=>{
      try{
        while(!controller.signal.aborted){
          const result=await api('/tasks/'+t.id+'/answer-status','GET',undefined,controller.signal);
          if(result.finished){
            if(!controller.signal.aborted)await reload();
            return;
          }
        }
      }catch{ /* The regular job refresh covers connection interruptions. */ }
    };
    void watch();
    return ()=>controller.abort();
  },[t.id,preparing,submitted?.token]);
  const inputId=React.useId();
  useEffect(()=>{
    setAnswer(submitted?.draft??submitted?.value??'');
    setSelected([]);setAsking(false);
  },[t.id,question,JSON.stringify(options),submitted?.token,submitted?.state]);
  function insertDraft(text:string){
    if(answer.trim()&&text!==answer&&!window.confirm('Replace the text in your answer with this draft?'))return;
    setAnswer(text);setAsking(false);
    requestAnimationFrame(()=>document.getElementById(inputId)?.focus());
  }
  const blocked=['browser','resume_review','submission_uncertain'].includes(t.kind);
  return <article className={'task'+(blocked?' needs-input':'')+(question?' application-question':'')}><div className={'task-symbol priority-'+t.priority}>{blocked?<Bell size={19}/>:<Circle size={18}/>}</div><div className="task-body">
    {t.company&&<small className="overline">{t.company} · {t.role}</small>}{blocked&&<small className="attention-label">{t.kind==='submission_uncertain'?'Submission not confirmed':t.kind==='browser'&&!question?'Agent needs attention':'Application waiting for you'}</small>}
    <h3>{question||t.title}</h3>{t.body!==question&&<p>{t.body}</p>}{t.details?.message_id&&<small className="email-source">From Gmail · {t.details.subject||'Imported email'}</small>}
    {t.kind==='review'&&t.details?.concerns?.length>0&&<div className="review-flags"><strong>Flagged for review</strong><ul>{t.details.concerns.map((c:string,i:number)=><li key={i}>{c}</li>)}</ul></div>}{question&&!preparing&&<div className="question-mode" role="group" aria-label="Respond to application question"><button aria-pressed={!asking} className={!asking?'active':''} disabled={saving} onClick={()=>setAsking(false)}>Answer</button><button aria-pressed={asking} className={asking?'active':''} disabled={saving} onClick={()=>setAsking(true)}>Ask a question</button></div>}
    {preparing&&<div className="answer-preparing" role="status">Preparing a preview. You can come back to approve it.</div>}
    {question&&asking&&!preparing&&<Clarification key={t.id+question} task={t} act={act} onDraft={options.length?undefined:insertDraft}/>}
    {question&&!asking&&!preparing&&<form className="answer-form" onSubmit={e=>{e.preventDefault();void send(preview||failed)}}>
      {options.length?(multiple?<fieldset className="answer-choices">
        <legend>Your answer · select all that apply</legend>
        {options.map(option=><label key={option}>
          <input type="checkbox" disabled={saving} checked={selected.includes(option)} onChange={e=>setSelected(values=>e.target.checked?[...values,option]:values.filter(v=>v!==option))}/>
          <span>{option}</span>
        </label>)}
      </fieldset>:<>
        <label htmlFor={inputId}>Your answer</label>
        <select disabled={saving} id={inputId} value={answer} onChange={e=>setAnswer(e.target.value)} required>
          <option value="">Choose an option</option>
          {options.map(option=><option value={option} key={option}>{option}</option>)}
        </select>
      </>):<>
        {failed&&<p role="alert">Couldn’t prepare a rewrite. Edit your original below or try again.</p>}
        <div className="answer-label">
          <label htmlFor={inputId}>{preview?'Review your answer':'Your answer'}</label>
          {preview&&submitted.draft!==submitted.value&&<button type="button" className="text-button" disabled={saving}
            onClick={()=>setAnswer(answer===submitted.value?submitted.draft:submitted.value)}>
            {answer===submitted.value?'Use rewrite':'Use original'}
          </button>}
        </div>
        <textarea id={inputId} value={answer} onChange={e=>setAnswer(e.target.value)} rows={preview?4:3} maxLength={10000}
          disabled={saving} placeholder="Write naturally. You can review the wording before saving." required/>
        {preview?<small>Edit the wording here. Only the answer you approve will be saved.</small>:
          !failed&&!direct&&answer.trim()&&<small>You’ll review the rewrite before the application continues.</small>}
      </>}
      {!!t.related?.length&&<div>
        <label className="check-label"><input type="checkbox" disabled={saving} checked={share} onChange={e=>setShare(e.target.checked)}/>
          Use this answer for {t.related.length} other {t.related[0].company} application{t.related.length===1?'':'s'} with the same question
        </label>
        <details><summary>Review affected roles</summary><ul>{t.related.map((r:Row)=><li key={r.id}>{r.title} · {r.location}</li>)}</ul></details>
      </div>}
      <div className="answer-buttons">
        <button className="primary small" disabled={(multiple?!selected.length:!answer.trim())||saving}>
          {saving?'Working…':preview||failed?'Approve and continue':direct?'Answer and continue':'Preview answer'}
        </button>
        {failed&&<button type="button" className="text-button" disabled={saving||!answer.trim()} onClick={()=>send(false)}>Retry rewrite</button>}
      </div>
    </form>}
    {t.due&&<small className={t.due<Date.now()/1000?'overdue':''}><Clock3 size={13}/> {time(t.due)}</small>}
    <div className="task-actions">{t.kind==='portal'&&<a className="button subtle" href="#applications/portals">Open employer portals</a>}{t.job_id&&openJob&&<button className="text-button" onClick={()=>openJob(t.job_id)}>{t.kind==='review'?'Review job':t.kind==='resume_review'?'Review résumé':'Application details'}</button>}<TaskEmails task={t} openMessage={openMessage}/>
    {t.kind==='browser'&&!question&&!t.manualOnly&&<button className="text-button" onClick={()=>act(()=>api('/jobs/'+t.job_id+'/resume','POST'),'Application queued')}>Retry with agent</button>}
    {!blocked&&<button className="text-button muted" title="Dismiss only this reminder" onClick={()=>act(()=>api('/tasks/'+t.id,'POST',{action:'done'}),'Reminder dismissed')}>Dismiss reminder</button>}</div>
  </div></article>
}

function postingDate(value?:string){
  const stamp=Date.parse(value?.slice(0,10)||'');
  if(!Number.isFinite(stamp))return 'Posting date unavailable';
  return 'Posted '+new Date(stamp).toLocaleDateString('en-US',{month:'short',day:'numeric',year:'numeric',timeZone:'UTC'});
}

function Jobs({route,openJob,refreshKey,counts,batch,paused,act,busy,saicLastSuccess}:any){
  const [q,setQ]=useState(''),[status,setStatus]=useState(groupOrder.includes(location.hash.split('/')[1])?location.hash.split('/')[1]:''),[sort,setSort]=useState('newest'),[error,setError]=useState('');
  useEffect(()=>{const group=route.split('/')[1];setStatus(groupOrder.includes(group)?group:'')},[route]);
  const statusCounts=orderedGroups(counts);
  if(!statusCounts.some(g=>g.name==='interviews'))statusCounts.push({name:'interviews',count:0});
  const [interviewStage,setInterviewStage]=useState('');
  const saicReview=status==='saic_review';
  const hasSaic=statusCounts.some(g=>g.name==='saic_review');
  useEffect(()=>{if(saicReview&&!hasSaic)setStatus('')},[saicReview,hasSaic]);
  const [search,setSearch]=useState('');
  const query='/jobs?'+new URLSearchParams({q:search,group:status,interview_stage:status==='interviews'?interviewStage:'',archived:'false',sort:saicReview?'score':sort,view:'summary',paged:'true',limit:'50'});
  const [target,setTarget]=useState({query,page:0});
  if(target.query!==query)setTarget({query,page:0});
  const page=target.page;
  const [result,setResult]=useState<{query:string,page:number,items:Row[],total:number}|null>(null);
  const shown=result?.query===query?result:null;
  const jobs=shown?.items||[],total=shown?.total||0,shownPage=shown?.page??0;
  const changingPage=!!shown&&shownPage!==page;
  const loading=!error&&(!shown||changingPage);
  const toolbar=useRef<HTMLDivElement>(null);
  const requestedPage=useRef<number|null>(null);
  function turnPage(next:number){
    requestedPage.current=next;
    setError('');
    setTarget({query,page:next});
  }
  React.useLayoutEffect(()=>{requestedPage.current=null},[query]);
  React.useLayoutEffect(()=>{
    if(shown&&requestedPage.current===shown.page){
      requestedPage.current=null;
      toolbar.current?.scrollIntoView({block:'start'});
    }
  },[shown]);
  const [chosen,setChosen]=useState<Record<string,number>>({});
  useEffect(()=>setChosen({}),[q,status,sort,page,batch?.id,batch?.state,paused]);
  const adding=batch?.state==='applying'&&!paused;
  const eligible=status==='review'&&(adding||batch?.state==='finished')?jobs.filter(j=>j.review_version!=null):[];
  const selected=eligible.filter(j=>chosen[j.id]===j.review_version);
  const canSelect=eligible.length>0&&!loading&&!error&&q===search;
  const selection=(rows:Row[])=>Object.fromEntries(rows.map(j=>[j.id,j.review_version]));
  async function approveSelected(){
    const result=await act(()=>api('/batches/approve_review','POST',{
      id:batch.id,jobs:selected.map(j=>j.id),reviewed:selection(selected)
    }),adding?'Added to the running batch':'Selected applications started');
    if(result){
      setChosen({});
      listCache.current.clear();
      if(selected.length===total)setStatus('');
    }
  }
  const listCache=useRef(new Map<string,{items:Row[],total:number}>());
  useEffect(()=>{const timer=setTimeout(()=>setSearch(q),55);return()=>clearTimeout(timer)},[q]);
  useEffect(()=>{
    const {query,page}=target;
    const key=query+'&offset='+page*50;
    const controller=new AbortController();
    const fail=(message:string)=>{
      requestedPage.current=null;
      setError(message);
    };
    const timer=setTimeout(()=>{
      controller.abort();fail('The application list took too long to load.');
    },10000);
    const cached=listCache.current.get(key);setError('');
    if(cached)setResult({...cached,query,page});
    api(key,'GET',undefined,controller.signal).then(result=>{
      if(controller.signal.aborted)return;
      if(page>0&&page*50>=result.total){
        const last=Math.max(0,Math.ceil(result.total/50)-1);
        if(requestedPage.current!==null)requestedPage.current=last;
        setTarget({query,page:last});
        return;
      }
      listCache.current.set(key,result);
      if(listCache.current.size>12)listCache.current.delete(listCache.current.keys().next().value!);
      setResult({...result,query,page});
    }).catch(e=>{if(!controller.signal.aborted)fail(e.message)}).finally(()=>clearTimeout(timer));
    return()=>{clearTimeout(timer);controller.abort()};
  },[target,refreshKey,saicLastSuccess]);
  const failure=error&&<p role="alert" className="inline-error">{error} <button className="text-button" onClick={()=>changingPage?turnPage(page):setTarget({query,page})}>Retry</button></p>;
  return <>
    <div className="page-title">
      <h1>{status==='interviews'?'Interviews':'Applications'}</h1>
      <div className="page-actions">
        <EmployerPortals api={api} Modal={Modal}/>
        <a className="button subtle" href="/api/export?format=csv" download><Download size={16}/>Export</a>
      </div>
    </div>
    <section className="application-directory panel">
      {statusCounts.length>0&&<div className="status-summary" role="group" aria-label="Application groups">
        {groupStages.map(stage=>{
          const items=statusCounts.filter((c:Row)=>stage.groups.includes(c.name));
          return items.length>0&&<div className="status-stage" key={stage.label}>
            <span className="status-stage-label sr-only">{stage.label}</span>
            <div className="status-stage-options">{items.map((c:Row)=>
              <button key={c.name} className={status===c.name?'selected':''} data-status={c.name}
                aria-pressed={status===c.name} onClick={()=>{const next=status===c.name?'':c.name;setStatus(next);location.hash='applications'+(next?'/'+next:'')}}>
                <span>{groupLabels[c.name]}</span><strong>{c.count.toLocaleString()}</strong>
              </button>)}</div>
          </div>
        })}
      </div>}
      {status==='interviews'&&<div className="tabs interview-filters" role="group" aria-label="Interview stages">
        <button className={!interviewStage?'active':''} onClick={()=>setInterviewStage('')}>All interviews</button>
        {Object.entries(interviewStages).map(([stage,label])=><button key={stage} className={interviewStage===stage?'active':''} data-stage={stage} aria-pressed={interviewStage===stage} onClick={()=>setInterviewStage(stage)}>{label}</button>)}
      </div>}
      <div className="list-toolbar" ref={toolbar}>
        <label className="search"><Search size={18}/><input aria-label="Search applications" placeholder="Search roles, companies or notes" value={q} onChange={e=>setQ(e.target.value)}/></label>
        {saicReview?<small className="saic-scan">{saicLastSuccess?'Last successful scan · '+easternTime.format(saicLastSuccess*1000):'No successful scan yet'}</small>:
        <select aria-label="Sort applications" value={sort} onChange={e=>setSort(e.target.value)}>
          <option value="newest">Newest first</option><option value="score">Highest score</option>
        </select>}
        {status&&<button className="text-button" onClick={()=>{setStatus('');location.hash='applications'}}>Show all jobs</button>}
      </div>
    {canSelect&&<section className="review-toolbar" aria-label="Review approvals">
      <div><strong>{selected.length} selected</strong><p>Open a role to check its flags before approving. {adding?'Selected roles join your running batch.':'Regular limits and holds still apply.'}</p></div>
      <button className="text-button" disabled={busy} onClick={()=>setChosen(selected.length?{}:selection(eligible.slice(0,40)))}>
        {selected.length?'Clear selection':eligible.length>40?'Select first 40':'Select all on page'}
      </button>
      <button className="primary" disabled={busy||!selected.length} onClick={approveSelected}>
        {adding?(selected.length?'Approve & add '+selected.length:'Approve & add'):(selected.length?'Approve '+selected.length+' & start':'Approve & start')}
      </button>
    </section>}
    {status==='review'&&!adding&&batch&&['applying','searching','review'].includes(batch.state)&&
      <p className="helper">{batch.state==='applying'?'Resume your paused batch':'Finish your current search'} on <a href="#today">Today</a> before approving flagged roles.</p>}
    {!changingPage&&failure}
    <section className={canSelect?'job-list reviewing':'job-list'}>{loading&&!jobs.length?<div className="loading small"><LoaderCircle className="spin"/>Loading applications</div>:error&&!jobs.length?null:!jobs.length?<Empty icon={BriefcaseBusiness} title={q||status?'No matching applications':'Your next opportunity starts here'}>{q||status?'Try another search or status.':<span>Jobs from your enabled discovery sources appear here.</span>}</Empty>:<>
    {jobs.map(j=>{
      const group=j.workflow_group;
      const networking=['networking_hold','finding_contacts'].includes(group);
      const salary=pay(j);
      const saic=group==='saic_review';
      const row=<button key={j.id} className="job-row" data-status={group} onClick={()=>openJob(j.id)}>
        <span className="role-icon"><BriefcaseBusiness size={19}/></span>
        <span className="role-identity">
          <strong>{j.title}</strong>
          <span>{[j.company,j.location,salary].filter(Boolean).join(' · ')}</span>
          {saic&&<small>Clearance · {j.clearance||'Not specified'}</small>}
          {networking&&<small>{j.fit.networking?.score!==undefined?`${j.fit.networking.score}/100 networking`:group==='networking_hold'?'No networking score':'Networking score pending'}</small>}
          {group==='networking_hold'&&j.networking_reason&&<small>{j.networking_reason}</small>}
        </span>
        {saic?<span className="role-date">{postingDate(j.posted_at)}</span>:
        <span className="role-date" title={(j.applied_at?'Applied ':'Added ')+time(j.applied_at||j.created_at)}>{date(j.applied_at||j.created_at)}</span>}
        <span className="role-stage">
          <GroupBadge group={group} previousScore={j.fit.score} evaluation={j.evaluation} status={j.status} interviewStage={j.interview_stage}/>
          {j.fit.score!==undefined&&<small>{group==='scoring'?'Previous score '+j.fit.score:j.fit.score+'/100 fit'}</small>}
        </span>
        <ChevronRight className="role-chevron" size={18}/>
      </button>;
      if(!canSelect)return row;
      const checked=selected.includes(j);
      return <div className="review-entry" key={j.id}>
        {j.review_version!=null&&<label>
          <input type="checkbox" aria-label={'Select '+j.title+' at '+j.company} checked={checked}
            disabled={busy||(!checked&&selected.length>=40)}
            onChange={()=>setChosen(selection(checked?selected.filter(item=>item!==j):[...selected,j]))}/>
        </label>}
        {row}
      </div>
    })}</>}</section>
    <div className="application-pages">
      <div className="list-foot" aria-live="polite">
        {total>50&&<strong>Page {shownPage+1} of {Math.ceil(total/50)}</strong>}
        <span>{total?`${shownPage*50+1}–${shownPage*50+jobs.length}`:'0'} of {total} jobs</span>
      </div>
      {total>50&&<>
        <button className="subtle" aria-label="Previous applications" disabled={loading||!shownPage} onClick={()=>turnPage(shownPage-1)}><ChevronLeft size={16} aria-hidden/><span>Previous</span></button>
        <button className="subtle" aria-label="Next applications" disabled={loading||(shownPage+1)*50>=total} onClick={()=>turnPage(shownPage+1)}><span>Next</span><ChevronRight size={16} aria-hidden/></button>
      </>}
    </div>
    {changingPage&&(failure||<p role="status" className="helper">Loading applications…</p>)}
    </section>
  </>
}

function JobForm({initial,onClose,onSave}:any){
  const [form,setForm]=useState<Row>(initial||{title:'',company:'',url:'',description:'',location:'',status:'saved',salary_min:'',salary_max:'',currency:'USD',salary_period:'year',notes:''}),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const update=(k:string,v:any)=>setForm(f=>({...f,[k]:v}));
  return <Modal title={initial?'Edit application':'Add a job'} onClose={onClose}><form className="modal-body form-stack" onSubmit={async e=>{e.preventDefault();setBusy(true);setError('');try{await onSave({...form,salary_min:form.salary_min?Number(form.salary_min):null,salary_max:form.salary_max?Number(form.salary_max):null})}catch(e){setError((e as Error).message)}finally{setBusy(false)}}}><div className="inline-form"><Field label="Job link (optional)"><input type="url" placeholder="https://…" value={form.url} onChange={e=>update('url',e.target.value)}/></Field><button type="button" className="subtle" disabled={!form.url||busy} onClick={async()=>{setBusy(true);setError('');try{const data=await api('/jobs/import','POST',{url:form.url});setForm(f=>({...f,...data}))}catch(e){setError((e as Error).message)}finally{setBusy(false)}}}>Read link</button></div><div className="form-grid"><Field label="Role"><input required value={form.title} onChange={e=>update('title',e.target.value)}/></Field><Field label="Company"><input required value={form.company} onChange={e=>update('company',e.target.value)}/></Field><Field label="Location / remote eligibility"><input value={form.location} onChange={e=>update('location',e.target.value)}/></Field><Field label="Status"><select value={form.status} onChange={e=>update('status',e.target.value)}>{!manualStatuses[form.status]&&<option value={form.status}>{groupLabels[form.workflow_group]||'Agent managed'}</option>}{Object.entries(manualStatuses).map(([value,label]:any)=><option key={value} value={value}>{label}</option>)}</select></Field><Field label="Applied on (if already applied)"><input type="date" value={form.applied_at?new Date(form.applied_at*1000).toISOString().slice(0,10):''} onChange={e=>update('applied_at',e.target.value?new Date(e.target.value+'T12:00:00').getTime()/1000:null)}/></Field><Field label="Base pay period"><select value={form.salary_period} onChange={e=>update('salary_period',e.target.value)}><option value="year">Year</option><option value="hour">Hour</option></select></Field><Field label="Base pay minimum"><input type="number" min="0" value={form.salary_min??''} onChange={e=>update('salary_min',e.target.value)}/></Field><Field label="Base pay maximum"><input type="number" min="0" value={form.salary_max??''} onChange={e=>update('salary_max',e.target.value)}/></Field><Field label="Currency"><input value={form.currency} onChange={e=>update('currency',e.target.value.toUpperCase())} maxLength={3}/></Field></div><Field label="Job description"><textarea rows={6} value={form.description} onChange={e=>update('description',e.target.value)}/></Field><Field label="Your notes"><textarea rows={3} value={form.notes} onChange={e=>update('notes',e.target.value)}/></Field>{error&&<p className="inline-error">{error}</p>}<div className="form-actions"><button type="button" className="subtle" onClick={onClose}>Cancel</button><button className="primary" disabled={busy}>{busy?'Saving…':'Save job'}</button></div></form></Modal>
}

function CompanyPacing({gate}:any){
  return <section className="callout"><h3>Employer application limit</h3><p>{gate.reason}{gate.until&&<> Eligible {time(gate.until)}.</>}</p></section>
}

function OutcomeSummary(){
  const [rows,setRows]=useState<Row[]>([]),[error,setError]=useState('');
  const [loaded,setLoaded]=useState(false);
  useEffect(()=>{
    const controller=new AbortController();
    api('/outcomes','GET',undefined,controller.signal).then(data=>{setRows(data);setLoaded(true)}).catch(e=>{if(!controller.signal.aborted)setError(e.message)});
    return ()=>controller.abort();
  },[]);
  const totals=rows.filter(r=>r.kind==='source').reduce((sum,r)=>({
    confirmed:sum.confirmed+r.confirmed, interviews:sum.interviews+r.interviews, rejected:sum.rejected+r.rejected
  }),{confirmed:0,interviews:0,rejected:0});
  return <section className="settings-card">
    <div className="panel-heading"><h2>Application outcomes</h2><span className="badge closed">All time</span></div>
    {error?<p className="inline-error">{error}</p>:!loaded?<p className="helper">Loading outcomes…</p>:<>
      <dl className="outcome-metrics">
        <div><dt>Confirmed</dt><dd>{totals.confirmed}</dd></div>
        <div><dt>Interview or assessment</dt><dd>{totals.interviews}</dd></div>
        <div><dt>Rejected</dt><dd>{totals.rejected}</dd></div>
      </dl>
      <details className="panel-fold">
        <summary>Results by source and role family</summary>
        <p className="helper">Costs include unsuccessful model calls. Codex figures are API-equivalent estimates.</p>
        <div className="outcome-table"><table><thead><tr><th>Source / family</th><th>Confirmed</th><th>Interview / assessment</th><th>Rejected</th><th>Cost / confirmed</th></tr></thead><tbody>{rows.map(r=><tr key={r.kind+r.name}><td>{r.name}</td><td>{r.confirmed}</td><td>{r.interviews}</td><td>{r.rejected}</td><td>{r.cost_per_confirmed===null?'—':'$'+r.cost_per_confirmed.toFixed(2)}{r.unpriced>0?' + unpriced calls':''}</td></tr>)}</tbody></table></div>
      </details>
    </>}
  </section>
}

function ConfirmationOverride({onSave}:{onSave:(outcome:string,evidence:string)=>Promise<void>}){
  const [evidence,setEvidence]=useState(''),[saving,setSaving]=useState(false);
  const remaining=Math.max(0,10-Array.from(evidence.trim()).length);
  async function record(outcome:string){
    setSaving(true);
    try{await onSave(outcome,evidence.trim())}finally{setSaving(false)}
  }
  return <details className="receipt-evidence">
    <summary>Record outcome</summary>
    <p>Use the employer’s receipt or explicit failure message. Missing email alone doesn’t confirm failure.</p>
    <Field label="What confirms the outcome?" hint={remaining?
      (remaining===10?'Enter at least 10 characters.':remaining+' more '+(remaining===1?'character':'characters')+' needed.'):'Choose the outcome the employer confirmed.'}>
      <textarea rows={2} value={evidence} onChange={e=>setEvidence(e.target.value)} placeholder="Paste the receipt or explicit failure message."/>
    </Field>
    <div className="button-row">
      <button className="subtle" disabled={!!remaining||saving} onClick={()=>record('received')}>Confirmed received</button>
      <button className="subtle" disabled={!!remaining||saving} onClick={()=>record('not_received')}>Confirmed failed</button>
    </div>
  </details>
}

function ReviewFlags({job}:{job:Row}){
  const evidence=(job.fit.eligibility??[]).filter((item:Row)=>
    ['essential','level'].includes(item.kind)&&['conflict','unknown'].includes(item.status)&&item.reason);
  return <section className="review-flags">
    <h3>Flagged for your review</h3>
    <ul>{job.review_blockers.map((flag:string)=><li key={flag}>{flag}</li>)}</ul>
    {evidence.length>0&&<details>
      <summary>Why these requirements were flagged</summary>
      {evidence.map((item:Row,i:number)=><div key={i}>
        <strong>{item.requirement}</strong>
        <p>{item.reason}</p>
      </div>)}
    </details>}
  </section>
}

function JobDetail({id,onClose,refresh,writes,openMessage}:any){
  const [failure,setFailure]=useState(''),[notice,setNotice]=useState(''),[interviewSaving,setInterviewSaving]=useState(false);
  const mounted=useRef(false);
  useEffect(()=>{
    if(!notice)return;
    const timer=setTimeout(()=>setNotice(''),5000);
    return()=>clearTimeout(timer);
  },[notice]);
  async function act(fn:()=>Promise<any>,success:string){
    if(writes.has(id))return null;
    setFailure('');setNotice('');
    const write=Promise.resolve().then(fn);
    writes.set(id,write);
    try{
      const result=await write;
      void refresh();
      if(!mounted.current)return result;
      if(success)setNotice(result?.message?result.message+(result.resume_at?' Resumes '+time(result.resume_at)+'.':''):success);
      await load();
      return result;
    }catch(e){
      if(mounted.current)setFailure((e as Error).message);
      return null;
    }finally{writes.delete(id)}
  }
  const [job,setJob]=useState<Row|null>(null),[tab,setTab]=useState('details'),[editing,setEditing]=useState(false),[error,setError]=useState('');
  const pending=useRef<AbortController|null>(null);
  async function load(){
    pending.current?.abort();
    const controller=new AbortController();
    pending.current=controller;
    const timer=setTimeout(()=>controller.abort(),10000);
    try{
      const detail=await api('/jobs/'+id,'GET',undefined,controller.signal);
      if(pending.current===controller){setJob(detail);setError('')}
    }catch(e){
      if(pending.current===controller)setError(controller.signal.aborted?'This application took too long to load.':(e as Error).message)
    }finally{
      clearTimeout(timer);
      if(pending.current===controller)pending.current=null;
    }
  }
  useEffect(()=>{
    mounted.current=true;
    const reopen=()=>{if(mounted.current)void load()};
    const write=writes.get(id);
    if(write)write.then(reopen,reopen);else reopen();
    const refresh=()=>{if(!document.hidden&&!pending.current&&!writes.has(id))void load()};
    const t=setInterval(refresh,8000);
    document.addEventListener('visibilitychange',refresh);
    return()=>{mounted.current=false;clearInterval(t);document.removeEventListener('visibilitychange',refresh);pending.current?.abort();pending.current=null}
  },[id]);
  const [checking,setChecking]=useState(false);
  async function action(a:string,body?:Row){await act(()=>api('/jobs/'+id+'/'+a,'POST',body),({approve:'Application queued',evaluate:'Fit check queued',skip:'Job skipped',stop:'Application stopped',resume:'Application queued',reported:'Submission recorded. Watching for a receipt.',saic_applied:'Submission recorded. Watching for a receipt.'} as Row)[a]||'Saved')}
  const screen=job?.progress?.receipt_image||job?.progress?.last_screen?.path;
  const manualScreen=job?.progress?.manual_screen?.path;
  const issue=job?.workflow_group==='agent_issue';
  const saicReview=job?.workflow_group==='saic_review';
  const awaiting=job?.workflow_group==='unconfirmed'&&job.submission_state==='pending';
  const manual=job?.daily&&!job.archived&&(issue||job.workflow_group==='applied'||job.workflow_group==='interviews'&&job.submission_state!=='none'||awaiting&&job.reported_manually);
  const finishing=manual&&issue&&job.submission_state==='none';
  async function reportSubmission(screenshot?:string){
    const body=screenshot?{outcome:'received',screenshot}:{outcome:'pending'};
    await act(async()=>{
      try{return await api('/jobs/'+id+'/reported','POST',body)}
      catch(error){
        const current=await api('/jobs/'+id);
        if(['applied','interviews'].includes(current.workflow_group)&&current.submission_state==='confirmed')
          return {message:'Receipt already confirmed. You can still save screenshots and answers.'};
        throw error;
      }
    },screenshot?'Application confirmed':'Submission recorded. Watching for a receipt.');
  }
  const attempts=job&&(job.recovery?.attempts>0||screen||manualScreen||issue||job.workflow_group==='unconfirmed')&&
    <div className="attempt-line"><span><Activity size={15} aria-hidden/>{job.recovery?.attempts||0} agent {job.recovery?.attempts===1?'attempt':'attempts'}</span>
        {manualScreen&&<a href={'/api/'+manualScreen} target="_blank" rel="noreferrer"><ImageIcon size={15}/>Your screenshot</a>}
        {screen&&<a href={'/api/evidence/'+screen.split('/').pop()} target="_blank" rel="noreferrer"><ImageIcon size={15}/>{job.progress.receipt_image?'Confirmation screenshot':manualScreen?'Agent screenshot':'Last screenshot'}</a>}
      </div>;
  const active=job&&['ready','applying','needs_input','agent_issue','unconfirmed'].includes(job.workflow_group);
  return <Feedback.Provider value={{error:failure,notice,clear:()=>setFailure('')}}><Modal title={job?.company||'Application'} onClose={onClose} wide>
    {error&&<div role="alert" className="banner error">{error}<button className="subtle" onClick={()=>{setError('');void load()}}>Retry</button></div>}
    {!job?(!error&&<div role="status" className="loading small"><LoaderCircle size={18} className="spin"/>Opening application…</div>):<>
    <div className={issue||job.workflow_group==='unconfirmed'?'completion-heading':'job-heading'}>
      <div className="detail-title">
        <div>
          <GroupBadge group={job.workflow_group} previousScore={job.fit.score} evaluation={job.evaluation} status={job.status} interviewStage={job.interview_stage}/>
          <h2>{job.title}</h2>
          <p>{[job.location,pay(job)].filter(Boolean).join(' · ')}</p>
          {saicReview&&<p><strong>{job.fit.score}/100 fit</strong> · Clearance · {job.clearance||'Not specified'} · {postingDate(job.posted_at)}</p>}
        </div>
        {!active&&!saicReview&&<button className="subtle" onClick={()=>setEditing(true)}>Edit job</button>}
      </div>
      {saicReview?<div className="detail-actions">
        <a href={job.url} target="_blank" rel="noreferrer" className="button subtle"><ExternalLink size={15}/>Open role</a>
        <button className="subtle" onClick={()=>action('skip')}>Skip</button>
        <button className="primary" onClick={()=>action('saic_applied')}><Check size={15}/>I applied</button>
      </div>:
      <div className="detail-actions">{job.url&&(!finishing||job.apply_url&&job.apply_url!==job.url)&&<a href={job.url} target="_blank" rel="noreferrer" className="button subtle"><ExternalLink size={15}/>Job posting</a>}
    {issue&&!finishing&&job.apply_url&&job.apply_url!==job.url&&<a href={job.apply_url} target="_blank" rel="noreferrer" className="button subtle"><ExternalLink size={15}/>Application form</a>}{!job.archived&&job.submission_state==='none'&&<>
    {job.daily&&job.can_continue&&job.previously_approved&&job.workflow_group!=='finding_contacts'&&['matched','queued','review'].includes(job.status)&&
      <button className="primary" onClick={async()=>{await act(()=>api('/batches/'+(job.status==='review'?'approve_review':'continue'),'POST',{id:job.last_batch,job_id:id}),'Application resumed')}}>
        {job.status==='review'?'Approve flagged role and resume':'Resume this application'}</button>}
    {(!job.daily||job.in_batch)&&<>{job.workflow_group==='unscored'&&!job.evaluation&&<button className="primary" onClick={()=>action('evaluate')}>Queue scoring</button>}{!job.daily&&job.workflow_group==='review'&&<button className="primary" onClick={()=>action('approve')}>Apply despite flagged concerns</button>}{['review','unscored'].includes(job.workflow_group)&&job.fit.score!==undefined&&!job.evaluation&&<button className="subtle" onClick={()=>action('evaluate')}>Recheck with current facts</button>}</>}{active?<button className="text-button" onClick={()=>action('stop')}>{issue?'Skip':'Stop application'}</button>:['unscored','scoring','review','finding_contacts'].includes(job.workflow_group)&&<button className="text-button" onClick={()=>action('skip')}>Skip</button>}</>}
      </div>}
    </div>
    <div className="tabs">{['details','messages'].map(x=><button className={tab===x?'active':''} onClick={()=>setTab(x)} key={x}>{pretty(x)}</button>)}</div><div className="modal-body">
    {tab==='details'&&job.status==='interview'&&<div className="detail-section">
      <Field label="Interview stage" hint="Update after you book a time or finish the interview.">
        <select value={job.interview_stage||'needs_scheduling'} disabled={interviewSaving} onChange={async e=>{
          const stage=e.target.value;setInterviewSaving(true);
          try{const result=await act(()=>api('/jobs/'+id+'/interview','PUT',{stage}),'Interview stage saved');if(result)await load()}finally{setInterviewSaving(false)}
        }}>{Object.entries(interviewStages).map(([stage,label])=><option key={stage} value={stage}>{label}</option>)}</select>
      </Field>
    </div>}
    {tab==='details'&&manual&&
      <ManualOutcome reason={job.tasks.find((t:Row)=>t.kind==='browser')?.body} clicked={job.progress?.submit_clicks>0}
        formUrl={job.apply_url||job.url} screenshot={manualScreen}
        upload={async body=>!!await act(()=>api('/jobs/'+id+'/screenshot','POST',body),'Screenshot saved')}
        report={finishing?reportSubmission:undefined}/>}
    {tab==='details'&&awaiting&&<section className="receipt-status">
      <div className="completion-row">
        <span className="completion-icon"><Inbox size={19}/></span>
        <div><strong>Awaiting confirmation</strong><p>Checks the form if it’s still open, then checks for a receipt in your inbox. Never resubmits.</p></div>
        <button className="subtle" disabled={checking} onClick={async()=>{
          setChecking(true);
          try{await action('check-confirmation')}finally{setChecking(false)}
        }}><Search size={15}/>{checking?'Checking…':'Check now'}</button></div>
      <ConfirmationOverride onSave={(outcome:string,evidence:string)=>action('reconcile',{outcome,evidence})}/>
    </section>}
    {tab==='details'&&attempts}
    {tab==='details'&&manual&&<ApplicationAnswers key={id} submitted={!issue} answers={job.answers} request={(path,body)=>api('/jobs/'+id+'/'+path,'POST',body)} reload={load}/>}
    {tab==='details'&&!saicReview&&job.browser_view?.available&&!job.browser_view?.busy&&<BrowserView id={id} api={api} onChange={load} pending={awaiting} resume={issue}/>}
    {tab==='details'&&!saicReview&&job.posting_check&&<section className="callout"><h3>Posting availability: {pretty(job.posting_check.state)}</h3><p>{job.posting_check.reason||'Checking the employer posting before applying.'}</p>{['pending','unknown'].includes(job.posting_check.state)&&<p className="helper">Applications wait for verification. Next check: {job.posting_check.next_check?time(job.posting_check.next_check):'Queued'}.</p>}{job.posting_check.evidence.map((url:string)=><a key={url} href={url} target="_blank" rel="noreferrer">Employer evidence</a>)}</section>}
    {tab==='details'&&!saicReview&&<JobNetworking job={job} api={api} act={act} onClose={onClose}/>}
    {tab==='details'&&job.workflow_group==='review'&&<ReviewFlags job={job}/>}

    {tab==='details'&&<>{job.company_pacing&&!job.company_pacing.allowed&&job.submission_state==='none'&&['ready','applying'].includes(job.workflow_group)&&<CompanyPacing gate={job.company_pacing}/>}{!saicReview&&job.queue&&<div className="callout"><p>{job.queue.message}{job.queue.resume_at&&<> Resumes {time(job.queue.resume_at)}.</>}</p></div>}{!saicReview&&job.tasks?.filter((t:Row)=>t.kind==='browser'&&!manual&&!['applied','interviews','rejected','withdrawn','skipped'].includes(job.workflow_group)).map((t:Row)=><Task key={t.id} task={t} openMessage={openMessage} act={act} reload={load}/>)}{job.resume_variant?.changes?.length>0&&<details className="detail-section"><summary>Résumé wording used for this application</summary>{job.resume_variant.changes.map((c:Row,i:number)=><div className="resume-change" key={i}><small>Original</small><p>{c.before}</p><small>Used for this role</small><p>{c.after}</p><small>{c.reason}</small></div>)}</details>}{job.notes&&<div className="detail-section"><h3>Your notes</h3><p className="prewrap">{job.notes}</p></div>}<details className="detail-section" open={saicReview}><summary>Full job description</summary><div className="job-description" dangerouslySetInnerHTML={{__html:job.description_html||'<p>No description added.</p>'}}/></details>{!manual&&(!saicReview||Object.keys(job.answers).length>0)&&<ApplicationAnswers answers={job.answers}/>}{job.document_id&&<div className="application-document"><a className="button subtle" target="_blank" rel="noreferrer" href={'/api/documents/'+job.document_id}><FileText size={15}/>Application résumé</a></div>}</>}
    {tab==='messages'&&(job.messages.length?<div className="messages">{job.messages.map((m:Row)=><button className="message" key={m.id} onClick={()=>openMessage(m.id)}><div><strong>{m.subject}</strong><span>{m.sender}</span></div><small>{date(m.received_at)}</small></button>)}</div>:<Empty title="No messages linked yet">Gmail replies will appear here when they can be matched to this application.</Empty>)}
    </div></>}</Modal>{editing&&<JobForm initial={job} onClose={()=>setEditing(false)} onSave={async (data:Row)=>{const r=await act(()=>api('/jobs/'+id,'PUT',data),'Application updated');if(r)setEditing(false)}}/>}</Feedback.Provider>
}

function MessageView({id,onClose}:any){
  const [msg,setMsg]=useState<Row|null>(null),[error,setError]=useState('');
  useEffect(()=>{
    const controller=new AbortController();
    api('/messages/'+id,'GET',undefined,controller.signal).then(setMsg).catch(e=>{if(!controller.signal.aborted)setError(e.message)});
    return ()=>controller.abort();
  },[id]);
  return <Modal title="Message" onClose={onClose} wide><div className="modal-body">
    {error?<p role="alert" className="inline-error">{error}</p>:!msg?<p role="status">Loading message…</p>:<>
      <small>{msg.sender} · {time(msg.received_at)}</small><h2>{msg.subject}</h2><div className="email-body">{msg.body}</div>
    </>}
  </div></Modal>
}

const settingsTabs=[
  ['profile','Profile'],['preferences','Job preferences'],['resume','Résumés'],['connections','Connections'],
  ['sources','Discovery'],['networking','Networking'],['answers','Saved answers'],['usage','Usage & backup']
];

function Settings({state,tab,act,busy}:any){
  if(tab==='review')tab='preferences';
  const [current,title]=settingsTabs.find(([id])=>id===tab)||settingsTabs[0];
  return <div className="settings-layout">
    <nav className="settings-nav" aria-label="Settings sections">
      {settingsTabs.map(([id,label])=><a key={id} href={'#settings/'+id}
        aria-current={current===id?'page':undefined} className={current===id?'active':''}>
        {label}{state.readiness.some((x:Row)=>x.section===id&&!x.ok)&&<span className="setup-dot"/>}
      </a>)}
    </nav>
    <h1>{title}</h1>
    <div className="settings-panel">
      {(current==='profile'||current==='preferences')&&<ProfileForm key={current} state={state} tab={current} act={act} busy={busy}/>}
      {current==='resume'&&<ResumeSettings state={state} act={act} busy={busy}/>}
      {current==='connections'&&<div className="settings-stack">
        <ResearchAccess state={state} api={api} act={act} always/>
        <Connections state={state} act={act} busy={busy}/>
      </div>}
      {current==='networking'&&<NetworkingSettings state={state} api={api} act={act}/>}
      {current==='sources'&&<Sources state={state} act={act}/>}
      {current==='answers'&&<Answers state={state} act={act}/>}
      {current==='usage'&&<Usage state={state} act={act}/>}
    </div>
  </div>
}

function ProfileForm({state,tab,act,busy}:any){
  const [p,setP]=useState<Row>(state.profile);
  const field=(key:string,label:string,type='text',hint?:string)=><Field label={label} hint={hint}><input type={type} value={p[key]??''} onChange={e=>setP({...p,[key]:type==='number'?Number(e.target.value):e.target.value})}/></Field>;
  const text=(key:string,label:string,hint?:string)=><Field label={label} hint={hint}><textarea rows={3} value={p[key]} onChange={e=>setP({...p,[key]:e.target.value})}/></Field>;
  const toggle=(key:string,label:string,hint?:string)=><Toggle checked={p[key]} onChange={v=>setP({...p,[key]:v})} hint={hint}>{label}</Toggle>;
  const eligibility=(key:string,label:string)=><Field label={label}>
    <select value={String(p[key]??'')} onChange={e=>setP({...p,[key]:e.target.value===''?null:e.target.value==='true'})}>
      <option value="">Not specified</option><option value="true">Yes</option><option value="false">No</option>
    </select>
  </Field>;
  const profile=tab==='profile';
  return <form className="settings-stack profile-settings" onSubmit={e=>{
    e.preventDefault();
    act(()=>api('/profile','PUT',p),'Preferences saved');
  }}>
    {profile?<><section className="settings-card">
      <h2>Contact details</h2>
      <div className="form-grid">
        {field('name','Full name')}{field('email','Application email','email')}
        {field('phone','Phone','tel')}{field('city','City')}
        {field('region','State / region')}{field('country','Country')}
        {field('linkedin','LinkedIn','url')}{field('github','GitHub','url')}
        {field('portfolio','Portfolio (optional)','url')}{field('start_date','Start date or notice period')}
      </div>
    </section>
    <section className="settings-card">
      <h2>Work eligibility</h2>
      <div className="form-grid">
      {eligibility('citizen','United States citizen')}
      {eligibility('authorized_us','Authorized to work in the United States')}
      {eligibility('needs_sponsorship','Requires employment sponsorship')}
      </div>
    </section>
    <details className="settings-card" open={!p.auto_submit}>
      <summary>Application permissions</summary>
      {toggle('auto_submit','Allow submission of approved roles','You still choose which roles to approve.')}
      {toggle('auto_create_accounts','Create employer accounts when required')}
      {toggle('cover_letters','Write cover letters when requested')}
    </details></>:<>
    <section className="settings-card">
      <h2>Where you can work</h2>
      <p>Remote roles come first. Choose where you would also work in person.</p>
      {['Boston, MA','Washington, DC'].map(city=><label className="check-label" key={city}>
        <input type="checkbox" checked={(p.nonremote_locations||[]).includes(city)}
          onChange={e=>setP({...p,remote_only:true,nonremote_locations:e.target.checked?
            [...(p.nonremote_locations||[]),city]:(p.nonremote_locations||[]).filter((x:string)=>x!==city)})}/>
        Also consider hybrid and on-site roles in {city} and adjacent areas{city==='Washington, DC'?' including Arlington, VA':''}
      </label>)}
      {field('employment','Employment type')}
    </section>
    <section className="settings-card">
      <h2>Compensation</h2>
      <p>Annual base pay in US dollars. Once pay is acceptable, fit comes first.</p>
      <div className="form-grid">
        {field('salary_target_low','Target range from ($)','number')}
        {field('salary_target_high','Target range to ($)','number')}
      </div>
      {field('salary_default','Single-number application answer ($)','number','Adjusted to the employer’s published annual base range.')}
      <div className="private-pay">
        <h3><ShieldCheck size={17}/> Private screening</h3>
        <p>Compare the top of the posted range. Undisclosed pay stays eligible. Neither threshold is shared with employers.</p>
        <div className="form-grid">
          {field('salary_min','Exclude below ($)','number')}
          {field('salary_preferred_min','Acceptable from ($)','number')}
        </div>
        <small>In between, review exceptional fit, benefits, flexibility and growth.</small>
      </div>
    </section>
    <details className="settings-card" open={!p.hours_confirmed}><summary>Hours and commitments</summary>
      <div className="form-grid">
        {field('earliest_hour','Earliest regular start (Boston, 0–23)','number')}
        {field('latest_hour','Latest regular finish (Boston, 1–24)','number')}
      </div>
      {text('meeting_flexibility','Flexibility for occasional meetings')}
      {toggle('hours_confirmed','This working-hour band is correct')}
      {toggle('apply_with_missing_terms','Allow missing employment details','Explicit conflicts and eligibility checks still apply.')}
      {text('on_call','On-call and overnight incidents')}{text('travel','Company travel')}
    </details>
    <details className="settings-card"><summary>Role focus and exclusions</summary>
      {text('targets','Applied AI and workflow automation')}{text('secondary','Data engineering and infrastructure')}
      {text('review_roles','How to interpret these roles')}{text('exclusions','Roles to exclude')}
      {text('employer_exclusions','Employers to exclude','Separate company names with commas or new lines.')}
    </details></>}
    <div className="save-row"><button className="primary" disabled={busy}>Save {profile?'profile':'preferences'}</button></div>
  </form>
}


function ResumeSettings({state,act,busy}:any){
  const [loading,setLoading]=useState(false),[deleting,setDeleting]=useState<Row|null>(null);
  const files=state.documents.filter((d:Row)=>d.kind==='docx');
  async function remove(){
    if(!deleting)return;
    const result=await act(()=>api('/documents/'+deleting.id,'DELETE'),'Résumé deleted');
    if(result)setDeleting(null);
  }
  if(state.resume_pair)return <ResumePairSettings state={state} act={act} busy={busy} api={api}/>;
  return <>{state.base_resume_review_pending&&<div className="callout warning"><h3>Base résumé cleanup pending</h3><p>These are review drafts. Finish cleanup and approve the final PDF to select its DOCX pair before resuming applications.</p></div>}<h2>Your résumé</h2><p className="section-description">Upload a DOCX, create its PDF, then approve the PDF to select both as your main résumé. Update the document on your computer before uploading a new version.</p>
    <label className="upload-zone"><Upload size={24}/><strong>Upload a DOCX</strong><small>Up to 15 MB · Include your application email</small><input aria-label="Upload résumé DOCX" type="file" accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document" disabled={loading||busy} onChange={async e=>{
      const f=e.target.files?.[0];if(!f)return;
      setLoading(true);const body=new FormData();body.append('file',f);
      await act(()=>api('/documents','POST',body),'DOCX uploaded');setLoading(false);e.target.value='';
    }}/></label>
    {!files.length&&<p className="helper">Upload your DOCX to get started.</p>}
    {files.map((d:Row)=>{
      const versions=state.documents.filter((p:Row)=>p.kind==='pdf'&&p.parent_id===d.id);
      const pdf=versions.find((p:Row)=>p.approved)||versions[0];
      const main=!!(d.approved&&pdf?.approved);
      const matches=!!state.profile.email&&d.email.toLowerCase()===state.profile.email.toLowerCase()&&(!pdf||pdf.email.toLowerCase()===state.profile.email.toLowerCase());
      return <div className="document" key={d.id} data-document-id={d.id}><span className="file-icon"><FileText/></span><div><strong>{d.name}</strong><small>{d.email||'No email detected'} · {time(d.created_at)}</small>{main?<span className="badge applied">Main résumé · PDF + DOCX</span>:<small>{pdf?'PDF ready for review':'Create a PDF to preview and approve'}</small>}{!matches&&<small>Use the application email saved in Your profile before approving.</small>}</div>
        <div className="document-actions"><a href={'/api/documents/'+d.id+'?download=true'}>Download DOCX</a>{pdf?<><a target="_blank" rel="noreferrer" href={'/api/documents/'+pdf.id}>Preview PDF</a>{!main&&<button className="text-button" disabled={busy||loading||!matches} onClick={()=>act(()=>api('/documents/'+pdf.id+'/approve','POST'),'PDF and DOCX selected as main résumé')}>Approve PDF</button>}</>:<button className="text-button" disabled={busy||loading} onClick={()=>act(()=>api('/documents/'+d.id+'/create-pdf','POST'),'PDF created for review')}>Create PDF</button>}<button className="text-button muted" disabled={busy||loading} onClick={()=>setDeleting({...d,main})}>Delete</button></div>
      </div>;
    })}
    <p className="helper">Delete removes a DOCX and its generated PDFs. Files already used in applications stay in their application history.</p>
    {deleting&&<Modal title="Delete résumé?" onClose={()=>{if(!busy)setDeleting(null)}}><div className="modal-body"><p>Delete <strong>{deleting.name}</strong> and its generated PDFs?</p>{deleting.main&&<p className="helper">This is your main résumé. Approve another pair before applying to more jobs.</p>}<div className="form-actions"><button className="subtle" disabled={busy} onClick={()=>setDeleting(null)}>Cancel</button><button className="primary" disabled={busy} onClick={remove}>Delete résumé</button></div></div></Modal>}
  </>
}

function HunterConnection({connection,act,busy}:any){
  const [key,setKey]=useState('');
  const {connected,error}=connection;
  return <details className="account-row" onToggle={e=>{if(!e.currentTarget.open)setKey('')}}>
    <summary>
      <Search className="setting-glyph" aria-hidden/>
      <span className="setting-text"><strong>Hunter.io</strong><small>{error?'Needs attention':connected?'Connected · Free plan only':'Optional email search fallback'}</small></span>
      <span className="account-action">{connected?'Manage':'Connect'}<ChevronRight size={16}/></span>
    </summary>
    <form className="connection" onSubmit={async e=>{
      e.preventDefault();
      if(!key.trim()||busy)return;
      const value=key.trim();
      setKey('');
      await act(()=>api('/connections/hunter','POST',{key:value}),'Hunter connected');
    }}>
      {error&&<p className="inline-error">{error}</p>}
      <p className="helper">Career Desk tries public search and OpenEnrich first. Only if both miss does it share a contact’s name and employer with Hunter. It checks the free balance before each search and stops at 50 credits per billing period or sooner if you’ve used credits elsewhere.</p>
      <Field label={connected?'Replacement Hunter API key':'Hunter API key'}>
        <input type="password" autoComplete="off" spellCheck={false} value={key} maxLength={256} onChange={e=>setKey(e.target.value)}/>
      </Field>
      <div className="button-row">
        <button className="subtle" disabled={busy||!key.trim()}>{connected?'Update key':'Connect Hunter'}</button>
        {connected?<button type="button" className="text-button muted" disabled={busy} onClick={()=>{setKey('');act(()=>api('/connections/hunter','DELETE'),'Hunter disconnected')}}>Disconnect Hunter</button>
          :<a className="text-link" href="https://hunter.io/users/sign_up?from=api" target="_blank" rel="noreferrer">Get a key <ExternalLink size={13}/></a>}
      </div>
    </form>
  </details>
}

function Connections({state,act,busy}:any){
  const [key,setKey]=useState(''),[token,setToken]=useState(''),[pair,setPair]=useState(''),[login,setLogin]=useState<Row|null>(null),[prefs,setPrefs]=useState<Row>(state.preferences),[apiModels,setApiModels]=useState<Row[]>([]),[codexModels,setCodexModels]=useState<Row[]>([]),[load,setLoad]=useState(false);
  const c=state.connections;
  async function models(provider:string){setLoad(true);const r=await act(()=>api('/models/'+provider),'');if(r)(provider==='api'?setApiModels:setCodexModels)(r);setLoad(false)}
  useEffect(()=>{if(c.api.connected&&prefs.provider!=='codex_only')models('api');if(c.codex.connected)models('codex')},[]);
  const modelSelect=(provider:string,options:Row[])=> <Field label={provider==='api'?'API fallback model':'Codex fallback model'}><select value={prefs['model_'+provider]} onChange={e=>setPrefs({...prefs,['model_'+provider]:e.target.value})}><option value="">Select a model</option>{prefs['model_'+provider]&&!options.some(o=>(o.model||o.id)===prefs['model_'+provider])&&<option value={prefs['model_'+provider]}>{prefs['model_'+provider]}</option>}{options.map(o=><option key={o.id} value={o.model||o.id}>{o.displayName||o.id}</option>)}</select></Field>;
  return <>
    <section className="settings-card linked-accounts">
      <h2>Email and alerts</h2>
      <details className="account-row">
        <summary>
          <Mail className="setting-glyph" aria-hidden/>
          <span className="setting-text"><strong>Gmail</strong><small>{c.gmail.error||c.gmail.organization?.error||c.gmail.organization?.needs_reconnect||c.gmail.connected&&c.gmail.email!==state.profile.email?'Needs attention':c.gmail.connected?c.gmail.email:'Receipts and employer replies'}</small></span>
          <span className="account-action">{c.gmail.connected?'Manage':c.gmail.client_configured?'Sign in':'Set up'}<ChevronRight size={16}/></span>
        </summary>
        <div className="connection">{c.gmail.error&&<p className="inline-error">{c.gmail.error}</p>}{c.gmail.connected&&c.gmail.email!==state.profile.email&&<div className="callout warning">This mailbox differs from the email in your profile. Update the profile or reconnect the intended mailbox.</div>}<details open={!c.gmail.client_configured}><summary>One-time Google setup</summary><ol className="setup-steps"><li>Open <a href="https://console.cloud.google.com/auth/overview/personal" target="_blank" rel="noreferrer">Google’s Personal mode setup</a> while signed in to your job-search Gmail. Create a Personal mode project.</li><li>Enable the Gmail API in that project. Personal mode works only with the Google account that created the app.</li><li>Create an OAuth client of type <strong>Web application</strong>. Add this exact authorized redirect URI:<code>{location.origin}/api/gmail/callback</code></li><li>Download the client JSON, upload it below, then sign in with that same Gmail. Personal mode needs no publishing step or test-user renewal. A working existing connection needs no changes.</li></ol><label className="button subtle upload-button"><Upload size={16}/>Upload OAuth client JSON<input type="file" accept="application/json,.json" onChange={async e=>{const f=e.target.files?.[0];if(!f)return;await act(async()=>api('/connections/gmail/client','POST',JSON.parse(await f.text())),'Google client configured');e.target.value=''}}/></label><a className="text-link" href="https://support.google.com/cloud/answer/15544987?hl=en" target="_blank" rel="noreferrer">Google setup documentation <ExternalLink size={12}/></a></details><div className="button-row"><button className="subtle" disabled={!c.gmail.client_configured||busy} onClick={async()=>{const r=await act(()=>api('/connections/gmail/login','POST'),'');if(r)location.href=r.url}}>{c.gmail.connected?'Reconnect Gmail':'Sign in with Google'}</button>{c.gmail.connected&&<button className="text-button muted" onClick={()=>act(()=>api('/connections/gmail','DELETE'),'Gmail disconnected')}>Disconnect</button>}</div><small>Last inbox check · {time(c.gmail.last_sync)}</small><div className="mail-organization"><Toggle checked={c.gmail.organization?.enabled} onChange={v=>act(()=>api('/connections/gmail/organize','POST',{enabled:v}),'Email filing updated')} hint="Emails receive Applications, Confirmation codes, Follow-ups, Rejections or Job alerts labels and remain in your Inbox. Nothing is deleted or marked read.">Organize job email</Toggle>{c.gmail.organization?.needs_reconnect&&<p className="callout warning">Reconnect Gmail above to allow labeling messages. Existing mail will be organized automatically after reconnecting.</p>}{c.gmail.organization?.authorized&&c.gmail.organization?.enabled&&<p className="helper">{c.gmail.organization.organized} messages organized · existing mail is included.</p>}{c.gmail.organization?.error&&<p className="inline-error">{c.gmail.organization.error}</p>}</div><details className="connection-note"><summary>Upcoming Gmail connection update · February 2027</summary><p>Your current connection remains active. Google’s announced agent-access requirements take effect February 1, 2027.</p><ol><li>In the existing Google Cloud project, enable <strong>Gmail MCP API</strong> and mark the OAuth client <strong>Use this client for an AI-powered agent</strong>.</li><li>Reconnect Gmail here if Google requests renewed consent. Keep the project on the free <strong>Standard tier</strong>.</li><li>Have the agent verify reading, verification-code lookup, labels and approved sending, then activate the prepared Google Workspace adapter. Reconnecting alone does not switch it.</li></ol><p>The replacement is not yet verified. <a href="https://developers.google.com/workspace/guides/workspace-cli" target="_blank" rel="noreferrer">Google’s setup guide</a></p></details></div>
      </details>
      <details className="account-row">
        <summary>
          <Bell className="setting-glyph" aria-hidden/>
          <span className="setting-text"><strong>Telegram</strong><small>{c.telegram.error?'Needs attention':!c.telegram.connected?'Notifications only':!state.preferences.telegram_enabled?'Notifications off':state.preferences.telegram_mode==='daily'?'Daily summary':'Task alerts and daily summary'}</small></span>
          <span className="account-action">{c.telegram.connected?'Manage':'Connect'}<ChevronRight size={16}/></span>
        </summary>
        <div className="connection"><p className="helper">Create a bot with <a href="https://t.me/BotFather" target="_blank" rel="noreferrer">@BotFather</a>, then paste its token here.</p><div className="inline-form"><Field label="Bot token"><input type="password" autoComplete="off" value={token} onChange={e=>setToken(e.target.value)}/></Field><button className="subtle" disabled={!token||busy} onClick={async()=>{const r=await act(()=>api('/connections/telegram','POST',{token}),'');if(r){setPair(r.url);setToken('')}}}>Connect bot</button></div>{pair&&<p>Open <a href={pair} target="_blank" rel="noreferrer">your bot in Telegram</a> and press Start. Then send a test below.</p>}<button className="subtle notification-test" disabled={busy||!c.telegram.connected} onClick={()=>act(()=>api('/connections/telegram/test','POST'),'Test notification sent')}>Send test notification</button>{c.telegram.error&&<p className="inline-error">{c.telegram.error}</p>}{c.telegram.connected&&<><Field label="Telegram notifications"><select value={!state.preferences.telegram_enabled?'off':state.preferences.telegram_mode||'alerts'} disabled={busy} onChange={e=>act(()=>api('/preferences','PUT',{telegram_enabled:e.target.value!=='off',...(e.target.value!=='off'?{telegram_mode:e.target.value,telegram_digest:true}:{})}),'Telegram frequency saved')}><option value="daily">Daily summary only · 6 PM Boston</option><option value="alerts">Task alerts + daily summary</option><option value="off">Off</option></select></Field><p className="helper">Daily mode sends one summary, including replies and applications needing attention. Individual task alerts are silenced.</p></>}</div>
      </details>
      <HunterConnection connection={c.hunter} act={act} busy={busy}/>
    </section>
    <section className="settings-card">
      <h2>AI accounts</h2>
    {prefs.provider!=='codex_only'&&<section className="connection"><div className="connection-title"><span className="connection-icon">AI</span><div><h3>OpenAI API <span className="optional">Optional</span></h3><p>{c.api.connected?'API key connected':'Use your separate monthly API-credit benefit'}</p></div>{c.api.connected&&<CheckCircle2 className="success" size={20}/>}</div><p className="helper">Eligible Pro accounts can claim monthly API credits in ChatGPT Settings → Billing. These are separate from the credits on your Codex usage page and can be used before your subscription limit is reached.</p><div className="inline-form"><Field label="Project API key"><input type="password" autoComplete="off" placeholder={c.api.connected?'Enter a replacement key':'sk-…'} value={key} onChange={e=>setKey(e.target.value)}/></Field><button className="subtle" disabled={!key||busy} onClick={async()=>{const r=await act(()=>api('/connections/api','POST',{key}),'API connected');if(r){setKey('');setApiModels(r.models.map((id:string)=>({id})))}}}>Connect</button></div>{modelSelect('api',apiModels)}<p className="helper">Claim the benefit first, then use a key from the linked API organization. Check that its grant is active in <a href="https://platform.openai.com/settings/organization/billing/overview" target="_blank" rel="noreferrer">OpenAI billing</a>. No extra purchase is needed. Leave Auto Recharge off; Career Desk never purchases credits.</p><p className="helper">Claiming the grant disables signing into Codex with that organization’s API keys. This app uses regular API calls and a separate ChatGPT sign-in, so both connections remain supported. <a href="https://developers.openai.com/api/docs/guides/chatgpt-api-credits" target="_blank" rel="noreferrer">About this benefit</a></p>{c.api.connected&&<button className="text-button muted" onClick={()=>act(()=>api('/connections/api','DELETE'),'API disconnected')}>Disconnect API</button>}</section>}
    <section className="connection"><div className="connection-title"><span className="connection-icon">C</span><div><h3>ChatGPT / Codex</h3><p>{c.codex.connected?c.codex.account?.email||'Signed in on Pine':'Your ChatGPT plan and Codex credits'}</p></div>{c.codex.connected&&<CheckCircle2 className="success" size={20}/>}</div><p className="helper">Uses your ChatGPT plan and Codex credit balance through the account signed in on Pine. OpenAI applies included usage before these credits. This connection needs no API key. The account can have a different email from your job mailbox.</p><div className="button-row"><button className="subtle" disabled={busy} onClick={async()=>{const r=await act(()=>api('/connections/codex/login','POST'),'');if(r)setLogin(r)}}>Sign in with ChatGPT</button><button className="text-button" disabled={busy} onClick={async()=>{const r=await act(()=>api('/connections/codex/status','POST'),'Account checked');if(r?.connected){setLogin(null);await models('codex')}}}>Check existing sign-in</button></div>{login&&!c.codex.login&&<div className="callout"><p>Open <a href={login.verificationUrl} target="_blank" rel="noreferrer">the verification page</a> and enter:</p><code className="login-code">{login.userCode}</code><p>After signing in, select Check existing sign-in above.</p></div>}{modelSelect('codex',codexModels)}{c.codex.login?.error&&<p className="inline-error">Last sign-in attempt: {c.codex.login.error}. Select Sign in with ChatGPT to try again.</p>}</section>
    <ModelRoutes state={state} prefs={prefs} setPrefs={setPrefs} apiModels={apiModels} codexModels={codexModels}/>
    <div className="provider-settings"><Field label="Provider preference"><select value={prefs.provider} onChange={e=>setPrefs({...prefs,provider:e.target.value})}><option value="api_first">API first, then signed-in Codex</option><option value="api_only">API only</option><option value="codex_only">Signed-in Codex only</option></select></Field>{prefs.api_exhausted&&<div className="callout">The API last reported unavailable credits. <button className="text-button" onClick={()=>setPrefs({...prefs,api_exhausted:false})}>Try API again after saving</button></div>}<button className="primary" disabled={busy||load} onClick={()=>act(()=>api('/preferences','PUT',pick(prefs,['provider','model_api','model_codex','model_routes',...(prefs.api_exhausted===false&&state.preferences.api_exhausted?['api_exhausted']:[])])),'AI settings saved')}>Save AI settings</button></div>
    </section>
  </>
}

function Sources({state,act}:any){
  const [search,setSearch]=useState(''),[pending,setPending]=useState<Record<string,boolean>>({});
  const [adding,setAdding]=useState(false),[saving,setSaving]=useState(false);
  const [readerSearch,setReaderSearch]=useState('');
  const [expanded,setExpanded]=useState<Record<string,boolean>>({});
  function toggleGroup(key:string,open:boolean){
    setExpanded(groups=>({...groups,[key]:open}));
  }
  async function toggle(source:Row,enabled:boolean){
    setPending(p=>({...p,[source.id]:enabled}));
    try{await act(()=>api('/sources/'+source.id,'PUT',{enabled}),'Source updated')}
    finally{setPending(p=>{const next={...p};delete next[source.id];return next})}
  }
  const term=search.trim().toLowerCase();
  const sources=state.sources.filter((s:Row)=>(s.name+' '+s.kind+' '+s.locator).toLowerCase().includes(term));
  const enabled=sources.filter((s:Row)=>pending[s.id]??!!s.enabled).length;
  const countLabel=term?(sources.length===1?'match':'matches'):(sources.length===1?'source':'sources');
  return <div className="settings-stack">
    <section className="settings-card">
      <div className="panel-heading source-toolbar">
        <div><h2>Job boards</h2><h3 aria-live="polite">{sources.length} {countLabel} · {enabled} enabled · {sources.length-enabled} disabled</h3></div>
        <button className="subtle" onClick={()=>setAdding(true)}><Plus size={16}/>Add source</button>
      </div>
      {adding&&<Modal title="Add a discovery source" onClose={()=>setAdding(false)}>
        <form className="modal-body form-stack" onSubmit={async e=>{
          e.preventDefault();
          const data=Object.fromEntries(new FormData(e.currentTarget));
          setSaving(true);
          try{
            if(await act(()=>api('/sources','POST',data),'Source added')){setAdding(false);setSearch('')}
          }finally{setSaving(false)}
        }}>
          <Field label="Company or source"><input required name="name" placeholder="Company name" autoFocus/></Field>
          <Field label="Source type"><select name="kind" defaultValue="auto">
            <option value="auto">Detect from board URL</option>
            <option value="greenhouse">Greenhouse identifier</option>
            <option value="lever">Lever identifier</option>
            <option value="ashby">Ashby identifier</option>
            <option value="rss">RSS feed URL</option>
            <option value="careers">Company careers URL</option>
          </select></Field>
          <Field label="Board URL or identifier" hint="Use the careers page with all openings, or the board identifier for the selected provider.">
            <input required name="locator" placeholder="https://example.com/careers" spellCheck={false}/>
          </Field>
          <div className="form-actions">
            <button className="subtle" type="button" disabled={saving} onClick={()=>setAdding(false)}>Cancel</button>
            <button className="primary" disabled={saving}>{saving?'Adding…':'Add source'}</button>
          </div>
        </form>
      </Modal>}
      <label className="panel-search"><Search size={17} aria-hidden/><input aria-label="Search sources" type="search" value={search} onChange={e=>setSearch(e.target.value)} placeholder="Search sources"/></label>
      <div className="source-list">{sources.map((s:Row)=>{
        const on=pending[s.id]??!!s.enabled;
        return <div key={s.id}><label>
          <Building2 className="setting-glyph" aria-hidden/>
          <span className="setting-text"><strong>{s.name}</strong><small>{pretty(s.kind)} · {s.last_checked?s.count+' postings · '+date(s.last_checked):'Not checked yet'}</small>
            {s.last_error&&<small className="inline-error">{s.last_error}</small>}
          </span>
          <span className="source-toggle"><input type="checkbox" aria-label={'Enable '+s.name} checked={on} disabled={s.id in pending} onChange={e=>toggle(s,e.target.checked)}/>
            <span className={'badge '+(on?'applied':'closed')}>{on?'Enabled':'Disabled'}</span>
          </span>
        </label></div>
      })}</div>
      {!sources.length&&<p className="helper">{term?'No sources match your search.':'Add a source to get started.'}</p>}
      <p className="helper">Counts include all postings before filtering. <a href="#today">Start a search on Today</a>.</p>
    </section>
    <section className="settings-card">
      <h2>Early leads</h2>
      <p className="helper">Discovery looks for official job boards for new companies. Verified boards join the sources above.</p>
      <Toggle checked={state.preferences.hn_enabled} onChange={v=>act(()=>api('/preferences','PUT',{hn_enabled:v}),'Hiring feed updated')} hint="Hacker News · Who is hiring?">Hiring discussions</Toggle>
      {state.discovery_health?.hn_error&&<p className="inline-error">{state.discovery_health.hn_error}</p>}
      <Toggle checked={state.preferences.sec_enabled} onChange={v=>act(()=>api('/preferences','PUT',{sec_enabled:v}),'Funding signals updated')} hint="SEC Form D filings identify technology companies to research.">Funding notices</Toggle>
      {state.discovery_health?.sec_error&&<p className="inline-error">{state.discovery_health.sec_error}</p>}
      {state.discovery_leads?.length>0&&<details className="panel-fold" onToggle={e=>toggleGroup('discovery_leads',e.currentTarget.open)}>
        <summary>Early company leads · {state.discovery_leads.length}</summary>
        <p className="helper">Verified job links enter scoring. Company leads alone never trigger outreach.</p>
        {expanded.discovery_leads&&state.discovery_leads.map((lead:Row)=>{
          let info=lead.details;
          if(typeof info==='string'){
            try{info=JSON.parse(info)}catch{info=null}
          }
          return <div className="answer-item" key={lead.id}><a href={lead.url} target="_blank" rel="noreferrer">{lead.name}</a><small>{lead.source}</small><p>{info?.note||info?.text?.slice(0,500)}</p></div>
        })}
      </details>}
      {state.company_watchlist?.length>0&&<details className="panel-fold" onToggle={e=>toggleGroup('company_watchlist',e.currentTarget.open)}>
        <summary>AI company watchlist · {state.company_watchlist.length}</summary>
        <p className="helper">Checked weekly for working feeds with relevant technical openings.</p>
        {expanded.company_watchlist&&state.company_watchlist.map((company:Row)=><div className="answer-item" key={company.name}><a href={company.url} target="_blank" rel="noreferrer">{company.name}</a><small>{company.state}</small></div>)}
      </details>}
      {state.reader_checks?.length>0&&<details className="panel-fold" onToggle={e=>toggleGroup('reader_checks',e.currentTarget.open)}>
        <summary>Job board reader tests · {state.reader_checks.length}</summary>
        <p className="helper">These are saved results. Career Desk tests whether it can extract openings and application links before adding a board. Only temporary failures retry, up to three attempts total.</p>
        <input type="search" aria-label="Search reader tests" value={readerSearch} onChange={e=>setReaderSearch(e.target.value)} placeholder="Search companies or results"/>
        {expanded.reader_checks&&state.reader_checks.filter((r:Row)=>(r.company+' '+r.state+' '+(r.reason||'')+(['exhausted','unavailable'].includes(r.state)?' stopped':'')).toLowerCase().includes(readerSearch.trim().toLowerCase())).map((r:Row)=><div className="answer-item" key={r.board}><a href={r.board} target="_blank" rel="noreferrer">{r.company}</a><small>{['exhausted','unavailable'].includes(r.state)?'Stopped':pretty(r.state)} · {r.attempts||0} {r.attempts===1?'attempt':'attempts'}</small>{r.reason&&<p>{r.reason}</p>}</div>)}
      </details>}
    </section>
  </div>
}

function Answers({state,act}:any){
  const [search,setSearch]=useState(''),[category,setCategory]=useState('all');
  const [editing,setEditing]=useState<Row|null>(null),[saving,setSaving]=useState(false);
  const [matches,setMatches]=useState<string[]>([]);
  const term=search.trim().toLowerCase();
  useEffect(()=>{
    setMatches([]);
    if(!term)return;
    const controller=new AbortController();
    const timer=setTimeout(()=>api('/answers/search','POST',{query:term},controller.signal).then(ids=>{if(!controller.signal.aborted)setMatches(ids)}).catch(()=>{}),100);
    return ()=>{clearTimeout(timer);controller.abort()};
  },[term]);
  const ranks=new Map(matches.map((id,i)=>[id,i+1]));
  const filtered=state.answers.flatMap((a:Row)=>{
    if(category!=='all'&&a.category!==category)return [];
    const rank=(a.question+' '+a.answer).toLowerCase().includes(term)?0:ranks.get(a.id);
    return rank===undefined?[]:[{a,rank}];
  }).sort((a:Row,b:Row)=>a.rank-b.rank);
  return <div className="settings-stack"><section className="settings-card">
    <div className="panel-heading"><h2>Reusable answers</h2><button className="primary" onClick={()=>setEditing({})}><Plus size={16}/>New answer</button></div>
    <div className="saved-filters">
      <label className="panel-search"><Search size={17} aria-hidden/><input aria-label="Search saved answers" type="search" value={search} onChange={e=>setSearch(e.target.value)} placeholder="Search questions or answers"/></label>
      <select aria-label="Answer type" value={category} onChange={e=>setCategory(e.target.value)}>
        <option value="all">All answers</option><option value="experience">Facts &amp; experience</option><option value="preference">Preferences</option><option value="permission">Agent permissions</option>
      </select>
    </div>
    {!filtered.length&&<p className="empty">{state.answers.length?'No answers match these filters.':'No saved answers yet.'}</p>}
    {filtered.map(({a}:Row)=><div className="answer-item saved-preview" key={a.id}>
      <MessagesSquare className="setting-glyph" aria-hidden/>
      <div className="setting-text"><strong>{a.question}</strong><p>{a.answer}</p>{a.review_note&&<small className="helper">{a.review_note}</small>}</div>
      <button className="subtle small" onClick={()=>setEditing(a)}><PenLine size={15}/>Edit</button>
    </div>)}
    {editing&&<Modal title={editing.id?'Edit answer':'New answer'} onClose={()=>setEditing(null)}>
      <form className="modal-body form-stack" onSubmit={async e=>{
        e.preventDefault();
        const data=Object.fromEntries(new FormData(e.currentTarget));
        setSaving(true);
        try{if(await act(()=>api('/answers','POST',data),'Answer saved'))setEditing(null)}
        finally{setSaving(false)}
      }}>
        <Field label="Question" hint={editing.id?'Changing the question creates a separate answer.':undefined}><textarea rows={3} name="question" required maxLength={1000} defaultValue={editing.question}/></Field>
        <Field label="Your answer" hint="Saving cleans up the wording. Earlier applications keep their original answers."><textarea rows={7} name="answer" required maxLength={10000} defaultValue={editing.answer}/></Field>
        {editing.review_note&&<p className="helper">{editing.review_note}</p>}
        <div className="form-actions">
          {editing.id&&<button type="button" className="text-button remove-answer" disabled={saving} onClick={async()=>{
            if(confirm('Remove this saved answer? Past applications keep their original wording.')&&await act(()=>api('/answers/'+editing.id,'DELETE'),'Answer removed'))setEditing(null)
          }}>Remove</button>}
          <button type="button" className="subtle" disabled={saving} onClick={()=>setEditing(null)}>Cancel</button>
          <button className="primary" disabled={saving}>{saving?'Saving…':'Save answer'}</button>
        </div>
      </form>
    </Modal>}
  </section></div>
}

function Usage({state,act}:any){
  const [prefs,setPrefs]=useState<Row>(state.preferences),[backupConfirm,setBackupConfirm]=useState(false);
  async function backup(){await act(async()=>{const r=await fetch('/api/backup',{method:'POST',headers:{'X-Career-CSRF':csrf}});if(!r.ok)throw new Error('Backup could not be created');const url=URL.createObjectURL(await r.blob());const a=document.createElement('a');a.href=url;a.download='career-private-backup.zip';a.click();setTimeout(()=>URL.revokeObjectURL(url),10000);return {ok:true}},'Backup downloaded')}
  return <div className="settings-stack">
    <OutcomeSummary/>
    <section className="settings-card">
      <h2>Model activity</h2>
      <UsageCharts api={api}/>
      {state.preferences.provider!=='codex_only'&&<section className="detail-section"><h3>Optional spending cap</h3><p>Limit cumulative estimated API spending in this app, or use $0 for no cap. This does not reset monthly or read your credit balance. With API first selected, reaching the cap switches work to Codex.</p><Field label="Optional cumulative API spending cap ($)"><input type="number" min={0} step="0.01" value={prefs.api_session_budget} onChange={e=>setPrefs({...prefs,api_session_budget:Number(e.target.value)})}/></Field><button className="subtle" onClick={()=>act(()=>api('/preferences','PUT',{api_session_budget:prefs.api_session_budget}),'Usage settings saved')}>Save cap</button></section>}
    </section>
    <section className="settings-card">
      <h2>Export history</h2>
      <p className="helper">Download the full records or a spreadsheet of jobs.</p>
      <div className="button-row"><a className="button subtle" href="/api/export" download><Download size={16}/>Export records</a><a className="button subtle" href="/api/export?format=csv" download>Jobs CSV</a></div>
      <details className="panel-fold"><summary>Full private backup</summary>
        <label className="check-label backup-confirm"><input type="checkbox" checked={backupConfirm} onChange={e=>setBackupConfirm(e.target.checked)}/>Full backups include documents, account tokens, and the key needed to restore them. I’ll store this file privately.</label><button className="subtle" disabled={!backupConfirm} onClick={backup}>Download full backup</button>
      </details>
    </section>
  </div>
}

createRoot(document.getElementById('root')!).render(<React.StrictMode><App/></React.StrictMode>);
