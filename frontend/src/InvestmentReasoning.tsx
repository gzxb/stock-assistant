import React from 'react';

const sources:Record<string,string>={financial_trends:'财务趋势',income:'利润表',cashflow:'现金流',balance:'资产负债表',valuation_history:'历史估值',peer_valuation:'同日同行估值',daily_history:'历史行情',industry_history:'行业行情',announcement_pdfs:'公告原文',official_announcements:'官方公告',announcement_texts:'公告正文',execution_prices:'未复权成交价格'};

export function HoldingReview({row}:{row:any}){
 if(row.kind==='fund'||row.research_status==='failed'||row.action==='exit')return null;
 const review=row.holding_review;
 if(!review)return <p className="notice">该次研究尚缺持有逻辑、兑现条件和复查期限，请补充研究。</p>;
 const insufficiencyNames:Record<string,string>={data_gap:'关键资料待补齐',evidence_unfavorable:'当前证据暂不支持该持有策略',mixed:'资料与策略条件均待确认'};
 return <details className="action-item"><summary>{review.status==='supported'?'持有或保留余仓的依据':insufficiencyNames[review.insufficiency_kind]||'持有依据待确认，查看原因和复查安排'}</summary>
  {review.missing_data?.length>0&&<p className="notice">待补资料　{review.missing_data.join('；')}</p>}
  <p><b>持有逻辑</b>　{review.thesis}</p>
  <p><b>估值与局限</b>　{review.valuation}</p>
  <p><b>兑现条件</b>　{review.milestone}</p>
  <p><b>复查期限</b>　{review.review_condition}</p>
  <p><b>失效条件</b>　{review.failure_condition}</p>
  <p className="muted">依据 {review.evidence_ids.map((id:string)=>sources[id.split(':').pop()||'']||'已引用的研究资料').filter((name:string,index:number,list:string[])=>list.indexOf(name)===index).join('、')||'正面依据待补齐'}</p>
 </details>;
}

export function SaleComparison({plan}:{plan:any}){
 const review=plan.sale_comparison;
 if(!review)return null;
 const names=new Map((plan.calculation?.items||[]).map((r:any)=>[r.key,r.name]));
 return <details className="action-item"><summary>为什么优先调整这些股票</summary>
  <p><b>选择依据</b>　{review.selection_reason}</p>
  {review.alternatives.map((r:any)=><div className="action-item" key={r.key}>
   <b>{String(names.get(r.key)||r.key.split('|').pop())}</b>
   <p>{r.tradeoff}</p><p><b>费用与机会成本</b>　{r.costs}</p>
  </div>)}
  <p><b>保留下来的风险</b>　{review.remaining_risk}</p>
  <p><b>下一次复查</b>　{review.revisit}</p>
 </details>;
}
