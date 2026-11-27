export type Horizon='standard'|'1w'|'1m'|'3m'
export type HoldingPeriod={id:Horizon;name:string;sessions:number|null;description?:string;note?:string}
export const holdingPeriods:HoldingPeriod[]=[
 {id:'standard',name:'Daily signals',sessions:null,description:'Five selectable daily rules; no fixed holding limit.'},
 {id:'1w',name:'1 week',sessions:5,description:'SMA10/50 trend, 5-session momentum and 10-session breakout.'},
 {id:'1m',name:'1 month',sessions:21,description:'SMA20/100 trend, 21-session momentum and 20-session breakout.'},
 {id:'3m',name:'3 months',sessions:63,description:'SMA50/200 trend, 63-session momentum and 55-session breakout.'},
]
export const holdingPeriod=(key?:string)=>holdingPeriods.find(p=>p.id===key)||holdingPeriods[0]
export function HorizonSelect({value,onChange,disabled=false}:{value:Horizon;onChange:(h:Horizon)=>void;disabled?:boolean}){
 return <label className="horizon-select"><span>Holding period</span><select aria-label="Holding period" value={value} disabled={disabled} onChange={e=>onChange(e.target.value as Horizon)}>{holdingPeriods.map(p=><option key={p.id} value={p.id}>{p.name}{p.sessions?` · ~${p.sessions} sessions`:''}</option>)}</select></label>
}
