import {ChartColumn} from 'lucide-react';
import {useEffect, useRef, useState} from 'react';

type Row=Record<string,any>;
const number=(n:number)=>n.toLocaleString('en-US',{maximumFractionDigits:0});
const money=(n:number)=>new Intl.NumberFormat('en-US',{style:'currency',currency:'USD',minimumFractionDigits:2,maximumFractionDigits:4}).format(n);
const compact=(n:number)=>new Intl.NumberFormat('en-US',{notation:'compact',maximumFractionDigits:1}).format(n);
const value=(row:Row,metric:string)=>metric==='tokens'?row.input_tokens+row.output_tokens:row[metric];
const label=(key:string)=>new Date(key+'T12:00:00').toLocaleDateString('en-US',{month:'short',day:'numeric'});

function Breakdown({title,rows,metric}: {title:string,rows:Row[],metric:string}){
  const sorted=[...rows].sort((a,b)=>value(b,metric)-value(a,metric));
  const maximum=Math.max(1e-9,...sorted.map(r=>value(r,metric)));
  return <section className="usage-chart breakdown" aria-label={title}><h3>{title}</h3><ul>{sorted.map(row=><li key={row.key} title={`${number(row.calls)} calls · ${number(row.input_tokens)} input · ${number(row.output_tokens)} output tokens`}><div><span>{row.label}</span><strong>{metric==='cost'?(row.unpriced_calls===row.calls?'Unpriced':money(row.cost)):number(value(row,metric))}</strong></div><div className="bar-track" aria-hidden="true"><span style={{width:`${value(row,metric)/maximum*100}%`}}/></div></li>)}</ul></section>
}

function Timeline({rows,metric,bucket}: {rows:Row[],metric:string,bucket:string}){
  const [selected,setSelected]=useState<number|null>(null);
  const canvas=useRef<SVGSVGElement>(null),[width,setWidth]=useState(700);
  useEffect(()=>{const observer=new ResizeObserver(entries=>setWidth(Math.max(260,entries[0].contentRect.width)));if(canvas.current)observer.observe(canvas.current);return()=>observer.disconnect()},[]);
  useEffect(()=>setSelected(null),[rows,metric]);
  const height=220,left=58,bottom=30,top=14,plot=width-left-12,step=plot/rows.length;
  const maximum=Math.max(metric==='cost'?.0001:1,...rows.map(r=>value(r,metric)))*1.1;
  const scale=(n:number)=>n/maximum*(height-bottom-top);
  const active=selected===null?null:rows[Math.min(selected,rows.length-1)];
  const ticks=Array.from(new Set([0,Math.floor((rows.length-1)/2),rows.length-1]));
  const describe=(r:Row)=>`${bucket==='week'?'Week of ':''}${label(r.key)}: ${metric==='cost'?money(r.cost):number(value(r,metric))} ${metric==='cost'?'estimated USD':metric}; ${number(r.calls)} calls`;
  return <section className="usage-chart"><div className="section-title"><h3>Over time</h3><small>{bucket==='week'?'Weeks start Monday':'Daily totals'} · Boston time</small></div>
    <svg ref={canvas} className="usage-timeline" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${metric==='cost'?'Estimated cost':metric==='tokens'?'Token usage':'Model calls'} over time. Use left and right arrows to inspect periods.`} tabIndex={0}
      onFocus={()=>setSelected(rows.length-1)} onKeyDown={e=>{if(e.key==='ArrowLeft'||e.key==='ArrowRight'){e.preventDefault();setSelected(n=>Math.max(0,Math.min(rows.length-1,(n??rows.length-1)+(e.key==='ArrowLeft'?-1:1))))}}}>
      {[0,.5,1].map(f=><g key={f}><line x1={left} x2={width-12} y1={height-bottom-scale(maximum*f)} y2={height-bottom-scale(maximum*f)} className="chart-grid"/><text x={left-8} y={height-bottom-scale(maximum*f)+4} textAnchor="end">{metric==='cost'?money(maximum*f):compact(maximum*f)}</text></g>)}
      {rows.map((row,i)=>{const x=left+i*step+step*.12,w=step*.76,total=value(row,metric),h=scale(total);return <g key={row.key} onMouseEnter={()=>setSelected(i)} onClick={()=>setSelected(i)}><title>{describe(row)}</title><rect x={left+i*step} y={top} width={step} height={height-bottom-top} fill={selected===i?'#eef2f7':'transparent'}/><rect x={x} y={height-bottom-h} width={w} height={h} fill="#5476b4"/>{metric==='tokens'&&<rect x={x} y={height-bottom-scale(row.output_tokens)} width={w} height={scale(row.output_tokens)} fill="#6baca3"/>}</g>})}
      {ticks.map(i=><text key={i} x={left+(i+.5)*step} y={height-5} textAnchor={i===0?'start':i===rows.length-1?'end':'middle'}>{label(rows[i].key)}</text>)}
    </svg>
    <div className="chart-caption" aria-live="polite">{active?describe(active):'Hover, tap, or use arrow keys to inspect a period.'}</div>
    {metric==='tokens'&&<div className="chart-legend"><span><i/>Input</span><span><i/>Output</span><small>Cached input and reasoning are already included.</small></div>}
  </section>
}

export function UsageCharts({api}: {api:(path:string,method?:string,body?:undefined,signal?:AbortSignal)=>Promise<Row>}){
  const [days,setDays]=useState('30'),[bucket,setBucket]=useState('day'),[provider,setProvider]=useState('all'),[metric,setMetric]=useState('tokens');
  const [data,setData]=useState<Row|null>(null),[error,setError]=useState(''),[loading,setLoading]=useState(true);
  useEffect(()=>{
    const controller=new AbortController();
    const {signal}=controller;
    let fetching=false;
    setLoading(true);setError('');setData(null);
    async function load(){
      if(fetching||document.hidden)return;
      fetching=true;
      try{
        const next=await api('/usage?'+new URLSearchParams({days,bucket,provider}),'GET',undefined,signal);
        if(!signal.aborted){setData(next);setError('')}
      }catch(e){if(!signal.aborted)setError((e as Error).message)}
      finally{fetching=false;if(!signal.aborted)setLoading(false)}
    }
    void load();
    const timer=setInterval(load,60000);
    document.addEventListener('visibilitychange',load);
    return ()=>{controller.abort();clearInterval(timer);document.removeEventListener('visibilitychange',load)};
  },[days,bucket,provider,api]);
  const t=data?.total;
  return <div className="usage-dashboard" aria-busy={loading}>
    <div className="chart-controls">
      <label>Lookback<select aria-label="Lookback" value={days} onChange={e=>setDays(e.target.value)}><option value="7">7 days</option><option value="30">30 days</option><option value="90">90 days</option><option value="365">1 year</option></select></label>
      <label>Group by<select aria-label="Group by" value={bucket} onChange={e=>setBucket(e.target.value)}><option value="day">Day</option><option value="week">Week</option></select></label>
      <label>Measure<select aria-label="Measure" value={metric} onChange={e=>setMetric(e.target.value)}><option value="tokens">Tokens</option><option value="cost">Estimated cost</option><option value="calls">Model calls</option></select></label>
      <label>Account<select aria-label="Account" value={provider} onChange={e=>setProvider(e.target.value)}><option value="all">API + Codex</option><option value="api">API only</option><option value="codex">Codex only</option></select></label>
    </div>
    {error&&<p role="alert" className="inline-error">{error}</p>}
    {loading&&<p className="helper">Loading usage…</p>}
    {data&&t&&<>{!t.calls?<div className="model-empty"><ChartColumn className="setting-glyph" aria-hidden/><div><strong>No model calls in this period</strong><small>Change the date range or account to see other activity.</small></div></div>:<>
      <div className="usage-totals"><div><small>Total tokens</small><strong>{number(t.input_tokens+t.output_tokens)}</strong></div><div><small>Model calls</small><strong>{number(t.calls)}</strong></div>{data.providers.map((p:Row)=><div key={p.key}><small>{p.key==='api'?'Estimated API cost':'Codex API equivalent'}</small><strong>{p.unpriced_calls===p.calls?'Unpriced':money(p.cost)}</strong></div>)}</div>
      {metric==='cost'&&<p className="helper">{provider==='all'?'Charts combine estimated API spending and the API equivalent of Codex usage.':provider==='codex'?'Charts show the API equivalent of Codex usage.':'Charts show estimated API spending.'} Codex equivalents are not subscription charges.</p>}
      <Timeline rows={data.timeline} metric={metric} bucket={bucket}/>
      <div className="usage-breakdowns"><Breakdown title="By model" rows={data.models} metric={metric}/><Breakdown title="By section" rows={data.sections} metric={metric}/></div>

      {t.unpriced_calls>0&&<p className="helper">{t.unpriced_calls} calls have no known price. Cost charts exclude them; token and call charts include them.</p>}
    </>}</>}
  </div>
}
