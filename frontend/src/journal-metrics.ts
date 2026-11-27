import type {Trade, Quote} from './journal'

export function positionMetrics(t:Trade,q?:Quote){
  const current=q?.price?Number(q.price):null
  const value=t.status==='CLOSED'?Number(t.exit_price):current
  const change=value===null?null:(value/Number(t.entry_price)-1)*100
  const pnl=value===null?null:(value-Number(t.entry_price))*t.quantity-Number(t.entry_fees)-(t.status==='CLOSED'?Number(t.exit_fees):0)
  const progress=value!==null&&t.target_price?Math.max(0,Math.min(100,(value-Number(t.entry_price))/(Number(t.target_price)-Number(t.entry_price))*100)):null
  const label=t.status==='CLOSED'?'Closed':current===null?'Quote unavailable':t.stop_loss&&current<=Number(t.stop_loss)?'Stop reached':t.target_price&&current>=Number(t.target_price)?'Target reached':'Open'
  return {current,change,pnl,progress,label}
}
