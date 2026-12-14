import SecurityStudies from './SecurityStudies';
import ChatEntry from './ChatEntry';
import React,{useEffect,useRef,useState} from 'react';
import FundRecurring,{FundWeeklyResult,FundExecution} from './FundRecurring';
import DecisionFramework from './DecisionFramework';
import {QuoteRefresh,StockPreparation} from './ExecutionReview';
import StockActions,{PlanEvidence} from './StockActions';
import PortfolioReview from './PortfolioReview';

async function api(path:string,body?:any){
 const r=await fetch('/api/'+path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Stock-Client':'local-ui'},body:JSON.stringify(body)});
 const data=await r.json();if(!r.ok)throw Error(data.detail||'请求失败');return data;
}
const assetKey=(a:any)=>[a.market,a.kind,a.code].join('|');
const fmt=(v:any)=>v==null?'—':Number(v).toLocaleString('zh-CN',{maximumFractionDigits:2});
const time=(v:any)=>v?new Date(v).toLocaleString('zh-CN'):'—';
const action:any={buy:'买入',add:'加仓',hold:'持有',reduce:'减仓',exit:'退出',observe:'观察'};
const status:any={research_failed:'研究失败，待重新评估',queued:'等待开始',collecting:'采集证据',analyzing:'生成建议',completed:'已完成',failed:'失败',cancelled:'已取消',interrupted:'已中断',awaiting_execution:'执行条件待完善',waiting_review:'等待复查或补齐比较',ready:'当前条件满足',conditional:'条件计划',blocked:'暂不能计算',observe:'保持观察',not_selected:'未选入'};
const phases:any={collecting:'资料采集',security:'单证券研究',portfolio:'组合汇总',refreshing:'结束时行情核对',calculating:'金额与股数计算',saving:'方案保存'};
const strategyNames:any={pending:'待评估',long_term:'长期持有',short_term:'短期持有',swing:'波段操作',exit:'考虑退出',defensive:'稳健配置',broad_market:'宽基配置',overseas:'海外分散',sector:'行业补充'};
function StrategyBasis({basis}:{basis:any}){
 if(!basis)return <p className="muted">旧方案未保存逐证券策略依据，请重新生成。</p>;
 return <div><p><b>策略依据：{strategyNames[basis.effective_strategy]||'待评估'}</b> · {({confirmed:'已确认的持仓策略',ai_reference:'参考 AI 建议，尚未采纳',screen_template:'候选筛选方向，尚待研究',pending:'本次结合资料评估'} as any)[basis.source]}</p>
 {basis.confirmed?.note&&<p className="muted">你的备注：{basis.confirmed.note}</p>}
 {basis.confirmed?.adjustment==='break_even'&&<p className="muted">退出意向：回本退出；分析仍需评估等待风险。</p>}
 {basis.confirmed?.adjustment==='swing_recovery'&&<p className="muted">退出意向为保留底仓、波段修复，需比较机动份额、接回条件及停止条件。</p>}
 {basis.recommendation&&<details><summary>AI 策略参考：{strategyNames[basis.recommendation.strategy]} · {time(basis.recommendation.captured_at)}</summary><p>{basis.recommendation.reason}</p><p className="muted">历史评估需要结合本次证据复核，未自动改写已确认策略。</p></details>}
 {basis.conflict&&<p className="notice">AI 建议与已确认策略不同，本次方案须说明分歧和调整依据。</p>}</div>;
}

function conclusion(row:any,calc:any){
 if(row.kind!=='fund')return {quantity:Number(row.quantity)>0?fmt(row.quantity)+' 股':'—',status:status[row.status]||row.status};
 const weekly=calc.fund_weekly,entry=weekly?.items.find((r:any)=>r.key===row.key);
 if(['reduce','exit'].includes(row.direction||row.action))return {quantity:'赎回份额待核对',status:'配置调整方向'};
 if(Number(entry?.amount)>0)return {quantity:'追加 ¥'+fmt(entry.amount),status:({pending:'申购条件待确认',blocked:'公开规则受限',public_checked:'公开条件已核对'} as any)[entry.execution?.status]||'申购条件待确认'};
 return {quantity:'—',status:weekly?.status==='fulfilled'?'本周已达建议金额':entry?.decision==='insufficient_data'?'资料不足待判断':entry?.decision==='no_add'?'本周不追加':'仅配置方向'};
}

export default function ActionPlans({navigate}:{navigate:(page:string)=>void}){
 const [config,C]=useState<any>(null),[prefs,P]=useState<any>(null),[plans,H]=useState<any[]>([]),[plan,V]=useState<any>(null),[message,M]=useState(''),[busy,B]=useState(false),[advanced,A]=useState(false);
 const [positions,R]=useState<any[]>([]),[selected,S]=useState<string[]>([]),[preview,PV]=useState<any>(null),[sellable,SS]=useState<any>({}),[trades,T]=useState<any[]>([]),[links,L]=useState<any>({}),[budget,PB]=useState(''),[batches,BT]=useState(1);
 const [strategies,ST]=useState<any[]>([]);
 const [fundDirty,FD]=useState(false);
 const [quantities,Q]=useState<Record<string,string>>({});
 const [cashAmount,CA]=useState(''),[generationMessage,GM]=useState('');
 const target=useRef(localStorage.getItem('stock-plan-target'));
 const securityTarget=useRef(localStorage.getItem('stock-plan-security-target'));
 const settingsSection=useRef<HTMLElement>(null);
 const executionDetails=useRef<HTMLDetailsElement>(null);
 const executionItems=useRef<Record<string,HTMLElement|null>>({});
 function showExecution(k:string){if(executionDetails.current)executionDetails.current.open=true;executionItems.current[k]?.scrollIntoView({behavior:'smooth',block:'start'});}
 function showSettings(){const details=settingsSection.current?.querySelector('details');if(details)details.open=true;settingsSection.current?.scrollIntoView({behavior:'smooth',block:'start'});}
 async function load(){const [c,h,s]=await Promise.all([api('investment'),api('action-plans'),api('action-plans/strategies')]);C(c);P(c.preferences);CA(c.cash.amount??'');H(h.plans);ST(s);if(!plan&&!target.current&&h.plans.length){V(current=>current||h.plans[0]);S(current=>current.length?current:h.plans[0].calculation?.items.filter((i:any)=>Number(i.quantity)>0).map((i:any)=>i.key)||[]);}}
 useEffect(()=>{load().catch(e=>M(e.message))},[]);
 useEffect(()=>{const id=target.current;localStorage.removeItem('stock-plan-security-target');if(id){localStorage.removeItem('stock-plan-target');open({id}).catch(e=>M(e.message))}},[]);
 useEffect(()=>{
  if(!securityTarget.current||plan?.id!==target.current||!plan.calculation)return;
  const card=document.getElementById('plan-evidence-'+securityTarget.current);
  if(card){card.scrollIntoView({block:'start'});card.focus({preventScroll:true});securityTarget.current=null;}
 },[plan?.id,plan?.calculation]);
 useEffect(()=>{if(!plan||!['queued','collecting','analyzing'].includes(plan.status))return;const timer=setInterval(()=>api('action-plans/'+plan.id).then(p=>{V(p);if(p.status==='completed')S(p.calculation.items.filter((i:any)=>Number(i.quantity)>0).map((i:any)=>i.key))}).catch(e=>M(e.message)),2000);return()=>clearInterval(timer)},[plan?.id,plan?.status]);
 async function run(fn:()=>Promise<any>){B(true);M('');try{await fn()}catch(e:any){M(e.message)}finally{B(false)}}
 function change(k:string,v:any){P((p:any)=>({...p,[k]:v}));}
 async function generate(){
  GM('');
  try{
   if(fundDirty){GM('基金定投计划有未保存的修改，请先保存计划。');return;}
   const changed=prefs&&config&&JSON.stringify(prefs)!==JSON.stringify(config.preferences);
   const current=await api('investment');C(current);CA(current.cash.amount??'');
   if(changed){GM('投资设置有未保存的修改，请先点击上方“确认并保存设置”。');return;}
   P(current.preferences);
   if(!current.preferences.confirmed){GM('请先确认投资设置，再生成方案。');return;}
   if(!current.cash.confirmed){GM('请在下方核对可用资金并保存，再点击生成。');return;}
   V(await api('action-plans',{}));PV(null);Q({});
  }catch(e:any){GM(e.message);}
 }
 async function confirmCash(){
  GM('');
  try{
   const cash=await api('funds-estimate',{amount:cashAmount,expected_cash_version:config.cash.current_cash_version,expected_transaction_version:config.cash.current_transaction_version,expected_fund_execution_version:config.cash.current_fund_execution_version});
   C((current:any)=>({...current,cash}));CA(cash.amount);GM('可用资金已确认，可以点击“生成持仓操作方案”。');
  }catch(e:any){
   GM(e.message);
   const current=await api('investment');C(current);CA(current.cash.amount??'');
  }
 }
 async function open(p:any){const found=await api('action-plans/'+encodeURIComponent(p.id));V(found);S(found.calculation?.items.filter((i:any)=>Number(i.quantity)>0).map((i:any)=>i.key)||[]);PV(null);Q({});}
 async function updatedExecution(){const [c,p]=await Promise.all([api('investment'),plan?api('action-plans/'+plan.id):Promise.resolve(null)]);C(c);CA(c.cash.amount??'');if(p)V(p);PV(null);}
 async function retry(mode:string){V(await api('action-plans/'+plan.id+'/retry',{mode}));PV(null);Q({});}
 async function recheck(){
  GM('');
  try{const fresh=await api('action-plans/'+plan.id+'/recheck',{});V(fresh);PV(null);GM(fresh.execution_calculation?.research_review_required?'执行条件已刷新，未调用模型；原研究仍待更新。':'执行条件已刷新，未调用模型；研究结论和计划分配保持原建议。');}
  catch(e:any){GM(e.message);}
 }
 async function feedback(k:string,state:string,record_id?:string){V(await api('action-plans/'+plan.id+'/feedback',{key:k,state,record_id}));}
 const execution=plan?.execution_calculation||plan?.calculation;
 const calc=preview?.calculation||execution;
 return <><ChatEntry reportTaskId={plan?'plan:'+plan.id:undefined}/>
 {message&&<div className="notice" role="status">{message}</div>}
 <section className="card" ref={settingsSection}><details open={!!config&&!config.preferences.confirmed}><summary>组合资金与风险设置{config?.preferences.confirmed?' · 已确认':''}</summary><div className="section-heading"><div><small>整个组合共用的资金与风险边界</small><h2>组合资金与风险设置</h2></div><button onClick={()=>A(!advanced)}>{advanced?'收起详细设置':'详细设置'}</button></div>
 <p className="muted">这里只设置总仓位、单只上限、保留资金和整体风险偏好。每只股票分别沿用持仓策略中的长期、短期、波段或退出计划；基金和 ETF 沿用配置用途。</p>
 {!prefs?<p>正在读取…</p>:<><div className="plan-settings">
 <label>整个组合承受损失的意愿<select value={prefs.loss_tolerance} onChange={e=>change('loss_tolerance',e.target.value)}><option value="low">较低</option><option value="medium">中等</option><option value="high">较高</option></select></label>
 {([['stock_limit','直接股票总仓位上限（%）'],['single_limit','单只股票上限（%）'],['cash_reserve','至少保留可用资金（元）']] as const).map(([k,label])=><label key={k}>{label}<input type="number" min="0" value={prefs[k]??''} onChange={e=>change(k,e.target.value)}/></label>)}
 <fieldset><legend>已开通的板块权限</legend>{[['main','沪深主板'],['chinext','创业板'],['star','科创板']].map(([k,label])=><label className="check-label" key={k}><input type="checkbox" checked={prefs.boards.includes(k)} onChange={e=>change('boards',e.target.checked?[...prefs.boards,k]:prefs.boards.filter((b:string)=>b!==k))}/>{label}</label>)}</fieldset>
 </div>{advanced&&<div className="plan-settings">
 {([['industry_limit','直接持股行业上限（%，留空不启用）'],['trade_budget','本次新增买入预算（元，留空按资金）'],['commission_rate','佣金比例（如0.0003）'],['commission_min','最低佣金（元/笔）'],['transfer_rate','过户费比例'],['stamp_rate','卖出印花税比例'],['fee_buffer','费率未确认时每笔额外预留（元）']] as const).map(([k,label])=><label key={k}>{label}<input type="number" min="0" step="any" value={prefs[k]??''} onChange={e=>change(k,e.target.value)}/></label>)}
 <label>每日候选深研最多几只<input type="number" min="0" max="20" value={prefs.daily_candidates} onChange={e=>change('daily_candidates',Number(e.target.value))}/></label>
 <label className="check-label"><input type="checkbox" checked={prefs.fees_confirmed} onChange={e=>change('fees_confirmed',e.target.checked)}/>已核对上述账户费率（实际费用仍以成交为准）</label>
 <p className="muted">费用为预计值，可能补缴的红利税未精算。可接受损失用于偏好判断；本页不监控完整账户最大回撤。</p>
 </div>}<div className="actions"><button disabled={busy} onClick={()=>run(async()=>{const c=await api('investment',{...prefs,confirmed:true});C(c);P(c.preferences);M('投资设置已确认，修改后旧方案需复核。')})}>确认并保存设置</button><span className="muted">可用资金 {fmt(config.cash.amount)} 元 · {time(config.cash.updated_at)}</span><button onClick={()=>navigate('portfolio')}>{config.cash.confirmed?'更新资金':'确认当前可用资金'}</button></div>{!config.cash.confirmed&&<p className="notice">{config.cash.confirmation_note} 点击“确认当前可用资金”前往保存；上面的投资设置不等于资金确认。</p>}</>}
 </details></section>
 <FundRecurring onDirty={FD} onSaved={()=>{if(plan)api('action-plans/'+plan.id).then(V).catch(e=>M(e.message))}}/>
 <section className="card"><details><summary>各证券的策略依据 · {strategies.length} 只</summary><div className="section-heading"><h2>各证券的策略依据</h2><button onClick={()=>navigate('strategies')}>查看或调整持仓策略</button></div><p className="muted">已确认策略优先，并参考最新有效的 AI 策略评估。尚未确认时可参考 AI 建议生成方案，不会自动采纳或改写策略。</p>{strategies.map(s=><article className="action-item" key={s.key}><b>{s.name} · {s.code}</b><StrategyBasis basis={s.strategy_basis}/></article>)}</details></section>
 <section className="card"><small>以当前持仓和可用资金生成</small><h2>操作方案</h2><p className="muted">给出持有、加减仓或退出的条件建议，由程序统一计算金额和股数。采纳后请自行在券商下单，再录入实际成交。休市展示下一交易日条件计划。</p>
 <div className="actions"><button className="primary" disabled={busy||['queued','collecting','analyzing'].includes(plan?.status)} onClick={()=>run(generate)}>生成持仓操作方案</button>{plan?.status==='completed'&&<button disabled={busy||!plan.execution_refresh?.allowed} onClick={()=>run(recheck)}>刷新执行条件（不调用模型）</button>}<button disabled={busy} onClick={()=>run(async()=>{R((await api('action-plans/positions')).assets)})}>核对持仓与可卖数</button>{['queued','collecting','analyzing'].includes(plan?.status)&&<button onClick={()=>run(async()=>{await api('action-plans/'+plan.id+'/cancel',{});V(await api('action-plans/'+plan.id))})}>取消生成</button>}</div>
 {generationMessage&&<p className="notice" role="status">{generationMessage}</p>}
 {plan?.status==='completed'&&!plan.execution_refresh?.allowed&&<p className="notice">暂不能刷新执行条件：{plan.execution_refresh?.note||plan.validity_note||'请刷新页面读取方案状态。'}</p>}
 {plan?.execution_refresh?.allowed&&plan.execution_refresh.requires_research&&<p className="notice">{plan.execution_refresh.note}</p>}
 {!config?<p className="muted">正在读取生成条件；读取失败时可点击生成重试。</p>:<>
 {(!config.preferences.confirmed||JSON.stringify(prefs)!==JSON.stringify(config.preferences))&&<div className="notice">请先确认并保存投资设置。<button onClick={showSettings}>前往确认投资设置</button></div>}
 {!config.cash.confirmed&&<div className="notice"><p>{config.cash.confirmation_note}</p><p>核对当前证券账户可用余额；保存只确认资金，不会自动生成方案。</p><div className="actions"><label>生成前核对可用资金（元）<input type="number" min="0" step="0.01" inputMode="decimal" value={cashAmount} disabled={busy} onChange={e=>CA(e.target.value)}/></label><button disabled={busy||cashAmount.trim()===''} onClick={()=>run(confirmCash)}>确认并保存可用资金</button></div></div>}
 </>}
 {positions.length>0&&<details><summary>当前持仓核对</summary><div className="table-scroll"><table><thead><tr><th>证券</th><th>持有数量</th><th>摊薄成本价</th><th>估值</th><th>当前可卖数量</th><th>核对</th></tr></thead><tbody>{positions.map(a=><tr key={assetKey(a)}><td>{a.name}<small>{a.code}</small></td><td>{fmt(a.quantity)}</td><td>{fmt(a.diluted_unit_cost)}</td><td>{fmt(a.market_value)}</td><td>{a.kind==='stock'?<input aria-label={a.code+'可卖数量'} type="number" min="0" max={a.quantity} value={sellable[assetKey(a)]??a.sellable??''} placeholder="需核对" onChange={e=>SS({...sellable,[assetKey(a)]:e.target.value})}/>: '仅配置方向'}</td><td>{a.kind==='stock'&&<button disabled={busy} onClick={()=>run(async()=>{await api('action-plans/sellable',{key:assetKey(a),quantity:sellable[assetKey(a)]??a.sellable});R((await api('action-plans/positions')).assets);M('已保存今日可卖数，请重新生成方案。')})}>确认</button>}</td></tr>)}</tbody></table></div></details>}
 {plan&&<><div className="actions">{plan.resume?.affected&&<button disabled={busy} onClick={()=>run(()=>retry('affected'))}>只重评受影响证券并汇总</button>}{plan.resume?.failed&&<button disabled={busy} onClick={()=>run(()=>retry('failed'))}>只补失败证券并重新汇总</button>}{plan.resume?.summary&&<button disabled={busy} onClick={()=>run(()=>retry('summary'))}>仅重试组合汇总</button>}{plan.resume?.finish&&<button disabled={busy} onClick={()=>run(()=>retry('finish'))}>{plan.status==='completed'?'重新计算股数与金额（不调用模型）':'仅重试行情与计算（不调用模型）'}</button>}</div>{plan.resume&&<p className="muted">{plan.resume.note}</p>}<p><b>{plan.status==='completed'&&plan.result_status==='needs_review'?'研究完成，方案待完善':status[plan.status]||plan.status}</b> · {time(plan.created_at)}{plan.actual_model&&' · '+plan.actual_model}</p>{plan.validity==='review'&&!plan.execution_refresh?.requires_research&&<div className="notice">{plan.validity_note}。{!plan.input_changed&&'可先刷新执行条件；研究判断需要调整时重新生成。'}</div>}{plan.error&&<div className="notice">{plan.error}</div>}{plan.failure&&<p className="muted">失败阶段：{phases[plan.failure.phase]||'单证券研究'}。已完成的研究会按有效期和输入条件复用；未生成的金额不执行。</p>}{plan.model_retries?.length>0&&<p className="muted">临时连接故障已自动重试 {plan.model_retries.length} 次；每个失败调用最多重试一次。</p>}<PortfolioReview review={plan.calculation?.portfolio_review}/><SecurityStudies plan={plan} names={strategies}/>{plan.notices?.filter((n:string)=>n!==plan.execution_refresh?.note).map((n:string,i:number)=><p className="notice" key={i}>{n}</p>)}{plan.historical_notices?.length>0&&<details><summary>原研究生成时的提示（刷新前）</summary>{plan.historical_notices.map((n:string,i:number)=><p key={i}>{n}</p>)}</details>}{(plan.display_summary||plan.summary)&&<details><summary>查看组合判断</summary><p className="report">{plan.display_summary??plan.summary}</p></details>}
 {calc&&<><StockActions calc={calc} plan={plan} selected={selected} onSelect={(k,value)=>{S(value?[...selected,k]:selected.filter(s=>s!==k));PV(null)}} onDetails={showExecution} navigate={navigate}/>{calc.items.filter((r:any)=>r.kind!=='stock').length>0&&<section className="stock-actions"><h3>基金与 ETF 配置判断</h3>{calc.items.filter((r:any)=>r.kind!=='stock').map((r:any)=><article className="stock-operation" key={r.key}><h4>{r.name} · {action[r.direction||r.action]}</h4><PlanEvidence row={r} plan={plan} navigate={navigate}/></article>)}</section>}<details><summary>查看组合交易试算</summary><div className="plan-totals"><div><small>组合参考规模</small><b>¥{fmt(calc.reference_total)}</b></div><div><small>预计股票买入支出</small><b>¥{fmt(calc.buy_spend)}</b></div><div><small>股票与基金投入后剩余资金</small><b>¥{fmt(calc.remaining_after_funds??calc.remaining_cash)}</b></div><div><small>条件卖出净收入</small><b>¥{fmt(calc.conditional_sell_proceeds)}</b></div></div><p className="muted">{calc.note}</p></details>
 <details><summary>全部证券结论汇总</summary><h3>操作结论</h3><div className="table-scroll"><table><thead><tr><th>证券</th><th>持仓方向</th><th>本次数量 / 金额</th><th>状态</th></tr></thead><tbody>{calc.items.map((r:any)=><tr key={r.key}><td>{r.name}<small>{r.code}</small></td><td>{action[r.direction||r.action]}</td><td>{conclusion(r,calc).quantity}</td><td>{conclusion(r,calc).status}</td></tr>)}</tbody></table></div></details>{calc.checks&&<div className="action-item"><b>程序核对</b><p>直接股票仓位情景 {fmt(calc.checks.stock_weight_before)}% → {fmt(calc.checks.stock_weight_after)}% · 投入后现金 ¥{fmt(calc.checks.remaining_cash)} · 至少保留 ¥{fmt(calc.checks.cash_reserve)}</p>{calc.checks.issues.map((n:string,i:number)=><p className="notice" key={i}>{n}</p>)}<p className="muted">{calc.checks.note}</p></div>}<QuoteRefresh data={calc.quote_refresh}/><p className="muted">以下风险与基础指标对应生成完成时快照；刷新执行条件仅重算金额和检查申购规则，不改写原研究判断。</p><FundWeeklyResult weekly={calc.fund_weekly} stages={plan.stages}/><FundExecution onSaved={()=>{updatedExecution().catch(e=>M(e.message))}}/><details><summary>基础指标与组合风险详情</summary><DecisionFramework frame={plan.calculation?.decision_framework}/></details><details ref={executionDetails}><summary>逐只执行、预演股数与成交反馈</summary><div className="action-list">{calc.items.map((r:any)=>{
 const entryFeedback=execution?.items.find((item:any)=>item.key===r.key)?.feedback;
 return <article className="action-item" key={r.key} ref={el=>{executionItems.current[r.key]=el}}><div className="section-heading"><div><b>{r.name} · {r.code}</b><p>{r.status==='awaiting_execution'?`持仓方向：${action[r.direction]}`:action[r.action]} · {status[r.status]} · 优先级 {r.priority}</p></div>{Number(plan.calculation?.items.find((i:any)=>i.key===r.key)?.quantity)>0&&<label className="check-label"><input type="checkbox" checked={selected.includes(r.key)} onChange={e=>{S(e.target.checked?[...selected,r.key]:selected.filter(k=>k!==r.key));PV(null)}}/>选入预演</label>}</div>{r.portfolio_note&&<p><b>组合取舍：</b>{r.portfolio_note}</p>}<details><summary>研究理由与策略依据</summary><p>{r.reason}</p>
 <StrategyBasis basis={r.strategy_basis}/></details><StockPreparation data={r.execution_preparation}/>
 {Number(r.quantity)>0&&<p className="plan-numbers"><b>{fmt(r.quantity)} 股</b><span>参考成交额 ¥{fmt(r.amount)}</span><span>预计费用 ¥{fmt(r.fees?.total)}</span><span>计算价 {r.calculation_price} 元</span><span>操作后占比 {r.after_weight}%</span></p>}
 {Number(plan.calculation?.items.find((i:any)=>i.key===r.key)?.quantity)>0&&selected.includes(r.key)&&<label>预演股数（最多 {fmt(plan.calculation.items.find((i:any)=>i.key===r.key).quantity)} 股）<input aria-label={r.code+'预演股数'} type="number" min="1" step="1" max={plan.calculation.items.find((i:any)=>i.key===r.key).quantity} placeholder="沿用建议" value={quantities[r.key]??''} onChange={e=>{Q({...quantities,[r.key]:e.target.value});PV(null)}}/></label>}<p className="muted">{r.note}</p>{r.batches?.length>1&&<p>分批：{r.batches.map((b:any,i:number)=>`第${i+1}笔 ${b.quantity}股，预计费用${b.fees.total}元`).join('；')}</p>}<details><summary>依据、风险和失效条件</summary><p>条件价格：{r.price_min??'—'}～{r.price_max??'—'} 元；目标仓位：{r.target_min??'—'}～{r.target_max??'—'}%</p><p>风险：{r.risks.join('；')||'未单列'}</p><p>失效：{r.invalidations.join('；')||'按行情、持仓与资金版本重新校验'}</p><p>引用：{r.evidence_ids.join('、')||'没有形成操作依据'}；研究时间 {time(plan.stages?.find((s:any)=>s.key===r.key)?.research_at||plan.research_captured_at)}</p></details>
 <div className="actions"><button disabled={busy||!entryFeedback?.can_submit} onClick={()=>run(()=>feedback(r.key,'submitted'))}>已自行下单，待记账</button><button disabled={busy} onClick={()=>run(()=>feedback(r.key,'ignored'))}>忽略 / 已取消委托</button><button disabled={busy} onClick={()=>run(async()=>{T(await api('transactions'))})}>关联录入的成交</button>{Number(r.quantity)>0&&<button disabled={busy||plan.input_changed} onClick={()=>run(async()=>{await api('action-plans/'+plan.id+'/reminder',{key:r.key,direction:['buy','add'].includes(r.action)?'below':'above',threshold:['buy','add'].includes(r.action)?r.price_max:r.price_min});M('已加入价格提醒，可在价格提醒页关闭；方案变化后停止触发。')})}>添加到价提醒</button>}</div>
 {trades.length>0&&<div className="actions"><select aria-label={r.code+'关联成交'} value={links[r.key]||''} onChange={e=>L({...links,[r.key]:e.target.value})}><option value="">选择成交记录</option>{trades.filter(t=>assetKey(t)===r.key&&['buy','sell'].includes(t.action)).map(t=><option key={t.record_id} value={t.record_id}>{t.date} · {t.action==='buy'?'买':'卖'} {t.quantity}股 · {t.amount}元</option>)}</select><button disabled={busy||!links[r.key]} onClick={()=>run(()=>feedback(r.key,'unselected',links[r.key]))}>确认关联</button></div>}
 {entryFeedback?.links.map((l:any)=><p key={l.record_id}><span>{l.quantity}股{l.needs_review?' · 成交已改删，需核对':''}</span><button onClick={()=>run(async()=>V(await api('action-plans/'+plan.id+'/feedback',{key:r.key,state:'unselected',unlink_record_id:l.record_id})))}>解除此笔关联</button></p>)}{entryFeedback&&<p className="muted">反馈：{({unselected:'未选',selected:'已选',submitted:'已下单待记账',ignored:'已忽略',partial:'部分成交',completed:'已完成'} as any)[entryFeedback.state]} · 已关联 {fmt(entryFeedback.filled_quantity)} 股{entryFeedback.links.some((l:any)=>l.needs_review)&&' · 成交已改删，请核对关联'}</p>}
 </article>})}</div></details><div className="actions"><label>本次股票买入预算（元，可留空）<input type="number" min="0" value={budget} onChange={e=>{PB(e.target.value);PV(null)}}/></label><label>分批次数<input type="number" min="1" max="5" value={batches} onChange={e=>{BT(Number(e.target.value));PV(null)}}/></label><button disabled={busy||plan.input_changed} onClick={()=>run(async()=>{const next=await api('action-plans/'+plan.id+'/preview',{selected,budget,batches,quantities:Object.fromEntries(Object.entries(quantities).filter(([k,v])=>selected.includes(k)&&v!==''))});V(await api('action-plans/'+plan.id));PV(next)})}>按所选建议重新预演</button>{preview?.token&&<button className="primary" disabled={busy} onClick={()=>run(async()=>{await api('action-plans/'+plan.id+'/select',{token:preview.token});V(await api('action-plans/'+plan.id));PV({...preview,token:undefined});M('已选定本次计划。未自动下单或改动账本。')})}>选定此次计划</button>}</div>{preview?.note&&<p className="notice">{preview.note}</p>}</>}
 </>}
 {!calc&&<FundExecution onSaved={()=>{updatedExecution().catch(e=>M(e.message))}}/>}
 </section>
 <section className="card"><h2>方案历史</h2><button onClick={()=>run(load)}>刷新历史</button><div className="analysis-history">{plans.map(p=><button key={p.id} onClick={()=>run(()=>open(p))}><span>{time(p.created_at)}</span><small>{p.status==='completed'&&p.result_status==='needs_review'?'研究完成，方案待完善':status[p.status]} · {(p.display_summary??p.summary)?.slice(0,80)||p.error||'处理中'}</small></button>)}</div></section>
 </>;
}

export function Candidates({navigate}:{navigate:(page:string)=>void}){
 const [data,D]=useState<any>(null),[template,T]=useState('quality'),[message,M]=useState(''),[busy,B]=useState(false),[code,C]=useState(''),[market,MS]=useState('SZ'),[selected,S]=useState<string[]>([]);
 const load=()=>api('candidates').then(D);
 useEffect(()=>{load().catch(e=>M(e.message));const timer=setInterval(()=>{if(document.visibilityState==='visible')load().catch(()=>{})},5000);return()=>clearInterval(timer)},[]);
 async function run(fn:()=>Promise<any>){B(true);M('');try{await fn()}catch(e:any){M(e.message)}finally{B(false)}}
 const result=data?.result,running=['queued','collecting','verifying'].includes(data?.status?.status);
 return <><ChatEntry/><section className="card"><small>先筛数据，再研究少量候选</small><h2>候选观察</h2>{message&&<div className="notice">{message}</div>}<p className="muted">筛选尚未持有的沪深股票；默认排除风险警示、上市不足一年及低流动性标的。候选通过数据核验后，才可加入整组合研究。筛选本身不调用AI。</p><div className="actions"><select aria-label="筛选模板" value={template} onChange={e=>T(e.target.value)}><option value="quality">长期质量与估值</option><option value="swing">波段趋势与量价</option></select><button disabled={busy||running} onClick={()=>run(async()=>{await api('candidates',{template});await load()})}>开始筛选</button>{running&&<button onClick={()=>run(async()=>{await api('candidates/cancel',{});await load()})}>取消筛选</button>}<label className="check-label"><input type="checkbox" disabled={busy} checked={!!data?.settings?.enabled} onChange={e=>run(async()=>{D(await api('candidates/settings',{enabled:e.target.checked,template}))})}/>收盘后自动筛选（独立开关）</label></div><p>{status[data?.status?.status]||({idle:'尚未筛选',verifying:'正在逐只核验'} as any)[data?.status?.status]||'读取中'}</p>{data?.status?.error&&<p className="notice">{data.status.error}</p>}{data?.outdated&&<p className="notice">下方为历史筛选结果，请重新筛选。</p>}
 {result&&<><p>{result.date} · 证券池 {result.universe_count} 只 · 初筛通过 {result.passed_initial} 只 · 关键缺失 {result.missing_count} 只</p><p className="muted">{result.explanation}</p><details><summary>排除原因与数据范围</summary>{Object.entries(result.excluded).map(([k,v])=><p key={k}>{k}：{v as number}</p>)}<p>{result.note}</p></details>{result.candidates.map((a:any)=><article className="action-item" key={assetKey(a)}><div className="section-heading"><b>{a.name} {a.code} · {a.industry}</b><label className="check-label"><input type="checkbox" disabled={!a.screen_eligible||data.outdated} checked={selected.includes(assetKey(a))} onChange={e=>S(e.target.checked?[...selected,assetKey(a)]:selected.filter(k=>k!==assetKey(a)))}/>加入研究</label></div>{a.screen_eligible&&!data.outdated&&<ChatEntry securityKey={assetKey(a)}/>}<p>{a.screen_eligible?'通过数据核验，尚待AI研究':a.verification_issues.join('；')}</p><p className="muted">行情时间 {time(a.source_time)} · 动态市盈率 {a.pe} · 财务报告期 {a.financial_report_date||'—'} · 日线截至 {a.history_end||'—'}</p></article>)}{result.candidates.length===0&&<p>本次没有可展示候选；请查看覆盖和排除原因。</p>}<div className="actions"><button className="primary" disabled={busy||selected.length===0||selected.length>3||data.outdated} onClick={()=>run(async()=>{await api('action-plans',{candidates:selected});navigate('actions')})}>与现有持仓一起研究（最多3只）</button><span className="muted">今日已用候选深研 {data.budget.attempts} 次</span></div></>}
 </section><section className="card"><h2>手动观察池</h2><p className="muted">添加代码只作关注，不绕过候选校验。</p><div className="actions"><select aria-label="观察股票市场" value={market} onChange={e=>MS(e.target.value)}><option value="SZ">深圳</option><option value="SH">上海</option></select><input aria-label="观察股票代码" value={code} maxLength={6} placeholder="六位股票代码" onChange={e=>C(e.target.value)}/><button disabled={busy} onClick={()=>run(async()=>{D(await api('candidates/watch',{code,market}));C('')})}>添加观察</button></div>{data?.watch?.map((a:any)=><p key={assetKey(a)}>{a.name} {a.code} <button onClick={()=>run(async()=>D(await api('candidates/watch',{code:a.code,market:a.market,remove:true})))}>移除</button></p>)}</section></>;
}
