import React from 'react';
import ChatEntry from './ChatEntry';
import PortfolioReview from './PortfolioReview';
import {TrackJudgment} from './ThesisReviews';
import StockFundamentals,{type StockFactors} from './StockFundamentals';

export const researchNames:Record<string,string>={
  fund_performance:'基金含分红收益与风险',fund_comparisons:'基金收益相关性',
  official_announcements:'官方公告索引',
  announcement_pdfs:'公告PDF逐页文本',financial_trends:'财务趋势',forecasts:'业绩预告',earnings_express:'业绩快报',
  unlocks:'限售解禁',dividends:'分红与除权',holder_changes:'股东增减持',meetings:'股东大会',fund_rules:'基金交易规则',
  macro_cpi:'居民消费价格',macro_pmi:'采购经理指数',macro_money:'货币供应量',macro_gdp:'国内生产总值',
  official_industry:'官方行业与经营数据',market_breadth:'市场广度与成交额',limit_up:'涨停统计',limit_down:'跌停统计',
  news:'资讯线索',research_reports:'机构研报观点',community:'社区讨论线索'};
const value=(v:any)=>v===null||v===undefined||v===''?'未披露':String(v);
const coverageNames={...researchNames,peer_valuation:'同日同行估值'} as Record<string,string>;
function Link({url,children}:{url?:string;children:React.ReactNode}){
  return url&&/^https:\/\//.test(url)?<a href={url} target="_blank" rel="noreferrer">{children}</a>:<span>{children}</span>;
}
function Fields({fields}:{fields:any}){
  return <dl>{Object.entries(fields||{}).map(([k,v])=><div key={k} style={{display:'flex',gap:12,flexWrap:'wrap',marginBottom:5}}><dt>{k}</dt><dd style={{margin:0}}>{value(v)}</dd></div>)}</dl>;
}
function Dataset({name,data}:{name:string;data:any}){
  const label=researchNames[name]||name;
  return <details style={{marginTop:12}}><summary>{label} · {data.status==='available'?'已取得':'暂不可用'}</summary>
    <p className="muted">{data.reason||data.notes} {data.report_date&&` · 数据期 ${data.report_date}`} {data.retrieved_at&&` · 采集 ${new Date(data.retrieved_at).toLocaleString('zh-CN')}`} {data.cache_hit&&' · 使用缓存'}</p>
    <Link url={data.url}>查看来源：{data.source||label}</Link>
    {data.stale&&<p role="status">本次刷新失败，展示最近成功资料（{data.retrieved_at}）。当前申赎状态、限额及费用需重新核对。</p>}
    {name==='market_breadth'&&data.status==='available'&&<Fields fields={{'统计覆盖':`${data.covered}/${data.total}`,'上涨家数':data.up,'下跌家数':data.down,'平盘家数':data.flat,'缺失涨跌':data.missing_change,'已知成交额（元）':data.known_turnover_cny,'缺失成交额条目':data.missing_turnover,'最早行情时间':data.source_time_min,'最新行情时间':data.source_time_max}}/>}
    {data.count!=null&&<p>{data.report_date} · {data.count} 家</p>}
    {data.fields&&<Fields fields={data.fields}/>}
    {data.fee_tables?.map((table:any,i:number)=><div key={i}><h4>{table.title}</h4><div className="tablewrap"><table><thead><tr>{table.headers.map((h:string,j:number)=><th key={j}>{h}</th>)}</tr></thead><tbody>{table.rows.map((r:string[],j:number)=><tr key={j}>{r.map((c:string,k:number)=><td key={k}>{c}</td>)}</tr>)}</tbody></table></div></div>)}
    {data.reports?.length>0&&<><h4>最新一期：{data.reports[data.reports.length-1].period_label||data.reports[data.reports.length-1].report_date}</h4><Fields fields={data.reports[data.reports.length-1].values}/>
      {name==='financial_trends'&&<div className="tablewrap"><table><thead><tr><th>指标</th><th>上年同期</th><th>变化值 / 百分比指标为百分点</th><th>同比</th></tr></thead><tbody>{Object.entries(data.reports[data.reports.length-1].same_period_comparison||{}).map(([k,r]:any)=><tr key={k}><td>{k}</td><td>{value(r.previous)}</td><td>{value(r.change)}</td><td>{r.yoy_pct==null?'不计算 / 缺数据':r.yoy_pct+'%'}</td></tr>)}</tbody></table></div>}
      <details><summary>历史报告期（{data.reports.length}期）</summary>{data.reports.map((r:any)=><div key={r.report_date}><h4>{r.period_label||r.report_date}</h4><Fields fields={r.values}/></div>)}</details></>}
    {data.items?.length===0&&<p>本次查询范围内无返回记录，不代表没有相关事项。</p>}
    {data.items?.map((item:any,i:number)=><article key={item.url+':'+i} style={{padding:'10px 0',borderBottom:'1px solid #eee'}}>
      <strong><Link url={item.url}>{item.title}</Link></strong>
      <p className="muted">{item.date_role||'来源日期'}：{item.date||'未提供完整日期'} {item.source_time_label&&` · 页面更新时间 ${item.source_time_label}（未推断年份）`} {item.institution&&` · ${item.institution}`} {item.rating&&` · 机构评级 ${item.rating}`}</p>
      {item.values&&<Fields fields={item.values}/>}
      {item.status==='unavailable'&&<p>{item.reason}</p>}
      {item.pdf_url&&<><p><Link url={item.pdf_url}>打开公告PDF</Link> · 已处理 {item.processed_pages}/{item.page_count} 页 · {item.text_complete?'各页已返回文本，图表未核验':'文本提取不完整'}</p><p className="muted">{item.notes}</p>{item.pages?.map((page:any)=><details key={page.page}><summary>第{page.page}页 · {page.text_status==='available'?(page.truncated?'文本截断':'有文本'):'未取得文本'}</summary><pre style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{page.text||'扫描页或提取失败，不视为无内容'}</pre></details>)}</>}
      {item.text&&<details><summary>查看正文摘录{item.truncated?'（已截断）':''}</summary><p style={{whiteSpace:'pre-wrap'}}>{item.text}</p></details>}
    </article>)}
  </details>;
}
export default function ResearchEvidence({input,recordId,navigate}:{input:any;recordId?:string;navigate?:(page:string)=>void}){
  if(!input)return null;
  return <><ChatEntry/><PortfolioReview review={input.portfolio_review}/>
    {(input.decision_framework?.stocks||[]).map((stock:StockFactors)=><StockFundamentals key={stock.key} stock={stock} named/>)}
    {input.analysis_memory&&<section className="notice"><strong>{input.analysis_memory.mode==='quick'?'日内快速更新':input.analysis_memory.mode==='incremental'?'按标的增量研究':'完整研究复核'}</strong><p>{input.analysis_memory.reason}。基础记录：{input.analysis_memory.basis_date||'历史日期待核实'} · {input.analysis_memory.basis_kind==='previous_recap'?'已有复盘':'历史事实档案（非补写复盘）'}。</p>{input.analysis_memory.assessments?.length>0&&<details><summary>查看引用的逐标的研究（{input.analysis_memory.assessments.length}只）</summary>{input.analysis_memory.assessments.map((a:any)=><p key={a.key}>{a.asset.name||a.asset.code} · {a.asset.code} · 研究于 {new Date(a.captured_at).toLocaleString('zh-CN')} · 来源记录 {a.record_id}</p>)}</details>}{input.analysis_memory.full_analysis_at&&<p>沿用完整研究时间：{new Date(input.analysis_memory.full_analysis_at).toLocaleString('zh-CN')}；本次使用最新采集的报价。研究资料按缓存周期检查，不保证即时覆盖新公告。</p>}</section>}
    {input.analysis_pipeline&&<section className="notice" aria-label="分层分析进度"><strong>分层分析 · {input.analysis_pipeline.stages.filter((s:any)=>s.status==='completed').length} 个阶段已完成</strong><p>{input.analysis_memory?.mode==='quick'?'沿用完整研究，结合本次行情一次生成更新建议。':'先核对组合约束，再结合市场环境独立研究各标的并汇总。'}</p>{input.analysis_pipeline.stages.map((s:any)=><details key={s.id} id={s.asset?'analysis-evidence-'+[s.asset.market,s.asset.kind,s.asset.code].join('|'):undefined}><summary>{s.label} · {({running:'进行中',completed:'已完成',failed:'失败',cancelled:'已取消'} as any)[s.status]||s.status}</summary><p>{s.error||s.assessment_error}</p>{s.research_reused&&<p>引用已有完整研究 · 原采集时间 {s.research_captured_at} · 来源记录 {s.source_record_id}；本次组合另用最新行情核对。</p>}{s.reused&&<p>复用同模型、相同有效输入的结果 · 原完成时间 {s.finished_at}</p>}{s.result&&<div style={{whiteSpace:'pre-wrap',overflowWrap:'anywhere'}}>{s.result}</div>}{recordId&&!input.account_changed&&s.assessment&&s.asset&&s.status==='completed'&&<TrackJudgment key={recordId+s.id} kind="analysis" identity={s.source_record_id||recordId} securityKey={[s.asset.market,s.asset.kind,s.asset.code].join('|')} condition={s.assessment.watch[0]||s.assessment.invalidations[0]||''} nextStep={s.assessment.missing[0]||''} navigate={navigate}/>}</details>)}</section>}
    {input.research_coverage?.sources&&<details style={{marginTop:16}}><summary>数据质量与缺项</summary><p className="muted">取数成功不代表字段齐全、实时或覆盖完整。以下检查保留在本次分析证据中。</p><div className="tablewrap"><table><thead><tr><th>证券 / 范围</th><th>数据</th><th>状态</th><th>最新来源日期</th><th>待核对</th></tr></thead><tbody>{input.research_coverage.sources.map((r:any,i:number)=><tr key={i}><td>{r.code}</td><td>{coverageNames[r.dataset]||r.dataset}</td><td>{r.status==='available'?'已取得':'不可用'}</td><td>{r.latest_source_date||'未提供'}</td><td>{r.reason||r.issues?.join('；')||'—'}</td></tr>)}</tbody></table></div></details>}
    {input.market_context&&<details style={{marginTop:16}}><summary>市场环境、宏观与行业</summary>{Object.entries(input.market_context).map(([name,data])=><Dataset key={name} name={name} data={data}/>)}</details>}
    {(input.assets||[]).filter((a:any)=>Object.keys(a.research||{}).some(k=>researchNames[k])).map((a:any)=><details key={a.market+a.kind+a.code} style={{marginTop:16}}><summary>{a.name} {a.code} · 决策辅助数据</summary>{Object.entries(a.research).filter(([name])=>researchNames[name]).map(([name,data])=><Dataset key={name} name={name} data={data}/>)}</details>)}
  </>;
}
