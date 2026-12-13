import React from 'react';

type Priority={key:string;name:string;level:string;reasons:string[]};
type Review={
 captured_at:string;
 issues:{code:string;text:string}[];
 priorities:Priority[];
 cash:string|null; cash_reserve:string|null; cash_headroom:string|null;
 stock_weight_pct:string|null; stock_limit_pct:string|null; single_limit_pct:string|null;
 disclosed_equity_pct:string|null; disclosed_bond_pct:string|null;
 unknown_funds:{key:string;name:string;value:string|null}[];
 known_unpenetrated_fund_value:string; note:string;
};
const fmt=(value:string|null,unit:string)=>value==null?'待核对':Number(value).toLocaleString('zh-CN',{maximumFractionDigits:2})+unit;

export default function PortfolioReview({review,compact=false,onSettings}:{review?:Review;compact?:boolean;onSettings?:()=>void}){
 if(!review)return null;
 const priorities=review.priorities.filter(row=>row.reasons.length>0);
 return <div className={compact?'portfolio-review':'action-item portfolio-review'}>
  <h3>组合约束</h3>
  {!compact&&<p className="muted">依据快照 {new Date(review.captured_at).toLocaleString('zh-CN')}</p>}
  {review.issues.map((issue,i)=><p className="notice" key={issue.code+i}>{issue.text}</p>)}
  <p>已确认可用资金 {fmt(review.cash,' 元')} · 储备 {fmt(review.cash_reserve,' 元')} · 扣除储备后 {fmt(review.cash_headroom,' 元')}</p>
  <p>直接股票 {fmt(review.stock_weight_pct,'%')} · 直接股票上限 {fmt(review.stock_limit_pct,'%')} · 单只上限 {fmt(review.single_limit_pct,'%')}</p>
  {!compact&&<p className="muted">仓位上限用于风险核对，具体配置目标依据研究判断。</p>}
  {priorities.length>0&&<div><b>优先复查</b><ul>{priorities.slice(0,compact?4:priorities.length).map(row=><li key={row.key}>{row.name} · {row.reasons.join('；')}</li>)}</ul></div>}
  <details>
   <summary>基金披露敞口{review.unknown_funds.length>0&&` · ${review.unknown_funds.length} 项权益穿透未知`}</summary>
   <p>权益披露情景 {fmt(review.disclosed_equity_pct,'%')} · 债券披露情景 {fmt(review.disclosed_bond_pct,'%')}</p>
   {review.unknown_funds.length>0&&<p>权益穿透未知：{review.unknown_funds.map(fund=>fund.name).join('、')}。其中有可用净值的部分市值 {fmt(review.known_unpenetrated_fund_value,' 元')}。</p>}
   <p className="muted">{review.note}</p>
  </details>
  {onSettings&&review.issues.some(issue=>['cash_unconfirmed','cash_below_reserve','settings_unconfirmed'].includes(issue.code))&&<div className="actions"><button onClick={onSettings}>核对资金与设置</button></div>}
 </div>;
}
