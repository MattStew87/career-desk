import {GraduationCap, UsersRound, UserRoundCheck, ExternalLink} from 'lucide-react';
import React,{useEffect,useState} from 'react';
type Props={state:any;api:any;act:any;openJob?:any};
export function ResearchAccess({state,api,act,always=false}:Props&{always?:boolean}){
 const [busy,setBusy]=useState(false);const data=state.networking||{};const connections=data.connections||[];
 const status=(c:any)=>{
   if(data.browser_mode==='manual')return 'check pending';
   if(data.error||!c?.last_checked||Date.now()/1000-c.last_checked>3900)return 'not verified';
   return c.state==='unavailable'?'not verified':c.state.replaceAll('_',' ');
 };
 const issues=['linkedin','indeed'].filter(site=>status(connections.find((c:any)=>c.site===site))==='sign in needed');
 const manual=data.browser_mode==='manual';
 async function open(){
   const tab=window.open('about:blank','career-research');
   if(!tab){
     await act(async()=>{throw new Error('Allow pop-ups for Career Desk to open the sign-in browser.')},'');
     return;
   }
   setBusy(true);
   try{
     const result=await act(()=>api('/research/manual','POST'),'');
     if(result)tab.location.href=result.url;
     else tab.close();
   }finally{setBusy(false)}
 }
 async function check(){
   setBusy(true);
   try{
     await act(async()=>{
       const result=await api('/research/check','POST');
       if(!result.connections?.length)throw new Error('The research browser could not be checked.');
       const complete=['linkedin','indeed'].every(site=>result.connections.some((c:any)=>c.site===site&&c.state==='connected'));
       return {message:complete?'LinkedIn and Indeed verified.':'Check the account statuses for details.'}
     },'Sign-in check completed');
   }finally{setBusy(false)}
 }
 if(!always&&!issues.length&&!manual)return null;
 return <section className={always?'settings-card account-access':'access-strip'} aria-label="Research account access">
   <div>
     {always&&<h2>LinkedIn and Indeed</h2>}
     <div className="account-status">
       {['linkedin','indeed'].map(site=>{
         const account=connections.find((c:any)=>c.site===site);
         const label=status(account);
         return <span className={'badge connection-state '+label.replaceAll(' ','_')} key={site}
           title={!manual&&account?.last_checked?'Last checked '+new Date(account.last_checked*1000).toLocaleString():undefined}>
           {site==='linkedin'?'LinkedIn':'Indeed'} · {label}
         </span>
       })}
     </div>
     {manual?<p>Sign in on Pine, then select “I’m signed back in” to resume research.</p>:
       data.error?<p>{data.error}</p>:always&&<p>Open the shared browser to sign in to either site. A check verifies both accounts.</p>}
   </div>
   <div className="page-actions">
     <button className="subtle" disabled={busy} onClick={open}>Open browser <ExternalLink size={15}/></button>
     <button className={manual?'primary':'subtle'} disabled={busy} onClick={check}>{busy?'Please wait…':manual?'I’m signed back in':'Check connections'}</button>
   </div>
 </section>
}
export {People} from './PeopleWorkspace';
export function JobNetworking({job,api,act,onClose}:any){
 const data=job.networking;if(!data?.research)return null;const r=data.research;
 const change=(action:'release'|'retry',notice:string)=>act(
  ()=>api('/jobs/'+job.id+'/networking/'+action,'POST',{expected_state:r.state}),notice);
 if(data.referral_label)return <section className="detail-section networking-job held"><h3>{data.referral_label}</h3><p>{['skipped','rejected','withdrawn'].includes(job.status)?'This role is not eligible for the referral hold.':r.state==='released'?'You released this referral hold. Normal application checks still apply.':r.state==='awaiting_score'?`Awaiting fit grading. Only roles scoring at least ${data.referral_min_score}/100 enter this referral hold.`:r.state==='below_threshold'?`Below the ${data.referral_min_score}/100 fit threshold. This role cannot be released.`:'Held for your existing referral. No contact research or outreach draft is needed.'}</p>{r.state==='held'&&!['skipped','rejected','withdrawn'].includes(job.status)&&<button className="primary" onClick={()=>change('release','Referral hold released. Application checks still apply.')}>Release referral hold</button>}</section>;
 if(!data.can_research&&!data.can_view_contacts)return null;
 if(!data.people.length&&['released','no_contact'].includes(r.state))return null;
 const label:any={pending:'Contact search queued',searching:'Finding contacts',blocked:'Contact research needs attention',held:'Networking hold',no_contact:'No suitable contact found',released:'Networking hold released'};
 const active=job.submission_state==='none'&&!['skipped','withdrawn','rejected'].includes(job.status);
 const research=job.workflow_group==='finding_contacts';
 const canRetry=r.state==='blocked'||(r.state==='pending'&&job.daily&&!job.in_batch);
 const assessment=job.fit?.networking;
 const reason=r.reason||(data.paused?'Applications are paused, so contact research is queued.':
  data.browser_mode==='manual'?'Finish browser sign-in to allow contact research.':'Contact research runs before the application continues.');
 return <section className={"detail-section networking-job "+r.state}>
  <h3>{label[r.state]||r.state}</h3>
  {assessment?<p className="networking-score"><strong>Networking {assessment.score}/100</strong> · {assessment.reason}</p>:
   ['held','pending','searching','blocked'].includes(r.state)&&<p className="networking-score">Networking score pending</p>}
  {!(assessment&&r.reason?.startsWith('Networking score '))&&<p>{reason}</p>}
  {data.people.map((p:any)=><p key={p.id}>
   <a href={"#people/job/"+job.id+"/"+p.id} onClick={onClose}>{p.name} →</a> · {p.role}{p.priority&&<> · Priority {p.priority}</>}
   <br/><small>{p.jobs.find((j:any)=>j.id===job.id)?.reason||p.reason}</small>
  </p>)}
  {job.tasks?.some((t:any)=>t.kind==='browser'&&t.details?.question)&&<p>The application also has an unanswered question below. Answering it does not release the networking hold.</p>}
  <div className="button-row">
   {data.can_view_contacts&&<a className="button subtle" href={"#people/job/"+job.id} onClick={onClose}>View job contacts</a>}
   {active&&data.can_research&&research&&canRetry&&
    <button className="primary" onClick={()=>change('retry','Contact research queued')}>Try again</button>}
   {active&&!['no_contact','released'].includes(r.state)&&
    <button className={research&&canRetry?'subtle':'primary'} onClick={()=>change('release',research?'Contact research skipped':'Networking hold released')}>
     {r.state==='held'?(job.daily?'Release networking hold':'Continue application'):'Apply without networking'}
    </button>}
   {active&&data.can_research&&!research&&(!job.daily||job.in_batch)&&
    <button className="subtle" onClick={()=>change('retry','Contact research queued')}>Find another contact</button>}
  </div>
 </section>
}
export function NetworkingSettings({state,api,act}:Props){
 const [form,setForm]=useState<any>(state.networking?.settings||{});
 const fields:any={min_job_score:'Minimum networking score',job_people:'Contacts per job',job_pages:'Research pages per job',job_seconds:'Seconds per job',reminder_days:'Referral reminder after days'};
 const school=form.alumni_school?.trim();
 return <div className="settings-stack">
   <form className="settings-stack" onSubmit={e=>{e.preventDefault();act(()=>api('/research/settings','PUT',form),'Networking settings saved')}}>
     <section className="settings-card network-order">
       <h2>Who to look for</h2>
       <div><UserRoundCheck/><span><strong>Hiring manager</strong>Look for evidence that they hire for this opening.</span></div>
       <div><GraduationCap/><span><strong>{school?school+' alumni':'Alumni'}</strong>Prioritize people doing related work.</span></div>
       <div><UsersRound/><span><strong>Team members and recruiters</strong>Look for a direct connection to the role.</span></div>
       <label>Prioritize alumni of<input value={form.alumni_school||''} placeholder="School or university" maxLength={120} onChange={e=>setForm({...form,alumni_school:e.target.value})}/></label>
     </section>
     <section className="settings-card">
       <h2>Research limits</h2>
       <div className="form-grid">{Object.entries(fields).map(([k,label]:any)=><label key={k}>{label}
         <input type="number" min={k==='job_seconds'?30:1} max={({min_job_score:100,job_people:5,job_pages:50,job_seconds:900,reminder_days:60} as any)[k]}
           value={form[k]} onChange={e=>setForm({...form,[k]:Number(e.target.value)})}/>
       </label>)}</div>
       <label className="check-label"><input type="checkbox" checked={form.sign_in_alerts} onChange={e=>setForm({...form,sign_in_alerts:e.target.checked})}/>Immediate Telegram sign-in alerts</label>
       <button className="primary" type="submit">Save networking settings</button>
     </section>
   </form>
   <ResearchAccess state={state} api={api} act={act} always/>
   <details className="settings-card"><summary>Listings needing an employer link</summary>
     {state.networking?.listings?.length?state.networking.listings.map((l:any)=><p key={l.url}><a href={l.url} target="_blank" rel="noreferrer">{l.title}</a> · {l.source}</p>):<p>No unresolved listings.</p>}
   </details>
   <details className="settings-card"><summary>Recent research</summary>
     {state.networking?.runs?.map((r:any)=><div className="answer-item" key={r.id}>
       <strong>{r.company?r.company+' · '+r.title:r.run_key.startsWith('jobs:')?'Job discovery':'Job contacts'}</strong>
       <p>{r.state} · {r.pages} pages · {r.calls} model calls · {r.people} new people</p>
       {r.error&&<small>{r.error}</small>}
     </div>)}
   </details>
 </div>
}
