import {useRef, useState} from 'react';
import {Check, CheckCircle2, Copy, ExternalLink, Inbox, Pencil, Sparkles} from 'lucide-react';
import './completion.css';

export function ManualOutcome({reason,clicked,report,formUrl,children}:{
  reason?:string; clicked:boolean; report:()=>Promise<void>;formUrl?:string;children:React.ReactNode;
}){
  const [busy,setBusy]=useState(false);
  return <section className="manual-steps" aria-label="Finish this application">
    <div className="manual-guide">
      <strong>Finish on the employer’s site</strong>
      <p>{clicked?'A previous attempt reached Submit. Check for a receipt before trying again.':'Use the answers below to complete the form, then report your submission here.'}</p>
      {reason&&<details><summary>Why it stopped</summary><p>{reason}</p></details>}
    </div>
    <div className="completion-row">
      <span className="completion-icon"><ExternalLink size={19}/></span>
      <div><strong>Employer application</strong>{children}</div>
      {formUrl&&<a className="button primary" target="_blank" rel="noreferrer" href={formUrl}>Open form <ExternalLink size={15}/></a>}
    </div>
    <div className="completion-row">
      <span className="completion-icon"><Inbox size={19}/></span>
      <div><strong>Track a manual submission</strong><p>Moves to Unconfirmed while Career Desk watches for a receipt.</p></div>
      <button className="subtle" disabled={busy} onClick={async()=>{
        setBusy(true);
        try{await report()}finally{setBusy(false)}
      }}><CheckCircle2 size={16}/>I submitted this myself</button>
    </div>
  </section>
}

function CopyAnswer({value}:{value:string}){
  const [label,setLabel]=useState('Copy');
  return <button type="button" className="text-button" onClick={async()=>{
    try{await navigator.clipboard.writeText(value);setLabel('Copied')}
    catch{setLabel('Select text to copy')}
    setTimeout(()=>setLabel('Copy'),2000);
  }}>{label==='Copied'?<Check size={14}/>:<Copy size={14}/>}{label}</button>
}

type Props={
  submitted?:boolean;
  answers:Record<string,{value:string}>;
  request?:(action:string,body:Record<string,string>)=>Promise<{answer:string;source:string;recorded?:boolean}>;
  reload?:()=>Promise<void>;
};

export function ApplicationAnswers({answers,request,reload,submitted}:Props){
  const [question,setQuestion]=useState(''),[answer,setAnswer]=useState(''),[note,setNote]=useState('');
  const [editing,setEditing]=useState<string|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const rows=Object.entries(answers);
  const editor=useRef<HTMLTextAreaElement>(null);
  function reset(q='',value=''){
    setQuestion(q);setAnswer(value);setEditing(q?value:null);setError('');setNote('');
  }
  async function run(save:boolean){
    if(!request||busy)return;
    setBusy(true);setError('');setNote('');
    try{
      if(save){
        await request('record-answer',{question,answer,...(editing!==null?{previous:editing}:{})});
        await reload?.();
        reset();setNote('Saved to this application.');
      }else{
        const draft=await request('draft-answer',{question});
        setAnswer(draft.answer);setNote(draft.source);
        if(draft.recorded)setEditing(draft.answer);
      }
    }catch(e){setError((e as Error).message)}
    finally{setBusy(false)}
  }
  const list=rows.map(([q,a])=><div className="form-answer" key={q}>
    <div><strong>{q}</strong><p>{a.value}</p></div>
    <div className="answer-tools"><CopyAnswer value={String(a.value)}/>
      {request&&<button type="button" className="text-button" disabled={busy||!!question}
        onClick={()=>{reset(q,String(a.value));requestAnimationFrame(()=>editor.current?.focus())}}><Pencil size={14}/>Edit</button>}
    </div>
  </div>);
  if(!request)return <details className="detail-section"><summary>Answers used</summary>
    {rows.length?list:<p>No answers recorded yet.</p>}
  </details>;
  return <details className="form-help" open={!submitted}>
    <summary>Form answers</summary>
    <p>{rows.length?'Copy a recorded answer or paste a new question.':'Paste an employer question to draft an answer from your saved information.'}</p>
    {rows.length>0&&<details className="recorded" open={rows.length<=3}><summary>Recorded answers ({rows.length})</summary>{list}</details>}
    <textarea aria-label="Application question" rows={2} placeholder="Paste a question from the form" maxLength={1000}
      disabled={busy||editing!==null} value={question} onChange={e=>{setQuestion(e.target.value);setAnswer('');setNote('');setError('')}}/>
    {question.trim()&&<textarea ref={editor} aria-label="Answer for this application" rows={3} maxLength={10000}
      placeholder="Draft an answer or enter what you used" value={answer} disabled={busy} onChange={e=>setAnswer(e.target.value)}/>}
    {note&&<p role="status">{note}</p>}
    {error&&<p className="inline-error" role="alert">{error}</p>}
    <div className="answer-tools">
      {answer.trim()?<>
        <button className="subtle" disabled={busy} onClick={()=>run(true)}>Save to application</button>
        <CopyAnswer value={answer}/>
      </>:editing===null&&<button className="primary" disabled={busy||!question.trim()} onClick={()=>run(false)}>
        <Sparkles size={15}/>{busy?'Drafting…':'Draft answer'}</button>}
      {question&&<button className="text-button" disabled={busy} onClick={()=>reset()}>Clear</button>}
    </div>
  </details>;
}
