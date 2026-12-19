import {DailySession} from './DailySession';
import {ApplicationAnswers,ManualOutcome} from './ManualApplication';
import { ResumePairSettings } from './ResumePairSettings';
import {People,ResearchAccess,JobNetworking,NetworkingSettings} from './People';
import {ModelRoutes} from './ModelRoutes';
import React, {useEffect, useRef, useState, type ReactNode} from 'react';
import {createRoot} from 'react-dom/client';
import {Activity, ArrowUpRight, Bell, BriefcaseBusiness, Check, CheckCircle2, ChevronRight, Circle, Clock3, Download, ExternalLink, FileText, Inbox, LoaderCircle, LogOut, Menu, Image as ImageIcon, Plus, Search, Settings as SettingsIcon, ShieldCheck, SlidersHorizontal, Upload, X} from 'lucide-react';
import './style.css';
import './theme.css';
import './review.css';
import './people.css';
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
const money=(n:number)=>new Intl.NumberFormat('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0}).format(n);
const pay=(j:Row)=>j.salary_min||j.salary_max?`${j.currency==='USD'?money(j.salary_min||j.salary_max):`${j.currency} ${j.salary_min||j.salary_max}`}${j.salary_min&&j.salary_max&&j.salary_min!==j.salary_max?` – ${j.currency==='USD'?money(j.salary_max):j.salary_max}`:''} / ${j.salary_period}`:'Salary not published';
const manualStatuses:Row={saved:'Unscored',applied:'Submitted',interview:'Interview',assessment:'Assessment',offer:'Offer',rejected:'Rejected',withdrawn:'Withdrawn',skipped:'Skipped'};
function Badge({status}:{status:string}){return <span className={'badge '+status}>{pretty(status)}</span>}
function Empty({icon:Icon=Inbox,title,children}:{icon?:any,title:string,children?:ReactNode}){return <div className="empty"><Icon size={32}/><h3>{title}</h3><p>{children}</p></div>}
function Field({label,hint,children}:{label:string,hint?:string,children:ReactNode}){const id=React.useId();return <div className="field"><label htmlFor={id}>{label}</label>{React.isValidElement(children)?React.cloneElement(children as React.ReactElement<any>,{id,'aria-describedby':hint?id+'-hint':undefined}):children}{hint&&<small id={id+'-hint'}>{hint}</small>}</div>}
function Toggle({checked,onChange,children,hint}:{checked:boolean,onChange:(v:boolean)=>void,children:ReactNode,hint?:string}){return <label className="toggle-row"><span><strong>{children}</strong>{hint&&<small>{hint}</small>}</span><input type="checkbox" role="switch" checked={!!checked} onChange={e=>onChange(e.target.checked)}/></label>}
function Modal({title,children,onClose,wide=false}:{title:string,children:ReactNode,onClose:()=>void,wide?:boolean}){
  const ref=useRef<HTMLDialogElement>(null);const feedback=React.useContext(Feedback);
  useEffect(()=>{const el=ref.current!;el.showModal();const cancel=(e:Event)=>{e.preventDefault();onClose()};el.addEventListener('cancel',cancel);return()=>{el.removeEventListener('cancel',cancel);el.close()}},[]);
  return <dialog ref={ref} className={'modal '+(wide?'wide':'')} onClick={e=>{if(e.target===ref.current)onClose()}} aria-label={title}><div className="modal-head"><h2>{title}</h2><button className="icon" onClick={onClose} aria-label="Close"><X/></button></div>{feedback.error&&<div className="banner error" role="alert">{feedback.error}<button className="icon" aria-label="Dismiss error" onClick={feedback.clear}><X size={16}/></button></div>}{children}</dialog>
}

function App(){
  const [auth,setAuth]=useState<Row|null>(null),[state,setState]=useState<Row|null>(null),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const [route,setRoute]=useState(location.hash.slice(1)||'today'),[job,setJob]=useState<string|null>(null),[message,setMessage]=useState<string|null>(null),[busy,setBusy]=useState(false),[mobile,setMobile]=useState(false);
  const scope=route.split('/')[0]==='messages'?'applications':route.startsWith('settings/')?route:route.split('/')[0];
  const stateRequest=useRef<AbortController|null>(null);
  const currentScope=useRef(scope);
  currentScope.current=scope;
  async function load(){
    stateRequest.current?.abort();
    const controller=new AbortController();
    stateRequest.current=controller;
    const timer=setTimeout(()=>controller.abort(),10000);
    try{
      // A mutation can finish after the user has already changed sections.
      const next=await api('/state?'+new URLSearchParams({scope:currentScope.current}),'GET',undefined,controller.signal);
      if(!controller.signal.aborted)setState(next);
    }catch(e){
      if(stateRequest.current===controller)setError(controller.signal.aborted?'Dashboard refresh timed out.':(e as Error).message);
    }finally{
      clearTimeout(timer);
      if(stateRequest.current===controller)stateRequest.current=null;
    }
  }
  useEffect(()=>{api('/auth/status').then(a=>{setAuth(a);csrf=a.csrf||''}).catch(e=>setError(e.message));const change=()=>{setRoute(location.hash.slice(1)||'today');setMobile(false)};window.addEventListener('hashchange',change);return()=>window.removeEventListener('hashchange',change)},[]);
  useEffect(()=>{if(!auth?.authenticated)return;load();const refresh=()=>{if(!document.hidden&&!stateRequest.current)void load()};const id=setInterval(refresh,scope==='today'&&state?.batch&&!state.preferences.paused?3000:12000);document.addEventListener('visibilitychange',refresh);return()=>{clearInterval(id);document.removeEventListener('visibilitychange',refresh);stateRequest.current?.abort();stateRequest.current=null}},[auth?.authenticated,scope,state?.preferences.paused]);
  useEffect(()=>{if(!notice)return;const id=setTimeout(()=>setNotice(''),5000);return()=>clearTimeout(id)},[notice]);
  async function act(fn:()=>Promise<any>,success='Saved'){setBusy(true);setError('');try{const result=await fn();await load();if(success)setNotice(result?.message?result.message+(result.resume_at?' Resumes '+time(result.resume_at)+'.':''):success);return result}catch(e){setError((e as Error).message);return null}finally{setBusy(false)}}
  if(!auth)return <div className="loading"><LoaderCircle className="spin"/> Loading Career Desk{error&&<p>{error}</p>}</div>;
  if(!auth.authenticated)return <Login registered={auth.registered} onLogin={a=>{csrf=a.csrf;setAuth(a)}}/>;
  if(!state)return <div className="loading">{error?<><span role="alert">{error}</span><button className="subtle" onClick={()=>{setError('');void load()}}>Retry</button></>:<><LoaderCircle className="spin"/> Opening your desk</>}</div>;
  const section=['today','applications','people','settings'].includes(scope.split('/')[0])?scope.split('/')[0]:'today',missing=state.readiness.filter((x:Row)=>!x.ok);
  return <Feedback.Provider value={{error,notice,clear:()=>setError('')}}><div className="shell">
    {mobile&&<button className="nav-scrim" aria-label="Close navigation" onClick={()=>setMobile(false)}/>}<aside className={mobile?'sidebar open':'sidebar'}><a href="#today" className="brand"><span className="brand-mark">c<span>·</span></span><div>Career Desk<small>Your search, in motion.</small></div></a>
      <nav aria-label="Main navigation"><a href="#today" className={section==='today'?'selected':''}><Inbox size={19}/>Today</a><a href="#applications" className={section==='applications'?'selected':''}><BriefcaseBusiness size={19}/>Applications</a><a href="#people" className={section==='people'?'selected':''}><Search size={19}/>People</a></nav>
      <div className="workspace-tools">
        <a href="#settings/profile" aria-current={section==='settings'?'page':undefined}><SettingsIcon size={18}/>Settings</a>
        <button title="Sign out" aria-label="Sign out" onClick={async()=>{
          await api('/auth/logout','POST');
          setMobile(false);setMessage(null);setJob(null);setAuth({registered:true,authenticated:false});setState(null)
        }}><LogOut size={17}/></button>
      </div>
    </aside>
    <main><header className="topbar"><button className="icon mobile-toggle" aria-label="Toggle navigation" onClick={()=>setMobile(!mobile)}><Menu/></button><div className="breadcrumb">Your workspace <ChevronRight size={14}/><strong>{section==='settings'?'Settings':section==='applications'?'Applications':section==='people'?'People':'Today'}</strong></div><div className="top-actions">{state.worker.active&&<span className="working"><LoaderCircle className="spin" size={14}/>{pretty(state.worker.active.kind)}</span>}</div></header>
      {error&&<div role="alert" className="banner error">{error}<button className="icon" aria-label="Dismiss error" onClick={()=>setError('')}><X size={16}/></button></div>}
      {notice&&<div role="status" className="toast"><CheckCircle2 size={18}/>{notice}</div>}
      <div className="content">{section==='people'&&<ResearchAccess state={state} api={api} act={act}/>}
      {section==='today'&&<><h1 className="sr-only">Today</h1>
        {missing.length>0&&<p className="helper">{missing.length} setup checks remain. <a href={'#settings/'+missing[0].section}>Review settings</a></p>}
        <Today state={state} openJob={setJob} act={act} busy={busy}/></>}
      {section==='applications'&&<Jobs route={route} openJob={setJob} batch={state.batch} paused={state.preferences.paused} act={act} busy={busy} refreshKey={(state.activity[0]?.id||'')+JSON.stringify(state.groups)+JSON.stringify(state.worker.active)+state.capacity.evaluations} counts={state.groups}/>}
      {section==='people'&&<People key={route.startsWith('people/job/')?route.split('/').slice(0,3).join('/'):route.startsWith('people/history')?'history':'jobs'} route={route} state={state} api={api} act={act} openJob={setJob} ModalComponent={Modal}/>}
      {section==='settings'&&<Settings state={state} tab={route.split('/')[1]||'profile'} act={act} busy={busy}/>}
      </div>
    </main>

    {job&&<JobDetail key={job} id={job} onClose={()=>setJob(null)} act={act} openMessage={setMessage}/>}
    {message&&<MessageView id={message} onClose={()=>setMessage(null)}/>}
  </div></Feedback.Provider>
}

function Login({registered,onLogin}:{registered:boolean,onLogin:(a:Row)=>void}){
  const [password,setPassword]=useState(''),[confirm,setConfirm]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  return <div className="login"><div className="login-art"><a className="brand" href="#"><span className="brand-mark">c<span>·</span></span>Career Desk</a><div><div className="eyebrow">A calmer job search</div><h1>More room for<br/>what comes next.</h1><p>A personal desk for opportunities, applications, and the conversations that matter.</p><div className="orbit"><div><BriefcaseBusiness size={30}/></div><span className="orbit-item one"><Check size={20}/></span><span className="orbit-item two"><Bell size={20}/></span><span className="orbit-item three"><FileText size={20}/></span></div></div><small>Private workspace · Running on Pine</small></div><div className="login-form"><div className="eyebrow">Welcome{registered?' back':''}</div><h2>{registered?'Open your desk':'Let’s set up your desk'}</h2><p>{registered?'Sign in to your personal workspace.':'Create a dashboard password. You’ll connect Gmail and your AI account in the next steps.'}</p><form onSubmit={async e=>{e.preventDefault();setError('');if(!registered&&password!==confirm){setError('The passwords don’t match');return}setBusy(true);try{onLogin(await api('/auth/'+(registered?'login':'register'),'POST',{password}))}catch(e){setError((e as Error).message)}finally{setBusy(false)}}}><Field label="Dashboard password" hint={registered?undefined:'Use at least 12 characters.'}><input type="password" autoComplete={registered?'current-password':'new-password'} value={password} minLength={12} required onChange={e=>setPassword(e.target.value)}/></Field>{!registered&&<Field label="Confirm password"><input type="password" autoComplete="new-password" value={confirm} minLength={12} required onChange={e=>setConfirm(e.target.value)}/></Field>}{error&&<p className="inline-error" role="alert">{error}</p>}<button className="primary full" disabled={busy}>{busy?<LoaderCircle className="spin" size={18}/>:null}{registered?'Sign in':'Create workspace'}</button></form><p className="login-note"><ShieldCheck size={16}/>This password protects this dashboard on Pine.</p></div></div>
}

const groupLabels:Row={networking_saic:'Networking SAIC',networking_hold:'Networking hold',finding_contacts:'Contact research',unscored:'Unscored',scoring:'Scoring',ready:'Ready',review:'Review',applying:'Applying',needs_input:'Needs answer',agent_issue:'Agent issue',unconfirmed:'Unconfirmed',applied:'Applied',skipped:'Skipped',rejected:'Rejected',withdrawn:'Withdrawn'};
const groupStages=[{label:'Pipeline',groups:['unscored','scoring','review','finding_contacts','networking_hold','networking_saic','ready','applying']},{label:'Blocked',groups:['needs_input','agent_issue','unconfirmed']},{label:'Outcomes',groups:['applied','rejected','skipped','withdrawn']}];
const groupOrder=groupStages.flatMap(stage=>stage.groups);
const orderedGroups=(rows:Row[])=>{const groups=(rows||[]).filter(g=>!g.archived&&g.count>0);return groups.sort((a,b)=>groupOrder.indexOf(a.name)-groupOrder.indexOf(b.name))};
const jobHint=(j:Row)=>['networking_hold','networking_saic'].includes(j.workflow_group)?'Waiting for you to release the referral hold':j.workflow_group==='finding_contacts'?'Contact research must finish before applying':j.evaluation?.message||(j.submission_state==='pending'&&j.workflow_group==='unconfirmed'?'Checking for a confirmation email':j.blocker||({saved:'Queue scoring to check this role',discovered:'Waiting for a fit check',review:'Waiting for your decision',matched:'Queued for the agent',queued:'Queued for the agent',applying:'Agent is completing the application',needs_you:'Waiting for your input',uncertain:'Agent investigation; no answer needed',applied:'Application received',interview:'Interview stage',assessment:'Assessment requested',offer:'Offer received',rejected:'Employer declined',withdrawn:'Withdrawn',skipped:'Not pursuing'} as Row)[j.status]);
function GroupBadge({group,previousScore,status,evaluation}:any){return <span className={'badge '+group}>{group==='scoring'&&evaluation?.state==='queued'?(typeof previousScore==='number'?'Re-score queued':'Scoring queued'):group==='scoring'&&typeof previousScore==='number'?'Re-scoring':group==='applied'&&['interview','assessment','offer'].includes(status)?pretty(status):groupLabels[group]||pretty(group)}</span>}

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
      <span className={online&&lanes.length?'run-live':''}><Activity size={15} aria-hidden/>{!online?'Unavailable':lanes.length?lanes.length+' active':'Idle'}</span>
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
    })}</ul>:<p className="helper">{online?'Nothing running right now.':'Live activity unavailable.'}</p>}
  </section>
}

function Today({state,act,busy,openJob}:any){
  const online=Boolean(state.worker.heartbeat && Date.now()/1000-state.worker.heartbeat<90);
  const c=state.capacity;
  return <div className="overview">
    <div className="section-title"><div><h2>Your search at a glance</h2><p className="helper">{online?'Worker is online.':'Worker heartbeat is unavailable.'}</p></div></div>
    {state.batch?.items&&<DailySession key={state.batch.id??'start'} batch={state.batch} paused={state.preferences.paused} busy={busy} openJob={openJob}
      run={(name,ids)=>act(()=>api('/batches/'+name,'POST',{id:state.batch.id,jobs:ids}), '')}/>}
    <RunningNow worker={state.worker} online={online}/>
    <section className="panel overview-panel"><div className="section-title"><h3>Today’s usage</h3><a href="#settings/usage">Full usage →</a></div>{c&&<dl className="overview-usage">{[['Grading',c.evaluations,c.evaluation_limit],['Application attempts',c.submissions,c.submission_limit],['Confirmed applications',c.confirmed,0]].map(([label,count,limit]:any)=><div key={label}><dt>{label}</dt><dd>{count||0}{limit===0?<span aria-label="out of unlimited"> / ∞</span>:limit>0?` / ${limit}`:''}</dd></div>)}</dl>}<p className="helper">Attempts may still be awaiting confirmation. Daily totals reset at midnight Eastern.</p></section>
  </div>
}

function Clarification({task:t,act}:any){
  const [message,setMessage]=useState(''),[messages,setMessages]=useState<Row[]>(t.details?.clarifications||[]),[waiting,setWaiting]=useState(false);
  useEffect(()=>{setMessages(t.details?.clarifications||[])},[JSON.stringify(t.details?.clarifications)]);
  return <div className="clarification"><div className="job-conversation" aria-live="polite">{messages.map((m,i)=><p className={m.role==='user'?'from-you':''} key={i}><small>{m.role==='user'?'You':'Career Desk'}</small>{m.text}</p>)}</div><form className="answer-form" onSubmit={async e=>{e.preventDefault();setWaiting(true);const r=await act(()=>api('/tasks/'+t.id+'/clarify','POST',{question:t.details.question,message}),'');if(r){setMessages(r.messages);setMessage('')}setWaiting(false)}}><Field label="Ask about this question"><textarea rows={2} value={message} onChange={e=>setMessage(e.target.value)} maxLength={3000} placeholder="What are they asking, and how does it relate to my experience?" required/></Field><small>This conversation stays here. It does not submit an answer or update your résumé.</small><button className="subtle small" disabled={waiting||!message.trim()}>{waiting?'Explaining…':'Ask the agent'}</button></form></div>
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

function Task({task:t,openJob,openMessage,act}:any){
  const question=t.kind==='browser'?t.details?.question:'';
  const options:string[]=t.details?.options||[],multiple=!!t.details?.multiple;
  const [answer,setAnswer]=useState(''),[selected,setSelected]=useState<string[]>([]),[saving,setSaving]=useState(false),[asking,setAsking]=useState(false);
  const [share,setShare]=useState(false);
  useEffect(()=>setShare(false),[t.id,question,JSON.stringify(t.related)]);
  const submitted=t.details?.answer_submission,preparing=submitted?.state==='queued';
  const refreshAnswer=useRef(act);
  refreshAnswer.current=act;
  useEffect(()=>{
    if(!preparing)return;
    const controller=new AbortController();
    const watch=async()=>{
      try{
        while(!controller.signal.aborted){
          const result=await api('/tasks/'+t.id+'/answer-status','GET',undefined,controller.signal);
          if(result.finished){
            if(!controller.signal.aborted)await refreshAnswer.current(async()=>({ok:true}),'');
            return;
          }
        }
      }catch{ /* The regular job refresh covers connection interruptions. */ }
    };
    void watch();
    return ()=>controller.abort();
  },[t.id,preparing,submitted?.token]);
  const inputId=React.useId();
  useEffect(()=>{setAnswer(t.details?.answer_submission?.value||'');setSelected([]);setAsking(false)},[t.id,question,JSON.stringify(options),t.details?.answer_submission?.state]);
  const blocked=['browser','resume_review','submission_uncertain'].includes(t.kind);
  return <article className={'task'+(blocked?' needs-input':'')}><div className={'task-symbol priority-'+t.priority}>{blocked?<Bell size={19}/>:<Circle size={18}/>}</div><div className="task-body">
    {t.company&&<small className="overline">{t.company} · {t.role}</small>}{blocked&&<small className="attention-label">{t.kind==='submission_uncertain'?'Submission not confirmed':t.kind==='browser'&&!question?'Agent needs attention':'Application waiting for you'}</small>}
    <h3>{question||t.title}</h3>{t.body!==question&&<p>{t.body}</p>}{t.details?.message_id&&<small className="email-source">From Gmail · {t.details.subject||'Imported email'}</small>}
    {t.kind==='review'&&t.details?.concerns?.length>0&&<div className="review-flags"><strong>Flagged for review</strong><ul>{t.details.concerns.map((c:string,i:number)=><li key={i}>{c}</li>)}</ul></div>}{question&&!preparing&&<div className="question-mode" role="group" aria-label="Respond to application question"><button aria-pressed={!asking} className={!asking?'active':''} onClick={()=>setAsking(false)}>Answer</button><button aria-pressed={asking} className={asking?'active':''} onClick={()=>setAsking(true)}>Ask a question</button></div>}
    {preparing&&<div className="answer-preparing" role="status"><span>Saved. Wording is being prepared in the background. You can close this panel.</span></div>}
    {submitted?.state==='failed'&&<p className="inline-error">Preparation failed. Your original answer is kept below; you can try again.</p>}
    {question&&asking&&!preparing&&<Clarification key={t.id+question} task={t} act={act}/>}
    {question&&!asking&&!preparing&&<form className="answer-form" onSubmit={async e=>{e.preventDefault();setSaving(true);const r=await act(()=>api('/tasks/'+t.id+'/answer','POST',{question,answer:multiple?selected:answer,related:share?t.related.map((r:Row)=>r.id):[]}),'Answer saved');if(r){setAnswer('');setSelected([])}setSaving(false)}}>{options.length?(multiple?<fieldset className="answer-choices"><legend>Your answer · select all that apply</legend>{options.map(option=><label key={option}><input type="checkbox" checked={selected.includes(option)} onChange={e=>setSelected(values=>e.target.checked?[...values,option]:values.filter(v=>v!==option))}/><span>{option}</span></label>)}</fieldset>:<><label htmlFor={inputId}>Your answer</label><select id={inputId} value={answer} onChange={e=>setAnswer(e.target.value)} required><option value="">Choose an option</option>{options.map(option=><option value={option} key={option}>{option}</option>)}</select></>):<><label htmlFor={inputId}>Your answer</label><textarea id={inputId} value={answer} onChange={e=>setAnswer(e.target.value)} rows={2} maxLength={10000} placeholder="Write naturally—the agent will format it for the form." required/></>}<small>{options.length?'Your selection is saved exactly as chosen.':'Saved immediately. The agent then cleans up the wording without adding facts.'}</small>{!!t.related?.length&&<div><label className="check-label"><input type="checkbox" checked={share} onChange={e=>setShare(e.target.checked)}/>Use this answer for {t.related.length} other {t.related[0].company} application{t.related.length===1?'':'s'} with the same question</label><details><summary>Review affected roles</summary><ul>{t.related.map((r:Row)=><li key={r.id}>{r.title} · {r.location}</li>)}</ul></details></div>}<button className="primary small" disabled={(multiple?!selected.length:!answer.trim())||saving}>{saving?'Saving…':'Answer and continue'}</button></form>}
    {t.due&&<small className={t.due<Date.now()/1000?'overdue':''}><Clock3 size={13}/> {time(t.due)}</small>}
    <div className="task-actions">{t.kind==='portal'&&<a className="button subtle" href="#applications/portals">Open employer portals</a>}{t.job_id&&openJob&&<button className="text-button" onClick={()=>openJob(t.job_id)}>{t.kind==='review'?'Review job':t.kind==='resume_review'?'Review résumé':'Application details'}</button>}<TaskEmails task={t} openMessage={openMessage}/>
    {t.kind==='browser'&&!question&&!t.manualOnly&&<button className="text-button" onClick={()=>act(()=>api('/jobs/'+t.job_id+'/resume','POST'),'Application queued')}>Retry with agent</button>}
    {!blocked&&<button className="text-button muted" title="Dismiss only this reminder" onClick={()=>act(()=>api('/tasks/'+t.id,'POST',{action:'done'}),'Reminder dismissed')}>Dismiss reminder</button>}</div>
  </div></article>
}

function Jobs({route,openJob,refreshKey,counts,batch,paused,act,busy}:any){
  const [rows,setJobs]=useState<Row[]>([]),[q,setQ]=useState(''),[status,setStatus]=useState(groupOrder.includes(location.hash.split('/')[1])?location.hash.split('/')[1]:''),[sort,setSort]=useState('newest'),[error,setError]=useState(''),[fetching,setLoading]=useState(true);
  useEffect(()=>{const group=route.split('/')[1];setStatus(groupOrder.includes(group)?group:'')},[route]);
  const statusCounts=orderedGroups(counts);
  const [search,setSearch]=useState(''),[page,setPage]=useState(0),[rowCount,setTotal]=useState(0);
  const key='/jobs?'+new URLSearchParams({q:search,group:status,archived:'false',sort,view:'summary',paged:'true',limit:'50',offset:String(page*50)});
  const [loadedKey,setLoadedKey]=useState('');
  const current=key===loadedKey;
  const jobs=current?rows:[],total=current?rowCount:0,loading=!current||fetching;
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
  const [retry,setRetry]=useState(0);
  const listCache=useRef(new Map<string,{items:Row[],total:number}>());
  useEffect(()=>{const timer=setTimeout(()=>setSearch(q),150);return()=>clearTimeout(timer)},[q]);
  useEffect(()=>{setPage(0)},[search,status,sort]);
  useEffect(()=>{
    const controller=new AbortController();
    const timer=setTimeout(()=>{
      controller.abort();setLoading(false);setError('The application list took too long to load.');
    },10000);
    const cached=listCache.current.get(key);setError('');
    setLoadedKey(key);setJobs(cached?.items||[]);setTotal(cached?.total||0);setLoading(!cached);
    api(key,'GET',undefined,controller.signal).then(result=>{
      if(controller.signal.aborted)return;
      listCache.current.set(key,result);
      if(listCache.current.size>12)listCache.current.delete(listCache.current.keys().next().value!);
      if(page>0&&page*50>=result.total)setPage(Math.max(0,Math.ceil(result.total/50)-1));
      setJobs(result.items);setTotal(result.total);
    }).catch(e=>{if(!controller.signal.aborted)setError(e.message)}).finally(()=>{clearTimeout(timer);if(!controller.signal.aborted)setLoading(false)});
    return()=>{clearTimeout(timer);controller.abort()};
  },[search,status,sort,refreshKey,page,retry]);
  return <><h1 className="sr-only">Applications</h1>{statusCounts.length>0&&<div className="status-summary" role="group" aria-label="Application groups">{groupStages.map(stage=>{const items=statusCounts.filter((c:Row)=>stage.groups.includes(c.name));return items.length>0&&<div className="status-stage" key={stage.label}><span className="status-stage-label">{stage.label}</span><div className="status-stage-options">{items.map((c:Row)=><button key={c.name} className={status===c.name?'selected':''} data-status={c.name} aria-pressed={status===c.name} title={`Show ${groupLabels[c.name].toLowerCase()} jobs; click again to show all`} onClick={()=>setStatus(status===c.name?'':c.name)}><span>{groupLabels[c.name]}</span><strong>{c.count.toLocaleString()}</strong></button>)}</div></div>})}</div>}<div className="list-toolbar"><EmployerPortals api={api} Modal={Modal}/><a className="button subtle" href="/api/export?format=csv" download><Download size={16}/>Export</a><label className="search"><Search size={18}/><input aria-label="Search applications" placeholder="Search roles, companies, or notes" value={q} onChange={e=>setQ(e.target.value)}/></label><select aria-label="Sort applications" value={sort} onChange={e=>setSort(e.target.value)}><option value="newest">Newest first</option><option value="score">Highest score</option></select>{status&&<button className="subtle small" onClick={()=>setStatus('')}>Show all jobs</button>}</div>
    {canSelect&&<section className="review-toolbar" aria-label="Review approvals">
      <div><strong>{selected.length} selected</strong><p>Approving accepts the flags below. {adding?'Selected roles join your running batch.':'Regular limits and holds still apply.'}</p></div>
      <button className="text-button" disabled={busy} onClick={()=>setChosen(selected.length?{}:selection(eligible.slice(0,40)))}>
        {selected.length?'Clear selection':eligible.length>40?'Select first 40':'Select all on page'}
      </button>
      <button className="primary" disabled={busy||!selected.length} onClick={approveSelected}>
        {adding?(selected.length?'Approve & add '+selected.length:'Approve & add'):(selected.length?'Approve '+selected.length+' & start':'Approve & start')}
      </button>
    </section>}
    {status==='review'&&!adding&&batch&&['applying','searching','review'].includes(batch.state)&&
      <p className="helper">{batch.state==='applying'?'Resume your paused batch':'Finish your current search'} on <a href="#today">Today</a> before approving flagged roles.</p>}
    {error&&<p role="alert" className="inline-error">{error} <button className="text-button" onClick={()=>setRetry(n=>n+1)}>Retry</button></p>}<section className={canSelect?'panel job-list reviewing':'panel job-list'}>{loading&&!jobs.length?<div className="loading small"><LoaderCircle className="spin"/>Loading applications</div>:error&&!jobs.length?null:!jobs.length?<Empty icon={BriefcaseBusiness} title={q||status?'No matching applications':'Your next opportunity starts here'}>{q||status?'Try another search or status.':<span>Jobs from your enabled discovery sources appear here.</span>}</Empty>:<><div className="job-list-head"><span>Role & company</span><span>Details</span><span>Status</span><span>Date</span></div>
    {jobs.map(j=>{
      const row=<button key={j.id} className="job-row" onClick={()=>openJob(j.id)}><div className="job-company"><span className="company-avatar">{j.company.slice(0,1)||'?'}</span><div><strong>{j.title}</strong><span>{j.company||'Company not supplied'}</span></div></div><div className="job-meta"><span>{j.location||'Location not specified'}</span><small>{pay(j)}</small></div><div><GroupBadge group={j.workflow_group} previousScore={j.fit.score} evaluation={j.evaluation} status={j.status}/><small className="job-next">{jobHint(j)}</small>{j.fit.score!==undefined&&<small className="fit-score">{j.workflow_group==='scoring'?'Previous score: ':''}{j.fit.score}/100{j.workflow_group==='scoring'?'':' fit'}</small>}{['networking_hold','networking_saic','finding_contacts'].includes(j.workflow_group)&&<small className="fit-score">{j.workflow_group==='networking_saic'?j.networking_reason:j.fit.networking?.score!==undefined?`${j.fit.networking.score}/100 networking`:j.workflow_group==='networking_hold'?'No networking score':'Networking score pending'}</small>}{j.workflow_group==='networking_hold'&&j.networking_reason&&<small>{j.networking_reason}</small>}</div><small title={(j.applied_at?'Applied ':'Added ')+time(j.applied_at||j.created_at)}>{date(j.applied_at||j.created_at)}{j.source==='manual'&&<span className="manual-label">Added by you</span>}</small></button>;
      if(!canSelect)return row;
      const checked=selected.includes(j);
      return <div className="review-entry" key={j.id}>
        {j.review_version!=null&&<label>
          <input type="checkbox" aria-label={'Select '+j.title+' at '+j.company} checked={checked}
            disabled={busy||(!checked&&selected.length>=40)}
            onChange={()=>setChosen(selection(checked?selected.filter(item=>item!==j):[...selected,j]))}/>
        </label>}
        {row}
        {j.review_blockers&&<p>{j.review_blockers.join(' ')}</p>}
      </div>
    })}</>}</section><div className="overview-links">{page>0&&<button className="subtle" disabled={loading} onClick={()=>setPage(n=>n-1)}>Previous applications</button>}{(page+1)*50<total&&<button className="subtle" disabled={loading} onClick={()=>setPage(n=>n+1)}>Next applications</button>}</div><p className="list-foot">{sort==='score'?'Highest score first':'Newest first'} · {total?`${page*50+1}–${page*50+jobs.length}`:'0'} of {total} jobs</p></>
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
  useEffect(()=>{api('/outcomes').then(setRows).catch(e=>setError(e.message))},[]);
  return <section className="detail-section"><h3>Application outcomes</h3><p className="helper">All-time results by source and role family. Cost includes attributable model calls, including unsuccessful work. Codex cost is an API-equivalent estimate.</p>{error&&<p className="inline-error">{error}</p>}<div className="outcome-table"><table><thead><tr><th>Source / family</th><th>Confirmed</th><th>Interview / assessment</th><th>Rejected</th><th>Cost / confirmed</th></tr></thead><tbody>{rows.map(r=><tr key={r.kind+r.name}><td>{r.name}</td><td>{r.confirmed}</td><td>{r.interviews}</td><td>{r.rejected}</td><td>{r.cost_per_confirmed===null?'—':'$'+r.cost_per_confirmed.toFixed(2)}{r.unpriced>0?' + unpriced calls':''}</td></tr>)}</tbody></table></div></section>
}

function ConfirmationOverride({onSave}:{onSave:(outcome:string,evidence:string)=>Promise<void>}){
  const [evidence,setEvidence]=useState(''),[saving,setSaving]=useState(false);
  const remaining=Math.max(0,10-Array.from(evidence.trim()).length);
  async function record(outcome:string){
    setSaving(true);
    try{await onSave(outcome,evidence.trim())}finally{setSaving(false)}
  }
  return <details className="detail-section">
    <summary>Record outcome</summary>
    <Field label="What confirms the outcome?" hint={remaining?
      (remaining===10?'Enter at least 10 characters.':remaining+' more '+(remaining===1?'character':'characters')+' needed.'):'Choose the outcome the employer confirmed.'}>
      <textarea rows={2} value={evidence} onChange={e=>setEvidence(e.target.value)} placeholder="Paste the receipt or explicit failure message."/>
    </Field>
    <div className="button-row">
      <button className="subtle" disabled={!!remaining||saving} onClick={()=>record('received')}>Confirmed received</button>
      <button className="subtle" disabled={!!remaining||saving} onClick={()=>record('not_received')}>Confirmed failed</button>
    </div>
    <small>A missing email alone doesn’t confirm failure.</small>
  </details>
}

function JobDetail({id,onClose,act,openMessage}:any){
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
    void load();
    const refresh=()=>{if(!document.hidden&&!pending.current)void load()};
    const t=setInterval(refresh,8000);
    document.addEventListener('visibilitychange',refresh);
    return()=>{clearInterval(t);document.removeEventListener('visibilitychange',refresh);pending.current?.abort();pending.current=null}
  },[id]);
  const [checking,setChecking]=useState(false);
  async function action(a:string,body?:Row){await act(()=>api('/jobs/'+id+'/'+a,'POST',body),({approve:'Application queued',evaluate:'Fit check queued',skip:'Job skipped',stop:'Application stopped',resume:'Application queued',reported:'Submission recorded. Watching for a receipt.'} as Row)[a]||'Saved');await load()}
  const screen=job?.progress?.receipt_image||job?.progress?.last_screen?.path;
  const issue=job?.workflow_group==='agent_issue';
  const manual=job?.daily&&(issue||job.reported_manually&&['unconfirmed','applied'].includes(job.workflow_group));
  const active=job&&['ready','applying','needs_input','agent_issue','unconfirmed'].includes(job.workflow_group);
  return <><Modal title={job?.company||'Application'} onClose={onClose} wide>
    {error&&<div role="alert" className="banner error">{error}<button className="subtle" onClick={()=>{setError('');void load()}}>Retry</button></div>}
    {!job?(!error&&<div role="status" className="loading small"><LoaderCircle size={18} className="spin"/>Opening application…</div>):<><div className="detail-title"><div><GroupBadge group={job.workflow_group} previousScore={job.fit.score} evaluation={job.evaluation} status={job.status}/><h2>{job.title}</h2><p>{job.location||'Location not specified'} · {pay(job)}</p></div>{!active&&<button className="subtle" onClick={()=>setEditing(true)}>Edit job</button>}</div><div className="detail-actions">{job.url&&<a href={job.url} target="_blank" rel="noreferrer" className="button subtle"><ExternalLink size={15}/>Job posting</a>}
    {job.workflow_group==='agent_issue'&&job.apply_url&&job.apply_url!==job.url&&<a href={job.apply_url} target="_blank" rel="noreferrer" className="button subtle"><ExternalLink size={15}/>Application form</a>}{!job.archived&&job.submission_state==='none'&&<>
    {job.daily&&job.can_continue&&job.previously_approved&&['matched','queued','review'].includes(job.status)&&
      <button className="primary" onClick={async()=>{await act(()=>api('/batches/'+(job.status==='review'?'approve_review':'continue'),'POST',{id:job.last_batch,job_id:id}),'Application resumed');await load()}}>
        {job.status==='review'?'Approve flagged role and resume':'Resume this application'}</button>}
    {(!job.daily||job.in_batch)&&<>{job.workflow_group==='unscored'&&!job.evaluation&&<button className="primary" onClick={()=>action('evaluate')}>Queue scoring</button>}{job.workflow_group==='review'&&<button className="primary" onClick={()=>action('approve')}>Apply despite flagged concerns</button>}{['review','unscored'].includes(job.workflow_group)&&job.fit.score!==undefined&&!job.evaluation&&<button className="subtle" onClick={()=>action('evaluate')}>Recheck with current facts</button>}</>}{active?<button className="text-button" onClick={()=>action('stop')}>{issue?'Skip':'Stop application'}</button>:['unscored','scoring','review'].includes(job.workflow_group)&&<button className="text-button" onClick={()=>action('skip')}>Skip</button>}</>}</div><div className="tabs">{['details','messages'].map(x=><button className={tab===x?'active':''} onClick={()=>setTab(x)} key={x}>{pretty(x)}</button>)}</div><div className="modal-body">
    {tab==='details'&&job.daily&&job.workflow_group==='agent_issue'&&job.submission_state==='none'&&
      <ManualOutcome reason={job.tasks.find((t:Row)=>t.kind==='browser')?.body} clicked={job.progress?.submit_clicks>0}
        report={()=>action('reported',{outcome:'pending'})}/>}
    {tab==='details'&&job.submission_state==='pending'&&<section className="receipt-status">
      <div><div><strong>Awaiting confirmation</strong><p>Checks the open form and inbox without resubmitting.</p></div>
        <button className="subtle" disabled={checking} onClick={async()=>{
          setChecking(true);
          try{await action('check-confirmation')}finally{setChecking(false)}
        }}>{checking?'Checking…':'Check now'}</button></div>
      <ConfirmationOverride onSave={(outcome:string,evidence:string)=>action('reconcile',{outcome,evidence})}/>
    </section>}
    {tab==='details'&&(job.recovery?.attempts>0||screen||issue||job.workflow_group==='unconfirmed')&&
      <div className="attempt-line"><span>{job.recovery?.attempts||0} agent {job.recovery?.attempts===1?'attempt':'attempts'}</span>
        {screen&&<a href={'/api/evidence/'+screen.split('/').pop()} target="_blank" rel="noreferrer"><ImageIcon size={15}/>{job.progress.receipt_image?'Confirmation screenshot':'Last screenshot'}</a>}
      </div>}
    {tab==='details'&&manual&&<ApplicationAnswers key={id} submitted={!issue} answers={job.answers} request={(path,body)=>api('/jobs/'+id+'/'+path,'POST',body)} reload={load}/>}
    {tab==='details'&&job.browser_view?.available&&!job.browser_view?.busy&&<BrowserView id={id} api={api} onChange={load} pending={job.submission_state==='pending'} resume={issue}/>}
    {tab==='details'&&job.posting_check&&<section className="callout"><h3>Posting availability: {pretty(job.posting_check.state)}</h3><p>{job.posting_check.reason||'Checking the employer posting before applying.'}</p>{['pending','unknown'].includes(job.posting_check.state)&&<p className="helper">Applications wait for verification. Next check: {job.posting_check.next_check?time(job.posting_check.next_check):'Queued'}.</p>}{job.posting_check.evidence.map((url:string)=><a key={url} href={url} target="_blank" rel="noreferrer">Employer evidence</a>)}</section>}
    {tab==='details'&&<JobNetworking job={job} api={api} act={act} reload={load} onClose={onClose}/>}
    {job.workflow_group==='review'&&<div className="review-flags"><h3>Flagged for your review</h3><ul>{(job.review_blockers?.length?job.review_blockers:[job.fit.summary||'This match needs your decision.']).map((c:string,i:number)=><li key={i}>{c}</li>)}</ul></div>}

    {tab==='details'&&<>{job.company_pacing&&!job.company_pacing.allowed&&job.submission_state==='none'&&['ready','applying'].includes(job.workflow_group)&&<CompanyPacing gate={job.company_pacing}/>}{job.queue&&<div className="callout"><p>{job.queue.message}{job.queue.resume_at&&<> Resumes {time(job.queue.resume_at)}.</>}</p></div>}{job.tasks?.filter((t:Row)=>t.kind==='browser'&&!(issue&&manual)).map((t:Row)=><Task key={t.id} task={t} openMessage={openMessage} act={async(fn:any,msg:string)=>{return act(async()=>{const r=await fn();await load();return r},msg)}}/>)}{job.resume_variant?.changes?.length>0&&<details className="detail-section"><summary>Résumé wording used for this application</summary>{job.resume_variant.changes.map((c:Row,i:number)=><div className="resume-change" key={i}><small>Original</small><p>{c.before}</p><small>Used for this role</small><p>{c.after}</p><small>{c.reason}</small></div>)}</details>}{job.notes&&<div className="detail-section"><h3>Your notes</h3><p className="prewrap">{job.notes}</p></div>}<details className="detail-section"><summary>Full job description</summary><div className="job-description" dangerouslySetInnerHTML={{__html:job.description_html||'<p>No description added.</p>'}}/></details>{!manual&&<ApplicationAnswers answers={job.answers}/>}{job.document_id&&<div className="application-document"><a className="button subtle" target="_blank" rel="noreferrer" href={'/api/documents/'+job.document_id}><FileText size={15}/>Application résumé</a></div>}</>}
    {tab==='messages'&&(job.messages.length?<div className="messages">{job.messages.map((m:Row)=><button className="message" key={m.id} onClick={()=>openMessage(m.id)}><div><strong>{m.subject}</strong><span>{m.sender}</span></div><small>{date(m.received_at)}</small></button>)}</div>:<Empty title="No messages linked yet">Gmail replies will appear here when they can be matched to this application.</Empty>)}
    </div></>}</Modal>{editing&&<JobForm initial={job} onClose={()=>setEditing(false)} onSave={async (data:Row)=>{const r=await act(()=>api('/jobs/'+id,'PUT',data),'Application updated');if(r){setEditing(false);load()}}}/>}</>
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

function Settings({state,tab,act,busy}:any){
  if(!['profile','preferences','resume','connections','review','sources','networking','answers','usage'].includes(tab))tab='profile';
  const tabs=[['profile','Your profile'],['preferences','Job preferences'],['resume','Résumé'],['connections','Connections'],['review','Automation'],['sources','Discovery'],['networking','Networking'],['answers','Saved answers'],['usage','Usage & backup']];
  return <><h1 className="sr-only">Settings</h1><div className="settings-layout"><nav className="settings-nav" aria-label="Settings sections">{tabs.map(([id,label])=><a key={id} href={'#settings/'+id} className={tab===id?'active':''}>{label}{state.readiness.some((x:Row)=>x.section===id&&!x.ok)&&<span className="setup-dot"/>}</a>)}</nav><section className="panel settings-panel">
    {(tab==='profile'||tab==='preferences'||tab==='review')&&<ProfileForm key={tab} state={state} tab={tab} act={act} busy={busy}/>}
    {tab==='resume'&&<ResumeSettings state={state} act={act} busy={busy}/>}
    {tab==='connections'&&<Connections state={state} act={act} busy={busy}/>}
    {tab==='networking'&&<NetworkingSettings state={state} api={api} act={act}/>}
    {tab==='sources'&&<Sources state={state} act={act}/>}
    {tab==='answers'&&<Answers state={state} act={act}/>}
    {tab==='usage'&&<Usage state={state} act={act}/>}
  </section></div></>
}

function ProfileForm({state,tab,act,busy}:any){
  const [p,setP]=useState<Row>(state.profile),[prefs,setPrefs]=useState<Row>(state.preferences);
  const field=(key:string,label:string,type='text',hint?:string)=><Field label={label} hint={hint}><input type={type} value={p[key]??''} onChange={e=>setP({...p,[key]:type==='number'?Number(e.target.value):e.target.value})}/></Field>;
  const text=(key:string,label:string,hint?:string)=><Field label={label} hint={hint}><textarea rows={3} value={p[key]} onChange={e=>setP({...p,[key]:e.target.value})}/></Field>;
  const toggle=(key:string,label:string,hint?:string)=><Toggle checked={p[key]} onChange={v=>setP({...p,[key]:v})} hint={hint}>{label}</Toggle>;
  return <form onSubmit={async e=>{e.preventDefault();await act(async()=>{await api('/profile','PUT',p);if(tab==='review')await api('/preferences','PUT',pick(prefs,['daily_volume_uncapped','daily_limit','mail_minutes','followup_days','daily_match_limit','daily_model_call_limit','min_score','company_daily_limit']));return {ok:true}},'Preferences saved')}}>
    {tab==='profile'&&<><h2>Your application details</h2><p className="section-description">These are the facts the agent can use. Review them before enabling submissions.</p><div className="form-grid">{field('name','Full name')}{field('email','Application email','email')}{field('phone','Phone','tel')}{field('city','City')}{field('region','State / region')}{field('country','Country')}{field('linkedin','LinkedIn','url')}{field('github','GitHub','url')}{field('portfolio','Portfolio (optional)','url')}{field('start_date','Earliest start date / notice period','text','A date or a clear answer such as “two weeks after accepting.”')}</div>{toggle('citizen','United States citizen')}{toggle('authorized_us','Authorized to work in the United States')}{toggle('needs_sponsorship','Requires employment sponsorship')}<details className="detail-section"><summary>Candidate background</summary>{text('background','Approved background','The agent can use this alongside your résumé. Correct any statement that is inaccurate.')}</details></>}
    {tab==='preferences'&&<><h2>The right opportunities</h2><p className="section-description">Focus on responsibilities and actual working hours, including Eastern daylight saving time.</p><h3 className="settings-group-title">Location & employment</h3><p className="helper">Remote first, then hybrid, then on-site in the cities you select below.</p>{['Boston, MA','Washington, DC'].map(city=><label className="check-label" key={city}><input type="checkbox" checked={(p.nonremote_locations||[]).includes(city)} onChange={e=>setP({...p,remote_only:true,nonremote_locations:e.target.checked?[...(p.nonremote_locations||[]),city]:(p.nonremote_locations||[]).filter((x:string)=>x!==city)})}/>Also consider hybrid and on-site roles in {city} and adjacent areas{city==='Washington, DC'?' including Arlington, VA':''}</label>)}{field('employment','Employment type')}<h3 className="settings-group-title">Compensation</h3><div className="form-grid">{field('salary_target_low','Preferred base pay from ($)','number')}{field('salary_target_high','Preferred base pay to ($)','number')}{field('salary_default','Desired salary when one number is required ($)','number')}{field('salary_min','Private screening floor ($)','number','Below this amount requires review. It is never quoted to employers.')}</div><p className="helper">No maximum salary filter. Undisclosed salary remains eligible; higher published minimums take precedence over your default answer.</p><h3 className="settings-group-title">Working hours & commitments</h3><div className="form-grid">{field('earliest_hour','Earliest regular start (Boston, 0–23)','number')}{field('latest_hour','Latest regular finish (Boston, 1–24)','number')}</div>{text('meeting_flexibility','Flexibility for occasional meetings','For example: up to two hours earlier once a week.')}{toggle('hours_confirmed','This working-hour band is correct')}{toggle('apply_with_missing_terms','Apply when employment details are omitted','Keep missing salary, hours, benefits, travel and on-call details visible without holding otherwise suitable roles. Explicit conflicts and unclear remote or location eligibility still stop applications.')}{text('on_call','On-call and overnight incidents')}{text('travel','Company travel')}<h3 className="settings-group-title">Role focus</h3>{text('targets','Applied AI and workflow automation')}{text('secondary','Data engineering and infrastructure')}{text('review_roles','How to interpret these roles')}{text('exclusions','Roles to exclude')}{text('employer_exclusions','Employers to exclude','Separate company names with commas or new lines.')}</>}
    {tab==='review'&&<><h2>Set the pace</h2><p className="section-description">Daily limits reset at midnight Boston time. Pausing and resuming does not reset them.</p><label className="check-label"><input type="checkbox" checked={!!prefs.daily_volume_uncapped} onChange={e=>setPrefs({...prefs,daily_volume_uncapped:e.target.checked})}/>Temporarily remove daily grading and application caps</label><p className="helper">Includes the per-company cap. Saved limits below return when you turn this off and save. Duplicate checks and qualification rules still apply.</p><div className="form-grid"><Field label="Maximum applications per day" hint="Includes attempts whose submission is still unconfirmed."><input type="number" min={1} max={150} disabled={prefs.daily_volume_uncapped} value={prefs.daily_limit} onChange={e=>setPrefs({...prefs,daily_limit:Number(e.target.value)})}/></Field><Field label="Job evaluations per day" hint="Only jobs that pass the free filters use an AI fit check."><input type="number" min={1} max={1000} disabled={prefs.daily_volume_uncapped} value={prefs.daily_match_limit} onChange={e=>setPrefs({...prefs,daily_match_limit:Number(e.target.value)})}/></Field><Field label="Model calls per day, excluding people research" hint="Use 0 for no daily call cap. People research uses page, contact and time limits instead."><input type="number" min={0} max={100000} value={prefs.daily_model_call_limit} onChange={e=>setPrefs({...prefs,daily_model_call_limit:Number(e.target.value)})}/></Field></div><h3 className="settings-group-title">Per-company limit</h3><p className="helper">No waiting period or monthly cap. Interviews at a company do not block its other roles. Duplicate applications remain blocked.</p><div className="form-grid"><Field label="Applications per company per day" hint="Up to 10 distinct roles. Includes unconfirmed submission attempts; resets at midnight Eastern time."><input type="number" min={1} max={10} disabled={prefs.daily_volume_uncapped} value={prefs.company_daily_limit} onChange={e=>setPrefs({...prefs,company_daily_limit:Number(e.target.value)})}/></Field></div><h3 className="settings-group-title">Schedule</h3><div className="form-grid"><Field label="Check Gmail every (minutes)"><input type="number" min={2} max={60} value={prefs.mail_minutes} onChange={e=>setPrefs({...prefs,mail_minutes:Number(e.target.value)})}/></Field><Field label="Follow-up reminder after (days)"><input type="number" min={1} max={60} value={prefs.followup_days} onChange={e=>setPrefs({...prefs,followup_days:Number(e.target.value)})}/></Field></div><h3 className="settings-group-title">Matching</h3><Field label="Minimum automatic match score" hint="Suitable roles at or above this score can apply automatically. Explicit conflicts still block them."><input type="number" min={0} max={100} value={prefs.min_score} onChange={e=>setPrefs({...prefs,min_score:Number(e.target.value)})}/></Field><h3 className="settings-group-title">What the agent can do</h3>{toggle('auto_submit','Submit matching applications automatically','Unknown required answers and uncertain matches become tasks for you.')}{toggle('auto_create_accounts','Create job-site accounts when required','Unique passwords are stored encrypted on Pine.')}{toggle('cover_letters','Create cover letters when requested','The agent may attach or enter a factual letter using your approved experience.')}<p className="helper">Your approved résumés are submitted unchanged.</p><h3 className="settings-group-title">Ready to apply</h3>{toggle('existing_reviewed','I’ve added existing applications or exclusions','Keep existing application records current so the agent can avoid duplicates.')}{toggle('facts_confirmed','I’ve reviewed my profile, résumé, and application answers')}<div className="readiness">{state.readiness.map((r:Row)=><a href={'#settings/'+r.section} key={r.label}>{r.ok?<CheckCircle2 size={17}/>:<Circle size={17}/>}<span>{r.label}</span></a>)}</div><p className="helper">Start a session on Today when setup is complete. Email monitoring continues between sessions.</p></>}
    <div className="sticky-save"><button className="primary" disabled={busy}>Save {tab==='profile'?'profile':tab==='review'?'automation settings':'preferences'}</button></div></form>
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

function Connections({state,act,busy}:any){
  const [key,setKey]=useState(''),[token,setToken]=useState(''),[pair,setPair]=useState(''),[login,setLogin]=useState<Row|null>(null),[prefs,setPrefs]=useState<Row>(state.preferences),[apiModels,setApiModels]=useState<Row[]>([]),[codexModels,setCodexModels]=useState<Row[]>([]),[load,setLoad]=useState(false);
  const c=state.connections;
  async function models(provider:string){setLoad(true);const r=await act(()=>api('/models/'+provider),'');if(r)(provider==='api'?setApiModels:setCodexModels)(r);setLoad(false)}
  useEffect(()=>{if(c.api.connected&&prefs.provider!=='codex_only')models('api');if(c.codex.connected)models('codex')},[]);
  const modelSelect=(provider:string,options:Row[])=> <Field label={provider==='api'?'API fallback model':'Codex fallback model'}><select value={prefs['model_'+provider]} onChange={e=>setPrefs({...prefs,['model_'+provider]:e.target.value})}><option value="">Select a model</option>{prefs['model_'+provider]&&!options.some(o=>(o.model||o.id)===prefs['model_'+provider])&&<option value={prefs['model_'+provider]}>{prefs['model_'+provider]}</option>}{options.map(o=><option key={o.id} value={o.model||o.id}>{o.displayName||o.id}</option>)}</select></Field>;
  return <><h2>Your connections</h2><p className="section-description">Connect once here. Credentials stay on Pine and are never shown in application history.</p>
    <section className="connection"><div className="connection-title"><span className="connection-icon gmail">M</span><div><h3>Gmail</h3><p>{c.gmail.connected?c.gmail.email:'Your dedicated job-search mailbox'}</p></div>{c.gmail.connected&&<CheckCircle2 className="success" size={20}/>}</div>{c.gmail.error&&<p className="inline-error">{c.gmail.error}</p>}{c.gmail.connected&&c.gmail.email!==state.profile.email&&<div className="callout warning">This mailbox differs from the email in your profile. Update the profile or reconnect the intended mailbox.</div>}<details open={!c.gmail.client_configured}><summary>One-time Google setup</summary><ol className="setup-steps"><li>Open <a href="https://console.cloud.google.com/auth/overview/personal" target="_blank" rel="noreferrer">Google’s Personal mode setup</a> while signed in to your job-search Gmail. Create a Personal mode project.</li><li>Enable the Gmail API in that project. Personal mode works only with the Google account that created the app.</li><li>Create an OAuth client of type <strong>Web application</strong>. Add this exact authorized redirect URI:<code>{location.origin}/api/gmail/callback</code></li><li>Download the client JSON, upload it below, then sign in with that same Gmail. Personal mode needs no publishing step or test-user renewal. A working existing connection needs no changes.</li></ol><label className="button subtle upload-button"><Upload size={16}/>Upload OAuth client JSON<input type="file" accept="application/json,.json" onChange={async e=>{const f=e.target.files?.[0];if(!f)return;await act(async()=>api('/connections/gmail/client','POST',JSON.parse(await f.text())),'Google client configured');e.target.value=''}}/></label><a className="text-link" href="https://support.google.com/cloud/answer/15544987?hl=en" target="_blank" rel="noreferrer">Google setup documentation <ExternalLink size={12}/></a></details><div className="button-row"><button className="subtle" disabled={!c.gmail.client_configured||busy} onClick={async()=>{const r=await act(()=>api('/connections/gmail/login','POST'),'');if(r)location.href=r.url}}>{c.gmail.connected?'Reconnect Gmail':'Sign in with Google'}</button>{c.gmail.connected&&<button className="text-button muted" onClick={()=>act(()=>api('/connections/gmail','DELETE'),'Gmail disconnected')}>Disconnect</button>}</div><small>Last inbox check: {time(c.gmail.last_sync)}</small><div className="mail-organization"><Toggle checked={c.gmail.organization?.enabled} onChange={v=>act(()=>api('/connections/gmail/organize','POST',{enabled:v}),'Email filing updated')} hint="Emails receive Applications, Confirmation codes, Follow-ups, Rejections or Job alerts labels and remain in your Inbox. Nothing is deleted or marked read.">Organize job email</Toggle>{c.gmail.organization?.needs_reconnect&&<p className="callout warning">Reconnect Gmail above to allow labeling messages. Existing mail will be organized automatically after reconnecting.</p>}{c.gmail.organization?.authorized&&c.gmail.organization?.enabled&&<p className="helper">{c.gmail.organization.organized} messages organized · existing mail is included.</p>}{c.gmail.organization?.error&&<p className="inline-error">{c.gmail.organization.error}</p>}</div><details className="connection-note"><summary>Upcoming Gmail connection update · February 2027</summary><p>Your current connection remains active. Google’s announced agent-access requirements take effect February 1, 2027.</p><ol><li>In the existing Google Cloud project, enable <strong>Gmail MCP API</strong> and mark the OAuth client <strong>Use this client for an AI-powered agent</strong>.</li><li>Reconnect Gmail here if Google requests renewed consent. Keep the project on the free <strong>Standard tier</strong>.</li><li>Have the agent verify reading, verification-code lookup, labels and approved sending, then activate the prepared Google Workspace adapter. Reconnecting alone does not switch it.</li></ol><p>The replacement is not yet verified. <a href="https://developers.google.com/workspace/guides/workspace-cli" target="_blank" rel="noreferrer">Google’s setup guide</a></p></details></section>
    {prefs.provider!=='codex_only'&&<section className="connection"><div className="connection-title"><span className="connection-icon">AI</span><div><h3>OpenAI API <span className="optional">Optional</span></h3><p>{c.api.connected?'API key connected':'Use your separate monthly API-credit benefit'}</p></div>{c.api.connected&&<CheckCircle2 className="success" size={20}/>}</div><p className="helper">Eligible Pro accounts can claim monthly API credits in ChatGPT Settings → Billing. These are separate from the credits on your Codex usage page and can be used before your subscription limit is reached.</p><div className="inline-form"><Field label="Project API key"><input type="password" autoComplete="off" placeholder={c.api.connected?'Enter a replacement key':'sk-…'} value={key} onChange={e=>setKey(e.target.value)}/></Field><button className="subtle" disabled={!key||busy} onClick={async()=>{const r=await act(()=>api('/connections/api','POST',{key}),'API connected');if(r){setKey('');setApiModels(r.models.map((id:string)=>({id})))}}}>Connect</button></div>{modelSelect('api',apiModels)}<p className="helper">Claim the benefit first, then use a key from the linked API organization. Check that its grant is active in <a href="https://platform.openai.com/settings/organization/billing/overview" target="_blank" rel="noreferrer">OpenAI billing</a>. No extra purchase is needed. Leave Auto Recharge off; Career Desk never purchases credits.</p><p className="helper">Claiming the grant disables signing into Codex with that organization’s API keys. This app uses regular API calls and a separate ChatGPT sign-in, so both connections remain supported. <a href="https://developers.openai.com/api/docs/guides/chatgpt-api-credits" target="_blank" rel="noreferrer">About this benefit</a></p>{c.api.connected&&<button className="text-button muted" onClick={()=>act(()=>api('/connections/api','DELETE'),'API disconnected')}>Disconnect API</button>}</section>}
    <section className="connection"><div className="connection-title"><span className="connection-icon">C</span><div><h3>ChatGPT / Codex</h3><p>{c.codex.connected?c.codex.account?.email||'Signed in on Pine':'Your ChatGPT plan and Codex credits'}</p></div>{c.codex.connected&&<CheckCircle2 className="success" size={20}/>}</div><p className="helper">Uses your ChatGPT plan and Codex credit balance through the account signed in on Pine. OpenAI applies included usage before these credits. This connection needs no API key. The account can have a different email from your job mailbox.</p><div className="button-row"><button className="subtle" disabled={busy} onClick={async()=>{const r=await act(()=>api('/connections/codex/login','POST'),'');if(r)setLogin(r)}}>Sign in with ChatGPT</button><button className="text-button" disabled={busy} onClick={async()=>{const r=await act(()=>api('/connections/codex/status','POST'),'Account checked');if(r?.connected){setLogin(null);await models('codex')}}}>Check existing sign-in</button></div>{login&&!c.codex.login&&<div className="callout"><p>Open <a href={login.verificationUrl} target="_blank" rel="noreferrer">the verification page</a> and enter:</p><code className="login-code">{login.userCode}</code><p>After signing in, select Check existing sign-in above.</p></div>}{modelSelect('codex',codexModels)}{c.codex.login?.error&&<p className="inline-error">Last sign-in attempt: {c.codex.login.error}. Select Sign in with ChatGPT to try again.</p>}</section>
    <ModelRoutes state={state} prefs={prefs} setPrefs={setPrefs} apiModels={apiModels} codexModels={codexModels}/>
    <div className="provider-settings"><Field label="Provider preference"><select value={prefs.provider} onChange={e=>setPrefs({...prefs,provider:e.target.value})}><option value="api_first">API first, then signed-in Codex</option><option value="api_only">API only</option><option value="codex_only">Signed-in Codex only</option></select></Field>{prefs.api_exhausted&&<div className="callout">The API last reported unavailable credits. <button className="text-button" onClick={()=>setPrefs({...prefs,api_exhausted:false})}>Try API again after saving</button></div>}<button className="primary" disabled={busy||load} onClick={()=>act(()=>api('/preferences','PUT',pick(prefs,['provider','model_api','model_codex','model_routes',...(prefs.api_exhausted===false&&state.preferences.api_exhausted?['api_exhausted']:[])])),'AI settings saved')}>Save AI settings</button></div>
<section className="connection"><div className="connection-title"><span className="connection-icon telegram"><Bell size={20}/></span><div><h3>Telegram <span className="optional">Optional</span></h3><p>{c.telegram.connected?'Connected to your private chat':'Interview requests and questions on your phone'}</p></div>{c.telegram.connected&&<CheckCircle2 className="success" size={20}/>}</div><p className="helper">Create a bot with <a href="https://t.me/BotFather" target="_blank" rel="noreferrer">@BotFather</a>, then paste its token here.</p><div className="inline-form"><Field label="Bot token"><input type="password" autoComplete="off" value={token} onChange={e=>setToken(e.target.value)}/></Field><button className="subtle" disabled={!token||busy} onClick={async()=>{const r=await act(()=>api('/connections/telegram','POST',{token}),'');if(r){setPair(r.url);setToken('')}}}>Connect bot</button></div>{pair&&<p>Open <a href={pair} target="_blank" rel="noreferrer">your bot in Telegram</a> and press Start. Then send a test below.</p>}<button className="subtle notification-test" disabled={busy||!c.telegram.connected} onClick={()=>act(()=>api('/connections/telegram/test','POST'),'Test notification sent')}>Send test notification</button>{c.telegram.error&&<p className="inline-error">{c.telegram.error}</p>}{c.telegram.connected&&<><Field label="Telegram notifications"><select value={!state.preferences.telegram_enabled?'off':state.preferences.telegram_mode||'alerts'} disabled={busy} onChange={e=>act(()=>api('/preferences','PUT',{telegram_enabled:e.target.value!=='off',...(e.target.value!=='off'?{telegram_mode:e.target.value,telegram_digest:true}:{})}),'Telegram frequency saved')}><option value="daily">Daily summary only · 6 PM Boston</option><option value="alerts">Task alerts + daily summary</option><option value="off">Off</option></select></Field><p className="helper">Daily mode sends one summary, including replies and applications needing attention. Individual task alerts are silenced.</p></>}</section>
  </>
}

function Sources({state,act}:any){
  const [name,setName]=useState(''),[locator,setLocator]=useState(''),[kind,setKind]=useState('auto'),[search,setSearch]=useState(''),[pending,setPending]=useState<Record<string,boolean>>({});
  async function toggle(source:Row,enabled:boolean){setPending(p=>({...p,[source.id]:enabled}));try{await act(()=>api('/sources/'+source.id,'PUT',{enabled}),'Source updated')}finally{setPending(p=>{const next={...p};delete next[source.id];return next})}}
  const sources=state.sources.filter((s:Row)=>(s.name+' '+s.kind+' '+s.locator).toLowerCase().includes(search.trim().toLowerCase()));
  const enabled=sources.filter((s:Row)=>pending[s.id]??!!s.enabled).length;
  const countLabel=search.trim()?(sources.length===1?'match':'matches'):(sources.length===1?'source':'sources');
  return <><h2>Where opportunities come from</h2><div className="discovery-options"><label className="check-label"><input type="checkbox" checked={state.preferences.hn_enabled} onChange={e=>act(()=>api('/preferences','PUT',{hn_enabled:e.target.checked}),'Hiring feed updated')}/>Read Hacker News hiring comments</label><label className="check-label"><input type="checkbox" checked={state.preferences.sec_enabled} onChange={e=>act(()=>api('/preferences','PUT',{sec_enabled:e.target.checked}),'Funding signals updated')}/>Watch SEC Form D technology-company filings</label><p className="helper">Funding filings are company leads, not job openings.</p>{state.discovery_health?.hn_error&&<p className="inline-error">{state.discovery_health.hn_error}</p>}{state.discovery_health?.sec_error&&<p className="inline-error">{state.discovery_health.sec_error}</p>}</div><p className="section-description">Public employer boards, remote job feeds, and links from your email alerts. New companies are checked for official job boards when discovery is enabled. Pauses and the application-only batch hold these checks.</p><details className="detail-section"><summary>Add a discovery source</summary><form className="form-stack" onSubmit={async e=>{e.preventDefault();const r=await act(()=>api('/sources','POST',{name,locator,kind}),'Source added');if(r){setName('');setLocator('')}}}><div className="form-grid"><Field label="Company / source name"><input required value={name} onChange={e=>setName(e.target.value)}/></Field><Field label="Type"><select value={kind} onChange={e=>setKind(e.target.value)}><option value="auto">Detect from board URL</option><option value="greenhouse">Greenhouse identifier</option><option value="lever">Lever identifier</option><option value="ashby">Ashby identifier</option><option value="rss">RSS feed URL</option><option value="careers">Company careers URL</option></select></Field></div><Field label="Board URL or identifier"><input required value={locator} onChange={e=>setLocator(e.target.value)}/></Field><button className="subtle" type="submit"><Plus size={16}/>Add source</button></form></details><div className="source-toolbar"><h3 aria-live="polite">{sources.length} {countLabel} · {enabled} enabled · {sources.length-enabled} disabled</h3><a href="#today">Daily session →</a></div><Field label="Search sources"><input type="search" value={search} onChange={e=>setSearch(e.target.value)} placeholder="Company or feed type"/></Field><p className="helper">Posting counts include all jobs on a feed; obvious mismatches are filtered before AI review.</p><div className="source-list">{sources.map((s:Row)=><div key={s.id}><label><input type="checkbox" checked={pending[s.id]??!!s.enabled} disabled={s.id in pending} onChange={e=>toggle(s,e.target.checked)}/><span><strong>{s.name}</strong><small>{pretty(s.kind)} · {s.last_checked?`${s.count} postings · ${date(s.last_checked)}`:'Not checked yet'}</small>{s.last_error&&<small className="inline-error">{s.last_error}</small>}</span></label></div>)}</div>{state.reader_checks?.length>0&&<details className="detail-section"><summary>Automatic reader tests · {state.reader_checks.length}</summary><p className="helper">Each attempt has a 65-second limit. Missing boards or unsupported job details stop after the first completed check. Only temporary failures can retry, at most three attempts and at least a day apart.</p>{state.reader_checks.filter((r:Row)=>(r.company+' '+r.state).toLowerCase().includes(search.toLowerCase())).map((r:Row)=><div className="answer-item" key={r.board}><a href={r.board} target="_blank" rel="noreferrer">{r.company}</a><small>{r.state==='exhausted'?'Stopped — needs review':pretty(r.state)} · {r.attempts||0} unsuccessful attempts</small>{r.reason&&<p>{r.reason}</p>}</div>)}</details>}{state.company_watchlist?.length>0&&<details className="detail-section"><summary>AI company watchlist · {state.company_watchlist.length}</summary><p className="helper">Checked weekly. Only working feeds with relevant technical openings are enabled; a company on this list is not a promise of a suitable remote role.</p>{state.company_watchlist.map((company:Row)=><div className="answer-item" key={company.name}><a href={company.url} target="_blank" rel="noreferrer">{company.name}</a><small>{company.state}</small></div>)}</details>}{state.discovery_leads?.length>0&&<details className="detail-section"><summary>Early company leads · {state.discovery_leads.length}</summary><p className="helper">Verified job links enter scoring. Email-only hiring posts and funding signals stay here for discovery; they do not trigger outreach.</p>{state.discovery_leads.map((lead:Row)=><div className="answer-item" key={lead.id}><a href={lead.url} target="_blank" rel="noreferrer">{lead.name}</a><small>{lead.source}</small><p>{JSON.parse(lead.details).note||JSON.parse(lead.details).text?.slice(0,500)}</p></div>)}</details>}<p className="helper">These feeds share one daily evaluation limit. Coverage depends on each public board; LinkedIn email alerts can supply additional links. Start a search on Today.</p></>
}

function Answers({state,act}:any){
  const [question,setQuestion]=useState(''),[answer,setAnswer]=useState(''),[search,setSearch]=useState(''),[category,setCategory]=useState('all');
  const form=useRef<HTMLFormElement>(null);
  const [matches,setMatches]=useState<string[]>([]);
  useEffect(()=>{
    setMatches([]);
    if(!search.trim())return;
    const controller=new AbortController();
    const timer=setTimeout(()=>api('/answers/search','POST',{query:search},controller.signal).then(ids=>{if(!controller.signal.aborted)setMatches(ids)}).catch(()=>{}),250);
    return ()=>{clearTimeout(timer);controller.abort()};
  },[search]);
  const relevance=(a:Row)=>(a.question+' '+a.answer).toLowerCase().includes(search.toLowerCase())?0:matches.includes(a.id)?matches.indexOf(a.id)+1:Infinity;
  const filtered=state.answers.filter((a:Row)=>(category==='all'||a.category===category)&&isFinite(relevance(a))).sort((a:Row,b:Row)=>relevance(a)-relevance(b));
  return <><h2>Reusable answers</h2><p className="section-description">Free-text answers are cleaned before saving. Experience, preferences and bot permissions are kept separate; submitted application records keep their original wording.</p><form ref={form} onSubmit={async e=>{e.preventDefault();const r=await act(()=>api('/answers','POST',{question,answer}),'Answer saved');if(r){setQuestion('');setAnswer('')}}}><Field label="Question"><input required value={question} onChange={e=>setQuestion(e.target.value)}/></Field><Field label="Your answer"><textarea required rows={3} value={answer} onChange={e=>setAnswer(e.target.value)}/></Field><button className="primary">Save answer</button></form><div className="form-grid answer-filters"><Field label="Search saved answers"><input type="search" value={search} onChange={e=>setSearch(e.target.value)}/></Field><Field label="Answer type"><select value={category} onChange={e=>setCategory(e.target.value)}><option value="all">All answers</option><option value="experience">Facts & experience</option><option value="preference">Preferences</option><option value="permission">Agent permissions</option></select></Field></div>{!filtered.length&&<p className="empty">{state.answers.length?'No answers match these filters.':'No saved answers yet. Add a supported answer above to reuse it.'}</p>}{filtered.map((a:Row)=><div className="answer-item" key={a.id}><strong>{a.question}</strong><p className="prewrap">{a.answer}</p>{a.review_note&&<small className="helper">{a.review_note}</small>}<button className="text-button" onClick={()=>{setQuestion(a.question);setAnswer(a.answer);form.current?.scrollIntoView({block:'start'});form.current?.querySelector('input')?.focus()}}>Edit</button><button className="text-button muted" onClick={()=>act(()=>api('/answers/'+a.id,'DELETE'),'Answer removed')}>Remove</button></div>)}</>
}

function Usage({state,act}:any){
  const [prefs,setPrefs]=useState<Row>(state.preferences),[backupConfirm,setBackupConfirm]=useState(false);
  async function backup(){await act(async()=>{const r=await fetch('/api/backup',{method:'POST',headers:{'X-Career-CSRF':csrf}});if(!r.ok)throw new Error('Backup could not be created');const url=URL.createObjectURL(await r.blob());const a=document.createElement('a');a.href=url;a.download='career-private-backup.zip';a.click();setTimeout(()=>URL.revokeObjectURL(url),10000);return {ok:true}},'Backup downloaded')}
  return <><h2>Usage & records</h2><p className="section-description">Actual tokens by step and model. Costs use published model rates automatically, including cached input when reported. Codex amounts are API equivalents, not charges to your subscription.</p><UsageCharts api={api}/><OutcomeSummary/>{state.preferences.provider!=='codex_only'&&<section className="detail-section"><h3>Optional spending cap</h3><p>Limit cumulative estimated API spending in this app, or use $0 for no cap. This does not reset monthly or read your credit balance. With API first selected, reaching the cap switches work to Codex.</p><Field label="Optional cumulative API spending cap ($)"><input type="number" min={0} step="0.01" value={prefs.api_session_budget} onChange={e=>setPrefs({...prefs,api_session_budget:Number(e.target.value)})}/></Field><button className="subtle" onClick={()=>act(()=>api('/preferences','PUT',{api_session_budget:prefs.api_session_budget}),'Usage settings saved')}>Save cap</button></section>}<div className="detail-section"><h3>Keep a copy</h3><p>Export your application records or download a full private backup.</p><div className="button-row"><a className="button subtle" href="/api/export" download><Download size={16}/>Export records</a><a className="button subtle" href="/api/export?format=csv" download>Jobs CSV</a></div><label className="check-label backup-confirm"><input type="checkbox" checked={backupConfirm} onChange={e=>setBackupConfirm(e.target.checked)}/>Full backups include documents, account tokens, and the key needed to restore them. I’ll store this file privately.</label><button className="subtle" disabled={!backupConfirm} onClick={backup}>Download full backup</button></div></>
}

createRoot(document.getElementById('root')!).render(<React.StrictMode><App/></React.StrictMode>);
