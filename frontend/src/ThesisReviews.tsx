import React,{useEffect,useState} from 'react';

type SourceKind='analysis'|'plan'|'transaction';
export type Source={kind:SourceKind;id:string;key:string;at?:string;direction:string;thesis:string;adjustment?:string};
type EvidenceChange={kind:string;label:string;date:string;before_date?:string|null;published?:string;url?:string;
 source?:Source;comparison?:'year_over_year'|'same_period_update'|'first_available';values?:{label:string;before?:string;after:string;yoy_pct?:string}[]};
export type ResearchChange={baseline:Source;current:Source;facts:EvidenceChange[];conditions:string[];direction_changed:boolean;review_events?:string[];remaining_facts?:number;
 direction_changes?:{event:string;baseline:Source;current:Source}[];baselines?:Source[]};
type QuickContext={id:string;revision:number;review_on:string;trigger:string;next_step:string;holding_quantity?:string};
export type ReviewContext=QuickContext&{origin:Source;changed?:ResearchChange;suggested_source?:Source;conditions:string[]};
type Origin=Source&{name:string;conditions:string[];invalidations:string[];risks:string[];missing:string[];review_hint?:string};
type Outcome='hold'|'wait'|'skip'|'adjust';
type ReviewEvent={at:string;outcome:Outcome;source?:Source;previous_trigger:string;trigger:string;previous_review_on:string;review_on?:string;evidence:string;conclusion:string;next_step:string};
type Track=QuickContext&{origin:Origin;closed:boolean;reviews:ReviewEvent[]};
type Data={tracks:Track[];sources:Record<string,Source[]>;comparisons:Record<string,ReviewContext>;holding_quantities:Record<string,string>;today:string};
type Navigate=(page:string)=>void;
const outcomeLabels:Record<Outcome,string>={hold:'继续持有',wait:'继续等待',skip:'不买 / 不追加',adjust:'需要调整'};
const sourceLabels:Record<SourceKind,string>={analysis:'证券分析',plan:'操作方案',transaction:'交易记录'};
const directions:Record<string,string>={...outcomeLabels,buy:'买入',add:'加仓',sell:'卖出',dividend:'分红',dividend_tax:'红利税',exit:'退出',reduce:'减仓',observe:'观察',pending:'待评估',long_term:'长期持有',short_term:'短期持有',swing:'波段持有',defensive:'稳健配置',broad_market:'宽基配置',overseas:'海外分散',sector:'行业补充'};
export const judgmentLabel=(value:string)=>directions[value]||value;
export const adjustmentLabel=(value:string)=>({none:'无调整',break_even:'回本退出',swing_recovery:'波段回收',maintain:'继续配置',observe:'观察',redeem:'考虑赎回'}[value]||value);
const day=(value?:string)=>value?.slice(0,10)||'日期待核';
const sourceKey=(source:Pick<Source,'kind'|'id'>)=>source.kind+':'+source.id;

async function api(path='',body?:unknown){
 const response=await fetch('/api/thesis-reviews'+path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Stock-Client':'local-ui'},body:JSON.stringify(body)});
 const data=await response.json();
 if(!response.ok)throw Error(data.detail||'判断跟踪暂不可用');
 return data;
}

export function TrackJudgment({kind,identity,securityKey,condition='',nextStep='',navigate}:{
 kind:'analysis'|'plan';identity:string;securityKey:string;condition?:string;nextStep?:string;navigate?:Navigate;
}){
 const [opened,setOpened]=useState(false),[trigger,setTrigger]=useState(condition),[next,setNext]=useState(nextStep),[date,setDate]=useState(''),[result,setResult]=useState<Track|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 return <div className="thesis-start">
  {result?<p role="status">已加入判断跟踪。{navigate&&<button onClick={()=>{localStorage.setItem('stock-thesis-target',result.id);navigate('reviews')}}>打开跟踪</button>}</p>:<>
   <button type="button" aria-expanded={opened} onClick={()=>setOpened(!opened)}>{opened?'收起跟踪设置':'跟踪这个判断'}</button>
   {opened&&<form className="thesis-form" onSubmit={async e=>{
    e.preventDefault();setBusy(true);setError('');
    try{setResult(await api('',{key:securityKey,source:{kind,id:identity},trigger,next_step:next,review_on:date}))}
    catch(error:any){setError(error.message)}finally{setBusy(false)}
   }}>
    <label>复查触发条件<textarea required maxLength={1000} value={trigger} onChange={e=>setTrigger(e.target.value)}/></label>
    <label>下一步核对什么<textarea required maxLength={1000} value={next} onChange={e=>setNext(e.target.value)}/></label>
    <label>最迟复查日期<input type="date" required value={date} onChange={e=>setDate(e.target.value)}/></label>
    <div className="actions"><button type="submit" disabled={busy}>保存判断跟踪</button></div>
    {error&&<p role="alert">{error}</p>}
   </form>}
  </>}
 </div>;
}

export function SourceLink({source,navigate}:{source:Source;navigate:Navigate}){
 return <button onClick={()=>{
  if(source.kind==='analysis'){localStorage.setItem('stock-analysis-target',source.id);localStorage.setItem('stock-analysis-security-target',source.key)}
  if(source.kind==='plan'){localStorage.setItem('stock-plan-target',source.id);localStorage.setItem('stock-plan-security-target',source.key)}
  if(source.kind==='transaction')localStorage.setItem('stock-trade-target',source.id);
  navigate(source.kind==='plan'?'actions':source.kind==='transaction'?'trades':'analysis');
 }}>查看{sourceLabels[source.kind]} · {day(source.at)}</button>;
}

function labelSource(source:Source){
 return judgmentLabel(source.direction)+(source.adjustment&&source.adjustment!=='none'?` · ${adjustmentLabel(source.adjustment)}`:'');
}

export function CompareResearch({origin,conditions,current,change,navigate}:{
 origin:Source;conditions:string[];current?:Source;change?:ResearchChange;navigate:Navigate;
}){
 const previous=change?.baseline||origin;
 const newer=change?.current||current;
 return <div className="review-comparison">
  <div className="review-comparison-grid">
   <section><h4>{previous.id===origin.id?'原判断':'上次复查参照'} · {day(previous.at)}</h4>
    <p><b>{labelSource(previous)}</b>　{previous.thesis}</p><SourceLink source={previous} navigate={navigate}/>
   </section>
   <section><h4>{change?.facts.length?(change.facts.every(fact=>fact.comparison==='first_available')?'补齐的资料':'本次证据变化'):newer?'本次研究':'本次核对'}</h4>
    {change?.facts.length?<ul>{change.facts.map((fact,i)=><li key={fact.kind+i}>
     <b>{fact.label}</b> · {fact.kind!=='financial'&&fact.before_date&&fact.before_date!==fact.date?`${fact.before_date} → ` : ''}{fact.date}{fact.published&&`（披露 ${fact.published}）`}
     {fact.comparison==='year_over_year'&&<p>{fact.before_date?`按上年同期（${fact.before_date}）比较累计值。`:'上年同期可比数据未取得，显示本期披露值。'}</p>}
     {fact.comparison==='first_available'&&<p>本次首次取得这些资料，按原报告日期显示。</p>}
     {!!fact.values?.length&&<ul>{fact.values.map(value=><li key={value.label}>
      <b>{value.label}</b>　
      {fact.comparison==='year_over_year'?<>
       本期 {value.after}{value.before!==undefined?<> · 上年同期 {value.before}
        {value.yoy_pct!==undefined?` · 同比 ${Number(value.yoy_pct)>0?'+':''}${value.yoy_pct}%`:' · 同期基数非正，同比百分比不适用'}</>:fact.before_date?' · 上年同期数据缺失':''}
      </>:value.before!==undefined?<>{value.before} → {value.after}</>:<>本次取得 {value.after} · 原值未知</>}
     </li>)}</ul>}
     {fact.url&&/^https:\/\//i.test(fact.url)&&<a href={fact.url} target="_blank" rel="noreferrer">打开披露来源</a>}
     {fact.source&&<SourceLink source={fact.source} navigate={navigate}/>}
    </li>)}</ul>:<p>{change?.direction_changed?'研究建议重新评估。当前记录没有可核实的披露变化。':'当前未比对到新的披露变化。'}</p>}
    {!!change?.direction_changes?.length&&<ul>{change.direction_changes.map(row=><li key={row.event}>
     研究建议变化　{labelSource(row.baseline)} → {labelSource(row.current)}　<SourceLink source={row.current} navigate={navigate}/>
    </li>)}</ul>}
    {!!change?.remaining_facts&&<p className="muted">还有 {change.remaining_facts} 条证据待查看，处理本批后继续显示。</p>}
    {newer&&<><p><b>{labelSource(newer)}</b>　{newer.thesis}</p><SourceLink source={newer} navigate={navigate}/></>}
   </section>
  </div>
  {!!(change?.conditions.length||conditions.length)&&<p><b>核对这些证据是否影响原条件</b>　{(change?.conditions.length?change.conditions:conditions).join('；')}</p>}
 </div>;
}

const addDays=(day:string,days:number)=>new Date(Date.parse(day+'T00:00:00Z')+days*86400000).toISOString().slice(0,10);
const recordRef=(source?:Source)=>source&&{kind:source.kind,id:source.id};

export function QuickReview({track,origin,current,conditions=[],today,onSaved,reviewEvents=[],baselines=[]}:{
 track?:QuickContext;origin?:Source;current?:Source;conditions?:string[];today:string;onSaved:()=>void;reviewEvents?:string[];baselines?:Source[];
}){
 const [outcome,setOutcome]=useState<Exclude<Outcome,'adjust'>|null>(null);
 const [reviewedEvents,setReviewedEvents]=useState<string[]>([]);
 const [quantity,setQuantity]=useState<string|undefined>(undefined);
 const [date,setDate]=useState(track&&track.review_on>today?track.review_on:addDays(today,7));
 const [note,setNote]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState('');
 return <div className="quick-review">
  <div className="actions" aria-label="快捷复查结论">
   {(['hold','wait','skip'] as const).map(action=><button key={action} aria-pressed={outcome===action}
    className={outcome===action?'primary':undefined} onClick={()=>{setReviewedEvents(reviewEvents);setQuantity(track?.holding_quantity);setOutcome(action);setError('')}}>{outcomeLabels[action]}</button>)}
  </div>
  {outcome&&<form className="thesis-form" onSubmit={async e=>{
   e.preventDefault();setBusy(true);setError('');
   try{
    const review={outcome,review_on:date,source:recordRef(current),evidence:note,reviewed_events:reviewedEvents,expected_quantity:quantity};
    if(track)await api('/'+track.id+'/record',{...review,quick:true,revision:track.revision});
    else if(origin)await api('',{key:origin.key,source:recordRef(origin),review_on:date,
     comparison_baselines:baselines.map(recordRef),
     trigger:conditions[0]||'有影响原判断的新披露时复查',next_step:'核对最新披露和原判断的适用条件。',initial_review:review});
    setOutcome(null);onSaved();
   }catch(error:any){setError(error.message)}finally{setBusy(false)}
  }}>
   <p className="muted">{current?`本次引用 ${day(current.at)} 的${sourceLabels[current.kind]}。`:'可补充本次核对到的事实。'}{track?' 下次沿用现有复查条件。':' 保存后会建立判断跟踪。'}</p>
   {quantity!==undefined&&<p>本次核对持仓数量：{quantity}</p>}
   <label>下次复查日期<input type="date" required min={addDays(today,1)} value={date} onChange={e=>setDate(e.target.value)}/></label>
   <details><summary>补充说明（选填）</summary><textarea aria-label="补充说明" value={note} maxLength={1000} onChange={e=>setNote(e.target.value)}/></details>
   <div className="actions"><button type="submit" className="primary" disabled={busy}>确认复查</button>
    <button type="button" disabled={busy} onClick={()=>setOutcome(null)}>取消</button></div>
   {error&&<p role="alert">{error}</p>}
  </form>}
 </div>;
}

export function ReviewForm({track,sources,today,onSaved,current,reviewEvents=[]}:{track:QuickContext&{origin:Source};sources:Source[];today:string;onSaved:()=>void;current?:Source;reviewEvents?:string[]}){
 const [reviewedEvents]=useState(reviewEvents);
 const [quantity]=useState(track.holding_quantity);
 const [outcome,setOutcome]=useState<Outcome>('adjust'),[chosen,setChosen]=useState(current?sourceKey(current):''),[evidence,setEvidence]=useState(''),[conclusion,setConclusion]=useState(''),[next,setNext]=useState(track.next_step),[trigger,setTrigger]=useState(track.trigger),[date,setDate]=useState(''),[close,setClose]=useState(false),[error,setError]=useState(''),[busy,setBusy]=useState(false);
 const options=sources.filter(source=>sourceKey(source)!==sourceKey(track.origin));
 return <form className="thesis-form" onSubmit={async e=>{
  e.preventDefault();setBusy(true);setError('');
  try{
   const source=options.find(option=>sourceKey(option)===chosen);
   await api('/'+track.id+'/record',{revision:track.revision,outcome,source:source&&{kind:source.kind,id:source.id},evidence,conclusion,next_step:next,trigger,review_on:date,close,reviewed_events:reviewedEvents,expected_quantity:quantity});
   onSaved();
  }catch(error:any){setError(error.message)}finally{setBusy(false)}
 }}>
  {quantity!==undefined&&<p>本次核对持仓数量：{quantity}</p>}
  <label>引用已有记录<select aria-label="引用已有记录" value={chosen} onChange={e=>setChosen(e.target.value)}><option value="">手工记录本次证据</option>{options.map(source=><option key={sourceKey(source)} value={sourceKey(source)}>{day(source.at)} · {sourceLabels[source.kind]} · {judgmentLabel(source.direction)}</option>)}</select></label>
  <label>核对到的事实或证据缺口<textarea required={!chosen} maxLength={1000} value={evidence} onChange={e=>setEvidence(e.target.value)}/></label>
  <label>复查结论<select aria-label="复查结论" value={outcome} onChange={e=>setOutcome(e.target.value as Outcome)}>{Object.entries(outcomeLabels).map(([value,label])=><option value={value} key={value}>{label}</option>)}</select></label>
  <label>复查理由<textarea required maxLength={1000} value={conclusion} onChange={e=>setConclusion(e.target.value)}/></label>
  <label>下一步<textarea required maxLength={1000} value={next} onChange={e=>setNext(e.target.value)}/></label>
  <label className="check-label"><input type="checkbox" checked={close} onChange={e=>setClose(e.target.checked)}/>结束这条跟踪</label>
  {!close&&<><label>下次复查触发条件<textarea required maxLength={1000} value={trigger} onChange={e=>setTrigger(e.target.value)}/></label><label>下次复查日期<input type="date" required min={today} value={date} onChange={e=>setDate(e.target.value)}/></label></>}
  <div className="actions"><button type="submit" className="primary" disabled={busy}>保存本次复查</button></div>
  {error&&<p role="alert">{error}</p>}
 </form>;
}

export default function ThesisReviews({navigate}:{navigate:Navigate}){
 const [data,setData]=useState<Data|null>(null),[error,setError]=useState(''),[message,setMessage]=useState(''),[recording,setRecording]=useState('');
 const [target]=useState(()=>localStorage.getItem('stock-thesis-target'));
 async function load(){try{setData(await api());setError('')}catch(error:any){setError(error.message)}}
 useEffect(()=>{localStorage.removeItem('stock-thesis-target');load()},[]);
 useEffect(()=>{if(data&&target)document.getElementById('thesis-'+target)?.scrollIntoView({block:'start'})},[data===null,target]);
 return <section className="card"><div className="section-heading"><h2>判断跟踪</h2><button onClick={load}>刷新记录</button></div>
  {error&&<p role="alert">{error}</p>}{message&&<p role="status">{message}</p>}
  {data?.tracks.length===0&&<p>可以从操作方案或已完成的证券分析开始跟踪，留下触发条件和最迟复查日期。</p>}
  {data?.tracks.map(track=>{
   const comparison=data.comparisons?.[track.id],current=comparison?.suggested_source;
   const saved=()=>{setRecording('');setMessage('已保存本次复查。');load()};
   return <article className="action-item thesis-record" id={'thesis-'+track.id} key={track.id}>
   <div className="section-heading"><h3>{track.origin.name} · {track.origin.key.split('|').pop()}</h3><span>{track.closed?'已结束':track.review_on<=data.today?'已到复查日期':'跟踪中'}</span></div>
   {comparison?.changed?<CompareResearch origin={track.origin} conditions={comparison.conditions} current={current} change={comparison.changed} navigate={navigate}/>:
    <><p><b>原判断</b>　{judgmentLabel(track.origin.direction)} · {track.origin.thesis}</p><SourceLink source={track.origin} navigate={navigate}/></>}
   <details><summary>原判断的反证、条件与缺项</summary>
    <p>反证与风险　{track.origin.risks.join('；')||'待复核'}</p><p>失效条件　{track.origin.invalidations.join('；')||'待确认'}</p>
    <p>观察条件　{track.origin.conditions.join('；')||'由复查安排确定'}</p>
    {track.origin.review_hint&&<p>原研究的复查时间　{track.origin.review_hint}</p>}
    {track.origin.missing.length>0&&<p>待补资料　{track.origin.missing.join('；')}</p>}
   </details>
   {!track.closed&&<><p><b>当前触发条件</b>　{track.trigger}</p><p><b>下一步</b>　{track.next_step} · {track.review_on} 前复查</p>
    <QuickReview key={track.revision} track={{...track,holding_quantity:data.holding_quantities[track.origin.key]||'0'}} today={data.today} current={current} onSaved={saved} reviewEvents={comparison?.changed?.review_events}/>
    <button aria-expanded={recording===track.id} onClick={()=>setRecording(recording===track.id?'':track.id)}>{recording===track.id?'收起复查表单':'调整判断或记录更多'}</button>
    {recording===track.id&&<ReviewForm key={track.revision} track={{...track,holding_quantity:data.holding_quantities[track.origin.key]||'0'}} sources={data.sources[track.origin.key]||[]} today={data.today} onSaved={saved} current={current} reviewEvents={comparison?.changed?.review_events}/>}</>}
   {track.reviews.length>0&&<details open={track.closed}><summary>复查历史 · {track.reviews.length} 次</summary>
    <ol>{[...track.reviews].reverse().map((event,i)=><li key={event.at+i}><p><b>{day(event.at)} · {outcomeLabels[event.outcome]}</b>　{event.conclusion}</p>
     <p>本次触发条件　{event.previous_trigger}</p>{event.evidence&&<p>本次证据　{event.evidence}</p>}
     {event.source&&<SourceLink source={event.source} navigate={navigate}/>}<p>下一步　{event.next_step}{event.review_on&&` · ${event.review_on} 前复查`}</p>
    </li>)}</ol>
   </details>}
  </article>})}
 </section>;
}
