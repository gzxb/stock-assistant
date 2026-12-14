import React,{useEffect,useState,useRef} from 'react';
import PortfolioReview from './PortfolioReview';
import {CompareResearch,QuickReview,ReviewForm,type ResearchChange,type ReviewContext} from './ThesisReviews';
type ReviewItem={id:string;kind:string;priority:number;title:string;reason:string;next_step:string;code?:string;
 review?:ReviewContext;change?:ResearchChange;seen_tokens?:string[];alert?:{id:string;price:string;threshold:string;source_time:string}};
type ReviewQueue={today:string;items:ReviewItem[];other_items?:ReviewItem[];plan_id?:string};
type Overview={review_queue:ReviewQueue;portfolio_review:React.ComponentProps<typeof PortfolioReview>['review'];account_captured_at:string};
let lastDashboard:any=null;
let lastOverview:Overview|null=null;
const amount=(v:any)=>v==null?'—':Number(v).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
const itemKey=(item:ReviewItem)=>item.kind+':'+item.id;

export default function Dashboard({navigate}:{navigate:(page:string)=>void}){
 const [data,S]=useState<any>(lastDashboard),[busy,B]=useState(false),[error,E]=useState('');
 const [overview,setOverview]=useState<Overview|null>(lastOverview);
 const [reviewError,setReviewError]=useState(''),[message,setMessage]=useState(''),[expanded,setExpanded]=useState(''),[showAll,setShowAll]=useState(false);
 const [markingSeen,setMarkingSeen]=useState(false);
 const [plan,SP]=useState<any>(null),[planError,setPlanError]=useState('');
 const loading=useRef(false),constraints=useRef<HTMLDetailsElement>(null);
 const reviewRequest=useRef(0);
 function accept(next:Overview){
  if(lastOverview&&next.account_captured_at<lastOverview.account_captured_at)return;
  lastOverview=next;setOverview(next);
 }
 async function loadReviews(){
  const request=++reviewRequest.current;
  try{
   const response=await fetch('/api/dashboard/reviews');
   if(!response.ok)throw Error('本地待办暂不可用');
   const result=await response.json();
   if(request===reviewRequest.current){accept(result);setReviewError('')}
  }catch(e:any){if(request===reviewRequest.current)setReviewError(e.message)}
 }
 async function load(force=false){
  if(loading.current)return;
  const reviewAtStart=reviewRequest.current;
  loading.current=true;B(true);
  try{
   const r=await fetch('/api/dashboard'+(force?'?force=true':''));
   if(!r.ok)throw Error('行情暂不可用');
   lastDashboard=await r.json();S(lastDashboard);E('');
   if(reviewAtStart===reviewRequest.current){accept(lastDashboard);setReviewError('')}
  }catch(e:any){E(e.message)}finally{loading.current=false;B(false)}
 }
 async function loadPlan(){setPlanError('');try{const r=await fetch('/api/action-plans/today');if(!r.ok)throw Error('方案状态暂不可用');SP(await r.json())}catch(e:any){setPlanError(e.message)}}
 useEffect(()=>{
  loadReviews();load();
  const refresh=()=>{if(!document.hidden)load()};
  const timer=setInterval(refresh,30000);
  document.addEventListener('visibilitychange',refresh);
  return()=>{clearInterval(timer);document.removeEventListener('visibilitychange',refresh)};
 },[]);
 const tone=(v:any)=>({color:v==null?'inherit':Number(v)>0?'#b83e39':Number(v)<0?'#217355':'inherit'});
 const queue=overview?.review_queue;
 const items=queue?.items||[];
 const otherItems=queue?.other_items||[];
 function saved(){setExpanded('');setMessage('已记录复查。');loadReviews()}
 async function markSeen(item:ReviewItem){
  setMarkingSeen(true);setMessage('');
  try{
   const path=item.alert?'/api/alerts/'+encodeURIComponent(item.alert.id)+'/ack':'/api/dashboard/reviews/seen';
   const response=await fetch(path,{method:'POST',headers:{'X-Stock-Client':'local-ui','Content-Type':'application/json'},
    body:JSON.stringify(item.alert?{}:{tokens:item.seen_tokens})});
   if(!response.ok){
    if(response.status===409)await loadReviews();
    const result=await response.json();
    throw Error(typeof result.detail==='string'?result.detail:'暂时无法标记已看过');
   }
   if(lastOverview){
    const latest=lastOverview.review_queue;
    const sameItem=(row:ReviewItem)=>itemKey(row)===itemKey(item)&&
     (item.alert||row.seen_tokens?.every(token=>item.seen_tokens?.includes(token)));
    accept({...lastOverview,review_queue:{...latest,items:latest.items.filter(row=>!sameItem(row)),
     other_items:latest.other_items?.filter(row=>!sameItem(row))}});
   }
   setExpanded(current=>current===itemKey(item)?'':current);
   setMessage(item.alert?'已标记提醒为已读。':'已标记本次看过。');await loadReviews();
  }catch(e:any){setMessage(e.message)}finally{setMarkingSeen(false)}
 }
 function openItem(item:ReviewItem){
  if(item.kind==='watch'){navigate('strategies');return}
  if(item.kind==='pending'){if(queue?.plan_id)localStorage.setItem('stock-plan-target',queue.plan_id);navigate('actions');return}
  if(item.code?.startsWith('cash_')){navigate('portfolio');return}
  if(item.code==='settings_unconfirmed'){navigate('actions');return}
  if(item.kind==='constraint'&&constraints.current){constraints.current.open=true;constraints.current.scrollIntoView({block:'nearest'});return;}
  const key=itemKey(item);
  setExpanded(current=>current===key?'':key);
 }
 function renderItems(rows:ReviewItem[]){
  return <ul className="dashboard-review-list">{rows.map(item=>{
   const review=item.review,change=review?.changed||item.change;
   const origin=review?.origin||change?.baseline;
   const current=review?.suggested_source||change?.current;
   const inline=Boolean(review||change||item.alert);
   const key=itemKey(item),open=expanded===key;
   return <li className="action-item home-review" key={key}>
    <div className="section-heading"><div><b>{item.title}</b><p>{item.reason}</p></div>
     <button aria-expanded={inline?open:undefined} onClick={()=>openItem(item)}>
      {inline?(open?'收起':item.alert?'查看触发条件':'查看并复查'):item.kind==='pending'?'打开原方案':item.kind==='watch'?'查看待办':'前往核对'}
     </button>
    </div>
    <p className="muted">{item.next_step}{review&&` · 最迟 ${review.review_on}`}</p>
    {open&&item.alert&&<><p>行情时间 {item.alert.source_time?.replace('T',' ').slice(0,19)||'待核对'}</p>
     <div className="actions"><button disabled={markingSeen} onClick={()=>markSeen(item)}>标记已读</button><button onClick={()=>navigate('alerts')}>查看价格提醒</button></div></>}
    {open&&origin&&queue&&<>
     {review&&<p><b>复查触发条件</b>　{review.trigger}</p>}
     <CompareResearch origin={origin} current={current} change={change} conditions={review?.conditions||[]} navigate={navigate}/>
     {item.seen_tokens&&<div className="actions"><button disabled={markingSeen} onClick={()=>markSeen(item)}>本次看过，暂不操作</button></div>}
     <details><summary>设下次复查</summary>
      <QuickReview key={(review?.revision??0)+':'+(current?.id||'')} track={review} origin={origin} current={current}
       conditions={change?.conditions} today={queue.today} onSaved={saved} reviewEvents={change?.review_events} baselines={change?.baselines}/>
     </details>
     {review&&<><details><summary>调整判断或记录更多</summary><ReviewForm key={review.revision} track={review}
      current={current} sources={current?[current]:[]} today={queue.today} onSaved={saved} reviewEvents={change?.review_events}/></details>
      <button onClick={()=>{localStorage.setItem('stock-thesis-target',review.id);navigate('reviews')}}>查看复查历史</button></>}
    </>}
   </li>;
  })}</ul>;
 }
 return <><section className="card"><div className="section-heading"><h2>今天待复查</h2>
  <div className="actions"><button onClick={()=>{loadReviews();load(true)}}>刷新概览</button><button onClick={()=>navigate('reviews')}>判断跟踪</button></div>
 </div>
 {message&&<p role="status">{message}</p>}{reviewError&&<p role="alert">{reviewError}</p>}
 {!queue&&!reviewError&&<p className="muted">正在读取本地待办…</p>}
 {queue&&items.length===0&&<p>{busy?'当前没有本地的优先待办，正在核对行情和仓位。':'目前没有需要优先复查的事项。'}</p>}
 {items.length>0&&renderItems(showAll?items:items.slice(0,5))}
 {items.length>5&&<button onClick={()=>setShowAll(!showAll)}>{showAll?'收起其余优先事项':`查看其余 ${items.length-5} 项优先事项`}</button>}
 {otherItems.length>0&&<details className="dashboard-constraints"><summary>其他事项 · {otherItems.length} 项</summary>{renderItems(otherItems)}</details>}
 {overview&&<details className="dashboard-constraints" ref={constraints}><summary>查看组合约束与估值口径</summary>
  <PortfolioReview review={overview.portfolio_review} compact onSettings={()=>navigate(overview.portfolio_review?.cash!=null?'actions':'portfolio')}/>
 </details>}
 <div className="actions"><button onClick={()=>navigate('recaps')}>每日复盘</button><button onClick={()=>navigate('analysis')}>手动分析</button><button onClick={()=>navigate('alerts')}>价格提醒</button><button onClick={()=>navigate('actions')}>操作方案</button></div>
 {busy&&<p className="muted" role="status">行情与仓位核对中…</p>}{error&&<p role="alert">{error}，可继续处理已显示的本地待办。</p>}
 </section>
 <section className="card"><details onToggle={e=>{if(e.currentTarget.open)loadPlan()}}><summary>查看当日方案的执行条件</summary>
 <div className="actions"><button onClick={()=>navigate('actions')}>查看完整方案</button><button onClick={loadPlan}>重新核对条件</button></div>{planError&&<p role="alert">{planError}</p>}
 {plan?<><p>{plan.note}</p>{plan.latest&&<p className="muted">最新生成：{new Date(plan.latest.created_at).toLocaleString('zh-CN')} · {({completed:'研究完成',failed:'生成失败',queued:'排队中',collecting:'采集中',analyzing:'研究中',cancelled:'已取消',interrupted:'已中断'} as any)[plan.latest.status]||plan.latest.status}{plan.latest.error&&' · '+plan.latest.error}</p>}
 {plan.valid&&<><p>条件满足 {plan.counts.ready} 项 · 等待条件或核对 {plan.counts.waiting} 项 · 已下单待记账 {plan.counts.submitted} 项</p>{plan.items.map((r:any)=><p key={r.key}><b>{r.name}</b> · {({buy:'买入',add:'加仓',reduce:'减仓',exit:'退出'} as any)[r.action]||'观察'} · {({submitted:'已下单待记账',completed:'已关联成交',partial:'部分成交'} as any)[r.feedback]||(r.status==='ready'?'条件满足，待核对':r.status==='awaiting_execution'?'执行条件待补齐':'等待条件或核对')}{Number(r.quantity)>0&&' · '+amount(r.quantity)+' 股（条件试算）'}</p>)}</>}
 {plan.fund_weekly.enabled&&<><p>基金本周（{plan.fund_weekly.week}起）已投入 ¥{amount(plan.fund_weekly.executed_total)} · 每周基准 ¥{amount(plan.fund_weekly.base_amount)} · 计划日 {plan.fund_weekly.scheduled_date}</p><p>{plan.fund_weekly.proposed_remaining!=null?'本方案剩余建议投入 ¥'+amount(plan.fund_weekly.proposed_remaining):'剩余建议金额需生成或更新当日方案。'}{plan.fund_weekly.status==='incomplete'&&' 资料不足，尚未完成分配。'}{plan.fund_weekly.status==='paused'&&' 本方案有依据建议暂停。'}</p>{plan.fund_weekly.changes?.changed&&<p className="notice">本周基金分配有变化，请在方案中查看变更原因。</p>}</>}
 </>:<p className="muted">{planError?'请重试或打开操作方案。':'正在核对已保存的方案…'}</p>}</details></section>
 <div className="stats dashboard-stats">{[['股票与场内ETF今日盈亏',data?.stock_day_pnl,'含今日已录入买卖、费用和分红；依据不足时不汇总'],['当前持仓市值',data?.market_value,'股票报价与基金已公布净值合计，日期可能不同'],['当前持仓浮盈亏',data?.holding_pnl,'股票按券商摊薄成本、基金按录入成本；不是账户累计收益'],['可用资金',data?.cash?.confirmed?data.cash.amount:null,'手动填写，不随交易自动变化']].map(([label,v,note])=><section key={label}><small>{label}</small><strong style={label.includes("盈亏")?tone(v):undefined}>{amount(v)}</strong><p>{note}</p></section>)}</div>
 {data?.stale>0&&<p className="notice">有 {data.stale} 项估值仅供历史参考，不能用于当前仓位判断。</p>}
 <section className="card"><h2>股票今日表现</h2><p className="muted">按昨收持仓与今日交易核算；最新报价时间逐只列出，旧报价不能视为实时价格。交易未录入会影响结果。</p><div className="tablewrap"><table><thead><tr><th>证券</th><th>今日盈亏（元）</th><th>价格涨跌幅</th><th>当前市值</th><th>行情时间 / 状态</th></tr></thead><tbody>{(data?.rows||[]).filter((r:any)=>r.kind!=='fund').sort((a:any,b:any)=>Number(b.day_pnl||0)-Number(a.day_pnl||0)).map((r:any)=><tr key={r.market+r.code}><td>{r.name}<small> {r.code}</small></td><td style={tone(r.day_pnl)}>{amount(r.day_pnl)}</td><td>{r.quote?.change_pct==null?'—':r.quote.change_pct+'%'}</td><td>{amount(r.market_value)}</td><td>{r.reason||r.quote?.source_time||'未获取'}</td></tr>)}</tbody></table></div></section>
 <section className="card"><h2>基金最新净值变化</h2><p className="muted">按当前份额计算两期净值变化金额，不是今日实时盈亏或个人实际收益。分红、拆分期间不直接计算。</p><div className="tablewrap"><table><thead><tr><th>基金</th><th>净值日期</th><th>对比日期</th><th>净值变化金额（元）</th><th>当前市值</th></tr></thead><tbody>{(data?.rows||[]).filter((r:any)=>r.kind==='fund').map((r:any)=><tr key={r.code}><td>{r.name} {r.code}</td><td>{r.quote?.nav_date||'未获取'}</td><td>{r.quote?.previous_nav_date||'—'}</td><td style={tone(r.nav_change_value)}>{amount(r.nav_change_value)}{r.quote?.nav_event?'（有分红或拆分标记）':''}</td><td>{amount(r.market_value)}</td></tr>)}</tbody></table></div></section>
 <section className="card"><h2>最近分析与复盘</h2>{(data?.latest||[]).map((r:any)=><p key={r.id}>{r.purpose==='recap'?'每日复盘':'手动分析'} · {new Date(r.time).toLocaleString('zh-CN')} · {({partial:'部分完成，存在缺项',stale:'账户已变化，需重新核对',completed:'已完成',failed:'失败',analyzing:'分析中',collecting:'采集中',queued:'排队中',cancelled:'已取消',interrupted:'已中断'} as any)[r.result_status||r.status]||r.status}</p>)}{data&&!data.rows.length&&<p>暂无持仓，请先在持仓与资金页面录入。</p>}</section></>;
}
