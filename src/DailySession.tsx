import {pay, type PublishedPay} from './pay';
import {useState} from 'react';
import {Check, ChevronRight, List, ExternalLink, Pause, Play, ScanSearch, Search} from 'lucide-react';
import './daily.css';

type Item = PublishedPay & {
  pay_band?:string; attempted:number; submission_state:string;
  last_submission:'submitting'|'submission_prevented'|'submission_rejected'|null;
  id:string; title:string; company:string; location:string; score:number; bonus:number;
  summary:string; status:string; date_source:string; date:number; url:string; stage:string;
};
type Batch = {
  id:string|null; state:'idle'|'searching'|'review'|'applying'|'finished'; items:Item[];
  today:boolean; started:number; reason:string; failures:number; sources?:{checked:number;errors:number};
  searched:number; graded:number; shortlisted:number; selected:number; attempted:number; confirmed:number; blocked:number;
};
type Props = {
  batch:Batch; paused:boolean; busy:boolean; openJob:(id:string)=>void;
  run:(name:string,ids?:string[])=>void;
};

const shortDate=(stamp:number)=>new Date(stamp*1000).toLocaleDateString('en-US',{month:'short',day:'numeric',timeZone:'America/New_York'});
const batchTime=new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',hour:'numeric',minute:'2-digit',timeZone:'America/New_York',timeZoneName:'short'});
const labels:Record<string,string>={skipped:'Skipped',applied:'Applied',applying:'Applying',rejected:'Rejected',withdrawn:'Withdrawn',scoring:'Scoring',unscored:'Unscored',needs_input:'Needs answer',agent_issue:'Agent issue',unconfirmed:'Unconfirmed',networking_saic:'Networking SAIC',networking_hold:'Networking',review:'Review',ready:'Ready',finding_contacts:'Finding contacts'};

export function DailySession({batch:b,paused,busy,openJob,run}:Props){
  const [removed,setRemoved]=useState<string[]>([]);
  const review=b.state==='review', searching=b.state==='searching',active=searching||b.state==='applying';
  const selected=b.items?.filter(j=>!removed.includes(j.id)).map(j=>j.id)??[];
  const title=active&&paused?(b.reason||'Session paused'):({
    idle:'Find up to 40 matches',searching:'Finding your strongest matches',review:'Review your shortlist',
    applying:'Processing your applications',finished:b.reason
  })[b.state];
  const finished=b.state==='finished';
  const single=finished&&b.items.length===1?b.items[0]:null;
  const closed=(j:Item)=>['skipped','applied','rejected','withdrawn'].includes(j.stage);
  const results=b.items.filter(j=>!closed(j));
  if(finished)results.push(...b.items.filter(closed));
  const numbers=searching||review?
    [['Boards checked',b.sources?.checked],['Candidates',b.searched],['Graded',b.graded],['Shortlisted',b.shortlisted]]:
    [['Roles approved',b.selected],['Submit attempts',b.attempted],['Receipt confirmed',b.confirmed],['Need attention',b.blocked]];
  return <section className="panel overview-panel daily" data-phase={b.state} aria-label="Daily session">
    <div className="daily-head">
      {b.state==='idle'&&<span className="daily-scan"><ScanSearch size={32} aria-hidden/></span>}
      <div className="daily-intro">
        {b.id&&<small className="overline">{finished?'Last batch':'Current batch'} · {batchTime.format(b.started*1000)}</small>}
        <h2 aria-live="polite">{title}</h2>
        {finished&&b.items.length>0&&<p>Attempts count once per role. A receipt confirms the employer received your application.</p>}
        {b.state==='idle'&&<p>Search your enabled sources. You’ll review the shortlist before any applications start.</p>}
        {searching&&<p>Checking enabled sources and grading new roles. No applications will start during search.</p>}
        {review&&<p>{b.graded} of {b.searched} roles graded across {b.sources?.checked??0} {b.sources?.checked===1?'board':'boards'}. Flagged roles need separate approval.</p>}
        {b.state==='applying'&&<p>Only approved roles can run. You can answer questions while other roles continue.</p>}
      </div>
      <div className="daily-buttons">
        {active&&<button className="subtle" disabled={busy} onClick={()=>run(paused?'resume':'pause')}>
          {paused?<Play size={15}/>:<Pause size={15}/>}{paused?'Resume':'Pause'}</button>}
        {(review||(active&&paused))&&<button disabled={busy} className="text-button" onClick={()=>{
          if(window.confirm('End this batch? Your history and unfinished applications will be saved.'))run('finish')
        }}>End batch</button>}
        {!active&&!review&&<button className="primary" disabled={busy} onClick={()=>run('start')}>
          {b.today?<Search size={16}/>:<Play size={16}/>}{b.today?'Next 40':'Start session'}</button>}
      </div>
    </div>
    {b.id&&!review&&<dl className="daily-counts">{numbers.map(([label,n])=><div key={label}><dt>{label}</dt><dd>{n??0}</dd></div>)}</dl>}
    {Boolean(b.sources?.errors||b.failures)&&<p className="helper">Partial coverage · {b.sources?.errors} board errors · {b.failures} unfinished checks. <a href="#settings/sources">View sources</a></p>}
    {review&&<>
      <div className="daily-actions">
        <strong aria-live="polite">{selected.length} of {b.items.length} selected</strong>
        <button className="text-button" onClick={()=>setRemoved(selected.length?b.items.map(j=>j.id):[])}>{selected.length?'Clear selection':'Select all'}</button>
        <button className="primary" disabled={busy||!selected.length} onClick={()=>run('approve',selected)}><Check size={16}/>Approve {selected.length} &amp; start</button></div>
      <ol className="daily-list">{b.items.map(j=><li key={j.id}>
        <input type="checkbox" aria-label={'Include '+j.company+' '+j.title} checked={selected.includes(j.id)}
          onChange={e=>setRemoved(e.target.checked?removed.filter(id=>id!==j.id):[...removed,j.id])}/>
        <details className="daily-match">
          <summary>
            <span><strong>{j.title}</strong><small>{[j.company,j.location,pay(j)].filter(Boolean).join(' · ')}</small>
              {(j.status==='review'||j.pay_band==='selective')&&<small className="daily-flag">Needs review</small>}</span>
            <span className="daily-rank">{j.score} <small>fit</small></span>
            <ChevronRight aria-hidden size={18}/><span className="sr-only">Match details</span>
          </summary>
          <div className="daily-evidence">
            <p>{j.summary}</p>
            {j.pay_band==='above_target'&&<small>Published maximum above target</small>}
            {j.pay_band==='target'&&<small>Published maximum in target range</small>}
            {j.pay_band==='selective'&&<p>Consider only for exceptional fit, benefits, flexibility or growth.</p>}
            <small>{j.date_source} {shortDate(j.date)} · +{j.bonus.toFixed(1)} freshness</small>
            {j.url&&<a href={j.url} target="_blank" rel="noreferrer">View posting <ExternalLink size={13}/></a>}
          </div>
        </details>
      </li>)}</ol>
    </>}
    {single?<div className="daily-pending">
      <BatchRole role={single} openJob={openJob}/>
    </div>:!review&&results.length>0&&<details className="daily-pending">
      <summary>
        <List size={17} aria-hidden/>
        {finished?'Roles in this batch':'Unfinished roles'}
        <span>{results.length}</span>
        <ChevronRight size={17} aria-hidden/>
      </summary>
      <div className="batch-roles">
        {results.map(j=><BatchRole key={j.id} role={j} openJob={openJob}/>)}
      </div>
    </details>}
  </section>
}

function BatchRole({role,openJob}:{role:Item;openJob:Props['openJob']}){
  const confirmed=['confirmed','confirmed_manual'].includes(role.submission_state);
  const outcome=confirmed?'Receipt confirmed':
    role.last_submission==='submission_prevented'?'Stopped before sending':
    role.last_submission==='submission_rejected'?'Form rejected submission':
    role.attempted?'Submission attempted':'';
  return <button onClick={()=>openJob(role.id)}>
    <span className="batch-identity">
      <strong>{role.title}</strong>
      <small>{role.company}{outcome&&<> · {outcome}</>}</small>
    </span>
    <span className={'badge '+role.stage}>{labels[role.stage]??role.stage}</span>
    <ChevronRight size={16} aria-hidden/>
  </button>
}
