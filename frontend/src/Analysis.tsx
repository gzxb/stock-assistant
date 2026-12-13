import React,{useEffect,useState} from 'react';
import ChatEntry from './ChatEntry';
import {canRetryAnalysis} from './analysisRetry';
import FundLookthrough from './FundLookthrough';
import ResearchEvidence,{researchNames} from './ResearchEvidence';

async function api(path:string,body?:any){
  const response=await fetch('/api/'+path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Stock-Client':'local-ui'},body:JSON.stringify(body)});
  const data=await response.json();
  if(!response.ok)throw Error(data.detail||'请求失败');
  return data;
}

const datasetNames:any={announcement_texts:'公告正文提取',valuation_history:'历史估值分位',industry_history:'行业指数',linked_holdings:'目标ETF持仓',announcements:'公告索引',income:'利润表',balance:'资产负债表',cashflow:'现金流量表',valuation:'估值',fund_profile:'基金资料与费率',fund_holdings:'披露股票重仓',fund_history:'历史净值与现金分红',fund_allocation:'披露资产配置'};
datasetNames.fof_holdings='FOF披露基金与一层穿透';
datasetNames.fund_lookthrough='基金多层穿透';
Object.assign(datasetNames,researchNames);
const active=['queued','collecting','analyzing'];
const status:any={partial:'部分完成，存在缺项',stale:'账户已变化，需重新核对',queued:'排队中',collecting:'采集行情',analyzing:'等待模型',completed:'已完成',failed:'失败',cancelled:'已取消',interrupted:'服务重启时中断'};

export default function Analysis({visible,navigate}:{visible:boolean;navigate:(page:string)=>void}){
  const [options,setOptions]=useState<any[]>([]);
  const [history,setHistory]=useState<any[]>([]);
  const [scope,setScope]=useState('portfolio');
  const [security,setSecurity]=useState('');
  const [current,setCurrent]=useState<any>(null);
  const [evidenceTarget,setEvidenceTarget]=useState<{id:string;key:string}|null>(null);
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState('');

  async function refresh(){
    const [assets,records]=await Promise.all([api('analysis/options'),api('analysis')]);
    setOptions(assets);setHistory(records);
    if(!security&&assets.length)setSecurity(assets[0].key);
  }
  useEffect(()=>{if(visible)refresh().catch(error=>setMessage(error.message));},[visible]);
  useEffect(()=>{
    if(!visible)return;
    const id=localStorage.getItem('stock-analysis-target');
    const key=localStorage.getItem('stock-analysis-security-target');
    localStorage.removeItem('stock-analysis-target');
    localStorage.removeItem('stock-analysis-security-target');
    setEvidenceTarget(id&&key?{id,key}:null);
    if(id)api('analysis/'+encodeURIComponent(id)).then(setCurrent).catch(e=>setMessage(e.message));
  },[visible]);
  useEffect(()=>{
    if(!visible||!evidenceTarget||current?.id!==evidenceTarget.id)return;
    const section=document.getElementById('analysis-evidence-'+evidenceTarget.key) as HTMLDetailsElement|null;
    if(section){section.open=true;section.scrollIntoView({block:'start'});section.querySelector('summary')?.focus({preventScroll:true});}
  },[visible,current?.id,evidenceTarget]);
  useEffect(()=>{
    if(!visible||!current||!active.includes(current.status))return;
    const timer=setInterval(()=>{
      api('analysis/'+current.id).then(setCurrent).catch(()=>{});
      refresh().catch(()=>{});
    },1800);
    return()=>clearInterval(timer);
  },[visible,current?.id,current?.status]);

  async function start(){
    setBusy(true);setMessage('');
    try{
      const selected=options.find(item=>item.key===security);
      const created=await api('analysis',{scope,...(scope==='security'?{security:selected}:{})});
      setCurrent(created);await refresh();
    }catch(error:any){setMessage(error.message)}finally{setBusy(false)}
  }
  async function cancel(){
    if(!current)return;setBusy(true);
    try{setCurrent(await api('analysis/'+current.id+'/cancel',{}));await refresh()}catch(error:any){setMessage(error.message)}finally{setBusy(false)}
  }

  return <section className="analysis-page" style={{display:visible?'block':'none'}}>
    <section className="card analysis-card">
      <small>先核对组合约束，再按优先级研究各标的。组合分析最多同时研究两个标的。</small><h2>手动分析</h2>
      <div className="segmented"><button className={scope==='portfolio'?'selected':''} onClick={()=>setScope('portfolio')}>整个组合</button><button className={scope==='security'?'selected':''} onClick={()=>setScope('security')}>单只证券</button></div>
      {scope==='security'&&<label>选择证券<select value={security} onChange={event=>setSecurity(event.target.value)}>{options.map(item=><option key={item.key} value={item.key}>{item.name||'未命名'} · {item.code}</option>)}</select></label>}
      {options.length===0&&<p className="muted">当前没有可分析的持仓。先录入股票、ETF 或基金持仓。</p>}
      {message&&<div className="notice" role="status">{message}</div>}
      <div className="actions"><button className="primary" disabled={busy||options.length===0||(scope==='security'&&!security)} onClick={start}>{busy?'正在提交…':'开始分析'}</button>{current&&active.includes(current.status)&&<button disabled={busy} onClick={cancel}>取消</button>}</div>
      <FundLookthrough assets={current?.input?.assets||[]}/>
      {current&&<ChatEntry securityKey={current.scope==='security'&&current.security?[current.security.market,current.security.kind,current.security.code].join('|'):undefined} reportTaskId={'analysis:'+current.id}/>}
      {canRetryAnalysis(current)&&<button disabled={busy} onClick={async()=>{setBusy(true);try{setCurrent(await api('analysis/'+current.id+'/retry',{}));await refresh()}catch(e:any){setMessage(e.message)}finally{setBusy(false)}}}>按原证据重试未完成阶段（6小时内）</button>}
      <ResearchEvidence input={current?.input} recordId={current?.status==='completed'?current.id:undefined} navigate={navigate}/>
      {(current?.input?.fund_overlap?.direct_fund_matches?.length>0||current?.input?.fund_overlap?.fof_stock_matches?.length>0)&&<details style={{marginTop:12}}><summary>FOF披露重叠线索</summary><p className="muted">{current.input.fund_overlap.notes}</p>{current.input.fund_overlap.direct_fund_matches?.map((r:any)=><p key={r.fund_code+r.code}>{r.fund_code} 披露持有你直接持有的基金 {r.name} {r.code}，占母基金净资产 {r.parent_weight_pct}% · {r.report_date}</p>)}{current.input.fund_overlap.fof_stock_matches?.map((r:any)=><p key={r.fund_code+r.child_fund_code+r.market+r.code}>{r.fund_code} → {r.child_fund_code} → {r.name} {r.code} · 母基金报告期 {r.parent_report_date} / 子基金报告期 {r.child_report_date} · 子基金披露股票占比 {r.child_stock_weight_pct}%（非母基金占比）</p>)}</details>}
      {(current?.input?.assets||[]).filter((a:any)=>a.research?.fof_holdings).map((asset:any)=>{const data=asset.research.fof_holdings;return <details key={'fof'+asset.market+asset.code} style={{marginTop:12}}><summary>{asset.name} · 披露基金持仓与一层穿透</summary><p className="muted">{data.reason||data.notes} {data.report_date&&'母基金报告期：'+data.report_date}</p>{data.status==='available'&&<><p>披露基金 {data.disclosed_funds?.length||0} 只 · 子基金采集成功 {data.available_count} / {data.selected_count} 只</p><div className="tablewrap"><table><thead><tr><th>披露基金</th><th>占母基金净资产</th><th>子基金报告期/状态</th><th>子基金披露股票重仓</th></tr></thead><tbody>{(data.disclosed_funds||[]).map((fund:any)=>{const child=data.children?.find((c:any)=>c.code===fund.code);return <tr key={fund.code}><td>{fund.name} · {fund.code}</td><td>{fund.weight_pct}%</td><td>{child?(child.status==='available'?child.report_date:child.reason||'暂不可用'):'本次未采集'}</td><td>{child?.status==='available'?(child.stocks?.length?child.stocks.map((s:any)=>`${s.name} ${s.code}（子基金占比${s.weight_pct}%）`).join('、'):'接口未返回股票重仓，不能据此认定无股票敞口'):'—'}</td></tr>})}</tbody></table></div></>}</details>})}
      {current?.input?.assets?.some((a:any)=>a.research?.fund_allocation)&&<details style={{marginTop:12}}><summary>基金披露资产配置</summary><p className="muted">按披露报告期显示，非实时仓位；占净资产比例可能不合计100%，不能据此推断未披露资产。</p><div className="tablewrap"><table><thead><tr><th>基金</th><th>报告期/状态</th><th>股票占净比</th><th>债券占净比</th><th>现金占净比</th><th>净资产（亿元）</th></tr></thead><tbody>{current.input.assets.filter((a:any)=>a.research?.fund_allocation).map((a:any)=>{const data=a.research.fund_allocation;const latest=data.latest||{};const pct=(v:any)=>v!=null?v+'%':'—';return <tr key={a.market+a.kind+a.code}><td>{a.name} · {a.code}</td><td>{data.status==='available'?data.report_date:data.reason||'暂不可用'}</td><td>{pct(latest.stock_weight_pct)}</td><td>{pct(latest.bond_weight_pct)}</td><td>{pct(latest.cash_weight_pct)}</td><td>{latest.net_assets_100m_cny??'—'}</td></tr>})}</tbody></table></div></details>}
      {current&&<div className="analysis-result"><p><b>{current.security?.name||'组合分析'}</b> · {status[current.result_status||current.status]||current.status} · {current.model}{current.actual_model&&current.actual_model!==current.model?'（实际：'+current.actual_model+'）':''}</p>{current.error&&<div className="notice">{current.error}</div>}{current.result&&<div className="report">{current.result}</div>}{current.input&&<><p className="muted">证据固定于 {new Date(current.input.captured_at).toLocaleString('zh-CN')}</p>{current.input.research_coverage&&<div className="notice">历史日线覆盖 {current.input.research_coverage.daily_history_available} / {current.input.research_coverage.daily_history_requested} 个支持标的。尚未接入：{current.input.research_coverage.not_connected.join('、')}。研究数据成功 {current.input.research_coverage.sources?.filter((s:any)=>s.status==='available').length??'—'} / {current.input.research_coverage.sources?.length??'—'} 项。</div>}<div className="tablewrap"><table><thead><tr><th>证券</th><th>持仓</th><th>行情状态</th><th>价格/净值</th><th>来源时间</th><th>历史日线</th><th>20日涨跌</th><th>区间收盘回撤</th></tr></thead><tbody>{(current.input.assets||[]).map((asset:any)=><tr key={asset.market+asset.kind+asset.code}><td>{asset.name||'未命名'} · {asset.code}</td><td>{asset.quantity}</td><td>{asset.quote_status==='available'?'可用':'暂不可用'}</td><td>{asset.quote?.price||asset.quote?.unit_nav||'—'}</td><td>{asset.quote?.source_time||asset.quote?.nav_date||'—'}</td><td>{asset.daily_history?.status==='available'?`${asset.daily_history.bar_count}条 · 截至${asset.daily_history.end_date}`:(asset.daily_history?.reason||'本次未采集')}</td><td>{asset.daily_history?.return_pct?.['20']!=null?asset.daily_history.return_pct['20']+'%':'—'}</td><td>{asset.daily_history?.max_close_drawdown_pct!=null?asset.daily_history.max_close_drawdown_pct+'%':'—'}</td></tr>)}</tbody></table></div>{(current.input.fund_overlap?.direct_stock_matches?.length>0||current.input.fund_overlap?.linked_etf_stock_matches?.length>0)&&<details style={{marginTop:12}}><summary>已披露持仓重叠线索</summary><p className="muted">{current.input.fund_overlap.notes}</p>{current.input.fund_overlap.direct_stock_matches?.map((item:any)=><p key={'direct'+item.fund_code+item.code}>直接披露：{item.fund_code} · {item.name} {item.code} · {item.weight_pct}% · {item.report_date}</p>)}{current.input.fund_overlap.linked_etf_stock_matches?.map((item:any)=><p key={'linked'+item.fund_code+item.code}>目标ETF间接线索：{item.fund_code} → {item.target_etf} · {item.name} {item.code} · 目标ETF披露占比 {item.target_weight_pct}% · {item.target_report_date} · 母基金实际占比未知</p>)}</details>}{(current.input.assets||[]).filter((a:any)=>a.research).map((asset:any)=><details key={'research'+asset.market+asset.code} style={{marginTop:12}}><summary>{asset.name} · 研究数据与来源</summary>{Object.entries(asset.research).map(([key,value]:any)=><div key={key} style={{padding:'10px 0',borderBottom:'1px solid #eee'}}><strong>{datasetNames[key]||key}：{value.status==='available'?'已取得':'暂不可用'}</strong><p className="muted">{value.reason||value.notes||value.scope||value.units} {value.retrieved_at&&'采集于 '+new Date(value.retrieved_at).toLocaleString('zh-CN')}{value.report_date&&' · 披露报告期 '+value.report_date}{value.cache_hit&&' · 本次使用缓存'}</p>{value.url&&<a href={value.url} target="_blank" rel="noreferrer">查看来源</a>}{value.items&&<ul>{value.items.map((item:any)=><li key={item.url}><a href={item.url} target="_blank" rel="noreferrer">{item.date} · {item.title}</a></li>)}</ul>}{value.cash_distributions?.length>0&&<><strong>样本内现金分红（每份）</strong><ul>{value.cash_distributions.map((item:any)=><li key={item.date}>{item.date} · ¥{item.cash_per_unit} · {item.source_text}</li>)}</ul></>}<details><summary>查看本次保存的数据</summary><pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{JSON.stringify(value,null,2)}</pre></details></div>)}</details>)}</>}</div>}
      {current?.input?.benchmarks&&<details className="card" style={{marginTop:12}}><summary>A股市场基准和相对表现</summary><p className="muted">基准为价格指数，未计股息；相对表现按双方有数据的共同日期计算。</p><div className="tablewrap"><table><thead><tr><th>指数</th><th>行情覆盖</th>{(current.input.assets||[]).map((asset:any)=><th key={asset.market+asset.kind+asset.code}>{asset.name||asset.code} 20日超额</th>)}</tr></thead><tbody>{Object.entries(current.input.benchmarks).map(([key,value]:any)=><tr key={key}><td>{value.name||key}</td><td>{value.status==='available'?`${value.bar_count}条 · 截至${value.end_date}`:value.reason||'暂不可用'}</td>{(current.input.assets||[]).map((asset:any)=>{const result=asset.relative_performance_by_benchmark?.[key]?.periods?.['20']?.excess_pct_points;return <td key={asset.market+asset.kind+asset.code}>{result!=null?result+'个百分点':'—'}</td>})}</tr>)}</tbody></table></div></details>}
    </section>
    <section className="card"><h2>分析历史</h2>{history.filter(item=>item.purpose!=='recap').length===0?<p className="muted">还没有分析记录。</p>:<div className="analysis-history">{history.filter(item=>item.purpose!=='recap').map(item=><button key={item.id} className={current?.id===item.id?'selected-history':''} onClick={()=>api('analysis/'+item.id).then(setCurrent).catch(error=>setMessage(error.message))}><span>{item.scope==='portfolio'?'整个组合':'单只证券'} · {item.model}</span><small>{status[item.result_status||item.status]||item.status} · {new Date(item.requested_at).toLocaleString('zh-CN')}</small></button>)}</div>}</section>
  </section>;
}
