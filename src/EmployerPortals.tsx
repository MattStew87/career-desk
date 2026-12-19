import React,{useEffect,useState} from 'react';
import {ExternalLink,Plus,X,Check,Globe} from 'lucide-react';
export function EmployerPortals({api,Modal}:any){
 const [open,setOpen]=useState(location.hash==='#applications/portals'),[rows,setRows]=useState<any[]|null>(null),[adding,setAdding]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState('');
 const load=async()=>setRows(await api('/portals'));
 useEffect(()=>{
   const change=()=>setOpen(location.hash==='#applications/portals');
   window.addEventListener('hashchange',change);
   return()=>window.removeEventListener('hashchange',change)
 },[]);
 useEffect(()=>{
   if(!open)return;
   const controller=new AbortController();
   setRows(null);setError('');
   api('/portals','GET',undefined,controller.signal).then((items:any[])=>{
     if(!controller.signal.aborted)setRows(items)
   }).catch((e:Error)=>{if(!controller.signal.aborted)setError(e.message)});
   return()=>controller.abort();
 },[open]);
 async function action(work:()=>Promise<any>){setBusy(true);setError('');try{await work();await load();return true}catch(e:any){setError(e.message);return false}finally{setBusy(false)}}
 function close(){setOpen(false);setAdding(false);if(location.hash==='#applications/portals')location.hash='applications'}
 return <><button className="subtle" onClick={()=>setOpen(true)}><ExternalLink size={16}/>Employer portals</button>{open&&<Modal title="Employer portals" onClose={close}><div className="modal-body employer-portals">
  <div className="portal-heading">
    <div><h3>Saved portals</h3><p>Open a portal to check for updates, then mark it checked. You’ll get one daily reminder for due checks.</p></div>
    {!adding&&<button className="primary" onClick={()=>setAdding(true)}><Plus size={15}/>Add portal</button>}
  </div>
  {adding&&<form className="portal-add" onSubmit={async e=>{e.preventDefault();const data=new FormData(e.currentTarget);if(await action(()=>api('/portals','POST',{company:data.get('company'),url:data.get('url')})))setAdding(false)}}><label>Employer<input name="company" required maxLength={200} autoFocus/></label><label>Candidate portal URL<input name="url" type="url" required placeholder="https://…"/></label><div className="form-actions"><button type="button" className="subtle" onClick={()=>setAdding(false)}>Cancel</button><button className="primary" disabled={busy}>Add portal</button></div></form>}
  {error&&<p role="alert" className="inline-error">{error}</p>}
  {!rows?(!error&&<p role="status">Loading portals…</p>):rows.length===0?<p>No candidate portals saved yet. Add a link that shows your application status, rather than a public job listing.</p>:<ul className="portal-list">{rows.map(p=><li key={p.id}>
   <span className="completion-icon"><Globe size={19}/></span>
   <div className="portal-description"><strong>{p.company}</strong><small>{new URL(p.url).hostname}</small><small>{p.last_checked?'Checked '+new Date(p.last_checked*1000).toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'}):'Not checked yet'}{p.due&&<span className="portal-due">Check due</span>}</small></div>
   <div className="portal-actions"><a className="button subtle" href={p.url} target="_blank" rel="noreferrer">Open<ExternalLink size={14}/></a><button className="subtle" disabled={busy} onClick={()=>action(()=>api('/portals/'+p.id+'/checked','POST'))}><Check size={14}/>Checked</button><button className="icon" disabled={busy} aria-label={'Remove '+p.company+' portal'} title="Remove portal" onClick={()=>action(()=>api('/portals/'+p.id,'DELETE'))}><X size={15}/></button></div>
  </li>)}</ul>}
 </div></Modal>}</>
}
