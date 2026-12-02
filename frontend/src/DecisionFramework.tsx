import React from 'react';

const fmt=(value:any)=>value==null?'未知':Number(value).toLocaleString('zh-CN',{maximumFractionDigits:2});
const purposes:any={defensive:'债券／稳健补充',broad_market:'A股宽基',overseas:'海外权益',sector:'行业补充',pending:'用途待评估'};
const strategies:any={long_term:'长期质量与估值',swing:'波段趋势与量价',short_term:'短期催化与流动性',exit:'退出依据及执行条件',pending:'策略待评估'};

export default function DecisionFramework({frame}:{frame:any}){
 if(!frame)return null;
 const p=frame.portfolio,review=frame.review;
 return <section className="action-item"><h3>组合风险与选择依据</h3>
 <p className="muted">研究快照：{new Date(frame.captured_at).toLocaleString('zh-CN')}。以下是程序整理的计算依据，不是自动买卖评分。</p>
 <div className="plan-totals"><div><small>直接股票</small><b>{fmt(p.direct_stock_pct)}%</b></div><div><small>可用现金</small><b>{fmt(p.cash_pct)}%</b></div><div><small>含基金披露的权益情景</small><b>{fmt(p.disclosed_equity_proxy_pct)}%</b></div><div><small>尚未完成权益穿透的基金</small><b>¥{fmt(p.unpenetrated_fund_value)}</b></div></div>
 <p className="notice">{p.note}</p>
 {review?.allocation_review&&<p>本次基金投入中，按历史披露折算的权益增量约 ¥{fmt(review.allocation_review.known_equity_increment)}；另有 ¥{fmt(review.allocation_review.unknown_increment)} 尚不能穿透。{review.allocation_review.note}</p>}
 {review?.notes?.map((n:string,i:number)=><p className="notice" key={i}>{n}</p>)}
 <details open><summary>基金用途、费用与风险比较</summary><p>{frame.comparison_note}</p><div className="table-scroll"><table><thead><tr><th>基金／用途</th><th>跟踪目标／基准</th><th>公布年费率合计</th><th>历史披露配置</th><th>历史风险样本</th><th>公开申购条件</th></tr></thead><tbody>{frame.funds.map((f:any)=><tr key={f.key}>
 <td>{f.name}<small>{f.code} · {purposes[f.purpose]||f.purpose}</small></td>
 <td>{f.tracking||'未确认'}<small>{f.benchmark||'基准未确认'}</small></td>
 <td>{f.fee_total_pct==null?'费用未齐':fmt(f.fee_total_pct)+'%/年'}<small>{Object.entries(f.fee_components).map(([k,v])=>`${k} ${fmt(v)}%`).join('；')}</small></td>
 <td>{f.unknown_exposure?'权益穿透未知':`股票 ${fmt(f.equity_pct)}%`}<small>债券 {fmt(f.bond_pct)}% · {f.allocation_date||'日期未确认'}</small></td>
 <td>年化波动 {fmt(f.volatility_pct)}%<small>样本回撤 {fmt(f.drawdown_pct)}%</small><small>{f.performance_start||'未知'}～{f.performance_end||'未知'}，区间不同不直接排名</small></td>
 <td>起点 {f.subscription_min||'未知'}<small>日限额 {f.subscription_limit||'未知'}</small><small>以个人渠道当日为准</small></td>
 </tr>)}</tbody></table></div><p className="muted">公布费率不代表每笔另行扣款；净值已反映基金层面费用，不能再扣一次。联接基金的实际计费基数需核对。缺少同期间适当基准，不认定增强有效或无效。</p></details>
 <details><summary>逐只股票基础指标与执行准备</summary>{frame.stocks.map((s:any)=><article className="action-item" key={s.key}><b>{s.name} · {s.code}</b><p>{strategies[s.strategy]||s.strategy} · 行业 {s.industry} · 占比 {fmt(s.weight_pct)}%</p>
 <p>按本次快照计算，超过单只仓位上限的市值约 ¥{fmt(s.excess_value)}；当前持仓市值 ¥{fmt(s.market_value)}。</p><p className="muted">{s.execution_note} 报价时间：{s.quote_time||'未知'}；当前可卖数量：{fmt(s.sellable)}。</p>
 <div className="table-scroll"><table><thead><tr><th>指标</th><th>数值</th><th>依据日期</th><th>口径</th></tr></thead><tbody>{s.metrics.map((m:any,i:number)=><tr key={i}><td>{m.label}</td><td>{fmt(m.value)}{m.unit}</td><td>{m.date}<small>{m.published_date&&`披露 ${m.published_date}`}</small></td><td>{m.note||'沿用来源口径'}<small>{m.evidence_id}</small></td></tr>)}</tbody></table></div>
 {s.metrics.length===0&&<p>缺少可用、带日期的指标，不以0分代替。</p>}{s.limitations.map((n:string,i:number)=><p className="muted" key={i}>{n}</p>)}</article>)}</details>
 </section>;
}
