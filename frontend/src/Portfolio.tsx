import React,{useEffect,useState} from 'react';
import ChatEntry from './ChatEntry';

async function api(path:string,body?:any){
  const response=await fetch('/api/'+path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Stock-Client':'local-ui'},body:JSON.stringify(body)});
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
  const [cashAmount,setCashAmount]=useState(''),[cashBusy,setCashBusy]=useState(false),[cashMessage,setCashMessage]=useState('');
  const [editingFund,setEditingFund]=useState<any>(null);
  const [fundDraft,setFundDraft]=useState({units:'',total_cost:'',category:'other'});
  const [fundBusy,setFundBusy]=useState(false),[fundMessage,setFundMessage]=useState('');

  useEffect(()=>{
    if(!visible)return;
    let cancelled=false;
    Promise.all([api('portfolio'),api('fund-positions'),api('funds-estimate')]).then(async([portfolio,positions,estimate])=>{
      if(cancelled)return;
      setSnapshot(portfolio.snapshot);setFunds(positions);setCash(estimate);setCashAmount(estimate.amount??'');setCashMessage('');
      const details=await Promise.all(positions.map(async(fund:any)=>[fund.code,await api('funds/name?code='+fund.code).catch(()=>null)]));
      if(!cancelled)setFundDetails(Object.fromEntries(details));
      setMessage('');
    }).catch(error=>{if(!cancelled)setMessage(error.message)});
    return()=>{cancelled=true};
  },[visible]);

  async function saveCash(){
    setCashBusy(true);setCashMessage('');
    try{
      const saved=await api('funds-estimate',{amount:cashAmount,expected_cash_version:cash.current_cash_version,expected_transaction_version:cash.current_transaction_version,expected_fund_execution_version:cash.current_fund_execution_version});
      setCash(saved);setCashAmount(saved.amount);setCashMessage('可用资金已保存并确认，可以生成操作方案。');
    }catch(error:any){setCashMessage(error.message)}finally{setCashBusy(false)}
  }

  function editFund(fund:any){
    setEditingFund({...fund});
    setFundDraft({units:fund.units,total_cost:fund.total_cost??'',category:fund.category});
    setFundMessage('');
  }

  async function saveFund(event:React.FormEvent){
    event.preventDefault();
    if(!editingFund)return;
    setFundBusy(true);setFundMessage('');
    try{
      const saved=await api('fund-positions/'+editingFund.code,{...fundDraft,expected_position:editingFund});
      setFunds(current=>current.map(fund=>fund.code===saved.code?saved:fund));
      setEditingFund(null);setFundMessage(saved.name+'的持仓已保存，请按实际余额核对可用资金，并重新生成操作方案。');
    }catch(error:any){setFundMessage(error.message)}finally{setFundBusy(false)}
  }

  const stocks=snapshot?.positions||[];
  return <section className="portfolio-page" style={{display:visible?'block':'none'}}>
    <ChatEntry/>
    <section className="card">
      <div className="alert-heading"><div><small>当前起点与后续账本</small><h2>持仓与资金</h2></div><span className="monitor-status">{snapshot?'持仓日期 '+snapshot.date:'尚未建立持仓起点'}</span></div>
      {message&&<div className="notice" role="status">{message}</div>}
      {!snapshot&&<p className="muted">还没有股票或 ETF 持仓快照。可以先从交易记录建立账本。</p>}
      <div className="stats portfolio-stats"><section><small>股票与 ETF</small><strong>{stocks.length}</strong><p>当前账本中的证券</p></section><section><small>基金</small><strong>{funds.length}</strong><p>场外基金份额单独管理</p></section><section><small>可用资金</small><strong>{cash?.amount!==null&&cash?.amount!==undefined?'¥ '+Number(cash.amount).toLocaleString():'未填写'}</strong><p>手动填写，不随交易自动扣减</p></section></div>
      <div className="actions"><button className="primary" onClick={()=>onPage('analysis')}>分析当前组合</button><button onClick={()=>onPage('trades')}>查看或录入交易</button><button onClick={()=>onPage('strategies')}>分配持仓策略</button></div>
    </section>
    <section className="card">
      <h2>当前可用资金</h2><p className="muted">填写本次实际可调配的金额，不含已冻结资金和未到账款项。无需记录入金、出金；交易记录也不会自动增减这里的金额。</p>
      {cash&&<p className={cash.confirmed?'muted':'notice'}>{cash.confirmation_note}</p>}
      <label>可用资金（元）<input type="number" min="0" step="0.01" inputMode="decimal" value={cashAmount} disabled={!cash||cashBusy} onChange={e=>setCashAmount(e.target.value)}/></label>
      {cash?.updated_at&&<p className="muted">上次保存：{new Date(cash.updated_at).toLocaleString('zh-CN')}</p>}
      <div className="actions"><button className="primary" disabled={!cash||cashBusy||cashAmount.trim()===''} onClick={saveCash}>{cashBusy?'保存中…':'保存并确认可用资金'}</button><button onClick={()=>onPage('actions')}>前往操作方案</button></div>
      {cashMessage&&<p className="notice" role="status">{cashMessage}</p>}
    </section>
    <section className="card">
      <h2>股票与 ETF</h2>
      {stocks.length===0?<p className="muted">当前没有股票或 ETF 持仓。</p>:<div className="tablewrap"><table><thead><tr><th>证券</th><th>类型</th><th>数量</th><th>单位成本</th><th>成本金额</th><th>成本口径</th></tr></thead><tbody>{stocks.map((item:any)=><tr key={[item.market,item.kind,item.code].join('|')}><td>{item.name||'未命名'} · {item.code}</td><td>{item.kind==='etf'?'ETF':'股票'}</td><td>{item.quantity}</td><td>{item.unit_cost??'—'}</td><td>{item.total_cost??'—'}</td><td>{item.cost_basis==='broker_diluted'?'券商提供的摊薄成本':item.cost_basis==='user_declared'?'录入成本':'账本计算'}</td></tr>)}</tbody></table></div>}
      <p className="muted">行情市值会在分析时采集；这里展示账本数量和成本，不用过期行情计算资产总额。</p>
    </section>
    <section className="card">
      <h2>基金</h2>
      {fundMessage&&<p className="notice" role="status">{fundMessage}</p>}
      {editingFund&&<form className="action-item" aria-label="修改基金持仓" onSubmit={saveFund}>
        <h3>修改 {editingFund.name} · {editingFund.code}</h3>
        <div className="plan-settings">
          <label>持有份额<input aria-label="基金持有份额" type="number" min="0" step="any" inputMode="decimal" required value={fundDraft.units} disabled={fundBusy} onChange={event=>setFundDraft({...fundDraft,units:event.target.value})}/></label>
          <label>总成本（元）<input aria-label="基金总成本" type="number" step="any" inputMode="decimal" value={fundDraft.total_cost} disabled={fundBusy} onChange={event=>setFundDraft({...fundDraft,total_cost:event.target.value})}/></label>
          <label>基金类型<select aria-label="基金类型" value={fundDraft.category} disabled={fundBusy} onChange={event=>setFundDraft({...fundDraft,category:event.target.value})}>
            <option value="equity">股票型/混合型</option><option value="bond">债券型</option><option value="money">货币型</option><option value="gold">黄金类</option><option value="other">其他</option>
          </select></label>
        </div>
        <p className="muted">填写修改后的累计持有份额和总成本，可直接照持有平台填写小数。总成本未知可留空。</p>
        <div className="actions"><button className="primary" type="submit" disabled={fundBusy||!fundDraft.units.trim()||Number(fundDraft.units)<=0}>{fundBusy?'保存中…':'保存基金持仓'}</button><button type="button" disabled={fundBusy} onClick={()=>{setEditingFund(null);setFundMessage('')}}>取消修改</button></div>
      </form>}
      {funds.length===0?<p className="muted">当前没有单独登记的基金持仓。</p>:<div className="tablewrap"><table><thead><tr><th>基金</th><th>类型</th><th>份额</th><th>成本金额</th><th>最新净值</th><th>净值日期</th><th>估算市值</th><th>操作</th></tr></thead><tbody>{funds.map((item:any)=>{const quote=fundDetails[item.code],value=quote?.unit_nav?Number(quote.unit_nav)*Number(item.units):null;return <tr key={item.code}><td>{item.name||quote?.name||'基金'} · {item.code}</td><td>{{equity:'股票型/混合型',bond:'债券型',money:'货币型',gold:'黄金类',other:'其他'}[item.category]||'其他'}</td><td>{item.units}</td><td>{item.total_cost??'—'}</td><td>{quote?.unit_nav??'—'}</td><td>{quote?.nav_date??'—'}</td><td>{value===null?'—':'¥ '+value.toFixed(2)}</td><td><button type="button" aria-label={item.code+'修改持仓'} disabled={fundBusy||!!editingFund} onClick={()=>editFund(item)}>修改持仓</button></td></tr>})}</tbody></table></div>}
      <p className="muted">基金市值按最新已发布净值估算，可能不是当天净值；净值缺失时不填零。</p>
    </section>
  </section>;
}
