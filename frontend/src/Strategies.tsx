import React,{useEffect,useState} from 'react';
import {Assessment,WatchList} from './Workbench';

async function api(path:string,body?:any){
  const response=await fetch('/api/'+path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Stock-Client':'local-ui'},body:JSON.stringify(body)});
  const data=await response.json();
  if(!response.ok)throw Error(data.detail||'请求失败');
  return data;
}
const labels:any={pending:'待评估',long_term:'长期持有',swing:'波段操作',short_term:'短期持有',exit:'考虑退出'};
const fundLabels:any={pending:'待评估',defensive:'稳健配置',broad_market:'宽基配置',overseas:'海外分散',sector:'行业补充'};
const fundPlans:any={none:'待评估',maintain:'继续配置',observe:'观察',redeem:'考虑赎回 / 卖出'};
const isFund=(item:any)=>['fund','etf'].includes(item.kind);
export default function Strategies({visible}:{visible:boolean}){
  const [assets,setAssets]=useState<any[]>([]);
  const [message,setMessage]=useState('');
  const [busy,setBusy]=useState(false);
  const [assessments,setAssessments]=useState<any[]>([]);
  async function load(){setAssets(await api('holding-strategies'));setAssessments(await api('assessments'));}
  useEffect(()=>{if(visible)load().catch(error=>setMessage(error.message));},[visible]);
  function change(index:number,field:string,value:string){setAssets(current=>current.map((item,i)=>i===index?{...item,[field]:value}:item));}
  async function save(){
    setBusy(true);setMessage('');
    try{setAssets(await api('holding-strategies',{plans:assets}));setMessage('持仓策略已保存，下次手动分析或复盘会采用这些计划。');}
    catch(error:any){setMessage(error.message)}finally{setBusy(false)}
  }
  return <section className="strategy-page" style={{display:visible?'block':'none'}}>
    <section className="card"><small>股票看持有策略，基金看配置用途</small><h2>持仓策略</h2>
      <p className="muted">股票选择长期、短期或波段；基金和 ETF 按组合补充用途配置。尚未确定的保留“待评估”，手动分析会结合证据给出建议。</p>
      <p className="muted">不适合继续持有的股票可设置“回本退出”意向。回本并无保证，分析会同时说明等待风险及提前退出条件；这里保存的是计划，不会自动交易。</p>
      {message&&<div className="notice" role="status">{message}</div>}
      {!assets.length?<p className="muted">暂无持仓。</p>:<div className="strategy-list">{[false,true].map(fund=><section key={String(fund)}><h3>{fund?'基金配置用途（含 ETF）':'股票持有策略'}</h3>{fund&&<p className="muted">关注资产补充、持仓重叠和配置比例。配置用途不代表实际风险等级，也不等于对冲；调整计划供下次分析参考。</p>}{assets.map((item,index)=>({item,index})).filter(({item})=>isFund(item)===fund).map(({item,index})=><article key={[item.market,item.kind,item.code].join('|')} className="strategy-item">
        <div className="strategy-title"><strong>{item.name||'未命名'} · {item.code}</strong><span>当前持有 {item.quantity}</span></div>
        {assessments.filter(a=>a.key===[item.market,item.kind,item.code].join('|')).map(a=><Assessment key={a.key} item={a} onChange={load}/>)}
        {!assessments.some(a=>a.key===[item.market,item.kind,item.code].join('|'))&&<p>尚无可采纳的 AI 评估。请使用新版手动分析；旧报告不会自动改写为策略。</p>}
        <div className="strategy-fields">
          <label>{fund?'配置用途':'主要策略'}<select aria-label={item.code+(fund?'配置用途':'主要策略')} disabled={busy} value={item.strategy} onChange={e=>change(index,'strategy',e.target.value)}>{Object.entries(fund?fundLabels:labels).map(([value,label])=><option key={value} value={value}>{String(label)}</option>)}</select></label>
          <label>{fund?'调整计划':'退出计划'}<select aria-label={item.code+(fund?'调整计划':'退出计划')} disabled={busy} value={item.exit_plan} onChange={e=>change(index,'exit_plan',e.target.value)}>{Object.entries(fund?fundPlans:{none:'按策略条件评估',break_even:'回本退出'}).map(([value,label])=><option key={value} value={value}>{String(label)}</option>)}</select></label>
          <label>{fund?'配置理由（选填）':'持有理由或退出条件（选填）'}<input aria-label={item.code+'持有理由'} disabled={busy} maxLength={1000} value={item.note} placeholder={fund?'例如：补充海外资产，减少单一市场集中':'例如：不再看好，考虑回本退出'} onChange={e=>change(index,'note',e.target.value)}/></label>
        </div>
      {item.needs_review&&<p className="muted">此前按股票逻辑设置的基金策略需重新选择；原备注已保留。</p>}</article>)}</section>)}</div>}
      {!!assets.length&&<div className="actions"><button className="primary" disabled={busy} onClick={save}>{busy?'保存中…':'保存持仓策略'}</button></div>}
    </section><WatchList/>
  </section>;
}
