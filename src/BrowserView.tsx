import {useEffect, useRef, useState} from 'react';
import {ArrowDown, ArrowUp, Monitor, RefreshCw, X} from 'lucide-react';

type Screen={sms?:boolean;available?:boolean;image?:string;width?:number;height?:number;lease?:string;revision?:string;message?:string;host?:string;released?:boolean};
type Props={id:string;api:(path:string,method?:string,body?:any)=>Promise<any>;onChange:()=>void;pending:boolean;resume:boolean};

export function BrowserView({id,api,onChange,pending,resume}:Props){
  const [opened,setOpened]=useState(false),[screen,setScreen]=useState<Screen>({}),[busy,setBusy]=useState(false),[error,setError]=useState(''),[fullSize,setFullSize]=useState(false);
  const lease=useRef(''),mounted=useRef(true),inflight=useRef(false);
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;if(lease.current)void api('/jobs/'+id+'/browser/release','POST',{lease:lease.current}).catch(()=>{});}},[id]);
  async function action(name:string,extra:Record<string,unknown>={}){
    if(inflight.current)return;
    inflight.current=true;setBusy(true);setError('');
    try{
      const result:Screen=await api('/jobs/'+id+'/browser/'+name,'POST',{lease:lease.current,revision:screen.revision,...extra});
      lease.current=result.lease||'';
      if(!mounted.current){if(lease.current)void api('/jobs/'+id+'/browser/release','POST',{lease:lease.current}).catch(()=>{});return;}
      setScreen(result);
      if(result.released){setOpened(false);onChange();}
    }catch(e){if(mounted.current)setError((e as Error).message);}
    finally{inflight.current=false;if(mounted.current)setBusy(false);}
  }
  async function close(){if(lease.current)await action('release');else{setOpened(false);setError('');}}
  return <section className="detail-section browser-view" aria-label="Application screen">
    {!opened?<><button className="subtle" onClick={()=>{setOpened(true);void action('open');}}><Monitor size={16}/>View application screen</button>{screen.message&&<p role="status">{screen.message}</p>}</>:<>
      <div className="section-title"><h3>Application screen {screen.host&&<small>· {screen.host}</small>}</h3><button className="icon" disabled={busy} onClick={close} aria-label="Close application screen"><X size={18}/></button></div>
      {screen.sms&&<form className="button-row" onSubmit={e=>{
        e.preventDefault();
        const code=new FormData(e.currentTarget).get('code');
        e.currentTarget.reset();
        void action('sms',{code});
      }}>
        <label>Lumen SMS code <input name="code" type="password" autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}" maxLength={6} required disabled={busy}/></label>
        <button className="primary" disabled={busy}>Verify code</button>
      </form>}
      {screen.available&&<><p>Diagnostic view of the retained application. The agent handles verification; you are not being asked to complete a CAPTCHA. Form fields and submission remain with the agent.</p><div className="browser-toolbar"><button className="subtle small" disabled={busy} onClick={()=>action('refresh')}><RefreshCw size={14}/>Refresh screen</button><button className="subtle small" disabled={busy} onClick={()=>action('scroll',{direction:'up'})} aria-label="Scroll application screen up"><ArrowUp size={14}/></button><button className="subtle small" disabled={busy} onClick={()=>action('scroll',{direction:'down'})} aria-label="Scroll application screen down"><ArrowDown size={14}/></button><button className="text-button small" onClick={()=>setFullSize(!fullSize)}>{fullSize?'Fit to panel':'Full size'}</button></div><div className={'browser-image '+(fullSize?'full-size':'')} aria-busy={busy}><img src={screen.image} alt="Current application page on Pine" draggable={false} style={fullSize?{width:screen.width}:undefined} onClick={e=>{const rect=e.currentTarget.getBoundingClientRect();void action('click',{x:(e.clientX-rect.left)*(screen.width||1280)/rect.width,y:(e.clientY-rect.top)*(screen.height||900)/rect.height});}}/></div><div className="button-row">{!screen.sms&&<button className="primary" disabled={busy} onClick={()=>action('finish')}>{pending?'Done — check confirmation':resume?'Done — let agent continue':'Done — close screen'}</button>}<small>Images load only on request. No AI tokens are used for this view.</small></div></>}
      {!screen.available&&screen.message&&<p>{screen.message}</p>}
      {busy&&<p className="helper" role="status">Updating screen…</p>}
      {error&&<p role="alert" className="inline-error">{error} <button className="text-button" disabled={busy} onClick={()=>action('open')}>Open screen again</button></p>}
    </>}
  </section>;
}
