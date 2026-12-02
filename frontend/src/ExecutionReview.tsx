import React from 'react';

const fmt=(v:any)=>v==null?'—':Number(v).toLocaleString('zh-CN',{maximumFractionDigits:2});
const time=(v:any)=>v?new Date(v).toLocaleString('zh-CN'):'—';

export function QuoteRefresh({data}:{data:any}){
 if(!data)return null;
 const changed=data.items.filter((r:any)=>r.change_pct!=null&&Number(r.change_pct)!==0);
 const unavailable=data.items.filter((r:any)=>!r.usable);
 return <div className="action-item"><b>{unavailable.length?'部分行情与金额待核对':'行情与金额已核对'}</b><p>研究报价快照 {time(data.research_snapshot_at)}<br/>执行核对 {time(data.checked_at)}</p>
 {unavailable.length>0&&<p className="notice">{unavailable.map((r:any)=>r.code).join('、')}：未取得有效报价，请核对后再计算交易数量。</p>}
 {data.material&&<p className="notice">{data.items.filter((r:any)=>r.material).map((r:any)=>r.code).join('、')} 行情变化达到重评阈值，仅暂停相关证券。可只重评这些证券后重新汇总。</p>}
 {data.portfolio_crossings?.length>0&&<p className="notice">组合新跨越：{data.portfolio_crossings.join('、')}。新增投入待重新汇总，减仓退出仍逐项核对。</p>}
 {changed.length>0&&<details><summary>查看报价变化（{changed.length} 只）</summary>{changed.map((r:any)=><p key={r.key}>{r.code}：{fmt(r.before)} → {fmt(r.after)}（{Number(r.change_pct)>0?'+':''}{fmt(r.change_pct)}%）{r.material?' · 需重新研究':''}<small>研究报价时间 {time(r.research_at)}</small></p>)}</details>}
 <p className="muted">{data.note}</p></div>;
}

export function StockPreparation({data}:{data:any}){
 if(!data)return null;
 return <div className="action-item"><b>{data.quantity_basis==='plan'?'本次'+(data.direction==='exit'?'退出':'减仓')+'范围':data.direction==='exit'?'退出处理范围':'减仓处理范围'}</b>
 <p>{data.reference_quantity!=null?<>参考处理 <b>{fmt(data.reference_quantity)} 股</b> · 按现价估算 ¥{fmt(data.reference_value)}</>:'参考股数待核对'}{data.target_max_pct!=null&&<> · 仓位上限 {fmt(data.target_max_pct)}%</>}</p>
 {data.checks.map((c:string,i:number)=><p className="notice" key={i}>{c}</p>)}
 {data.final_direction==='exit'&&data.direction==='reduce'&&<p className="muted">后续考虑退出；此处仅对应本次部分减持，余仓待复查。</p>}
 {data.price_basis&&<p className="muted">{data.price_basis.status==='available'?<>实际价格依据：{data.price_basis.source}，{data.price_basis.end_date}（未复权），该日低 / 高 / 收盘 {data.price_basis.latest.low} / {data.price_basis.latest.high} / {data.price_basis.latest.close} 元。{data.price_basis.note}</>:data.price_basis.reason}</p>}
 <p className="muted">报价时间 {time(data.quote_time)}；核对时间 {time(data.checked_at)}</p><p className="muted">{data.note}</p></div>;
}

export function WeeklyChanges({data}:{data:any}){
 if(!data)return null;
 return <div className="action-item"><h4>与本周上一份建议比较</h4><p>上一份 {time(data.previous_time)} · ¥{fmt(data.previous_total)} → 本次 ¥{fmt(data.current_total)}</p>
 {data.items.map((r:any)=><p key={r.key}><b>{r.name}</b>：¥{fmt(r.before)} → ¥{fmt(r.after)}</p>)}
 <p>{data.reason_missing?'分配已有变化，但尚缺变更理由，请先核对。':data.reason}</p>
 <p className="muted">程序检测到的输入变化：{data.input_changes.join('、')||'未检测到设置或资料采集时间变化'}</p><p className="muted">{data.note}</p></div>;
}
