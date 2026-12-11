type Props={state:any;prefs:any;setPrefs:(value:any)=>void;apiModels:any[];codexModels:any[]};

export function ModelRoutes({state,prefs,setPrefs,apiModels,codexModels}:Props){
  return <details className="connection model-routing">
    <summary>Models by task</summary>
    <p className="helper">Choose a model for each task. The fallback handles uncertain answers and failed decisions. Prices are per million tokens.</p>
    <div className="routing-table">{Object.entries(state.model_sections||{}).map(([section,labels]:any)=>{
      const route=prefs.model_routes?.[section]||{api:'',codex:'',effort:'low'};
      const update=(key:string,value:string)=>setPrefs({...prefs,model_routes:{...prefs.model_routes,[section]:{...route,[key]:value}}});
      return <fieldset className="routing-row" key={section}>
        <legend>{labels[0]}</legend><p>{labels[1]}</p>
        <div className="routing-controls">{(prefs.provider==='codex_only'?['codex']:['api','codex']).map(provider=>{
          const available=provider==='api'?apiModels:codexModels;
          const ids=Array.from(new Set([...(available.length?available.map(o=>o.model||o.id):Object.keys(state.model_catalog||{})),route[provider]].filter(Boolean))) as string[];
          const selected=route[provider]||prefs['model_'+provider];
          const rates=state.model_catalog?.[selected]||available.find(o=>(o.model||o.id)===selected)?.rates;
          return <label className="route-field" key={provider}><span>{provider==='api'?'API model':'Codex model'}</span>
            <select aria-label={labels[0]+' · '+(provider==='api'?'API':'Codex')} value={route[provider]} onChange={e=>update(provider,e.target.value)}>
              <option value="">Use fallback model</option>{ids.map(id=><option key={id} value={id}>{state.model_catalog?.[id]?.name||id}</option>)}
            </select><small>{rates?`Input $${rates.input} · Output $${rates.output}`:'No published rate available'}{provider==='codex'&&rates?' · equivalent':''}</small>
          </label>;
        })}<label className="route-field"><span>Reasoning</span><select aria-label={labels[0]+' · reasoning'} value={route.effort} onChange={e=>update('effort',e.target.value)}><option value="none">None</option><option value="low">Low</option><option value="medium">Medium</option></select></label></div>
      </fieldset>;
    })}</div>
  </details>;
}
