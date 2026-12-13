import React from 'react';

type Unavailable={status:'unavailable';reason:string};
type Peers={status:'available';industry:string;date:string;peer_count:number;url?:string;note?:string;
 rows:{label:string;current:string|null;median:string|null;premium_pct:string|null;samples:number;history_percentile:string|null}[]};
type Profitability={status:'available';industry:string;report_date:string;published_date:string;previous_period?:string;url?:string;
 context:string;signals:string[];rows:{label:string;current:string|null;previous:string|null;change:string|null;unit:string;change_unit:string}[]};
export type StockFactors={key:string;name:string;code:string;peer_valuation?:Peers|Unavailable|null;profitability?:Profitability|Unavailable};

const fmt=(value:string|null,unit='',signed=false)=>value==null?'—':
 `${signed&&Number(value)>0?'+':''}${Number(value).toLocaleString('zh-CN',{maximumFractionDigits:2})}${unit}`;

export default function StockFundamentals({stock,named=false}:{stock?:StockFactors;named?:boolean}){
 const peers=stock?.peer_valuation,quality=stock?.profitability;
 if(!peers&&!quality)return null;
 return <details className="stock-fundamentals">
  <summary>{named&&stock?`${stock.name} ${stock.code} · `:''}同行估值与盈利质量</summary>
  {peers&&<section><h4>同行估值</h4>
   {peers.status==='available'?<>
    <p className="muted">{peers.date} · {peers.industry} · 行业样本 {peers.peer_count} 只同行</p>
    <div className="table-scroll"><table><thead><tr><th>指标</th><th>本股</th><th>自身历史分位</th><th>同行中位数</th><th>相对同行</th></tr></thead>
     <tbody>{peers.rows.map(row=><tr key={row.label}><td>{row.label}</td><td>{fmt(row.current,' 倍')}</td>
      <td>{fmt(row.history_percentile,'%')}</td><td>{fmt(row.median,' 倍')}<small>有效同行 {row.samples} 只</small></td>
      <td>{fmt(row.premium_pct,'%',true)}</td></tr>)}</tbody></table></div>
    <p className="muted">{peers.note}</p>
    {peers.url?.startsWith('https://')&&<a href={peers.url} target="_blank" rel="noreferrer">查看行业估值来源</a>}
   </>:<p>{peers.reason}</p>}
  </section>}
  {quality&&<section><h4>盈利质量</h4>
   {quality.status==='available'?<>
    <p className="muted">{quality.report_date} · 披露 {quality.published_date}{quality.previous_period&&` · 对照 ${quality.previous_period}`}</p>
    <div className="table-scroll"><table><thead><tr><th>指标</th><th>本期</th><th>上年同期</th><th>同比变化</th></tr></thead>
     <tbody>{quality.rows.map(row=><tr key={row.label}><td>{row.label}</td><td>{fmt(row.current,row.unit)}</td>
      <td>{fmt(row.previous,row.unit)}</td><td>{fmt(row.change,row.change_unit,true)}</td></tr>)}</tbody></table></div>
    {quality.signals.length>0&&<ul>{quality.signals.map(signal=><li key={signal}>{signal}</li>)}</ul>}
    <p className="muted">{quality.context}</p>
    {quality.url?.startsWith('https://')&&<a href={quality.url} target="_blank" rel="noreferrer">查看财务数据来源</a>}
   </>:<p>{quality.reason}</p>}
  </section>}
 </details>;
}
