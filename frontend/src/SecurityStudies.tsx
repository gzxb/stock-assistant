import React from 'react';
import ChatEntry from './ChatEntry';
import {HoldingReview} from './InvestmentReasoning';

const actions:any={buy:'买入',add:'加仓',reduce:'减仓',exit:'退出',hold:'持有',observe:'观察'};
const time=(v:any)=>v?new Date(v).toLocaleString('zh-CN'):'未记录';

export default function SecurityStudies({plan,names}:{plan:any,names:any[]}){
 const stages=plan.stages||[];
 if(!stages.length)return null;
 const completed=stages.filter((s:any)=>s.status==='completed').length,failed=stages.filter((s:any)=>s.status==='failed').length;
 const pending=stages.length-completed-failed,ready=plan.status==='completed'&&!!plan.calculation;
 const label=(key:string)=>names.find(a=>a.key===key)?.name||key.split('|').pop();
 return <details open={!ready||failed>0} className="security-studies"><summary>单证券研究：{completed} 项完成{failed>0&&`，${failed} 项失败`}{pending>0&&`，${pending} 项待完成`}</summary>
  {!ready&&<p className="notice">{completed===stages.length?'单证券研究已完成，组合方案尚未生成。':'已完成的单证券研究已保存。'}下方可查看研究方向和依据；组合取舍、资金与交易条件尚未核对，不作为执行方案。{plan.resume?.summary?'可仅重试组合汇总，不重复调用已完成的单证券研究。':plan.resume?.note||''}</p>}
  {stages.map((s:any)=>{
   const p=s.proposal;
   return <div className="action-item" key={s.key}>
    <b>{label(s.key)} · {s.key.split('|').pop()}</b>
    <ChatEntry securityKey={s.key} reportTaskId={'plan:'+plan.id}/>
    <p>{s.status==='completed'?(s.reused?'已复用有效研究':'研究已完成'):s.status==='failed'?'研究失败':s.status==='pending'?'等待研究':'正在研究'}{s.status==='completed'&&p&&` · 本次研究：${actions[p.action]||'观察'}`}{s.status==='completed'&&p?.direction&&p.direction!==p.action&&` · 后续方向：${actions[p.direction]||'观察'}`}</p>
    {s.error&&<p className="notice">{s.error}</p>}
    {s.status==='completed'&&p&&<details><summary>查看单证券研究依据</summary>
     <p className="muted">研究时间 {time(s.research_at||s.finished_at||plan.research_captured_at)}；以下为该次研究，未自动更新为当前建议。</p>
     <p>{p.reason}</p>
     {s.key.includes('|stock|')&&<HoldingReview row={p}/>}
     {p.exit_review?.reduction_basis&&<><p><b>目标幅度依据：</b>{p.exit_review.reduction_basis.target_reason}</p><p><b>少减一些的取舍：</b>{p.exit_review.reduction_basis.smaller_change}</p><p><b>分批节奏：</b>{p.exit_review.reduction_basis.pace}</p></>}
     {p.risks?.length>0&&<p><b>风险：</b>{p.risks.join('；')}</p>}
     {p.invalidations?.length>0&&<p><b>复查或失效条件：</b>{p.invalidations.join('；')}</p>}
    </details>}
   </div>;
  })}
 </details>;
}
