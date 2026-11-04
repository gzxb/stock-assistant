import React,{useEffect,useState} from 'react';

async function api(path:string){
  const response=await fetch('/api/'+path);
  const data=await response.json();
  if(!response.ok)throw Error(data.detail||'读取失败');
  return data;
}

export default function Portfolio({visible,onPage}:{visible:boolean;onPage:(page:string)=>void}){
  const [snapshot,setSnapshot]=useState<any>(null);
  const [funds,setFunds]=useState<any[]>([]);
  const [fundDetails,setFundDetails]=useState<Record<string,any>>({});
  const [cash,setCash]=useState<any>(null);
  const [message,setMessage]=useState('');

  useEffect(()=>{
    if(!visible)return;
    let cancelled=false;
    Promise.all([api('portfolio'),api('fund-positions'),api('funds-estimate')]).then(async([portfolio,positions,estimate])=>{
      if(cancelled)return;
      setSnapshot(portfolio.snapshot);setFunds(positions);setCash(estimate);
      const details=await Promise.all(positions.map(async(fund:any)=>[fund.code,await api('funds/name?code='+fund.code).catch(()=>null)]));
      if(!cancelled)setFundDetails(Object.fromEntries(details));
      setMessage('');
    }).catch(error=>{if(!cancelled)setMessage(error.message)});
    return()=>{cancelled=true};
  },[visible]);

  const stocks=snapshot?.positions||[];
  return <section className="portfolio-page" style={{display:visible?'block':'none'}}>
    <section className="card">
      <div className="alert-heading"><div><small>当前起点与后续账本</small><h2>持仓与资金</h2></div><span className="monitor-status">{snapshot?'持仓日期 '+snapshot.date:'尚未建立持仓起点'}</span></div>
      {message&&<div className="notice" role="status">{message}</div>}
      {!snapshot&&<p className="muted">还没有股票或 ETF 持仓快照。可以先从交易记录建立账本。</p>}
      <div className="stats portfolio-stats"><section><small>股票与 ETF</small><strong>{stocks.length}</strong><p>当前账本中的证券</p></section><section><small>基金</small><strong>{funds.length}</strong><p>场外基金份额单独管理</p></section><section><small>可用资金估计</small><strong>{cash?.amount!==null&&cash?.amount!==undefined?'¥ '+Number(cash.amount).toLocaleString():'未填写'}</strong><p>手动估计，不随交易自动扣减</p></section></div>
      <div className="actions"><button className="primary" onClick={()=>onPage('analysis')}>分析当前组合</button><button onClick={()=>onPage('trades')}>查看或录入交易</button><button onClick={()=>onPage('strategies')}>分配持仓策略</button></div>
    </section>
    <section className="card">
      <h2>股票与 ETF</h2>
      {stocks.length===0?<p className="muted">当前没有股票或 ETF 持仓。</p>:<div className="tablewrap"><table><thead><tr><th>证券</th><th>类型</th><th>数量</th><th>单位成本</th><th>成本金额</th><th>成本口径</th></tr></thead><tbody>{stocks.map((item:any)=><tr key={[item.market,item.kind,item.code].join('|')}><td>{item.name||'未命名'} · {item.code}</td><td>{item.kind==='etf'?'ETF':'股票'}</td><td>{item.quantity}</td><td>{item.unit_cost??'—'}</td><td>{item.total_cost??'—'}</td><td>{item.cost_basis==='legacy_diluted'?'券商提供的摊薄成本':item.cost_basis==='user_declared'?'录入成本':'账本计算'}</td></tr>)}</tbody></table></div>}
      <p className="muted">行情市值会在分析时采集；这里展示账本数量和成本，不用过期行情计算资产总额。</p>
    </section>
    <section className="card">
      <h2>基金</h2>
      {funds.length===0?<p className="muted">当前没有单独登记的基金持仓。</p>:<div className="tablewrap"><table><thead><tr><th>基金</th><th>类型</th><th>份额</th><th>成本金额</th><th>最新净值</th><th>净值日期</th><th>估算市值</th></tr></thead><tbody>{funds.map((item:any)=>{const quote=fundDetails[item.code],value=quote?.unit_nav?Number(quote.unit_nav)*Number(item.units):null;return <tr key={item.code}><td>{item.name||quote?.name||'基金'} · {item.code}</td><td>{{equity:'股票型/混合型',bond:'债券型',money:'货币型',gold:'黄金类',other:'其他'}[item.category]||'其他'}</td><td>{item.units}</td><td>{item.total_cost??'—'}</td><td>{quote?.unit_nav??'—'}</td><td>{quote?.nav_date??'—'}</td><td>{value===null?'—':'¥ '+value.toFixed(2)}</td></tr>})}</tbody></table></div>}
      <p className="muted">基金市值按最新已发布净值估算，可能不是当天净值；净值缺失时不填零。</p>
    </section>
  </section>;
}
