import React,{useEffect,useLayoutEffect,useRef,useState} from 'react';
import {ArrowUpRight,BarChart3,Check,ChevronDown,ChevronLeft,ChevronRight,Copy,Mail,Pause,Play,RefreshCw,Search,SlidersHorizontal,UserPlus,Users,X} from 'lucide-react';

type API=(path:string,method?:string,body?:unknown,signal?:AbortSignal)=>Promise<any>;
const methods={email:'Email',direct:'LinkedIn message',connect:'Connection request',premium:'LinkedIn Premium'};
export const stages={ready:'Ready',contacted:'Contacted',replied:'Replied',scheduled:'Scheduled',completed:'Completed',opportunity:'Opportunity',closed:'Closed',skipped:'Skipped'};
type Method=keyof typeof methods;
type Stage=keyof typeof stages;
type Entry={status:Stage|'followed_up',method:Method,message:string,subject:string,created_at:number};
type Row={id:string,name:string,company:string,role:string,score:number,affiliations:string[],method:Method,status:Stage,due_at:number|null};
type Drafts={initial:string,followup:string,subject:string,linkedin:string,notes:string};
type Person=Row&Drafts&{url:string,why:string,linkedin_method:Method|'',email_contact:null|{address:string,source_url:string,quote:string},
 sources:{url:string,quote:string}[],jobs:{id:string,title:string,company:string}[],history:Entry[],updated_at:number};
type Session={id:string,goal:number,state:'running'|'paused'|'finished',created_at:number,discovered:number,graded:number,confirmed:number,prepared:number,failed:number,reason:string};
type Stats={ready:number,contacted:number,replied:number,conversations:number,completed:number,opportunities:number,response_rate:number,
 breakdown:Record<string,{label:string,total:number,replied:number}[]>,recommendation:string};
type Directory={items:Row[],total:number,due:number,session:Session|null,sessions:Session[],replenish:number,categories:string[],affiliations:string[],analytics:Stats};
const stamp=(n:number)=>new Date(n*1000).toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
export const due=(p:Pick<Row,'due_at'>)=>p.due_at!=null&&p.due_at*1000<=Date.now();
export const reminder=(p:Pick<Row,'due_at'>)=>due(p)?'Follow-up due':'Follow up '+stamp(p.due_at!);
const choices=(labels:Record<string,string>)=>Object.entries(labels).map(([k,v])=><option key={k} value={k}>{v}</option>);
const defaults={search:'',affiliation:'',category:'',method:'',status:'',session:'',sort:'score',offset:0};
const size=50;
const go=(id?:string)=>{location.hash=id?'people/networking/'+id:'people'};

export function StageSelect({current,busy,change,label='Conversation status',canContact=true}:{
 current:Stage,busy:boolean,change:(status:string)=>void,label?:string,canContact?:boolean
}){
 function allowed(stage:string){
  if(stage===current)return true;
  if(current==='skipped')return stage==='ready';
  if(stage==='ready')return false;
  if(stage==='skipped')return current==='ready';
  if(stage==='contacted')return current==='ready'&&canContact;
  return true;
 }
 return <label className={'conversation-stage '+current}>
  <span className="stage-dot" aria-hidden="true"/>
  <select aria-label={label} value={current} disabled={busy} onChange={e=>change(e.target.value)}>
   {Object.entries(stages).map(([key,text])=><option key={key} value={key} disabled={!allowed(key)}>{text}</option>)}
  </select>
  <ChevronDown className="stage-chevron" size={14} aria-hidden="true"/>
 </label>
}

export function StageFilters(){
 return <>
  {choices(stages)}
  <optgroup label="Reminders"><option value="due">Follow-up due</option></optgroup>
 </>
}

export function History({entries}:{entries:Entry[]}){
 return <details className="net-history"><summary>Conversation history · {entries.length}</summary>
  {entries.map((e,i)=><div key={i}>
   <strong>{e.status==='followed_up'?'Follow-up sent':stages[e.status]||e.status}</strong>
   <small>{e.method&&methods[e.method]+' · '}{stamp(e.created_at)}</small>
   {e.subject&&<b>{e.subject}</b>}{e.message&&<p>{e.message}</p>}
  </div>)}
 </details>
}

function Results({data}:{data:Stats}){
 const [group,setGroup]=useState('affiliation');
 return <div className="modal-body net-results">
  <p>All time · {Math.round(data.response_rate)}% response rate</p>
  <p>Ready shows people awaiting first outreach. The other totals count people across all sessions. A reply counts once, and a scheduled or completed meeting also counts as a conversation.</p>
  <dl>{[['Conversations arranged',data.conversations],['Completed',data.completed],['Referrals or opportunities',data.opportunities]].map(([k,n])=>
   <div key={k}><dt>{k}</dt><dd>{n}</dd></div>)}</dl>
  <label>Compare response rates by<select value={group} onChange={e=>setGroup(e.target.value)}>
   {choices({affiliation:'Affiliation',category:'Profession',method:'Contact method',score:'Score range'})}</select></label>
  <dl>{data.breakdown[group]?.map(r=><div key={r.label}><dt>{methods[r.label as Method]||r.label}</dt>
   <dd>{r.replied} / {r.total} · {Math.round(r.replied*100/(r.total||1))}%</dd></div>)}</dl>
  {!data.breakdown[group]?.length&&<p>Mark an outreach message as sent to start tracking replies.</p>}
  {data.recommendation&&<p>{data.recommendation}</p>}
 </div>
}

function Overview({data,busy,action,results}:{data:Directory,busy:boolean,action:(name:string)=>void,results:()=>void}){
 const {analytics:a,session:s,replenish}=data;
 const active=s&&s.state!=='finished',paused=s?.state==='paused';
 return <section className="panel net-overview" aria-label="Networking overview">
  <div className="net-summary">
   <dl>{[['Ready',a.ready],['Contacted',a.contacted],['Replied',a.replied],['Conversations',a.conversations]].map(([label,n])=>
    <div key={label}><dt>{label}</dt><dd>{n}</dd></div>)}</dl>
   <div className="net-actions">
    <button className="icon" aria-label="Outreach results" title="Outreach results" onClick={results}><BarChart3 size={18}/></button>
    {active?<button className={paused?'primary':'subtle'} disabled={busy} onClick={()=>action(paused?'resume':'pause')}>
      {paused?<Play size={15}/>:<Pause size={15}/>}{paused?'Resume':'Pause'}</button>:
     <button className="primary" disabled={busy} onClick={()=>action('start')}><UserPlus size={17}/>{s?'Find another 50':'Find 50 people'}</button>}
   </div>
  </div>
  {active&&<div className="net-progress" role="status">
   <strong>{paused?'Paused':'Finding your next '+s.goal+' connections'}</strong>
   {s.discovered!==s.graded&&<span>{s.discovered} discovered</span>}
   <span>{s.graded} graded</span>
   {s.confirmed!==s.prepared&&<span>{s.confirmed} reachable</span>}
   <strong>{s.prepared} / {s.goal} prepared</strong>
   {paused&&<button className="text-button muted" title="Keep prepared people and end this search" disabled={busy} onClick={()=>action('finish')}>End search</button>}
  </div>}
  {(s?.reason||(!active&&replenish>0)||!!s?.failed)&&<div className="net-progress">
   {s?.reason&&<span>{s.reason}</span>}{!!s?.failed&&<span>{s.failed} unresolved</span>}
   {!active&&replenish>0&&<button className="text-button" disabled={busy} onClick={()=>action('replenish')}><RefreshCw size={14}/>Replenish skipped ({replenish})</button>}
  </div>}
 </section>
}

function Badges({person}:{person:Row}){
 return <span className="net-badges">{person.affiliations.map(item=><span key={item}>{item}</span>)}</span>
}

export function Networking({api,pid,openJob,Modal}:{api:API,pid?:string,openJob:(id:string)=>void,Modal:React.ComponentType<any>}){
 const [data,setData]=useState<Directory>(),[person,setPerson]=useState<Person>(),[filters,setFilters]=useState(defaults);
 const [more,setMore]=useState(false),[results,setResults]=useState(false),[busy,setBusy]=useState(false);
 const [reload,refresh]=useState(0),[retry,retryDetail]=useState(0);
 const [error,setError]=useState(''),[problem,setProblem]=useState('');
 const list=useRef<HTMLElement>(null),current=useRef(pid),writes=useRef(new Map<string,Promise<Person>>());
 current.current=pid;
 const filterCount=[filters.affiliation,filters.method,filters.category,filters.session].filter(Boolean).length;
 const params=new URLSearchParams({...filters,offset:String(filters.offset),limit:String(size)}).toString();
 const selected=data?.items.find(row=>row.id===pid);
 const mobileScroll=useRef(0);
 useLayoutEffect(()=>{
  const region=list.current;
  if(!region)return;
  if(matchMedia('(max-width:900px)').matches){
   if(!pid)window.scrollTo(0,mobileScroll.current);
  }else{
   const row=region.querySelector('.net-row[aria-pressed=true]');
   if(row)row.scrollIntoView({block:'nearest'});
  }
 },[pid]);
 const [search,setSearch]=useState('');
 useEffect(()=>{
  if(search.trim()===filters.search)return;
  const timer=setTimeout(()=>setFilters(v=>({...v,search:search.trim(),offset:0})),180);
  return ()=>clearTimeout(timer)
 },[search,filters.search]);
 useEffect(()=>{
  const controller=new AbortController();
  let timer:number,loading=false;
  async function read(){
   if(loading||document.hidden)return;
   loading=true;
   clearTimeout(timer);
   try{
    const rows:Directory=await api('/networking?'+params,'GET',undefined,AbortSignal.any([controller.signal,AbortSignal.timeout(12000)]));
    if(controller.signal.aborted)return;
    if(filters.offset&&filters.offset>=rows.total){setFilters(v=>({...v,offset:Math.max(0,v.offset-size)}));return}
    setData(rows);setError('');
    if(rows.session?.state==='running'||rows.analytics.contacted)timer=window.setTimeout(read,rows.session?.state==='running'?4000:60000)
   }catch(e){if(!controller.signal.aborted)setError((e as Error).message)}
   finally{loading=false}
  }
  timer=window.setTimeout(read,0);
  document.addEventListener('visibilitychange',read);
  return ()=>{clearTimeout(timer);controller.abort();document.removeEventListener('visibilitychange',read)}
 },[params,reload]);
 useEffect(()=>{if(list.current)list.current.scrollTop=0},[params]);
 useEffect(()=>{
  const controller=new AbortController();
  setProblem('');
  if(pid){
   const opening=async()=>{
    await writes.current.get(pid)?.catch(()=>{});
    if(controller.signal.aborted)return;
    try{
     const p=await api('/networking/'+pid,'GET',undefined,AbortSignal.any([controller.signal,AbortSignal.timeout(10000)]));
     if(!controller.signal.aborted)setPerson(p);
    }catch(e){if(!controller.signal.aborted)setProblem((e as Error).message)}
   };
   void opening();
  }else setPerson(undefined);
  return ()=>controller.abort()
 },[pid,retry]);
 useEffect(()=>{
  if(!pid||person?.id!==pid)return;
  const leftDueFilter=!selected&&filters.status==='due'&&person.due_at;
  if(leftDueFilter||selected&&(person.status!==selected.status||person.due_at!==selected.due_at))retryDetail(v=>v+1)
 },[selected?.status,selected?.due_at]);
 async function session(action:string){
  setBusy(true);setError('');
  try{
   await api('/networking/session','POST',{action},AbortSignal.timeout(15000));
   refresh(v=>v+1);
  }catch(e){setError((e as Error).message)}
  finally{setBusy(false)}
 }
 function update(change:Partial<typeof defaults>){
  setFilters(v=>({...v,offset:0,...change}));
  if(pid)go();
 }
 function next(skipCurrent=false){
  if(!data)return;
  const i=data.items.findIndex(r=>r.id===pid),rows=[...data.items.slice(i+1),...data.items.slice(0,Math.max(0,i))];
  const target=skipCurrent?rows.find(r=>r.status==='ready'||due(r)):rows[0];
  go(target?.id)
 }
 function write(id:string,body:Record<string,unknown>,regenerate=false){
  const map=writes.current;
  const save=async()=>{
   const prior=await map.get(id);
   const result=await api('/networking/'+id+(regenerate?'/regenerate':''),regenerate?'POST':'PATCH',
    prior&&!regenerate?{...body,updated_at:prior.updated_at}:body,AbortSignal.timeout(regenerate?155000:12000));
   if(current.current===id)setPerson(result);
   return result;
  }
  const task=save();
  map.set(id,task);
  const done=()=>{if(map.get(id)===task)map.delete(id)};
  task.then(done,done);
  return task;
 }
 return <>
  {error&&<div role="alert" className="inline-error">{error} <button className="text-button" onClick={()=>refresh(n=>n+1)}>Reload</button></div>}
  {!data&&!error&&<p role="status">Loading people…</p>}
  {data&&<>
   <Overview data={data} busy={busy} action={session} results={()=>setResults(true)}/>
   {results&&<Modal title="Outreach results" onClose={()=>setResults(false)}><Results data={data.analytics}/></Modal>}
   <div className="net-filters">
    <label className="net-search"><Search size={17}/><input type="search" maxLength={200} aria-label="Search networking" placeholder="Name, company or role" value={search} onChange={e=>setSearch(e.target.value)}/></label>
    <select aria-label="Conversation filter" value={filters.status} onChange={e=>update({status:e.target.value})}>
     <option value="">Active people</option><option value="all">All statuses</option><StageFilters/></select>
    <select aria-label="Sort people" value={filters.sort} onChange={e=>update({sort:e.target.value})}>
     {choices({score:'Top score',recent:'Newest first',name:'Name A–Z',due:'Follow-up date'})}</select>
    <button className="subtle" aria-expanded={more} onClick={()=>setMore(!more)}><SlidersHorizontal size={16}/>Filters{filterCount?' · '+filterCount:''}</button>
    {data.due>0&&<button className="net-due" onClick={()=>update({status:'due'})}>{data.due} due</button>}
   </div>
   {more&&<div className="net-filters net-extra">
    <select aria-label="Affiliation" value={filters.affiliation} onChange={e=>update({affiliation:e.target.value})}>
     <option value="">Any affiliation</option>{data.affiliations.map(s=><option key={s}>{s}</option>)}</select>
    <select aria-label="Profession" value={filters.category} onChange={e=>update({category:e.target.value})}>
     <option value="">Any profession</option>{data.categories.map(s=><option key={s}>{s}</option>)}</select>
    <select aria-label="Contact method" value={filters.method} onChange={e=>update({method:e.target.value})}>
     <option value="">Any method</option>{choices(methods)}</select>
    <select aria-label="Session" value={filters.session} onChange={e=>update({session:e.target.value})}>
     <option value="">All sessions</option>{data.sessions.map(s=><option key={s.id} value={s.id}>{stamp(s.created_at)}</option>)}</select>
    <button className="text-button" onClick={()=>{setSearch('');update(defaults)}}>Reset</button>
   </div>}
   <div className="net-layout">
    <section ref={list} className="net-list" aria-label="Ranked people">
     {data.items.map(p=><button key={p.id} className="net-row" aria-pressed={p.id===pid} onClick={()=>{if(!pid)mobileScroll.current=window.scrollY;go(p.id)}}>
      <span className="net-score" title="Networking score">{p.score}</span>
      <span className="net-who"><strong>{p.name}</strong><span>{[p.role,p.company].filter(Boolean).join(' · ')}</span></span>
      <Badges person={p}/>
      <span className="net-method">{p.method==='email'?<Mail size={14}/>:<UserPlus size={14}/>}{methods[p.method]}</span>
      <span className={'net-status '+p.status}>{stages[p.status]}{due(p)&&<span className="net-due">Follow-up due</span>}</span>
     </button>)}
     {!data.total&&<div className="empty"><Users size={26}/><h3>{filterCount||filters.status||filters.search?'No matching people':!data.session?'Meet people who build what interests you':'No people ready yet'}</h3>
      <p>{filterCount||filters.status||filters.search?'Try another search or filter.':!data.session?'Find up to 50 people with researched drafts. You decide what to send.':data.session.state==='running'?'People appear as soon as their drafts are ready.':data.session.state==='paused'?'Resume the search to keep preparing introductions.':'Your next session will look for more matches.'}</p></div>}
     {data.total>size&&<div className="net-pages">
      <span>{filters.offset+1}–{filters.offset+data.items.length} of {data.total}</span>
      <button className="icon" aria-label="Previous page" disabled={!filters.offset} onClick={()=>update({offset:filters.offset-size})}><ChevronLeft size={17}/></button>
      <button className="icon" aria-label="Next page" disabled={filters.offset+size>=data.total} onClick={()=>update({offset:filters.offset+size})}><ChevronRight size={17}/></button>
     </div>}
    </section>
    {pid&&(problem?<div role="alert" className="inline-error">{problem} <button className="text-button" onClick={()=>retryDetail(n=>n+1)}>Retry</button> <a href="#people">Back</a></div>:
     person?.id===pid?<Profile key={pid} person={person} openJob={openJob} write={write} next={next} reload={()=>refresh(n=>n+1)}/>:
     <div role="status" className="panel">Opening profile…</div>)}
   </div>
  </>}
 </>
}

function Profile({person:p,openJob,write,next,reload}:{person:Person,openJob:(id:string)=>void,
 write:(id:string,body:Record<string,unknown>,regenerate?:boolean)=>Promise<Person>,next:(advance?:boolean)=>void,reload:()=>void}){
 const [draft,setDraft]=useState<Drafts>(p),[busy,setBusy]=useState(false),[error,setError]=useState(''),[note,setNote]=useState('');
 const [alternate,setAlternate]=useState(false),[preview,setPreview]=useState(false);
 const previous=p.history.find(e=>e.status==='contacted')?.method||p.method;

 const panel=useRef<HTMLElement>(null),pending=useRef<Partial<Drafts>>({}),timer=useRef(0);
 const ready=p.status==='ready',following=p.status==='contacted'&&!!p.due_at;
 const editable=ready||following,follow=following||preview;
 const field=follow?'followup':alternate||p.method==='connect'?'linkedin':'initial';
 const text=draft[field];
 const method=following?(previous==='connect'?'direct':previous):alternate&&p.linkedin_method?p.linkedin_method:p.method;
 const isEmail=method==='email'&&!!p.email_contact?.address;
 const linked=/^https:\/\/(?:www\.)?linkedin\.com\/in\//i.test(p.url);
 const canMark=!!text.trim()&&(ready&&!preview||following&&due(p));

 const path=isEmail?'mailto:'+p.email_contact?.address+'?'+new URLSearchParams({subject:draft.subject,body:text}).toString().replaceAll('+','%20'):p.url;
 const live=useRef(true);
 const version=useRef(p.updated_at);
 useEffect(()=>{
  live.current=true;
  panel.current?.focus({preventScroll:true});
  if(matchMedia('(max-width:900px)').matches)panel.current?.scrollIntoView({block:'start'});
  const hide=()=>{if(document.hidden)void save()};
  document.addEventListener('visibilitychange',hide);
  return ()=>{live.current=false;document.removeEventListener('visibilitychange',hide);void save()}
 },[]);
 useEffect(()=>{if(note){const t=setTimeout(()=>setNote(''),2200);return ()=>clearTimeout(t)}},[note]);
 function edit(k:keyof Drafts,v:string){
  setDraft(prev=>({...prev,[k]:v}));
  pending.current[k]=v;
  clearTimeout(timer.current);setNote('');
  timer.current=window.setTimeout(()=>void save(),600);
 }
 async function save(status?:string,regenerate=false){
  clearTimeout(timer.current);
  const edits=pending.current;
  if(!status&&!regenerate&&!Object.keys(edits).length)return;
  pending.current={};
  const marking=status==='contacted'||status==='followed_up';
  if(status||regenerate)setBusy(true);
  setError('');
  try{
   let result:Person;
   if(!regenerate||Object.keys(edits).length){
    result=await write(p.id,{...edits,updated_at:version.current,...(status?{status}:{}),
     ...(marking?{message:text,method,...(isEmail?{subject:draft.subject}:{})}:{})});
    version.current=result.updated_at;
   }
   if(regenerate){
    result=await write(p.id,{},true);
    version.current=result.updated_at;
    setDraft(result);
   }
   if(status){
    reload();
    if(live.current&&(marking||status==='skipped'))next(true);
   }else if(live.current)setNote(regenerate?'Drafts refreshed':'Saved');
  }catch(e){
   pending.current={...edits,...pending.current};
   setError((e as Error).message);
  }finally{setBusy(false)}
 }
 async function copy(){
  try{await navigator.clipboard.writeText(text);setNote('Copied')}
  catch{setError('Select the message and copy it manually.')}
 }
 return <section className="panel net-profile" onKeyDown={e=>{if(e.key==='Escape'&&!busy&&e.target instanceof HTMLElement&&!e.target.matches('select'))go()}} aria-label={'Networking profile: '+p.name} tabIndex={-1} ref={panel}>
  <header><span className="net-score">{p.score}</span>
   <div><h2>{p.name}</h2><p>{[p.role,p.company].filter(Boolean).join(' · ')}</p></div>
   <button className="icon" title="Next person" aria-label="Next person" onClick={()=>next()} disabled={busy}><ChevronRight size={18}/></button>
   <a href="#people" aria-label="Close profile" className="icon"><X size={18}/></a>
  </header>
  <div className="net-meta">
   <a href={p.url} target="_blank" rel="noreferrer">{linked?'Open LinkedIn':'View profile'} <ArrowUpRight size={14}/></a>
   <Badges person={p}/>
   <StageSelect label="Update conversation" current={p.status} busy={busy} change={save} canContact={canMark}/>
  </div>
  <p className="net-why"><strong>Why reach out</strong> {p.why}</p>
  {p.method==='email'&&p.email_contact?.address&&<div className="net-email"><strong>{p.email_contact.address}</strong>
    <a href={p.email_contact.source_url} target="_blank" rel="noreferrer">Published address <ArrowUpRight size={13}/></a>
    <small>Delivery unverified</small></div>}
  {error&&<p role="alert" className="inline-error">{error} {Object.keys(pending.current).length>0&&<button className="text-button" onClick={()=>save()}>Retry save</button>}</p>}
  {editable&&<section className="net-editor">
   <div className="net-actions">
    {ready?<><button className={!preview?'selected':''} aria-pressed={!preview} onClick={()=>setPreview(false)}>Initial message</button>
      <button className={preview?'selected':''} aria-pressed={preview} onClick={()=>setPreview(true)}>Follow-up</button></>:
     <strong>{reminder(p)}</strong>}
    {ready&&<button className="icon" title="Regenerate drafts" aria-label="Regenerate drafts" disabled={busy} onClick={()=>save(undefined,true)}><RefreshCw size={15}/></button>}
   </div>
   {ready&&!preview&&linked&&p.method==='email'&&p.linkedin_method&&p.linkedin?
    <select aria-label="Draft channel" value={method} onChange={e=>setAlternate(e.target.value!=='email')}>
     <option value="email">Email</option><option value={p.linkedin_method}>{methods[p.linkedin_method]}</option></select>:
    <small>{following&&previous==='connect'?'LinkedIn message · Only after they accept your invitation':methods[method]}</small>}
   {isEmail&&<input aria-label="Email subject" value={draft.subject} disabled={busy} maxLength={200} onChange={e=>edit('subject',e.target.value)}/>}
   <textarea aria-label={follow?'Follow-up draft':'Initial outreach draft'} disabled={busy} rows={6} value={text} maxLength={field==='linkedin'?200:4000} onChange={e=>edit(field,e.target.value)}/>
   {field==='linkedin'&&<small>{text.length} / 200</small>}
   <div className="net-actions">
    <button className="subtle" disabled={!text.trim()||busy} onClick={copy}><Copy size={15}/>Copy message</button>
    {isEmail&&<a href={path}><Mail size={15}/>Open email</a>}
    {ready&&<button className="text-button muted" disabled={busy} onClick={()=>save('skipped')}>Skip</button>}
    {canMark&&<button className="primary" disabled={busy} onClick={()=>save(ready?'contacted':'followed_up')}><Check size={16}/>{ready?'Mark contacted':'Mark follow-up sent'}</button>}
   </div>
   <small>{canMark?'Send it yourself first. Marking it records the message above.':preview?'Prepared in case there’s no reply.':'Only follow up if there’s no reply.'}</small>
  </section>}
  {p.history.length>0&&<History entries={p.history}/>}
  {p.jobs.length>0&&<details><summary>Related applications · {p.jobs.length}</summary>
   {p.jobs.map(j=><button key={j.id} className="text-button" onClick={()=>openJob(j.id)}>{j.company} · {j.title}<ArrowUpRight size={14}/></button>)}</details>}
  <details><summary>Research sources · {p.sources.length}</summary>
   {p.sources.map((s,i)=><div key={i}><a target="_blank" rel="noreferrer" href={s.url}>{s.url}<ArrowUpRight size={13}/></a>{s.quote&&<p>{s.quote}</p>}</div>)}</details>
  <details><summary>Personal notes</summary>
   <textarea aria-label="Personal notes" disabled={busy} rows={4} maxLength={10000} value={draft.notes} onChange={e=>edit('notes',e.target.value)}/></details>
  <small role="status" className="net-feedback">{busy?'Saving…':note}</small>
 </section>
}
