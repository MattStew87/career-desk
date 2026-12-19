import React,{useEffect,useRef,useState} from 'react';
import {ArrowLeft,ArrowUpRight,Copy,RefreshCw,LoaderCircle,X,ChevronDown} from 'lucide-react';

const labels:Record<string,string>={to_contact:'To contact',contacted:'Contacted',replied:'Replied',conversation:'Conversation',referral:'Referral',closed:'Closed'};

function OutreachDraft({person,jobId,api,act}:any){
 const [text,setText]=useState(person.drafts?.[jobId]||''),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const alive=useRef(true);
 async function generate(refresh=false){
  setBusy(true);setError('');
  try{const result=await api('/people/'+person.id+'/draft','POST',{job_id:jobId||null,refresh});if(alive.current)setText(result.text)}
  catch(e){if(alive.current)setError((e as Error).message)}
  finally{if(alive.current)setBusy(false)}
 }
 useEffect(()=>{alive.current=true;if(!text)generate();return()=>{alive.current=false}},[]);
 return <section className="outreach-draft" aria-label="Suggested outreach">
  <div className="outreach-heading"><h3>Conversation starter</h3><span>Draft only</span></div>
  {busy&&!text?<div className="outreach-loading" role="status"><LoaderCircle size={17} className="spin"/> Preparing a personal draft…</div>:<textarea aria-label="Message draft" rows={6} readOnly={busy} value={text} placeholder="Your draft will appear here." onChange={e=>setText(e.target.value)}/>}
  {error&&<p role="alert" className="inline-error">{error}</p>}
  <div className="outreach-actions"><button className="primary small" disabled={!text||busy} onClick={()=>act(()=>navigator.clipboard.writeText(text).then(()=>({ok:true})),'Copied. Ready for you to send.')}><Copy size={15}/> Copy message</button><button className="text-button" disabled={busy} onClick={()=>generate(true)}><RefreshCw size={14} className={busy?'spin':''}/>{busy?'Writing…':text?'Rewrite':'Try again'}</button></div>
 </section>
}

export function People({state,api,act,openJob,route='people'}:any){
 const [,view,routeId,routePerson]=route.split('/');
 const group=view==='history'?'history':'jobs',jobId=view==='job'?routeId:'',personId=view==='job'?routePerson:['history','person'].includes(view)?routeId:'';
 const [search,setSearch]=useState(''),[listLoading,setListLoading]=useState(true),[listError,setListError]=useState('');
 const [rows,setRows]=useState<any[]>([]),[q,setQ]=useState(''),[status,setStatus]=useState(''),[selected,setSelected]=useState<any>(null),[notes,setNotes]=useState(''),[link,setLink]=useState(''),[noteOpen,setNoteOpen]=useState(false),[busy,setBusy]=useState(false),[loading,setLoading]=useState(false),[detailError,setDetailError]=useState('');
 const detail=useRef<HTMLElement>(null);
 const focusJob=rows[0]?.jobs.find((j:any)=>j.id===jobId);
 const visible=rows.filter(p=>(!jobId||p.jobs.some((j:any)=>j.id===jobId))&&(!status||p.status===status));
 if(jobId)visible.sort((a,b)=>(a.jobs.find((j:any)=>j.id===jobId)?.priority||6)-(b.jobs.find((j:any)=>j.id===jobId)?.priority||6));
 const school=selected?.sources.find((s:any)=>s.school_evidence)?.school;
 const draftJob=selected?.jobs.find((j:any)=>j.id===link)?.id||selected?.jobs[0]?.id||null;
 const base=jobId?'people/job/'+jobId:group==='history'?'people/history':'people';
 const destination=(pid:string)=>jobId?base+'/'+pid:group!=='jobs'?base+'/'+pid:'people/person/'+pid;
 const [reload,setReload]=useState(0),[retry,setRetry]=useState(0);
 const currentRoute=useRef(route);
 currentRoute.current=route;
 useEffect(()=>{const timer=setTimeout(()=>setSearch(q),150);return()=>clearTimeout(timer)},[q]);
 useEffect(()=>{const controller=new AbortController();setListLoading(true);setListError('');api('/people?'+new URLSearchParams({group,q:search,...(jobId?{job_id:jobId}:{})}),'GET',undefined,controller.signal).then((r:any)=>{if(!controller.signal.aborted)setRows(r)}).catch((e:Error)=>{if(!controller.signal.aborted)setListError(e.message)}).finally(()=>{if(!controller.signal.aborted)setListLoading(false)});return()=>controller.abort()},[group,jobId,search,state.activity?.[0]?.id,reload]);
 useEffect(()=>{setQ('');setSearch('');setStatus('');setRows([])},[group,jobId]);
 useEffect(()=>{
  const controller=new AbortController();setSelected(null);setDetailError('');setNotes('');setNoteOpen(false);setLink('');
  if(!personId){setLoading(false);return}
  setLoading(true);
  const timer=setTimeout(()=>{controller.abort();setLoading(false);setDetailError('Opening this contact took too long.')},10000);
  api('/people/'+personId,'GET',undefined,controller.signal).then((p:any)=>{
   if(controller.signal.aborted)return;
   if(jobId&&!p.jobs.some((j:any)=>j.id===jobId))throw new Error('This person is not linked to that job.');
   setSelected(p);setNotes(p.notes);setNoteOpen(Boolean(p.notes));setLink(jobId||p.jobs[0]?.id||'');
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
 return <div className={'people-workspace'+(personId?' viewing-person':'')}>{listError&&<p role="alert" className="inline-error">{listError}</p>}{listLoading&&<p role="status" className="helper">Loading contacts…</p>}<h1 className="sr-only">People</h1>
  <div className="attention-tabs people-tabs" role="tablist" aria-label="People groups">{[['jobs','Job contacts'],['history','Past job contacts']].map(([id,label])=><button role="tab" data-group={id} aria-selected={id===group} key={id} className={id===group?'active':''} onClick={()=>{location.hash=id==='jobs'?'people':'people/'+id;setQ('');setSearch('');setStatus('');setRows([])}}>{label}</button>)}</div>
  {group==='history'&&<p className="helper">Only job contacts you have marked Closed.</p>}
  {jobId&&<div className="people-job-focus"><div><small>Contacts for this application</small><strong>{focusJob?focusJob.company+' · '+focusJob.title:listLoading?'Loading application…':'Linked application'}</strong></div><a href="#people"><ArrowLeft size={14}/> All job contacts</a></div>}
  <div className="form-grid people-filters"><label>Search people<input type="search" value={q} onChange={e=>setQ(e.target.value)} placeholder="Name, company, or role"/></label><label>Conversation status<select aria-label="Filter by conversation status" value={status} onChange={e=>setStatus(e.target.value)}><option value="">All statuses</option>{Object.entries(labels).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label></div>
  <div className="people-layout"><section aria-label="People list">{visible.map(p=>{
   const relation=p.jobs.find((j:any)=>j.id===jobId),priority=relation?.priority||p.priority||(group==='jobs'?Math.min(...p.jobs.map((j:any)=>j.priority||6)):6);
   return <button className={'person-card panel '+group+' '+(selected?.id===p.id?'selected':'')} key={p.id} onClick={()=>{location.hash=destination(p.id)}}><div className="person-card-heading"><strong>{p.name}</strong>{priority<6&&<span className="badge">Priority {priority}</span>}</div><span>{[p.role,p.company].filter(Boolean).join(' · ')}</span><div className="contact-footer"><span className={'badge person-status '+p.status}>{labels[p.status]}</span>{!jobId&&p.jobs.length>0&&<small>{p.jobs.length} linked {p.jobs.length===1?'job':'jobs'}</small>}</div></button>
  })}{!visible.length&&<div className="panel empty"><h3>{q||status?'No matching contacts':jobId?'No contacts for this job yet':group==='jobs'?'No job contacts yet':group==='history'?'No closed contacts':'No people found yet'}</h3><p>{group==='jobs'?'Contacts appear after research completes.':'Job contacts appear here when you mark their status Closed.'}</p></div>}</section>
  {loading&&<div className="panel person-detail" role="status">Opening contact…</div>}
  {detailError&&<div className="panel person-detail" role="alert">{detailError} <button className="text-button" onClick={()=>setRetry(n=>n+1)}>Retry</button> <a href={'#'+base}>Back to contacts</a></div>}
  {selected&&<section ref={detail} tabIndex={-1} className="panel person-detail" aria-label={'Contact: '+selected.name}>
   <div className="person-heading"><div><h2>{selected.name}</h2><p>{selected.role} · {selected.company}</p></div><a className="icon" href={'#'+base} aria-label="Close contact"><X size={18}/></a></div>
   <div className="person-meta"><a href={selected.url} target="_blank" rel="noreferrer">View profile <ArrowUpRight size={14}/></a><label className={"conversation-stage "+selected.status}><span className="sr-only">Conversation status</span><span className="stage-dot" aria-hidden="true"/><select aria-label="Conversation status" value={selected.status} disabled={busy} onChange={e=>change(()=>api('/people/'+selected.id,'PATCH',{status:e.target.value}))}>{Object.entries(labels).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select><ChevronDown className="stage-chevron" size={14} aria-hidden="true"/></label></div>
   <section className="person-email" aria-label="Professional email">{selected.email_contact?.state==='found'?<><h3>Professional email</h3><a href={'mailto:'+selected.email_contact.address}>{selected.email_contact.address}</a><p className="helper">Published contact address; delivery is not verified. <a href={selected.email_contact.source_url} target="_blank" rel="noreferrer">View source</a></p></>:<p className="helper">{selected.email_contact?.state==='not_found'?'No public professional email found.':selected.email_contact?.state==='retry'?'Email lookup could not complete; a retry is scheduled.':'Professional email lookup pending.'}</p>}</section>
   <div className="person-angle"><h3>Why reach out</h3>{selected.jobs.find((j:any)=>j.id===draftJob)?.reason||selected.reason}{selected.angle&&<span>{selected.angle}</span>}{school&&<small>{school} · Education listed</small>}</div>
   {group==='jobs'&&selected.jobs.length>1&&<label>Writing about<select aria-label="Draft for job" value={draftJob||''} onChange={e=>{setLink(e.target.value);setNoteOpen(false)}}>{selected.jobs.map((j:any)=><option key={j.id} value={j.id}>{j.company} · {j.title}</option>)}</select></label>}
   {draftJob&&<OutreachDraft key={selected.id+':'+draftJob} person={selected} jobId={draftJob} api={api} act={act}/>}
   <details className="person-note" open={noteOpen} onToggle={e=>setNoteOpen(e.currentTarget.open)}><summary>{selected.notes?'Your note':'Add a note (optional)'}</summary><label className="sr-only" htmlFor="contact-note">Contact note</label><textarea id="contact-note" rows={3} maxLength={10000} value={notes} onChange={e=>setNotes(e.target.value)} placeholder="What you sent, their reply, a referral link, or anything to remember…"/><div className="person-note-actions"><small>Saved here only. Nothing is sent.</small><button className="subtle small" disabled={busy||notes===selected.notes} onClick={()=>change(()=>api('/people/'+selected.id,'PATCH',{notes}),'Note saved')}>Save note</button></div></details>
   {selected.jobs.length>0&&<section className="person-linked-jobs" aria-label="Linked jobs"><h3>Linked applications</h3>{selected.jobs.map((j:any)=><div key={j.id}><button className="text-button" onClick={()=>openJob?.(j.id)}>{j.company} · {j.title}<ArrowUpRight size={14}/></button>{j.referral&&<p className="referral-note">Referral recorded: {j.referral}</p>}</div>)}</section>}

   <details className="person-sources"><summary>Research sources</summary>{selected.sources.map((s:any,i:number)=><blockquote key={i}><a href={s.url} target="_blank" rel="noreferrer">Source · {s.checked_at?new Date(s.checked_at*1000).toLocaleDateString():'Added by you'}</a>{s.quote&&<p>{s.quote}</p>}{s.school_evidence&&<p>{s.school_evidence}</p>}</blockquote>)}</details>
  </section>}
  {!selected&&!loading&&!detailError&&visible.length>0&&<div className="people-placeholder"><h3>Choose a contact</h3><p>See why they’re relevant, get a personal message draft, and track the conversation.</p></div>}
  </div>
 </div>
}
