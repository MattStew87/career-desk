import {pay, type PublishedPay} from './pay';
import {useState} from 'react';
import {Check, ChevronLeft, ChevronRight, CircleAlert, CircleHelp, Clock, List, ExternalLink, Pause, Play, ScanSearch, Search, Users, FileText} from 'lucide-react';
import './daily.css';

type Item = PublishedPay & {
  blocks_next:boolean; research_blocked:boolean;
  pay_band?:string; attempted:number; submission_state:string;
  last_submission:'submitting'|'submission_prevented'|'submission_rejected'|null;
  id:string; title:string; company:string; location:string; score:number; bonus:number;
  summary:string; status:string; date_source:string; date:number; url:string; stage:string;
};
type Batch = {
  id:string|null; state:'idle'|'searching'|'review'|'applying'|'finished'; items:Item[];
  can_start:boolean; today:boolean; started:number; reason:string; failures:number; sources?:{checked:number;errors:number};
  listings?:number|null; partial?:number; unresolved?:number; deferred_alerts?:number; searched:number; graded:number; shortlisted:number; selected:number; attempted:number; confirmed:number; blocked:number;
};
type Props = {
  batch:Batch; paused:boolean; busy:boolean; openJob:(id:string)=>void;
  run:(name:string,options?:{jobs?:string[];skip_all?:true})=>void;
};

const shortDate=(stamp:number)=>new Date(stamp*1000).toLocaleDateString('en-US',{month:'short',day:'numeric',timeZone:'America/New_York'});
export const easternTime=new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',hour:'numeric',minute:'2-digit',timeZone:'America/New_York',timeZoneName:'short'});
const labels:Record<string,string>={skipped:'Skipped',applied:'Applied',applying:'Applying',rejected:'Rejected',withdrawn:'Withdrawn',scoring:'Scoring',unscored:'Unscored',needs_input:'Needs answer',agent_issue:'Agent issue',unconfirmed:'Unconfirmed',networking_hold:'Networking hold',review:'Review',ready:'Ready',finding_contacts:'Contact research'};
const stageLabel=(j:Item)=>j.research_blocked?'Research blocked':labels[j.stage]??j.stage;

export function DailySession({batch:b,paused,busy,openJob,run}:Props){
  const [removed,setRemoved]=useState<string[]>([]);
  const review=b.state==='review', searching=b.state==='searching',active=searching||b.state==='applying';
  const selected=b.items?.filter(j=>!removed.includes(j.id)).map(j=>j.id)??[];
  const locked=b.state==='finished'&&b.blocked>0;
  const title=active&&paused?(b.reason||'Session paused'):({
    idle:'Find up to 40 matches',searching:'Finding your strongest matches',review:'Review your shortlist',
    applying:'Processing your applications',finished:locked?'Batch in progress':b.reason
  })[b.state];
  const finished=b.state==='finished';
  const [page,setPage]=useState<number|null>(null);
  const allRoles=finished&&page!==null;
  const results=b.items.filter(j=>j.blocks_next);

  const numbers=searching||review?
    [['Boards checked',b.sources?.checked],['Candidates',b.searched],['Graded',b.graded],['Shortlisted',b.shortlisted]]:
    [['Roles approved',b.selected],['Submit attempts',b.attempted],['Receipt confirmed',b.confirmed],['Need attention',b.blocked]];
  const gaps=[
    b.partial&&b.partial+' limited scans',
    b.unresolved&&b.unresolved+' missing employer links',
    b.sources?.errors&&b.sources.errors+' board errors',
    b.failures&&b.failures+' failed or pending checks',
    !searching&&b.deferred_alerts&&b.deferred_alerts+' alerts saved for later'
  ].filter(Boolean);
  return <section className="panel overview-panel daily" data-phase={b.state} aria-label="Daily session">
    <div className="daily-head">
      {b.state==='idle'&&<span className="daily-scan"><ScanSearch size={32} aria-hidden/></span>}
      <div className="daily-intro">
        {b.id&&<small className="overline">{finished&&!locked?'Last batch':'Current batch'} · {easternTime.format(b.started*1000)}</small>}
        <h2 aria-live="polite">{allRoles?'Batch roles':title}</h2>
        {b.state==='idle'&&<p>Search your enabled sources. You’ll review the shortlist before any applications start.</p>}
        {locked&&!allRoles&&<p>Resolve or skip the remaining roles to unlock the next 40.</p>}
        {searching&&<p>{b.listings==null?'Checking boards and collecting fresh listings.':'Ranking candidates and grading the strongest matches first.'} Applications wait for your approval.</p>}
        {(review||finished&&!b.shortlisted&&b.listings!=null)&&<p>
          {b.listings!=null&&b.listings.toLocaleString()+' board listings checked. '}
          {b.searched} candidates across all sources · {b.graded} scored · {b.shortlisted} shortlisted.
          {review&&' Flagged roles need separate approval.'}
        </p>}
        {b.state==='applying'&&<p>Only approved roles can run. You can answer questions while other roles continue.</p>}
      </div>
      <div className="daily-buttons">
        {active&&<button className="subtle" disabled={busy} onClick={()=>run(paused?'resume':'pause')}>
          {paused?<Play size={15}/>:<Pause size={15}/>}{paused?'Resume':'Pause'}</button>}
        {(review||(active&&paused))&&<button disabled={busy} className="text-button" onClick={()=>{
          if(review){
            if(window.confirm('Skip all '+b.items.length+' shortlisted roles? They will move to Skipped.'))run('finish',{skip_all:true})
          }else if(window.confirm('End this run? Unfinished roles will still block the next search.'))run('finish')
        }}>{review?'Skip all':'End run'}</button>}
        {allRoles?<button className="text-button" onClick={()=>setPage(null)}><ChevronLeft size={15} aria-hidden/>Back to recap</button>:
          !active&&!review&&<button className="primary" disabled={busy||!b.can_start} onClick={()=>run('start')}>
          {b.today||locked?<><Search size={16}/>Next 40</>:<><Play size={16}/>Start session</>}</button>}
      </div>
    </div>
    {active&&<dl className="daily-counts">{numbers.map(([label,n])=><div key={label}><dt>{label}</dt><dd>{n??0}</dd></div>)}</dl>}
    {gaps.length>0&&<p className="helper">Partial coverage · {gaps.join(' · ')}. <a href="#settings/sources">View sources</a></p>}
    {review&&<>
      <div className="daily-actions">
        <strong aria-live="polite">{selected.length} of {b.items.length} selected</strong>
        <button className="text-button" onClick={()=>setRemoved(selected.length?b.items.map(j=>j.id):[])}>{selected.length?'Clear selection':'Select all'}</button>
        <button className="primary" disabled={busy||!selected.length} onClick={()=>run('approve',{jobs:selected})}><Check size={16}/>Approve {selected.length} &amp; {selected.length<b.items.length?'skip '+(b.items.length-selected.length):'start'}</button></div>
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
    {finished&&b.items.length>0&&<Recap batch={b} openJob={openJob} page={page} setPage={setPage}/>}
    {active&&results.length>0&&<details className="daily-pending">
      <summary>
        <List size={17} aria-hidden/>
        Unfinished roles <span>{results.length}</span>
        <ChevronRight size={17} aria-hidden/>
      </summary>
      <div className="batch-roles">
        {results.map(j=><BatchRole key={j.id} role={j} openJob={openJob}/>)}
      </div>
    </details>}
  </section>
}

function submissionNote(role:Item){
  const confirmed=['confirmed','confirmed_manual'].includes(role.submission_state);
  return confirmed?'Receipt confirmed':
    role.stage==='unconfirmed'?'Awaiting receipt':
    role.last_submission==='submission_prevented'?'Stopped before sending':
    role.last_submission==='submission_rejected'?'Form rejected submission':
    role.attempted?'Submission attempted':'';
}

function BatchRole({role,openJob}:{role:Item;openJob:Props['openJob']}){
  const outcome=submissionNote(role);
  return <button onClick={()=>openJob(role.id)}>
    <span className="batch-identity">
      <strong>{role.title}</strong>
      <small>{role.company}{outcome&&<> · {outcome}</>}</small>
    </span>
    <span className={'badge '+role.stage}>{stageLabel(role)}</span>
    <ChevronRight size={16} aria-hidden/>
  </button>
}


const actions:Record<string,string>={
  needs_input:'Answer',agent_issue:'Review form',review:'Review',finding_contacts:'Contact research',
  ready:'View role'
};
const icons:Record<string,typeof Check>={
  needs_input:CircleHelp,agent_issue:CircleAlert,applied:Check,unconfirmed:Clock,
  networking_hold:Users,finding_contacts:Users
};
const pageSize=4;

function Recap({batch,openJob,page,setPage}:Pick<Props,'batch'|'openJob'>&{page:number|null;setPage:(page:number)=>void}){
  const {items,confirmed}=batch;
  const single=items.length===1;
  const attention=items.filter(j=>j.blocks_next);
  const pending=items.filter(j=>j.stage==='unconfirmed').length;
  const start=(page??0)*pageSize;
  const roles=single?items:page===null?attention.slice(0,2):
    [...attention,...items.filter(j=>!j.blocks_next)].slice(start,start+pageSize);
  const end=start+roles.length;
  return <div className="batch-recap">
    {page===null&&<div className="batch-attention" aria-live="polite">
      {attention.length===0?'No action needed':attention.length===1?'1 needs your attention':attention.length+' need your attention'}
    </div>}
    {roles.map(j=>{
      const Icon=icons[j.stage]??FileText;
      const note=single?submissionNote(j):'';
      return <button key={j.id} className="batch-row" data-stage={j.stage} onClick={()=>openJob(j.id)}>
        <span className="batch-icon"><Icon size={18} aria-hidden/></span>
        <span className="batch-identity"><strong>{j.title}</strong><small>{j.company}{note&&' · '+note}</small></span>
        <span className="batch-tag">{(page===null&&j.blocks_next&&!j.research_blocked&&actions[j.stage])||stageLabel(j)}</span>
        <ChevronRight size={16} aria-hidden/>
      </button>
    })}
    {!single&&<div className="batch-footer">
      {page===null?<><small>{confirmed} confirmed · {pending} awaiting receipt</small>
        <button className="text-button" onClick={()=>setPage(0)}>All {items.length} roles<ChevronRight size={15} aria-hidden/></button>
      </>:<><small aria-live="polite">{roles.length===1?end:(start+1)+'–'+end} of {items.length}</small>
        {items.length>pageSize&&<>
          <button className="text-button" disabled={page===0} onClick={()=>setPage(page-1)}><ChevronLeft size={15} aria-hidden/>Previous</button>
          <button className="text-button" disabled={end>=items.length} onClick={()=>setPage(page+1)}>Next<ChevronRight size={15} aria-hidden/></button>
        </>}
      </>}
    </div>}
  </div>
}
