import { useState } from 'react';
import { FileText, Upload } from 'lucide-react';

export function ResumePairSettings({state,act,busy,api}:any){
  const [uploading,setUploading]=useState<string|null>(null);
  return <><h2>Your résumés</h2><p className="section-description">Two approved PDFs, selected automatically by the work involved. Your files are submitted unchanged.</p>
    {[
      ['ai','AI roles','AI engineering, agents, automation and AI implementation. Your main AI résumé.'],
      ['general','Software & data roles','Software, data, backend and other engineering work.'],
    ].map(([slot,label,description])=>{
      const doc=state.documents.find((d:any)=>d.id===state.resume_pair[slot]);
      return <div className="document" key={slot} data-resume-slot={slot}>
        <span className="file-icon"><FileText/></span><div><strong>{label}</strong><small>{description}</small><span className={'badge '+(slot==='ai'?'applied':'ready')}>{doc?.name||'PDF missing'}</span></div>
        <div className="document-actions">{doc&&<a href={'/api/documents/'+doc.id} target="_blank" rel="noreferrer">Preview PDF</a>}
          <label className="button subtle"><Upload size={15}/>{uploading===slot?'Uploading…':'Replace PDF'}<input className="sr-only" aria-label={'Replace '+label+' PDF'} type="file" accept=".pdf,application/pdf" disabled={busy||!!uploading} onChange={async e=>{
            const file=e.target.files?.[0];if(!file)return;
            setUploading(slot);const body=new FormData();body.append('file',file);
            try{await act(()=>api('/resumes/'+slot,'POST',body),label+' résumé replaced');}finally{setUploading(null);e.target.value='';}
          }}/></label>
        </div>
      </div>;
    })}
    <p className="helper">An AI company name alone does not select the AI résumé. Earlier application files remain available in application history.</p>
  </>;
}
