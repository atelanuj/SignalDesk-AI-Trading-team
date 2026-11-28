import {useEffect,useState} from 'react'
import {X,LoaderCircle} from 'lucide-react'
import type {Horizon} from './horizons'
type Candle={step:number;date:string;open:number;high:number;low:number;close:number;volume:number}
export type ActualPoint={date:string;actual_close:number;actual_open:number;actual_high:number;actual_low:number}
export type Forecast={tracking_id?:string;tracking_warning?:string;symbol:string;currency:string;status:string;message?:string;as_of?:string;observed_close?:number;context_bars?:number;model?:string;model_revision?:string;tokenizer_revision?:string;upstream_revision?:string;seed?:number;sample_count?:number;sampling_note?:string;calendar?:string;calendar_note?:string;candles?:Candle[]}
export type KronosEvidence={companies:Forecast[];omitted_symbols:string[];note:string;source:string}
const money=(n:number,currency:string)=>new Intl.NumberFormat(currency==='INR'?'en-IN':'en-US',{style:'currency',currency,maximumFractionDigits:2}).format(n)
function KronosCandleChart({forecast,actualPoints=[]}:{forecast:Forecast;actualPoints?:ActualPoint[]}){
 const candles=forecast.candles||[]
 const [inspected,setInspected]=useState<number|null>(null)
 if(!candles.length)return <p className="journal-note">No forecast candles were returned.</p>
 const selected=Math.min(inspected??candles.length-1,candles.length-1),candle=candles[selected]
 const actualByDate=new Map(actualPoints.map(p=>[p.date,p]))
 const actual=actualByDate.get(candle.date)
 const reference=forecast.observed_close
 const prices=[...candles.flatMap(c=>[c.low,c.high]),...actualPoints.flatMap(p=>[p.actual_low,p.actual_high])]
 if(reference!==undefined&&Number.isFinite(reference))prices.push(reference)
 const low=Math.min(...prices),high=Math.max(...prices),padding=Math.max((high-low)*.12,high*.002,0.01)
 const floor=low-padding,ceiling=high+padding
 const left=24,right=776,top=28,bottom=254,slot=(right-left)/candles.length
 const x=(i:number)=>left+slot*(i+.5),y=(price:number)=>bottom-(price-floor)/(ceiling-floor)*(bottom-top)
 const bodyWidth=Math.min(13,slot*.62),maxVolume=Math.max(...candles.map(c=>c.volume),1)
 const compact=(value:number)=>new Intl.NumberFormat('en',{notation:'compact',maximumFractionDigits:1}).format(value)
 const date=(value:string)=>new Date(value+'T12:00:00').toLocaleDateString(undefined,{month:'short',day:'numeric'})
 const ticks=[...new Set([0,Math.floor((candles.length-1)/2),candles.length-1])]
 return <figure className="kronos-chart">
  <figcaption>{actualPoints.length>0&&<span><i className="kronos-key realized"/>Realized candles</span>}<span><i className="kronos-key generated"/>Generated daily candles</span>{reference!==undefined&&<span><i className="kronos-key observed"/>Last observed close</span>}</figcaption>
  <div className="kronos-chart-readout" aria-live="polite" aria-atomic="true"><strong>Session {candle.step} · {date(candle.date)}</strong><span>Open <b>{money(candle.open,forecast.currency)}</b></span><span>High <b>{money(candle.high,forecast.currency)}</b></span><span>Low <b>{money(candle.low,forecast.currency)}</b></span><span>Close <b>{money(candle.close,forecast.currency)}</b></span><span>Generated volume <b>{compact(candle.volume)}</b></span>{actualPoints.length>0&&<span>Realized close <b>{actual?money(actual.actual_close,forecast.currency):'Not available yet'}</b></span>}</div>
  <div className="kronos-chart-scroll" tabIndex={0} role="region" aria-label={`${forecast.symbol} scrollable forecast chart`}>
   <svg className="kronos-candle-chart" viewBox="0 0 900 390" role="img" aria-label={`${forecast.symbol}: ${candles.length} experimental model-generated daily candlesticks and volume. Use the session slider below to inspect exact values.`} onPointerMove={e=>{const bounds=e.currentTarget.getBoundingClientRect();const position=(e.clientX-bounds.left)/bounds.width*900;setInspected(Math.max(0,Math.min(candles.length-1,Math.floor((position-left)/slot))))}}>
    <title>{forecast.symbol} · experimental Kronos forecast</title>
    <desc>Candles show generated open, high, low and close. Volume bars are also generated. The dashed line is the last observed close; future candles are not observed prices.</desc>
    {[0,1,2,3,4].map(i=>{const value=floor+(ceiling-floor)*i/4;return <g key={i}><line className="kronos-grid" x1={left} x2={right} y1={y(value)} y2={y(value)}/><text className="kronos-axis" x={right+14} y={y(value)+4}>{money(value,forecast.currency)}</text></g>})}
    {reference!==undefined&&<line className="kronos-observed-line" x1={left} x2={right} y1={y(reference)} y2={y(reference)}/>}
    <line className="kronos-cursor" x1={x(selected)} x2={x(selected)} y1={top} y2="344"/>
    {candles.map((c,i)=><g key={c.step} className={`kronos-candle ${c.close>=c.open?'rising':'falling'} ${i===selected?'inspected':''}`}><title>{`Generated session ${c.step} · ${c.date} · Open ${money(c.open,forecast.currency)} · High ${money(c.high,forecast.currency)} · Low ${money(c.low,forecast.currency)} · Close ${money(c.close,forecast.currency)}`}</title><line x1={x(i)} x2={x(i)} y1={y(c.high)} y2={y(c.low)}/><rect x={x(i)-bodyWidth/2} y={y(Math.max(c.open,c.close))} width={bodyWidth} height={Math.max(1.5,Math.abs(y(c.open)-y(c.close)))}/><rect className="kronos-volume" x={x(i)-bodyWidth/2} y={344-c.volume/maxVolume*45} width={bodyWidth} height={Math.max(.5,c.volume/maxVolume*45)}/></g>)}
    {candles.map((c,i)=>{const a=actualByDate.get(c.date);if(!a)return null;return <g key={c.date} className="kronos-actual-candle"><title>{`Realized ${c.date}: open ${money(a.actual_open,forecast.currency)}, high ${money(a.actual_high,forecast.currency)}, low ${money(a.actual_low,forecast.currency)}, close ${money(a.actual_close,forecast.currency)}`}</title><line x1={x(i)} x2={x(i)} y1={y(a.actual_high)} y2={y(a.actual_low)}/><rect x={x(i)-bodyWidth*.7} y={y(Math.max(a.actual_open,a.actual_close))} width={bodyWidth*1.4} height={Math.max(1.5,Math.abs(y(a.actual_open)-y(a.actual_close)))}/></g>})}
    <text className="kronos-axis" x={left} y="284">MODEL-GENERATED VOLUME</text><text className="kronos-axis" x={right+14} y="307">{compact(maxVolume)}</text>
    {ticks.map(i=><text className="kronos-axis" key={i} x={x(i)} y="370" textAnchor={i===0?'start':i===candles.length-1?'end':'middle'}>{date(candles[i].date)}</text>)}
   </svg>
  </div>
  <label className="kronos-scrubber">Inspect a generated session<input type="range" min={0} max={candles.length-1} step={1} value={selected} onChange={e=>setInspected(Number(e.target.value))} aria-label={`Inspect ${forecast.symbol} forecast session`} aria-valuetext={`Session ${candle.step}, ${candle.date}, generated close ${money(candle.close,forecast.currency)}`}/></label>
  <p className="journal-note kronos-chart-help">Hover the chart or move the slider for exact values. Green closes at or above its generated open; red closes below it. On small screens, scroll the chart horizontally. These candles are an experimental scenario, not price targets.</p>
 </figure>
}
export function KronosForecastView({data,actualPoints,onTrack}:{data:KronosEvidence;actualPoints?:ActualPoint[];onTrack?:()=>void}){
 return <section className="kronos-evidence"><h3>Kronos · experimental candle scenario</h3>{data.companies.map(row=><article className="kronos-company" key={row.symbol}><header><strong>{row.symbol}</strong><span className="source-status">{row.status}</span></header>{row.status!=='available'?<p className="journal-note">{row.message}</p>:<><p className="journal-note">Observed close: {row.observed_close!==undefined?money(row.observed_close,row.currency):'Unavailable'} · {row.as_of}. The {row.candles?.length} charted candles are <strong>model-generated daily candles</strong>; they are not observed prices, a profit forecast or price targets.</p><KronosCandleChart key={`${row.symbol}-${row.as_of}-${row.candles?.length}`} forecast={row} actualPoints={actualPoints}/><p className="journal-note">{row.tracking_id?'Saved unchanged for forward accuracy tracking.':row.tracking_warning||'This older forecast predates saved accuracy tracking.'} {row.tracking_id&&onTrack&&<button className="text-link" onClick={onTrack}>Open forecast tracker</button>}</p><p className="journal-note">{row.sampling_note} {row.calendar_note}</p><details><summary>Model provenance and reproducibility</summary><dl className="kronos-provenance"><dt>Model</dt><dd>{row.model}</dd><dt>Revision</dt><dd>{row.model_revision}</dd><dt>Tokenizer revision</dt><dd>{row.tokenizer_revision}</dd><dt>Upstream code</dt><dd>{row.upstream_revision}</dd><dt>Input / sampling</dt><dd>{row.context_bars} candles · seed {row.seed} · {row.sample_count} samples · {row.calendar} schedule</dd></dl></details></>}</article>)}{data.omitted_symbols.length>0&&<p className="journal-note">Not checked: {data.omitted_symbols.join(', ')}. Three-stock limit.</p>}<p className="journal-note">{data.note}</p><a className="text-link" href={data.source} target="_blank" rel="noreferrer">Kronos project and model documentation</a></section>
}
export function KronosForecastDialog({symbol,market,horizon,api,onClose,onTrack}:{onTrack?:()=>void;symbol:string;market:'IN'|'US';horizon:Horizon;api:<T>(path:string)=>Promise<T>;onClose:()=>void}){
 const [data,setData]=useState<KronosEvidence|null>(null),[error,setError]=useState('')
 useEffect(()=>{let live=true;api<KronosEvidence>(`/companies/${encodeURIComponent(symbol)}/kronos?market=${market}&horizon=${horizon}`).then(d=>{if(live)setData(d)}).catch(e=>{if(live)setError(e.message)});return()=>{live=false}},[symbol,market,horizon])
 return <div className="modal-backdrop" onClick={onClose}><section className="modal research-modal" role="dialog" aria-modal="true" aria-label="Experimental Kronos forecast" onClick={e=>e.stopPropagation()}><div className="modal-header"><div><div className="eyebrow">SEPARATE FROM OBSERVED PATTERNS</div><h2>{symbol} candle outlook</h2></div><button className="icon-button" aria-label="Close Kronos forecast" onClick={onClose}><X size={20}/></button></div>{error&&<p className="data-error" role="alert">{error}</p>}{!data&&!error&&<p className="journal-note" role="status"><LoaderCircle className="spin" size={16}/> Checking local model; inference can take up to 45 seconds.</p>}{data&&<KronosForecastView data={data} onTrack={onTrack}/>}</section></div>
}
