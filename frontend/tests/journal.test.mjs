import test from 'node:test'
import assert from 'node:assert/strict'
import {positionMetrics} from '../src/journal-metrics.ts'
const trade={status:'OPEN',entry_price:'100',entry_fees:'2',exit_fees:'0',quantity:10,target_price:'120',stop_loss:'90'}
const quote=(price)=>({price:String(price)})
test('market gains use entry for percentage and fees for position P&L',()=>{
  const m=positionMetrics(trade,quote(110))
  assert.ok(Math.abs(m.change-10)<1e-10)
  assert.equal(m.pnl,98)
  assert.equal(m.progress,50)
  assert.equal(m.label,'Open')
})
test('target and stop observations clamp progress without closing a position',()=>{
  assert.equal(positionMetrics(trade,quote(125)).progress,100)
  assert.equal(positionMetrics(trade,quote(125)).label,'Target reached')
  assert.equal(positionMetrics(trade,quote(85)).progress,0)
  assert.equal(positionMetrics(trade,quote(85)).label,'Stop reached')
  assert.equal(trade.status,'OPEN')
})
test('missing quotes and targets do not invent a return or progress',()=>{
  const m=positionMetrics(trade)
  assert.equal(m.current,null);assert.equal(m.change,null);assert.equal(m.pnl,null)
  assert.equal(m.label,'Quote unavailable')
  assert.equal(positionMetrics({...trade,target_price:null},quote(110)).progress,null)
})
test('closed results use saved exit and both fees even when current quote changes',()=>{
  const m=positionMetrics({...trade,status:'CLOSED',exit_price:'120',exit_fees:'3'},quote(80))
  assert.equal(m.current,80);assert.ok(Math.abs(m.change-20)<1e-10)
  assert.equal(m.pnl,195);assert.equal(m.label,'Closed');assert.equal(m.progress,100)
})
