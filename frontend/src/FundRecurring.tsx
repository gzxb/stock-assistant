import React,{useEffect,useState} from 'react';
import {WeeklyChanges} from './ExecutionReview';

async function api(body?:any){
 const r=await fetch('/api/fund-recurring',body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Stock-Client':'local-ui'},body:JSON.stringify(body)});
 const d=await r.json();if(!r.ok)throw Error(d.detail||'基金定投计划读取失败');return d;
}
const days=['一','二','三','四','五','六','日'];
const fmt=(v:any)=>Number(v).toLocaleString('zh-CN',{maximumFractionDigits:2});

export default function FundRecurring({onSaved,onDirty}:{onSaved:()=>void;onDirty:(dirty:boolean)=>void}){
 const [data,D]=useState<any>(null),[plan,P]=useState<any>(null),[busy,B]=useState(false),[message,M]=useState('');
 useEffect(()=>{api().then(d=>{D(d);P(d.plan)}).catch(e=>M(e.message))},[]);
 function change(k:string,v:any){P((p:any)=>({...p,[k]:v}));onDirty(true);M('计划有修改，请保存后生成操作方案。');}
 async function save(){B(true);try{const d=await api(plan);D(d);P(d.plan);onDirty(false);onSaved();M('定投计划已保存，下次生成操作方案时生效。')}catch(e:any){M(e.message)}finally{B(false)}}
 return <section className="card"><details><summary>基金每周手动定投设置{plan?.enabled?' · 已开启':''}</summary><h2>基金每周手动定投</h2>
 <p className="muted">按每周基准金额上下调整，再分配到各只基金；减持或退出单独判断，不要求每周卖出。只生成建议，由你手动执行。</p>
 {message&&<p className="notice" role="status">{message}</p>}
 {!plan?<p>正在读取定投计划…</p>:<>
 <label className="check-label"><input type="checkbox" checked={plan.enabled} disabled={busy} onChange={e=>change('enabled',e.target.checked)}/>在操作方案中加入基金定投建议</label>
 <div className="plan-settings"><label>每周执行日<select value={plan.weekday} disabled={busy} onChange={e=>change('weekday',Number(e.target.value))}>{days.map((day,i)=><option key={day} value={i}>周{day}</option>)}</select></label>
 {([['base_amount','每周基准金额（元）'],['min_amount','常规投入下限（元）'],['max_amount','常规投入上限（元）']] as const).map(([k,label])=><label key={k}>{label}<input type="number" min="0.01" step="0.01" value={plan[k]} disabled={busy} onChange={e=>change(k,e.target.value)}/></label>)}</div>
 <label className="check-label"><input type="checkbox" checked={plan.allow_pause} disabled={busy} onChange={e=>change('allow_pause',e.target.checked)}/>允许本周暂停投入</label>
 <p className="muted">资金不足或缺少可靠依据时仍会降低金额或不分配；下限不是必须投入的金额。预算包含申购费用，未投入金额不自动累积到下周。</p>
 <details><summary>参与定投的基金（不指定时评估全部当前基金）</summary>{data.funds.map((fund:any)=><label className="check-label" key={fund.key}><input type="checkbox" checked={plan.fund_keys.includes(fund.key)} disabled={busy} onChange={e=>change('fund_keys',e.target.checked?[...plan.fund_keys,fund.key]:plan.fund_keys.filter((k:string)=>k!==fund.key))}/>{fund.name} · {fund.code}</label>)}{data.funds.length===0&&<p>请先在持仓与资金页录入基金。</p>}</details>
 <p className="muted">本周计划日：{data.schedule.scheduled_date}。非执行日可提前研究，节假日自行决定顺延。同周多次生成不代表可以重复投入，执行后请更新基金份额、总成本和可用资金。</p>
 <button disabled={busy} onClick={save}>{busy?'保存中…':'保存基金定投计划'}</button>
 </>}
 </details></section>;
}

export function FundExecution({onSaved}:{onSaved:()=>void}){
 const [data,D]=useState<any>(null),[amounts,A]=useState<Record<string,string>>({}),[busy,B]=useState(false),[message,M]=useState('');
 async function load(){const r=await fetch('/api/fund-execution');const d=await r.json();if(!r.ok)throw Error(d.detail||'读取执行金额失败');D(d);A(Object.fromEntries(d.funds.map((f:any)=>[f.key,d.execution.items.find((r:any)=>r.key===f.key)?.amount||''])));}
 useEffect(()=>{load().catch(e=>M(e.message))},[]);
 async function save(){B(true);M('');try{const r=await fetch('/api/fund-execution',{method:'POST',headers:{'Content-Type':'application/json','X-Stock-Client':'local-ui'},body:JSON.stringify({week:data.execution.week,expected_revision:data.execution.revision,items:data.funds.map((f:any)=>({key:f.key,amount:amounts[f.key]||'0'}))})});const d=await r.json();if(!r.ok)throw Error(d.detail||'保存失败');D(d);M('本周执行金额已保存。金额有变化时，请核对可用资金后重新生成建议。');onSaved();}catch(e:any){M(e.message)}finally{B(false)}}
 return <section className="action-item"><h3>本周基金已执行金额</h3>{message&&<p className="notice" role="status">{message}</p>}{data&&<><p>本周已投入 <b>¥{fmt(data.execution.total)}</b> · 周起始 {data.execution.week}</p><details><summary>填写或修改各基金本周累计投入</summary><p className="muted">填写本周实际投入的累计金额；清零可撤销。此处不更新基金份额、成本或资金余额，请在持仓与资金页同步。</p><div className="plan-settings">{data.funds.map((f:any)=><label key={f.key}>{f.name} · {f.code}<input aria-label={f.code+'本周已投入'} type="number" min="0" step="0.01" value={amounts[f.key]??''} disabled={busy} onChange={e=>A({...amounts,[f.key]:e.target.value})}/></label>)}</div><button disabled={busy} onClick={save}>保存本周执行金额</button><button disabled={busy} onClick={()=>load().catch(e=>M(e.message))}>重新读取</button></details></>}</section>;
}

export function FundWeeklyResult({weekly,stages=[]}:{weekly:any,stages?:any[]}){
 if(!weekly)return null;
 const invested=weekly.items.filter((r:any)=>Number(r.amount)>0),paused=weekly.items.filter((r:any)=>Number(r.amount)===0),incomplete=weekly.status==='incomplete';
 const failed=new Map(stages.filter((s:any)=>s.status==='failed').map((s:any)=>[s.key,s.error]));
 return <section className="action-item"><h3>本周基金定投建议</h3><p>计划日 {weekly.scheduled_date} · 基准 ¥{fmt(weekly.base_amount)}</p>
 <p><b>{({fulfilled:'本周投入已完成',allocated:'已形成分配',partial:'部分分配待完善',incomplete:'分配未完成',cash_blocked:'资金约束',needs_confirmation:'计划冲突待确认',paused:'建议本周不追加'} as any)[weekly.status]||'历史方案，请重新生成核对'}</b></p>
 <p className="notice">{weekly.status_note||'历史方案未区分零投入原因，不能仅凭0元认定建议暂停。'}</p>
 <p className="plan-numbers"><span>本周已投入 ¥{fmt(weekly.executed_total??0)}</span><b>{incomplete?'本周投入建议待完成':`尚可投入建议 ¥${fmt(weekly.total)}`}</b><span>{incomplete?`当前已形成分配 ¥${fmt(weekly.total)}（非暂停结论）`:`本周合计 ¥${fmt(weekly.weekly_total??weekly.total)}`}</span></p>
 {invested.length>0&&<div className="notice"><b>申购执行条件</b><p>计划投入 ¥{fmt(weekly.total)} · 公开条件已核对 ¥{fmt(weekly.public_checked_amount??0)} · 待确认 ¥{fmt(weekly.pending_amount??weekly.total)} · 公开规则受限 ¥{fmt(weekly.blocked_amount??0)}</p><p>计划金额不等于可以立即申购的金额，也不代表已执行；待确认或受限部分仍预留资金，不自动转投。</p></div>}
 {invested.map((r:any)=><div className="action-item" key={r.key}><b>{r.name} · {r.code} · 计划 ¥{fmt(r.amount)}</b><p><b>{({pending:'申购条件待确认',blocked:'公开规则不允许当前金额',public_checked:'公开条件已核对'} as any)[r.execution?.status]||'申购条件待确认'}</b></p><p>{r.execution?.note||'历史方案未核对执行条件，请重新生成。'}</p>{r.execution?.source_time&&<p className="muted">规则采集时间 {new Date(r.execution.source_time).toLocaleString('zh-CN')} · 申购起点 {r.execution.minimum||'未知'} · 日限额 {r.execution.daily_limit||'未知'}</p>}<p>{r.portfolio_note||r.reason}</p>{r.portfolio_note&&<details><summary>单基金研究依据</summary><p>{r.reason}</p></details>}</div>)}
 <WeeklyChanges data={weekly.changes}/>
 <details><summary>总额、基金比较与风险理由</summary><p>{incomplete?'研究或分配尚未完成，暂不作出整周暂停判断；正常周基准仍为 '+fmt(weekly.base_amount)+' 元，补齐研究后再确定本周总额。':weekly.reason}</p>{weekly.limited&&['allocated','paused'].includes(weekly.status)&&<p className="notice">最终金额已按上下限、可用资金、保留资金及已投入金额调整，以下分配为准。</p>}
 {weekly.comparison_reason&&<div><b>为什么选择这些基金</b><p>{weekly.comparison_reason}</p></div>}
 {weekly.risk_reason&&<div><b>相对留现金和其他配置的风险影响</b><p>{weekly.risk_reason}</p></div>}
 </details>{paused.length>0&&<details><summary>未分配金额的基金与原因</summary>{paused.map((r:any)=><p key={r.key}><b>{r.name} · {r.code} · {failed.has(r.key)?'研究失败待重试':r.summary_omitted?'汇总待完善':r.action==='exit'?'建议退出':r.action==='reduce'?'建议减持':r.decision==='no_add'?'建议不追加':r.decision==='insufficient_data'?'资料不足待判断':'暂未分配'}</b><br/>{failed.has(r.key)?<>本次模型研究失败：{String(failed.get(r.key))}。不代表基金资料缺失或不适合投入。</>:<>{r.note}。{r.portfolio_note||r.reason}</>}</p>)}</details>}
 <p className="muted">{weekly.note}</p><p className="muted">赎回前需核对实际持有期限、赎回费和到账规则；本软件未记录基金历史流水，不推算实际赎回净额。</p>
 </section>;
}
