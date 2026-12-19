import { useState } from 'react';
import { Eye, FileText, Upload } from 'lucide-react';

export function ResumePairSettings({state,act,busy,api}:any){
  const [uploading,setUploading]=useState<string|null>(null);
  return <div className="settings-stack">
    <section className="settings-card current-resumes">
    <h2>Active files</h2>
    <p className="helper">Each role uses the approved PDF for its duties. Preview a file before replacing it.</p>
    {[
      ['ai','Applied AI'],
      ['general','Data and software engineering'],
    ].map(([slot,label])=>{
      const doc=state.documents.find((d:any)=>d.id===state.resume_pair[slot]);
      return <div className="document" key={slot} data-resume-slot={slot}>
        <FileText className="setting-glyph" aria-hidden/><div><strong>{label}</strong><small>{doc?.name||'PDF missing'}</small></div>
        <div className="document-actions">{doc&&<a className="button subtle" href={'/api/documents/'+doc.id} target="_blank" rel="noreferrer"><Eye size={16}/> Preview</a>}
          <label className="button subtle"><Upload size={15}/>{uploading===slot?'Uploading…':'Replace'}<input className="sr-only" aria-label={'Replace '+label+' PDF'} type="file" accept=".pdf,application/pdf" disabled={busy||!!uploading} onChange={async e=>{
            const input=e.currentTarget;const file=input.files?.[0];if(!file)return;
            setUploading(slot);const body=new FormData();body.append('file',file);
            try{await act(()=>api('/resumes/'+slot,'POST',body),label+' résumé replaced');}finally{setUploading(null);input.value='';}
          }}/></label>
        </div>
      </div>;
    })}
    </section>
    <p className="resume-history-note">Past applications keep their original files.</p>
  </div>;
}
