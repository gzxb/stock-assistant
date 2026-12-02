import React from 'react';

const number=(value:any)=>value==null?'—':Number(value).toLocaleString('zh-CN',{maximumFractionDigits:6});

export default function SwingRecovery({row}:{row:any}){
 const review=row.recovery_review,calculation=row.recovery_preview;
 const selected=row.strategy_basis?.confirmed?.adjustment==='swing_recovery';
 if(!review)return selected?<p className="notice">本次尚缺波段修复研究，请重新生成方案。</p>:null;
 return <details className="action-item" open><summary>波段修复安排 · {({eligible:'条件研究已形成',watch:'等待确认',avoid:'当前不适合'} as any)[review.status]}</summary>
  <p>{review.reason}</p>
  {review.status==='eligible'&&<>
   <p>机动仓上限 {number(review.tradable_pct)}%{calculation?.quantity&&`，参考 ${number(calculation.quantity)} 股`}，其余保留底仓。</p>
   <p>反弹减持研究区间 {number(review.sell_min)}～{number(review.sell_max)} 元</p>
   <p>回落接回研究区间 {number(review.buyback_min)}～{number(review.buyback_max)} 元</p>
  </>}
  <p><b>减持条件</b>　{review.sell_condition}</p>
  <p><b>接回条件</b>　{review.buyback_condition}</p>
  <p><b>停止条件</b>　{review.stop_condition}</p>
  <p><b>复查安排</b>　{review.review_condition}</p>
  <p><b>机会成本</b>　{review.opportunity_cost}</p>
  {calculation?.net_difference!=null&&<>
   <p>按机动仓上限同数量往返试算，卖出费用约 {number(calculation.sell_fees)} 元，接回费用约 {number(calculation.buy_fees)} 元，净价差约 {number(calculation.net_difference)} 元，摊薄净投入单价可减少约 {number(calculation.diluted_cost_change)} 元。</p>
   {calculation.status==='fee_blocked'&&<p className="notice">价差不足以覆盖双边费用，当前暂停波段股数方案。</p>}
  </>}
  <p className="muted">{calculation?.note||'价格、交易单位及费用待核对。'} 接回须在减持成交后重新分析，并核实可用资金和原持仓数量。</p>
 </details>;
}
