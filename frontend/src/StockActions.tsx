import React from 'react';
import {HoldingReview,SaleComparison} from './InvestmentReasoning';
import SwingRecovery from './SwingRecovery';

const number=(v:any)=>v==null?'—':Number(v).toLocaleString('zh-CN',{maximumFractionDigits:2});
const time=(v:any)=>v?new Date(v).toLocaleString('zh-CN'):'未取得';
const names:any={buy:'买入',add:'加仓',reduce:'减仓',exit:'退出',hold:'持有',observe:'观察'};
const exitModes:any={risk_exit:'风险优先退出',rebound_exit:'择价退出',rebalance:'超配部分减仓',replacement:'比较后换仓',observe:'先观察，复查后决定'};

function ExitDecision({row,historical}:{row:any,historical:boolean}){
 const review=row.exit_review,recovery=row.recovery_context,basis=review?.reduction_basis;
 if(row.research_status==='failed')return null;
 if(!review)return ['reduce','exit'].includes(row.direction||row.action)?<p className="notice">{historical?'原方案':'本项研究'}缺少等待、分批与留现金的比较，需重新生成研究；“考虑退出”不等于立即全部卖出。</p>:null;
 return <div className="exit-decision" aria-label={row.code+'退出比较'}>
  <b>{review.mode==='rebound_exit'?(row.action==='reduce'?'先分批减持，余仓复查':row.action==='observe'?'先等待复查，暂不卖出':'等待价格条件后退出'):exitModes[review.mode]}</b>
  <p><b>本次安排：</b>{review.why_now}</p>
  <p><b>回本偏好：</b>{review.preference_response}</p>
  {recovery?.cost_price!=null&&<p className="muted">账本摊薄成本 {number(recovery.cost_price)} 元{recovery.required_rise_pct!=null&&(Number(recovery.required_rise_pct)>0?` · 按方案报价仍需上涨约 ${number(recovery.required_rise_pct)}% 才到成本`:' · 方案报价已达到摊薄成本')}。{recovery.note}</p>}
  <p><b>复查条件：</b>{review.review_condition}</p>
  <p><b>提前调整条件：</b>{review.exit_trigger}</p>
  {row.action==='reduce'&&<div className="action-item"><b>减仓幅度与节奏</b>
   <p className="muted">{review.mode==='rebalance'?'目标用于恢复已设置的仓位约束。':'目标为本次研究判断，不是你设置的强制减仓比例。'}</p>
   {basis?<><p><b>为什么是这个目标：</b>{basis.target_reason}</p><p><b>少减一些的取舍：</b>{basis.smaller_change}</p><p><b>分批安排：</b>{basis.pace}</p></>:<p className="notice">原方案尚缺目标幅度、较小调整与分批节奏的依据，需重新研究；股数算得出不代表减仓幅度已有充分依据。</p>}
  </div>}
  <details><summary>等待、部分减持与留现金怎么比较</summary>
   <p><b>继续持有或等反弹：</b>{review.why_wait}</p>
   <p><b>先减一部分：</b>{review.why_partial}</p>
   <p><b>资金去向：</b>{review.cash_use}</p>
   <p><b>可能判断错在哪里：</b>{review.uncertainty}</p>
   {row.replacement_review?.validated?<><p><b>具体替代：</b>{row.replacement_review.target_name} · {row.replacement_review.target_key.split('|').pop()}</p>
    <p>{row.replacement_review.versus_hold}</p><p>{row.replacement_review.versus_cash}</p><p>{row.replacement_review.funding_reason}</p><p>{row.replacement_review.risks}</p>
    <p className="muted">替代买入仍受独立预算及交易条件限制，未成交卖出款不用于买入。</p></>:review.mode==='replacement'&&<p className="notice">尚未完成具体替代标的比较，本次不据此卖出。</p>}
  </details>
 </div>;
}

export default function StockActions({calc,plan,selected,onSelect,onDetails}:{calc:any,plan:any,selected:string[],onSelect:(key:string,value:boolean)=>void,onDetails:(key:string)=>void}){
 const rows=calc.items.filter((r:any)=>r.kind==='stock');
 if(!rows.length)return null;
 const active=rows.filter((r:any)=>['buy','add','reduce','exit'].includes(r.action)&&Number(r.quantity)>0);
 return <div className="stock-actions"><h3>股票操作建议</h3>
 {plan.reasoning_issues?.map((issue:string)=><p className="notice" key={issue}>{issue}</p>)}
 <SaleComparison plan={plan}/>
 <p className="muted">{plan.input_changed?'以下为历史研究及原数量，当前不可作为执行建议，请重新生成研究。':<>{active.length?`${active.length} 只形成买卖条件，其余持有或等待。`:'当前没有形成可预演的买卖数量，请逐只查看原因。'}以下是方案建议，尚未执行。</>}报价核对于 {time(calc.quote_refresh?.checked_at||plan.finished_at)}；盘中先刷新执行条件，再预演核对。</p>
 {rows.map((r:any)=>{
  const qty=Number(r.quantity),direction=r.direction||r.action;
  const verb=['buy','add'].includes(r.action)?'买入':'卖出';
  const targetUnmet=r.target_check?.met===false;
  const state=r.research_status==='failed'?'研究失败，待重新评估':plan.input_changed?'原方案已失效':plan.sizing_refresh_required?'原数量待重算':plan.validity==='review'?'报价待刷新核对':targetUnmet?'部分减持，目标未完成':({ready:'生成时条件满足',conditional:'等待价格或交易条件',waiting_review:'先等待条件或完成比较',awaiting_execution:'执行条件待补齐',blocked:'暂不能形成数量',not_selected:'未选入本次预演'} as any)[r.status]||(r.action==='hold'?'继续持有，暂不交易':'观察，暂不交易');
  const title=(plan.input_changed?'原方案：':'')+(r.research_status==='failed'?'研究失败，待重新评估':qty>0?`${verb} ${number(qty)} 股${r.action==='exit'?' · 退出':r.action==='reduce'?(direction==='exit'?' · 本次减持，后续考虑退出':' · 减仓'):''}`:r.status==='waiting_review'?'本次先等待，暂不卖出':direction==='hold'?'继续持有，暂不加仓':direction==='exit'?'计划退出，执行条件待补齐':direction==='reduce'?'计划减仓，执行条件待补齐':'暂不交易，继续观察');
  return <article className="stock-operation" key={r.key} aria-label={r.code+'股票操作建议'}>
   <div className="section-heading"><div><b>{r.name} <small>{r.code}</small></b><h4>{title}</h4></div><span className="operation-status">{state}</span></div>
   {qty>0?<><div className="operation-facts"><p><small>条件价格</small><strong>{number(r.price_min)}～{number(r.price_max)} 元</strong></p><p><small>参考成交额</small><strong>¥{number(r.amount)}</strong><small>按 {number(r.calculation_price)} 元试算，预计费用 ¥{number(r.fees?.total)}</small></p><p><small>持仓数量情景</small><strong>{number(r.holding_quantity)} → {number(r.after_quantity)} 股</strong>{r.target_max!=null&&<small>目标 {number(r.target_min)}%～{number(r.target_max)}% · 情景占比 {number(r.after_weight)}%</small>}</p></div>
    <p className="muted">方案报价 {number(r.current_price)} 元 · {time(r.quote_time)}。价格进入区间也不保证成交。</p></>:<p>{r.action==='hold'?'本次不新增买卖；持有逻辑或风险变化时再评估。':r.note||'尚未形成足够的操作依据。'}</p>}
   {targetUnmet&&<p className="notice">{r.target_check.note}</p>}
   <ExitDecision row={r} historical={!!plan.input_changed}/>
   <HoldingReview row={r}/>
   <SwingRecovery row={r}/>
   {r.portfolio_note&&<p><b>组合安排：</b>{r.portfolio_note}</p>}
   <details><summary>为什么{names[direction]||'观察'}，什么情况下调整</summary><p>{r.reason}</p>{r.risks?.map((s:string,i:number)=><p key={'risk'+i}>{s}</p>)}{r.invalidations?.map((s:string,i:number)=><p key={i}>{s}</p>)}</details>
   <div className="actions">{qty>0&&<label className="check-label"><input type="checkbox" aria-label={r.code+'选入预演'} checked={selected.includes(r.key)} disabled={plan.input_changed||plan.sizing_refresh_required} onChange={e=>onSelect(r.key,e.target.checked)}/>选入预演</label>}<button onClick={()=>onDetails(r.key)}>{qty>0?'调整股数 / 记录执行':'查看执行缺口与依据'}</button></div>
  </article>;
 })}</div>;
}
