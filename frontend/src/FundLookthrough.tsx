import React from 'react';

const reasons:any={cycle:'发现循环，停止展开',depth_limit:'达到层数上限',node_limit:'达到基金数量上限',branch_limit:'超出本节点采集数量',time_limit:'达到本次采集时间上限'};
export default function FundLookthrough({assets}:{assets:any[]}){
  return <>{assets.filter(a=>a.research?.fund_lookthrough).map(asset=>{
    const data=asset.research.fund_lookthrough;
    const nodes=new Map<string,any>((data.nodes||[]).map((n:any)=>[n.code,n]));
    return <details key={asset.market+asset.code} style={{marginTop:12}}>
      <summary>{asset.name} · 基金多层穿透</summary>
      <p className="muted">{data.reason||data.notes}</p>
      {data.status==='available'&&<><p>已取得 {data.available_nodes} 只基金披露 · 未完成关系 {data.incomplete_edges} 条 · 不代表完整持仓</p>
        {!data.edges?.length&&<p>接口未披露后续基金关系，不能据此认定没有间接持仓。</p>}
        <div className="tablewrap"><table><thead><tr><th>层级 / 持有关系</th><th>占直接母基金比例</th><th>母 / 子报告期</th><th>采集状态</th><th>子基金披露股票</th></tr></thead><tbody>{(data.edges||[]).map((edge:any)=>{
          const node=nodes.get(edge.code);return <tr key={edge.parent_code+':'+edge.code}>
            <td>第{edge.depth}层 · {edge.parent_code} → {edge.name||edge.code} {edge.name&&edge.code}</td>
            <td>{edge.parent_weight_pct==null?'未披露':edge.parent_weight_pct+'%'}</td>
            <td>{edge.parent_report_date||'—'} / {edge.child_report_date||'—'}</td>
            <td>{edge.status==='available'?'已取得':reasons[edge.reason]||edge.reason||'暂不可用'}</td>
            <td>{edge.status==='available'?(node?.stocks?.length?node.stocks.map((s:any)=>`${s.name} ${s.code}（子基金占比${s.weight_pct}%）`).join('、'):'接口未返回股票重仓，敞口不能据此判断'):'—'}</td>
          </tr>})}</tbody></table></div></>}
    </details>;
  })}</>;
}
