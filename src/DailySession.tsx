import {useState} from 'react';
import {ArrowRight, Check, ExternalLink, Pause, Play, Search} from 'lucide-react';
import './daily.css';

type Item = {
  id:string; title:string; company:string; location:string; score:number; bonus:number;
  summary:string; status:string; date_source:string; date:number; url:string; stage:string;
};
type Batch = {
  id:string|null; state:'idle'|'searching'|'review'|'applying'|'finished'; items:Item[];
  today:boolean; day:string; reason:string; failures:number; sources?:{checked:number;errors:number};
  searched:number; graded:number; shortlisted:number; selected:number; attempted:number; confirmed:number; blocked:number;
};
type Props = {
  batch:Batch; paused:boolean; busy:boolean; openJob:(id:string)=>void;
  run:(name:string,ids?:string[])=>void;
};

const shortDate=(stamp:number)=>new Date(stamp*1000).toLocaleDateString('en-US',{month:'short',day:'numeric',timeZone:'America/New_York'});
const labels:Record<string,string>={needs_input:'Needs answer',agent_issue:'Agent issue',unconfirmed:'Unconfirmed',networking_saic:'Networking SAIC',networking_hold:'Networking',review:'Review',ready:'Ready',finding_contacts:'Finding contacts'};

export function DailySession({batch:b,paused,busy,openJob,run}:Props){
  const [removed,setRemoved]=useState<string[]>([]);
  const review=b.state==='review', searching=b.state==='searching',active=searching||b.state==='applying';
  const selected=b.items?.filter(j=>!removed.includes(j.id)).map(j=>j.id)??[];
  const title=active&&paused?(b.reason||'Session paused'):({
    idle:'Find your next 40',searching:'Finding your strongest matches',review:'Review your shortlist',
    applying:'Processing your applications',finished:b.reason
  })[b.state];
  const pending=b.items?.filter(j=>labels[j.stage])??[];
  const numbers=searching||review?
    [['Boards checked',b.sources?.checked],['Candidates',b.searched],['Graded',b.graded],['Shortlisted',b.shortlisted]]:
    [['Selected',b.selected],['Attempts',b.attempted],['Confirmed',b.confirmed],['Need attention',b.blocked]];
  return <section className="panel overview-panel daily" aria-label="Daily session">
    <div className="daily-head">
      <div><small className="overline">{b.id&&!b.today?b.day:'Today'} · Daily session</small>
        <h2 aria-live="polite">{title}</h2>
        {b.state==='idle'&&<p>Search for up to 40 strong matches. Review the list before applications begin.</p>}
        {searching&&<p>Checking enabled sources and grading new roles. No applications will start during search.</p>}
        {review&&<p>Uncheck roles to leave them out. Flagged roles still require a decision before applying.</p>}
        {b.state==='applying'&&<p>Only approved roles can run. You can answer questions while other roles continue.</p>}
      </div>
      <div className="daily-buttons">
        {active&&<button className="subtle" disabled={busy} onClick={()=>run(paused?'resume':'pause')}>
          {paused?<Play size={15}/>:<Pause size={15}/>}{paused?'Resume':'Pause'}</button>}
        {(review||(active&&paused))&&<button disabled={busy} className="text-button" onClick={()=>{
          if(window.confirm('End this batch? Your history and unfinished applications will be saved.'))run('finish')
        }}>End batch</button>}
        {!active&&!review&&<button className="primary" disabled={busy} onClick={()=>run('start')}>
          <Search size={16}/>{b.today?'Next 40':'Start session'}</button>}
      </div>
    </div>
    {b.id&&<dl className="daily-counts">{numbers.map(([label,n])=><div key={label}><dt>{label}</dt><dd>{n??0}</dd></div>)}</dl>}
    {Boolean(b.sources?.errors||b.failures)&&<p className="helper">Partial coverage · {b.sources?.errors} board errors · {b.failures} unfinished checks. <a href="#settings/sources">View sources</a></p>}
    {review&&<>
      <div className="daily-actions"><button className="text-button" onClick={()=>setRemoved(selected.length?b.items.map(j=>j.id):[])}>{selected.length?'Clear selection':'Select all'}</button>
        <button className="primary" disabled={busy||!selected.length} onClick={()=>run('approve',selected)}><Check size={16}/>Approve {selected.length} &amp; start</button></div>
      <ol className="daily-list">{b.items.map(j=><li key={j.id}>
        <input type="checkbox" aria-label={'Include '+j.company+' '+j.title} checked={selected.includes(j.id)}
          onChange={e=>setRemoved(e.target.checked?removed.filter(id=>id!==j.id):[...removed,j.id])}/>
        <div><strong>{j.title}</strong><div>{j.company} · {j.location||'Location unspecified'}</div>
          <small>{j.date_source} {shortDate(j.date)}{j.status==='review'?' · Needs review':''}</small>
          <details><summary>Match details</summary><p>{j.summary}</p>
            {j.url&&<a href={j.url} target="_blank" rel="noreferrer">View posting <ExternalLink size={13}/></a>}</details>
        </div>
        <div className="daily-rank"><strong>{j.score} fit</strong><small>+{j.bonus.toFixed(1)} fresh</small></div>
      </li>)}</ol>
    </>}
    {!review&&pending.length>0&&<details className="daily-pending"><summary>Unfinished in this batch ({pending.length})</summary>
      {pending.map(j=><button key={j.id} onClick={()=>openJob(j.id)}><span>{j.company} · {j.title}</span><strong>{labels[j.stage]} <ArrowRight size={13}/></strong></button>)}</details>}
  </section>
}

export function ManualOutcome({save}:{save:(data:{outcome:string;evidence:string})=>Promise<void>}){
  const [evidence,setEvidence]=useState(''),[busy,setBusy]=useState(false);
  async function record(outcome:string){
    setBusy(true);
    try{await save({outcome,evidence})}finally{setBusy(false)}
  }
  return <details className="detail-section manual-outcome"><summary>I submitted this myself</summary>
    <p>Check the application history before trying again. Record a receipt or leave it unconfirmed while Career Desk watches your inbox.</p>
    <label>Success message or receipt<textarea rows={2} value={evidence} onChange={e=>setEvidence(e.target.value)}/></label>
    <div className="daily-buttons">
      <button className="subtle" disabled={busy} onClick={()=>record('pending')}>Submitted, awaiting receipt</button>
      <button className="primary" disabled={busy||evidence.trim().length<10} onClick={()=>record('received')}>Record confirmation</button>
    </div>
  </details>;
}
