import React from 'react';
import {HoldingReview,SaleComparison} from './InvestmentReasoning';
import SwingRecovery from './SwingRecovery';
import {TrackJudgment} from './ThesisReviews';
import StockFundamentals,{type StockFactors} from './StockFundamentals';

const number=(v:any)=>v==null?'—':Number(v).toLocaleString('zh-CN',{maximumFractionDigits:2});
const time=(v:any)=>v?new Date(v).toLocaleString('zh-CN'):'未取得';
const names:any={buy:'买入',add:'加仓',reduce:'减仓',exit:'退出',hold:'持有',observe:'观察'};
const exitModes:any={risk_exit:'风险优先退出',rebound_exit:'择价退出',rebalance:'超配部分减仓',replacement:'比较后换仓',observe:'先观察，复查后决定'};

export function PlanEvidence({row,plan,navigate}:{row:any;plan:any;navigate:(page:string)=>void}){
 const holding=row.holding_review,exiting=row.exit_review,revisit=row.review_plan;
 const missing=[...new Set<string>([...(holding?.missing_data||[]),...(revisit?.missing_data||[])])];
 const invalidations=[...new Set<string>([...(row.invalidations||[]),...(holding?.failure_condition?[holding.failure_condition]:[])])];
 const failed=row.research_status==='failed',insufficient=holding?.status==='insufficient'||row.fund_decision==='insufficient_data'||missing.length>0;
 const next=revisit?.check||(missing.length?`补齐并核对${missing.join('、')}，再评估原判断。`:failed?'重新运行该证券研究并核对数据来源。':exiting?.review_condition||holding?.milestone||
  (row.kind==='stock'?'查看交易所最新公告和定期报告，核对持有依据与失效条件。':'查看基金最新定期报告和配置说明，核对原配置用途与风险。'));
 const when=revisit?.when||holding?.review_condition||exiting?.review_condition||(failed?'取得研究结果后复查。':insufficient?'补齐关键资料后复查。':'出现新证据时复查，可在跟踪中设置最迟日期。');
 const origin=plan.proposals?.find((proposal:any)=>proposal.key===row.key)||plan.calculation?.items?.find((proposal:any)=>proposal.key===row.key);
 return <div className="plan-evidence" id={'plan-evidence-'+row.key} tabIndex={-1}>
  <p><b>判断依据</b>　{row.reason}</p>
  {row.portfolio_note&&<p><b>组合取舍</b>　{row.portfolio_note}</p>}
  <p><b>反证与风险</b>　{row.risks?.join('；')||'本次未形成可核实的反证，复查时补核。'}</p>
  <p><b>失效条件</b>　{invalidations.join('；')||'待核实原判断的失效条件。'}</p>
  <p><b>资料缺项</b>　{missing.join('；')||(failed?'本次研究未完成，资料待核对。':insufficient?'当前支持证据不足，按下列路径核对。':'本次研究未列出影响判断的缺项。')}</p>
  <p><b>复查路径</b>　{next}</p>
  <p><b>复查时间</b>　{when}</p>
  {insufficient&&<p className="notice">先完成上述复查。{Number(row.quantity)>0?'当前股数和金额用于检视条件情景。':'证据补齐后再决定是否制定交易条件。'}</p>}
  {row.evidence_ids?.length>0&&<details><summary>查看研究引用</summary><p>{row.evidence_ids.join('、')} · {time(plan.stages?.find((stage:any)=>stage.key===row.key)?.research_at||plan.research_captured_at)}</p></details>}
  {plan.status==='completed'&&origin&&!origin.summary_omitted&&origin.research_status!=='failed'&&
   <TrackJudgment key={plan.id+row.key} kind="plan" identity={plan.id} securityKey={row.key}
    condition={revisit?.when||holding?.failure_condition||exiting?.exit_trigger||invalidations[0]||''} nextStep={next} navigate={navigate}/>}
 </div>;
}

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

export default function StockActions({calc,plan,selected,onSelect,onDetails,navigate}:{calc:any,plan:any,selected:string[],onSelect:(key:string,value:boolean)=>void,onDetails:(key:string)=>void,navigate:(page:string)=>void}){
 const order=new Map<string,number>((plan.calculation?.portfolio_review?.priorities||[]).map((row:any,i:number)=>[row.key,i]));
 const factors=new Map<string,StockFactors>((plan.calculation?.decision_framework?.stocks||[]).map((stock:StockFactors)=>[stock.key,stock]));
 const rows=calc.items.filter((r:any)=>r.kind==='stock').sort((a:any,b:any)=>(order.get(a.key)??Infinity)-(order.get(b.key)??Infinity));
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
  const title=(plan.input_changed?'原判断 · ':'')+(r.research_status==='failed'?'研究失败，待重新评估':r.status==='waiting_review'?'本次先等待，暂不卖出':qty>0?(r.action==='reduce'&&direction==='exit'?'先减仓，后续复查退出条件':`条件${names[r.action]}`):direction==='hold'?'继续持有，暂不加仓':direction==='exit'?'考虑退出，先核对条件':direction==='reduce'?'考虑减仓，先核对条件':'暂不交易，继续观察');
  return <article className="stock-operation" key={r.key} aria-label={r.code+'股票操作建议'}>
   <div className="section-heading"><div><b>{r.name} <small>{r.code}</small></b><h4>{title}</h4></div><span className="operation-status">{state}</span></div>
   <PlanEvidence row={r} plan={plan} navigate={navigate}/>
   <StockFundamentals stock={factors.get(r.key)}/>
   <ExitDecision row={r} historical={!!plan.input_changed}/>
   <HoldingReview row={r}/>
   {qty>0?<details className="plan-execution-spec"><summary>查看交易条件与试算</summary><div className="operation-facts"><p><small>条件价格</small><strong>{number(r.price_min)}～{number(r.price_max)} 元</strong></p><p><small>数量与参考成交额</small><strong>{verb} {number(qty)} 股 · ¥{number(r.amount)}</strong><small>按 {number(r.calculation_price)} 元试算，预计费用 ¥{number(r.fees?.total)}</small></p><p><small>持仓数量情景</small><strong>{number(r.holding_quantity)} → {number(r.after_quantity)} 股</strong>{r.target_max!=null&&<small>目标 {number(r.target_min)}%～{number(r.target_max)}% · 情景占比 {number(r.after_weight)}%</small>}</p></div>
    <p className="muted">方案报价 {number(r.current_price)} 元 · {time(r.quote_time)}。价格进入区间也不保证成交。</p>{targetUnmet&&<p className="notice">{r.target_check.note}</p>}</details>:r.note&&<p className="muted">{r.note}</p>}
   <SwingRecovery row={r}/>
   <div className="actions">{qty>0&&<label className="check-label"><input type="checkbox" aria-label={r.code+'选入预演'} checked={selected.includes(r.key)} disabled={plan.input_changed||plan.sizing_refresh_required} onChange={e=>onSelect(r.key,e.target.checked)}/>选入预演</label>}<button onClick={()=>onDetails(r.key)}>{qty>0?'调整股数 / 记录执行':'查看执行缺口与依据'}</button></div>
  </article>;
 })}</div>;
}
