import {useState} from 'react';
import {Check, CheckCircle2, Copy, Pencil, Sparkles} from 'lucide-react';

export function ManualOutcome({reason,clicked,report}:{
  reason?:string; clicked:boolean; report:()=>Promise<void>;
}){
  const [busy,setBusy]=useState(false);
  return <section className="manual-report">
    <div>
      <strong>Finish on the employer’s site</strong>
      <p>{clicked?'A previous attempt reached Submit. Check for a receipt before trying again.':'After you submit, record it here to track the receipt.'}</p>
      {reason&&<details><summary>Why it stopped</summary><p>{reason}</p></details>}
    </div>
    <button className="primary" disabled={busy} onClick={async()=>{
      setBusy(true);
      try{await report()}finally{setBusy(false)}
    }}><CheckCircle2 size={16}/>I submitted this myself</button>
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
        onClick={()=>reset(q,String(a.value))}><Pencil size={14}/>Edit</button>}
    </div>
  </div>);
  if(!request)return <details className="detail-section"><summary>Answers used</summary>
    {rows.length?list:<p>No answers recorded yet.</p>}
  </details>;
  return <details className="form-help" open={!submitted}>
    <summary>Form answers</summary>
    <textarea aria-label="Application question" rows={2} placeholder="Paste a question from the form" maxLength={1000}
      disabled={busy||editing!==null} value={question} onChange={e=>{setQuestion(e.target.value);setNote('');setError('')}}/>
    {question.trim()&&<textarea aria-label="Answer for this application" rows={3} maxLength={10000}
      placeholder="Draft an answer or enter what you used" value={answer} disabled={busy} onChange={e=>setAnswer(e.target.value)}/>}
    {note&&<p role="status">{note}</p>}
    {error&&<p className="inline-error" role="alert">{error}</p>}
    <div className="answer-tools">
      {answer.trim()?<>
        <button className="subtle" disabled={busy} onClick={()=>run(true)}>Save to application</button>
        <CopyAnswer value={answer}/>
      </>:editing===null&&<button className="subtle" disabled={busy||!question.trim()} onClick={()=>run(false)}>
        <Sparkles size={15}/>{busy?'Drafting…':'Draft answer'}</button>}
      {question&&<button className="text-button" disabled={busy} onClick={()=>reset()}>Clear</button>}
    </div>
    {rows.length>0&&<details><summary>Recorded answers ({rows.length})</summary>{list}</details>}
  </details>;
}
