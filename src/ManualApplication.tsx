import {useEffect, useRef, useState} from 'react';
import {Check, CheckCircle2, ChevronDown, Copy, ExternalLink, ImagePlus, Inbox, Pencil, Sparkles} from 'lucide-react';
import './completion.css';

export function ManualOutcome({reason,clicked,report,formUrl,screenshot='',upload}:{
  reason?:string; clicked:boolean; report?:(path?:string)=>Promise<void>;formUrl?:string;
  screenshot?:string; upload:(data:FormData)=>Promise<boolean>;
}){
  const [busy,setBusy]=useState(false);
  const picker=useRef<HTMLInputElement>(null);
  const [draft,setDraft]=useState<{file:File;url:string;previous:string}>();
  const [error,setError]=useState('');
  const [confirmed,setConfirmed]=useState('');
  const confirms=!!screenshot&&confirmed===screenshot;
  const preview=draft?.url||(screenshot&&'/api/'+screenshot);
  function choose(file?:File){
    if(!file||busy)return;
    setConfirmed('');
    if(!['image/png','image/jpeg','image/webp'].includes(file.type)||file.size>10*1024*1024){
      setDraft(undefined);
      setError('Choose a PNG, JPEG or WebP up to 10 MB.');
      return;
    }
    setError('');
    setDraft({file,url:URL.createObjectURL(file),previous:screenshot});
  }
  useEffect(()=>()=>{if(draft)URL.revokeObjectURL(draft.url)},[draft]);
  useEffect(()=>{
    function paste(e:ClipboardEvent){
      if(e.target instanceof HTMLElement&&e.target.closest('input,textarea,[contenteditable]'))return;
      const file=e.clipboardData?.files[0];
      if(file?.type.startsWith('image/')){e.preventDefault();choose(file)}
    }
    document.addEventListener('paste',paste);
    return()=>document.removeEventListener('paste',paste);
  },[screenshot,busy]);
  async function save(){
    if(!draft||busy)return;
    const data=new FormData();
    data.set('file',draft.file);
    data.set('previous',draft.previous);
    setBusy(true);
    try{if(await upload(data))setDraft(undefined)}finally{setBusy(false)}
  }
  return <section className="manual-steps" aria-label={report?'Finish this application':'Application evidence'}>
    {report&&<>
    <div className="manual-guide">
      <strong>Finish on the employer’s site</strong>
      <p>{clicked?'A previous attempt reached Submit. Check for a receipt before trying again.':'Use the answers below to complete the form, then report your submission here.'}</p>
      {reason&&<details><summary>Why it stopped</summary><p>{reason}</p></details>}
    </div>
    <div className="completion-row">
      <span className="completion-icon"><ExternalLink size={19}/></span>
      <div><strong>Employer application</strong></div>
      {formUrl&&<a className="button primary" target="_blank" rel="noreferrer" href={formUrl}>Open form <ExternalLink size={15}/></a>}
    </div>
    </>}
    <div className="completion-row proof-row">
      {preview
        ? <a className="proof-zoom" href={preview} target="_blank" rel="noreferrer" aria-label="View full screenshot">
            <img className="proof-thumb" src={preview} alt={draft?'Screenshot preview':'Saved screenshot'}/>
          </a>
        : <span className="completion-icon"><ImagePlus size={19}/></span>}
      <div>
        <strong>{draft?'Review screenshot':'Submission screenshot'}</strong>
        <p>{draft?'Open the image to check it before saving.':screenshot?'Attached. Select the image to enlarge it.':'Optional · Choose a file or paste an image.'}</p>
        {error&&<p role="alert">{error}</p>}
      </div>
      <input type="file" hidden aria-label="Submission screenshot" ref={picker}
        accept="image/png,image/jpeg,image/webp" onChange={e=>{choose(e.target.files?.[0]);e.target.value=''}}/>
      {draft?<span className="proof-actions">
        <button className="text-button" disabled={busy} onClick={()=>{setDraft(undefined);setError('')}}>Cancel</button>
        <button className="primary" disabled={busy} onClick={save}>{busy?'Saving…':'Save screenshot'}</button>
      </span>:<button className="subtle" disabled={busy} onClick={()=>picker.current?.click()}>{screenshot?'Replace screenshot':'Add screenshot'}</button>}
    </div>
    {report&&<div className="completion-row">
      <span className="completion-icon"><Inbox size={19}/></span>
      <div><strong>Track a manual submission</strong><p>{confirms?'Moves to Applied with your screenshot as evidence.':'Moves to Unconfirmed while Career Desk watches for a receipt.'}</p>
        {screenshot&&!draft&&<label className="proof-confirm">
          <input type="checkbox" disabled={busy} checked={confirms} onChange={e=>setConfirmed(e.target.checked?screenshot:'')}/>
          This screenshot confirms the employer received my application
        </label>}
      </div>
      <button className="subtle" disabled={busy||!!draft} onClick={async()=>{
        setBusy(true);
        try{await report(confirms?screenshot:undefined)}finally{setBusy(false)}
      }}><CheckCircle2 size={16}/>I submitted this myself</button>
    </div>}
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
  const [mode,setMode]=useState<'draft'|'record'>(submitted?'record':'draft');
  const initiallyOpen=useRef(!submitted);
  const [question,setQuestion]=useState(''),[answer,setAnswer]=useState(''),[note,setNote]=useState('');
  const [draft,setDraft]=useState<{answer:string;source:string;recorded?:boolean;previous?:string}|null>(null);
  const [editing,setEditing]=useState<string|null>(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const rows=Object.entries(answers);
  const [filter,setFilter]=useState('');
  const composer=useRef<HTMLDetailsElement>(null);
  const history=useRef<HTMLDetailsElement>(null);
  const editor=useRef<HTMLTextAreaElement>(null);
  const recording=mode==='record';
  function reset(q='',value=''){
    setQuestion(q);setAnswer(value);setEditing(q?value:null);setError('');setNote('');setDraft(null);
  }
  function record(){
    setMode('record');
    setError('');setNote('');
    if(!recording&&draft?.answer&&!answer)setAnswer(draft.answer);
    requestAnimationFrame(()=>editor.current?.focus());
  }
  async function run(){
    if(!request||busy)return;
    setBusy(true);setError('');setNote('');
    try{
      if(recording){
        const previous=editing??draft?.previous;
        await request('record-answer',{question,answer,...(previous!==undefined?{previous}:{})});
        await reload?.();
        reset();setNote('Saved to this application.');
      }else{
        setDraft(await request('draft-answer',{question}));
      }
    }catch(e){setError((e as Error).message)}
    finally{setBusy(false)}
  }
  function edit(q:string,value:string){
    reset(q,value);setMode('record');
    if(history.current)history.current.open=false;
    if(composer.current)composer.current.open=true;
    requestAnimationFrame(()=>editor.current?.focus());
  }
  const term=filter.trim().toLowerCase();
  const visible=term?rows.filter(([q,a])=>(q+' '+a.value).toLowerCase().includes(term)):rows;
  const list=visible.map(([q,a])=><div className="form-answer" key={q}>
    <div><strong>{q}</strong><p>{a.value}</p></div>
    <div className="answer-tools"><CopyAnswer value={String(a.value)}/>
      {request&&<button type="button" className="text-button" disabled={busy||!!question||!!answer}
        onClick={()=>edit(q,String(a.value))}><Pencil size={14}/>Edit</button>}
    </div>
  </div>);
  if(!request)return <details className="detail-section"><summary>Answers used</summary>
    {rows.length?list:<p>No answers recorded yet.</p>}
  </details>;
  return <section className="form-help">
    <details ref={composer} className="answer-workspace" open={initiallyOpen.current}>
      <summary>Form answers</summary>
      <div className="answer-editor">
        <div className="question-mode" role="group" aria-label="Answer mode">
          <button className={!recording?'active':''} aria-pressed={!recording} disabled={busy||editing!==null} onClick={()=>{setMode('draft');setError('');setNote('')}}>
            <Sparkles size={15}/>Get a draft
          </button>
          <button className={recording?'active':''} aria-pressed={recording} disabled={busy} onClick={record}><Pencil size={15}/>Record answer</button>
        </div>
        <p>{recording?'Save exactly what you used on the employer’s form.':'Preview only. For dropdowns, add “Options” on a new line, then one choice per line.'}</p>
        <textarea aria-label="Application question" rows={2} placeholder="Paste a question from the form" maxLength={1000}
          disabled={busy||editing!==null} value={question} onChange={e=>{setQuestion(e.target.value);if(!recording)setAnswer('');setDraft(null);setNote('');setError('')}}/>
        {recording?<textarea ref={editor} aria-label="Answer for this application" rows={3} maxLength={10000}
          placeholder="Enter the answer you used" value={answer} disabled={busy} onChange={e=>{setAnswer(e.target.value);setNote('')}}/>:
          draft&&<div className="answer-draft" role="status">
            <small>{draft.source}</small>
            {draft.answer&&<p>{draft.answer}</p>}
          </div>}
        {note&&<p role="status">{note}</p>}
        {error&&<p className="inline-error" role="alert">{error}</p>}
        <div className="answer-tools">
          {recording?
            <button className="primary" disabled={busy||!question.trim()||!answer.trim()} onClick={run}>
              {busy?'Saving…':editing!==null||draft?.recorded?'Update answer':'Save answer'}
            </button>:
            draft?<>
              {draft.answer&&<CopyAnswer value={draft.answer}/>}
              <button className="subtle" onClick={record}>
                {answer?'Continue editing':draft.recorded?'Edit saved answer':draft.answer?'Use this draft':'Enter answer'}
              </button>
            </>:<button className="primary" disabled={busy||!question.trim()} onClick={run}>
              <Sparkles size={15}/>{busy?'Drafting…':'Draft answer'}
            </button>}
          {(question||answer)&&<button className="text-button" disabled={busy} onClick={()=>reset()}>{editing!==null?'Cancel':'Clear'}</button>}
        </div>
      </div>
    </details>
    {rows.length>0&&<details ref={history} className="recorded" onToggle={e=>{if(!e.currentTarget.open)setFilter('')}}>
      <summary>
        Recorded answers <span>{rows.length}</span><ChevronDown size={17} aria-hidden/>
      </summary>
      {rows.length>=5&&<input type="search" aria-label="Search recorded answers" placeholder="Find a question or answer"
        value={filter} onChange={e=>setFilter(e.target.value)}/>}
      {visible.length?<div className="answer-list">{list}</div>:<p>No matching answers.</p>}
    </details>}
  </section>;
}
