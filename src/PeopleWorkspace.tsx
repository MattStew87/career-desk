import React,{useEffect,useRef,useState} from 'react';
import {ArrowLeft,ArrowUpRight,UserRound,Copy,RefreshCw,LoaderCircle,X} from 'lucide-react';

import {Networking,History,stages,StageSelect,StageFilters,due,reminder} from './Networking';

const labels:Record<string,string>=stages;

function OutreachDraft({person,jobId,api,act}:any){
 const [text,setText]=useState(person.drafts?.[jobId]||''),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const [workUrl,setWorkUrl]=useState(person.sources.find((s:any)=>s.kind==='public_work')?.url);
 const [notice,setNotice]=useState(''),[intro,setIntro]=useState(false);
 const alive=useRef(true);
 async function generate(refresh=false){
  setBusy(true);setError('');
  try{
   const result=await api('/people/'+person.id+'/draft','POST',{job_id:jobId,refresh});
   if(!alive.current)return;
   if(result.work_url)setWorkUrl(result.work_url);
   if(!result.notice||!text){
    setText(result.text);
    setIntro(Boolean(result.notice));
   }
   setNotice(result.notice?(text?'Kept your draft. ':'')+result.notice:'');
  }
  catch(e){if(alive.current)setError((e as Error).message)}
  finally{if(alive.current)setBusy(false)}
 }
 useEffect(()=>{alive.current=true;if(!text)generate();return()=>{alive.current=false}},[]);
 return <section className="outreach-draft" aria-label="Suggested outreach">
  <div className="outreach-heading"><h3>Conversation starter</h3>{workUrl?<a href={workUrl} target="_blank" rel="noreferrer">Work source <ArrowUpRight size={13}/></a>:<span>{intro?'Needs context':'Draft only'}</span>}</div>
  {busy&&!text?<div className="outreach-loading" role="status"><LoaderCircle size={17} className="spin"/> Checking sources and drafting…</div>:<textarea aria-label="Message draft" rows={6} readOnly={busy} value={text} placeholder="Write a note or try a new draft." onChange={e=>setText(e.target.value)}/>}
  {notice&&<small role="status" className="draft-notice">{notice}</small>}
  {error&&<p role="alert" className="inline-error">{error}</p>}
  <div className="outreach-actions"><button className="primary small" disabled={!text||busy} onClick={()=>act(()=>navigator.clipboard.writeText(text).then(()=>({ok:true})),'Copied. Ready for you to send.')}><Copy size={15}/> Copy message</button><button className="text-button" disabled={busy} onClick={()=>generate(true)}><RefreshCw size={14} className={busy?'spin':''}/>{busy?'Writing…':intro?'Personalize':text?'Rewrite':'Try again'}</button></div>
 </section>
}

function PeopleTabs({group}:{group:string}){
 return <div className="people-head"><h1>People</h1>
  <div className="attention-tabs people-tabs" role="tablist" aria-label="People groups">{[['networking','Networking'],['jobs','Job contacts'],['history','Past job contacts']].map(([id,label])=><button role="tab" data-group={id} aria-selected={id===group} key={id} className={id===group?'active':''} onClick={()=>{location.hash=id==='networking'?'people':'people/'+id}}>{label}</button>)}</div></div>

}

export function People(props:any){
 const [,view,pid]=props.route.split('/');
 if(view&&view!=='networking')return <JobContacts {...props}/>;
 return <div className={'people-workspace network'+(pid?' viewing-person':'')}>
   <PeopleTabs group="networking"/>
   <Networking api={props.api} pid={pid} openJob={props.openJob} Modal={props.ModalComponent}/>
 </div>
}

function JobContacts({state,api,act,openJob,route}:any){
 const [,view,routeId,routePerson]=route.split('/');
 const group=view==='history'?'history':'jobs',jobId=view==='job'?routeId:'',personId=view==='job'?routePerson:['history','person','jobs'].includes(view)?routeId:view;
 const [listLoading,setListLoading]=useState(true),[listError,setListError]=useState('');
 const [rows,setRows]=useState<any[]>([]),[q,setQ]=useState(''),[status,setStatus]=useState(''),[selected,setSelected]=useState<any>(null),[link,setLink]=useState(''),[busy,setBusy]=useState(false),[loading,setLoading]=useState(false),[detailError,setDetailError]=useState('');
 const detail=useRef<HTMLElement>(null);
 const focusJob=rows[0]?.jobs.find((j:any)=>j.id===jobId);
 const needle=q.trim().toLowerCase();
 const listGroup=!jobId&&status==='closed'?'history':group;
 const visible=rows.filter(p=>(!needle||(p.name+' '+p.role+' '+p.company).toLowerCase().includes(needle))&&(!jobId||p.jobs.some((j:any)=>j.id===jobId))&&(status==='due'?due(p):!status||p.status===status));
 if(jobId)visible.sort((a,b)=>(a.jobs.find((j:any)=>j.id===jobId)?.priority||6)-(b.jobs.find((j:any)=>j.id===jobId)?.priority||6));
 const reason=selected?.jobs.find((j:any)=>j.id===link)?.reason||selected?.reason;
 const school=selected?.sources.find((s:any)=>s.school_evidence)?.school;
 const draftJob=selected?.jobs.find((j:any)=>j.id===link)?.id||selected?.jobs[0]?.id||null;
 const base=jobId?'people/job/'+jobId:group==='history'?'people/history':'people/jobs';
 const destination=(pid:string)=>jobId?base+'/'+pid:group!=='jobs'?base+'/'+pid:'people/person/'+pid;
 const [reload,setReload]=useState(0),[retry,setRetry]=useState(0);
 const currentRoute=useRef(route);
 currentRoute.current=route;
 useEffect(()=>{const controller=new AbortController();setListLoading(true);setListError('');api('/people?'+new URLSearchParams({group:listGroup,...(jobId?{job_id:jobId}:{})}),'GET',undefined,controller.signal).then((r:any)=>{if(!controller.signal.aborted)setRows(r)}).catch((e:Error)=>{if(!controller.signal.aborted)setListError(e.message)}).finally(()=>{if(!controller.signal.aborted)setListLoading(false)});return()=>controller.abort()},[listGroup,jobId,state.activity?.[0]?.id,reload]);
 useEffect(()=>{setQ('');setStatus('');setRows([])},[group,jobId]);
 useEffect(()=>{
  const controller=new AbortController();setSelected(null);setDetailError('');setLink('');
  if(!personId){setLoading(false);return}
  setLoading(true);
  const timer=setTimeout(()=>{controller.abort();setLoading(false);setDetailError('Opening this contact took too long.')},10000);
  api('/people/'+personId,'GET',undefined,controller.signal).then((p:any)=>{
   if(controller.signal.aborted)return;
   if(jobId&&!p.jobs.some((j:any)=>j.id===jobId))throw new Error('This person is not linked to that job.');
   setSelected(p);setLink(jobId||p.jobs[0]?.id||'');
  }).catch((e:Error)=>{if(!controller.signal.aborted)setDetailError(e.message)}).finally(()=>{clearTimeout(timer);if(!controller.signal.aborted)setLoading(false)});
  return()=>{clearTimeout(timer);controller.abort()}
 },[personId,jobId,group,retry]);
 useEffect(()=>{if(selected){detail.current?.focus({preventScroll:true});if(matchMedia('(max-width:900px)').matches)detail.current?.scrollIntoView({block:'start'})}},[selected?.id]);
 async function change(fn:any,msg='Saved locally'){
  setBusy(true);try{const r=await act(fn,msg);if(r){
   setReload(n=>n+1);
   if(selected&&currentRoute.current===route){
    const fresh=await api('/people/'+selected.id);
    if(currentRoute.current===route)setSelected(fresh);
   }
  }return r}catch(e){if(currentRoute.current===route)setDetailError((e as Error).message)}finally{setBusy(false)}
 }
 const record=(status:string)=>change(()=>api('/people/'+selected.id,'PATCH',{status}));
 return <div className={'people-workspace'+(personId?' viewing-person':'')}>{listError&&<p role="alert" className="inline-error">{listError}</p>}{listLoading&&<p role="status" className="helper">Loading contacts…</p>}<PeopleTabs group={group}/>
  {group==='history'&&<p className="helper">Only job contacts you have marked Closed.</p>}
  {jobId&&<div className="people-job-focus"><div><small>Contacts for this application</small><strong>{focusJob?focusJob.company+' · '+focusJob.title:listLoading?'Loading application…':'Linked application'}</strong></div><a href="#people/jobs"><ArrowLeft size={14}/> All job contacts</a></div>}
  <div className="form-grid people-filters"><label>Search people<input type="search" value={q} onChange={e=>setQ(e.target.value)} placeholder="Name, company, or role"/></label>{group==='jobs'&&<label>Conversation status<select aria-label="Filter by conversation status" value={status} onChange={e=>setStatus(e.target.value)}><option value="">{jobId?'All statuses':'Active job contacts'}</option><StageFilters/></select></label>}</div>
  <div className="people-layout"><section aria-label="People list">{visible.map(p=>{
   const relation=p.jobs.find((j:any)=>j.id===jobId),priority=relation?.priority||p.priority||(group==='jobs'?Math.min(...p.jobs.map((j:any)=>j.priority||6)):6);
   return <button className={'person-card panel '+group+' '+(selected?.id===p.id?'selected':'')} key={p.id} onClick={()=>{location.hash=destination(p.id)}}><div className="person-card-heading"><strong>{p.name}</strong>{priority<6&&<span className="badge">Priority {priority}</span>}</div><span>{[p.role,p.company].filter(Boolean).join(' · ')}</span><div className="contact-footer"><span className={'badge person-status '+p.status}>{labels[p.status]}</span>{due(p)&&<span className="net-due">Follow-up due</span>}{!jobId&&p.jobs.length>0&&<small>{p.jobs.length} linked {p.jobs.length===1?'job':'jobs'}</small>}</div></button>
  })}{!visible.length&&<div className="panel empty"><h3>{q||status?'No matching contacts':jobId?'No contacts for this job yet':group==='jobs'?'No job contacts yet':group==='history'?'No closed contacts':'No people found yet'}</h3><p>{group==='jobs'?'Contacts appear after research completes.':'Job contacts appear here when you mark their status Closed.'}</p></div>}</section>
  {loading&&<div className="panel person-detail" role="status">Opening contact…</div>}
  {detailError&&<div className="panel person-detail" role="alert">{detailError} <button className="text-button" onClick={()=>setRetry(n=>n+1)}>Retry</button> <a href={'#'+base}>Back to contacts</a></div>}
  {selected&&<section ref={detail} tabIndex={-1} className="panel person-detail" aria-label={'Contact: '+selected.name}>
   <div className="person-heading"><div><h2>{selected.name}</h2><p>{[selected.role,selected.company].filter(Boolean).join(' · ')}</p></div><a className="icon" href={'#'+base} aria-label="Close contact"><X size={18}/></a></div>
   <div className="person-meta"><a className="profile-link" href={selected.url} target="_blank" rel="noreferrer"><UserRound aria-hidden size={16}/>View profile <ArrowUpRight aria-hidden size={15}/></a><StageSelect current={selected.status} busy={busy} change={record}/></div>
   {selected.due_at!=null&&<div className="net-actions">
    <strong>{reminder(selected)}</strong>
    {due(selected)&&<button className="subtle" disabled={busy} onClick={()=>record('followed_up')}>Mark follow-up sent</button>}
   </div>}
   {selected.email_contact?.state==='found'?<WorkEmail email={selected.email_contact}/>:
    group==='jobs'&&selected.status!=='closed'&&selected.email_contact?.state!=='opt_out'&&
    <section className="person-email" aria-label="Work email lookup">
     {selected.email_contact?.state==='hunter_miss'?<small>No verified work email found.</small>:
      <><button className="subtle" disabled={busy} onClick={()=>change(()=>api('/people/'+selected.id+'/email','POST'),'')}>Find work email</button>
      <small>{state.connections.hunter.connected&&!state.connections.hunter.error?'Hunter Free only if public search and OpenEnrich miss':'Public search and OpenEnrich'}</small></>}
     {selected.email_contact?.state==='not_found'&&<small>No public work email found.</small>}
    </section>}
   {group==='jobs'&&selected.jobs.length>1&&<label>Writing about<select aria-label="Draft for job" value={draftJob||''} onChange={e=>{setLink(e.target.value)}}>{selected.jobs.map((j:any)=><option key={j.id} value={j.id}>{j.company} · {j.title}</option>)}</select></label>}
   {selected.proactive&&<p className="helper">Shared with <a href={'#people/networking/'+selected.id}>Networking</a>. Check previous outreach before messaging.</p>}
   {selected.notes&&<details><summary>Personal notes</summary><p>{selected.notes}</p></details>}
   {selected.history?.length>0&&<History entries={selected.history}/>}
   {draftJob&&(selected.status==='ready'||!selected.proactive&&selected.status!=='skipped'&&selected.drafts?.[draftJob])&&<OutreachDraft key={selected.id+':'+draftJob} person={selected} jobId={draftJob} api={api} act={act}/>}
   {selected.jobs.length>0&&<section className="person-linked-jobs" aria-label="Linked jobs"><h3>Linked applications</h3>{selected.jobs.map((j:any)=><div key={j.id}><button className="text-button" onClick={()=>openJob?.(j.id)}>{j.company} · {j.title}<ArrowUpRight size={14}/></button>{j.referral&&<p className="referral-note">Referral recorded: {j.referral}</p>}</div>)}</section>}

   {(reason||selected.angle||school)&&<details className="person-angle">
    <summary>Why reach out</summary>
    {reason&&<p>{reason}</p>}
    {selected.angle&&selected.angle!==reason&&<p>{selected.angle}</p>}
    {school&&<small>{school} · Education listed</small>}
   </details>}
   <details className="person-sources"><summary>Research sources</summary>
    {selected.email_contact?.state==='opt_out'&&<p className="helper">This contact opted out of email lookup.</p>}
    {selected.email_contact?.state==='retry'&&<p className="helper">Email lookup will retry.</p>}
    {selected.sources.map((s:any,i:number)=><blockquote key={i}><a href={s.url} target="_blank" rel="noreferrer">Source · {s.checked_at?new Date(s.checked_at*1000).toLocaleDateString():'Added by you'}</a>{s.quote&&<p>{s.quote}</p>}{s.school_evidence&&<p>{s.school_evidence}</p>}</blockquote>)}</details>
  </section>}
  </div>
 </div>
}

function WorkEmail({email}:{email:{address:string;source_url:string;quote:string}}){
 const hunter=email.quote==='Hunter · Inferred'||email.quote==='Hunter · Public';
 return <section className="person-email" aria-label="Professional email">
  <a href={'mailto:'+email.address}>{email.address}</a>
  {email.source_url!=='https://hunter.io/email-finder'&&<a href={email.source_url} target="_blank" rel="noreferrer">View source <ArrowUpRight size={14}/></a>}
  <small>{hunter?email.quote+' · Valid mailbox':email.quote==='OpenEnrich · Public'?'OpenEnrich · Published on employer site':'Published address · Delivery unverified'}</small>
 </section>
}
