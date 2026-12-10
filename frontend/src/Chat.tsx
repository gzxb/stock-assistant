import React,{useEffect,useRef,useState} from 'react';

async function api(path:string,body?:unknown){
  const response=await fetch('/api/chat/'+path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Stock-Client':'local-ui'},body:JSON.stringify(body)});
  const data=await response.json();if(!response.ok)throw Error(data.detail||'请求失败');return data;
}
const active=(s:string)=>['queued','planning','executing','answering'].includes(s);
const states:Record<string,string>={partial:'部分完成，存在缺项',stale:'账户已变化，需重新核对',queued:'排队中',planning:'理解问题',executing:'查询与处理',answering:'组织回答',completed:'已完成',failed:'未完成',cancelled:'已停止',interrupted:'服务重启中断',pending:'待确认',applied:'已执行',rejected:'已拒绝',expired:'已过期',invalidated:'已失效',running:'处理中'};
const labels:Record<string,string>={calculate:'金额计算',portfolio:'持仓与约束',transactions:'交易与费用',report:'所选报告',history:'历史研究与方案',alerts:'提醒与待办',quote:'刷新行情',analyze:'分析证券',plan:'操作方案',task:'任务结果',retry_task:'重试任务',strategy:'修改策略',alert:'价格提醒',watch:'更新待办',adopt:'采纳策略',feedback:'执行反馈',fund_execution:'本周已投',remember:'保存记忆'};
function content(text:string){try{return JSON.parse(text)}catch{return null}}
function mergeTimeline(previous:any,next:any,older=false){
  if(!previous||previous.id!==next.id)return next;
  const merge=(a:any[],b:any[])=>Array.from(new Map([...a,...b].map(x=>[x.id,x])).values());
  return {...previous,...next,messages:merge(previous.messages,next.messages).sort((a,b)=>a.sequence-b.sequence),
    runs:merge(previous.runs,next.runs),before:older?next.before:previous.before,
    has_more:older?next.has_more:previous.has_more};
}
function Facts({value}:{value:any}){return <pre className="chat-facts">{JSON.stringify(value,null,2)}</pre>}
function Evidence({value}:{value:any}){
  if(!value)return <p className="muted">暂无结果</p>;
  value={...value.details,...value};
  const rows=value.valuation_rows?.length?value.valuation_rows:value.assets;
  const show=(v:any)=>v===null||v===undefined?'未知':String(v);
  return <div className="chat-evidence">
    {value.coverage&&<div className="notice"><b>持仓共 {value.coverage.total} 只 · 基金 {value.coverage.funds} 只 · 股票 {value.coverage.stocks} 只</b><p>{value.coverage.verification}</p>{value.coverage.omitted>0&&<p>名单仅展示 {value.coverage.listed} 只，另有 {value.coverage.omitted} 只，请到持仓页查看完整名单。</p>}</div>}
    {value.roster&&<details><summary>查看本次持仓名单（{value.roster.length} 只）</summary>{value.roster.map((a:any)=><p key={a.key}>{a.name} · {a.key.split('|').pop()}</p>)}</details>}
    {value.values&&<div className="chat-calculation"><b>程序计算结果</b>{value.values.map((v:any)=><p key={v.label}>{v.label}：{v.value} {v.unit}</p>)}<details><summary>计算对象与口径</summary>{value.operands?.map((f:any)=><p key={f.id}>{f.display}<small>来源：{f.evidence_id}</small></p>)}</details></div>}{value.transactions&&<><p>符合条件 {value.total_records} 条 · 本页 {value.returned} 条{value.next_offset!==null&&value.next_offset!==undefined?' · 还有后续记录':''}</p><div className="table-scroll"><table><thead><tr><th>日期 / 证券</th><th>类型</th><th>金额 / 数量</th><th>费用 / 税</th><th>资金变化</th></tr></thead><tbody>{value.transactions.map((t:any)=><tr key={t.record_id}><td>{t.date}<small>{t.name} {t.code}</small></td><td>{({buy:'买入',sell:'卖出',dividend:'分红',dividend_tax:'红利税'} as Record<string,string>)[t.action]||t.action}</td><td>{t.amount} 元 / {t.quantity}</td><td>{t.fee||'0'} / {t.tax||'0'}</td><td>{t.cash_change} 元</td></tr>)}</tbody></table></div><p>所选范围合计：费用 {value.totals?.fees} 元 · 税 {value.totals?.taxes} 元 · 资金变化 {value.totals?.net_cash_change} 元</p></>}
    {(value.plan_calculation||value.plan?.execution_calculation||value.plan?.calculation||value.result?.execution_calculation||value.result?.calculation)&&<div className="notice"><b>方案计算结果</b><p>预计买入支出 {(value.plan_calculation||value.plan?.execution_calculation||value.plan?.calculation||value.result?.execution_calculation||value.result?.calculation).buy_spend??'未知'} 元 · 剩余资金 {(value.plan_calculation||value.plan?.execution_calculation||value.plan?.calculation||value.result?.execution_calculation||value.result?.calculation).remaining_cash??'未知'} 元</p><p>股数、费用及条件请打开完整方案核对。</p></div>}
    {value.fund_recommendation&&<div className="notice"><b>基金建议与执行条件</b><p>建议剩余投入 {show(value.fund_recommendation.total)} 元 · {({blocked:'当前存在申购阻断',pending:'执行条件待核实',public_checked:'公开条件已核对，仍需核对个人渠道',not_allocated:'未分配'} as Record<string,string>)[value.fund_recommendation.execution_status]||'执行条件待核实'}</p>{value.fund_recommendation.items?.map((r:any)=><p key={r.key}>{r.key.split('|').pop()} · 建议 {show(r.amount)} 元 · {r.execution?.note||r.note||'执行条件待核实'}</p>)}</div>}
    {value.as_of&&<small>资料时间：{new Date(value.as_of).toLocaleString('zh-CN')}</small>}
    {rows?.map((a:any)=><div className="chat-asset" key={[a.market,a.kind,a.code].join('|')}><b>{a.name||a.code} <small>{a.code}</small></b><dl><div><dt>持有数量</dt><dd>{show(a.quantity)}</dd></div><div><dt>市值（元）</dt><dd>{show(a.market_value)}</dd></div><div><dt>持仓盈亏（元）</dt><dd>{show(a.pnl??a.unrealized_pnl)}</dd></div></dl>{a.quote&&<small>{a.quote.source} · {a.quote.source_time||a.quote.nav_date||'时间未知'}</small>}</div>)}
    {value.funds&&<p>可用资金：{show(value.funds.amount)} 元 · {value.funds.confirmed?'已确认':'待核对'}</p>}
    {value.records&&<p>已有研究 {value.records.length} 份 · {value.previous_recap?'已找到上一交易日复盘':'上一交易日复盘缺失'}</p>}
    {value.quote&&<p>最新价格：{show(value.quote.price??value.quote.unit_nav)} · {value.quote.source} · {value.quote.source_time||value.quote.nav_date}</p>}
    {value.status&&<p>状态：{states[value.result_status||value.status]||value.status}</p>}
    {value.error&&<p role="status">{value.error}</p>}{value.note&&<p className="muted">{value.note}</p>}
    {typeof value.result==='string'&&<details><summary>查看研究正文</summary><p className="report">{value.result}</p></details>}
    {value.plan?.summary&&<details><summary>查看方案判断</summary><p className="report">{value.plan.summary}</p></details>}
    <details className="chat-raw"><summary>本轮资料摘要与来源</summary><p className="muted">部分资料已压缩；完整记录请打开原功能页。</p><Facts value={value}/></details>
  </div>
}
const valueNames:Record<string,string>={pending:'待评估',long_term:'长期持有',short_term:'短期持有',swing:'波段操作',exit:'考虑退出',none:'比较后决定',break_even:'尽量回本后退出',swing_recovery:'保留底仓，波段修复后退出',defensive:'稳健配置',broad_market:'宽基配置',overseas:'海外分散',sector:'行业补充',maintain:'继续配置',observe:'观察',redeem:'考虑赎回或卖出',unselected:'未选定',selected:'已选定',submitted:'下单待记账',ignored:'暂不执行'};
function ChangeSummary({card}:{card:any}){
  const old=card.old_value,newValue=card.new_value;
  let before='未设置',after='';
  const strategy=(p:any)=>[valueNames[p?.strategy]||'待评估',valueNames[p?.exit_plan||p?.adjustment]||'',p?.note||p?.reason||''].filter(Boolean).join('；');
  if(card.tool_name==='strategy'||card.tool_name==='adopt'){before=strategy(old);after=strategy(newValue?.assessment||newValue)}
  else if(card.tool_name==='alert'){const describe=(p:any)=>p?`${p.direction==='above'?'高于':'低于'} ${p.threshold} 元；${p.enabled?'启用':'关闭'}`:'未设置';before=describe(old);after=describe(newValue)}
  else if(card.tool_name==='watch'){before=old?.done?'已处理':'待处理';after=newValue?.done?'已处理':'待处理'}
  else if(card.tool_name==='remember'){after=(newValue?.text||'')+'；范围：'+(newValue?.scope==='global'?'全局共享':'仅当前会话')}
  else if(card.tool_name==='fund_execution'){const amount=(p:any)=>p?.items?.find((r:any)=>r.key===card.target_key)?.amount||'0';before=amount(old)+' 元';after=amount(newValue)+' 元'}
  else if(card.tool_name==='feedback'){before=valueNames[old?.[card.target_key]?.state]||'未反馈';after=valueNames[newValue?.state]||'待核对'}
  return <dl className="chat-diff"><div><dt>旧值</dt><dd>{before}</dd></div><div><dt>新值</dt><dd>{after||'请展开完整变更核对'}</dd></div></dl>
}

export default function Chat({navigate}:{navigate:(page:string)=>void}){
  const[sessions,S]=useState<any[]>([]),[sid,SI]=useState(()=>localStorage.getItem('stock-chat-id')||''),[current,C]=useState<any>(null);
  const[reportTask,RT]=useState(()=>localStorage.getItem('stock-chat-report')||'');
  const[mode,MO]=useState(()=>localStorage.getItem('stock-chat-report')?'explain':'auto');
  const[memoryList,ML]=useState<any[]>([]),[pollError,PE]=useState('');
  const selectedSession=useRef(sid);selectedSession.current=sid;
  const[text,T]=useState(''),[error,E]=useState(''),[busy,B]=useState(false),[filter,F]=useState(''),[search,Q]=useState('');
  const[assets,A]=useState<any[]>([]),[profiles,P]=useState<any[]>([]),[security,SK]=useState('');
  const[memoryText,MT]=useState(''),[memoryScope,MS]=useState('global'),[cardScopes,CS]=useState<Record<string,string>>({});
  const[memoryTarget,MY]=useState(''),[memoryTopic,MTP]=useState(''),[memoryConflict,MC]=useState<any>(null),[cardTargets,CT]=useState<Record<string,string>>({}),[cardTopics,CP]=useState<Record<string,string>>({});
  useEffect(()=>{MY(current?.kind==='security'?current.security_key:'');MTP('');MC(null)},[current?.id]);
  const[requestId,RI]=useState(''),[pendingText,PT]=useState('');
  const[continueId,CI]=useState<string|null>(null);
  const[sidebar,SB]=useState(false),[manage,MG]=useState(false),[following,FL]=useState(true);
  const transcript=useRef<HTMLDivElement>(null),input=useRef<HTMLTextAreaElement>(null),follow=useRef(true);
  const composer=useRef<HTMLFormElement>(null);
  useEffect(()=>{const form=composer.current;if(!form)return;const update=()=>form.closest<HTMLElement>('.chat-main')?.style.setProperty('--chat-composer-height',form.getBoundingClientRect().height+'px');const observer=new ResizeObserver(update);observer.observe(form);update();return()=>observer.disconnect()},[]);
  const manageState=useRef(manage),changeToken=useRef(''),refreshOrder=useRef(0),historyExpanded=useRef(false);manageState.current=manage;
  const pollingActive=!!current?.runs?.some((r:any)=>active(r.status))||!!current?.linked_tasks?.some((t:any)=>t.status==='pending');
  useEffect(()=>{follow.current=true;FL(true);SB(false);MG(false);CI(null)},[sid]);
  const lastMessage=current?.messages?.slice(-1)[0]?.id;
  const progressKey=JSON.stringify(current?.runs?.map((r:any)=>[r.status,r.tools.length,r.confirmations.map((c:any)=>c.status)]));
  useEffect(()=>{if(follow.current&&transcript.current)transcript.current.scrollTo({top:transcript.current.scrollHeight,behavior:'instant'})},[lastMessage,progressKey,sid]);
  function bottom(){follow.current=true;FL(true);transcript.current?.scrollTo({top:transcript.current.scrollHeight,behavior:'instant'})}
  async function load(){S(await api('sessions'));}
  async function refresh(id=sid){if(id){const order=++refreshOrder.current;const value=await api('sessions/'+id+'/timeline');if(selectedSession.current===id&&order===refreshOrder.current)C((old:any)=>historyExpanded.current||!follow.current?mergeTimeline(old,value):value);if(manageState.current){const memories=await api('sessions/'+id+'/memories');if(selectedSession.current===id)ML(memories)}}}
  async function older(){if(!current?.has_more)return;await act(async()=>{
    const id=sid,el=transcript.current,height=el?.scrollHeight||0,top=el?.scrollTop||0;
    historyExpanded.current=true;follow.current=false;FL(false);
    const value=await api('sessions/'+id+'/timeline?before='+current.before);
    if(selectedSession.current!==id)return;
    C((old:any)=>mergeTimeline(old,value,true));
    requestAnimationFrame(()=>{if(el)el.scrollTop=top+el.scrollHeight-height});
  })}
  async function act(fn:()=>Promise<void>){B(true);E('');try{await fn()}catch(e:any){E(e.message)}finally{B(false)}}
  useEffect(()=>{load().catch(e=>E(e.message));fetch('/api/chat/options').then(r=>r.json()).then(a=>{A(Array.isArray(a)?a:[])}).catch(()=>{});fetch('/api/model-profiles').then(r=>r.json()).then(P).catch(()=>{});},[]);
  useEffect(()=>{changeToken.current='';historyExpanded.current=false;ML([]);PE('');if(!sid){C(null);return}localStorage.setItem('stock-chat-id',sid);refresh(sid).catch(e=>{if(selectedSession.current===sid){E(e.message);C(null)}});},[sid]);
  useEffect(()=>{if(!sid)return;let cancelled=false,timer:ReturnType<typeof setTimeout>;let fetching=false;
    async function poll(){if(cancelled||fetching)return;fetching=true;let pending=false;
      try{if(!document.hidden){const update=await api('sessions/'+sid+'/changes');pending=update.pending;
        if(cancelled||selectedSession.current!==sid)return;
        if(changeToken.current!==update.token){await refresh(sid);if(!cancelled){changeToken.current=update.token;await load()}}PE('');}}
      catch{if(!cancelled)PE('连接暂时中断，正在重新连接；已有消息仍保留。')}
      finally{fetching=false;if(!cancelled)timer=setTimeout(poll,pending?1500:15000)}
    }
    const wake=()=>{if(!document.hidden){clearTimeout(timer);poll()}};
    poll();document.addEventListener('visibilitychange',wake);
    return()=>{cancelled=true;clearTimeout(timer);document.removeEventListener('visibilitychange',wake)};
  },[sid,pollingActive]);
  useEffect(()=>{if(manage&&sid)api('sessions/'+sid+'/memories').then(items=>{if(selectedSession.current===sid)ML(items)}).catch(e=>E(e.message))},[manage,sid]);
  useEffect(()=>{const open=()=>{const report=localStorage.getItem('stock-chat-report')||'';RT(report);MO(report?'explain':'auto');const target=localStorage.getItem('stock-chat-target');if(target){localStorage.removeItem('stock-chat-target');create(target==='@portfolio'?'portfolio':'security',target)}};window.addEventListener('stock-open-chat',open);open();return()=>window.removeEventListener('stock-open-chat',open)},[]);
  async function create(kind:string,target?:string){T('');await act(async()=>{const s=await api('sessions',{kind,security_key:target||security});if(s.id!==selectedSession.current)C(null);selectedSession.current=s.id;SI(s.id);SB(false);await refresh(s.id);await load()})}
  async function send(retry?:string){const value=retry||text;if(!value.trim())return;await act(async()=>{
    let target=sid;if(!current){const s=await api('sessions',{kind:'portfolio'});target=s.id}
    const id=pendingText===value&&requestId?requestId:crypto.randomUUID();RI(id);PT(value);
    follow.current=true;FL(true);await api('sessions/'+target+'/messages',{text:value,request_id:id,parent_message_id:continueId,report_task_id:reportTask||undefined,mode,answer_only:!!reportTask&&mode==='explain'});changeToken.current='';RT('');localStorage.removeItem('stock-chat-report');selectedSession.current=target;SI(target);T('');CI(null);RI('');PT('');await refresh(target);await load();input.current?.focus();
  })}
  async function retryRun(r:any,mode='resume'){await act(async()=>{await api('runs/'+r.id+'/retry',{request_id:crypto.randomUUID(),mode});await refresh();await load();bottom()})}
  async function explainTask(taskId:string){await act(async()=>{await api('sessions/'+sid+'/messages',{text:'请解释这份研究结果，列出适用时间、条件和缺项。',request_id:crypto.randomUUID(),report_task_id:taskId,answer_only:true,mode:'explain'});changeToken.current='';await refresh();await load();bottom()})}
  async function memoryRequest(path:string,body:any){
    const id=selectedSession.current;const response=await api(path,body);
    if(selectedSession.current!==id)return;
    if(response.requires_conflict_choice){MC({path,body,response,sid:id});return}
    MC(null);if(path==='sessions/'+id+'/memories')MT('');await refresh(id);
  }
  function targetLabel(value:string|null){const asset=assets.find(a=>a.key===value);return value?(asset?asset.name+' · '+asset.code:value.split('|').pop()+'（历史证券）'):'通用偏好'}
  function targetOptions(value=''){const choices=assets.filter(a=>current?.kind!=='security'||a.key===current.security_key);return <><option value="">通用偏好 · 不限定证券</option>{choices.map(a=><option key={a.key} value={a.key}>{a.name} · {a.code}</option>)}{value&&!choices.some(a=>a.key===value)&&<option value={value} disabled={current?.kind==='security'&&value!==current.security_key}>{targetLabel(value)}</option>}</>}
  async function settings(body:unknown){await api('sessions/'+sid+'/settings',body);await refresh();await load()}
  function openResult(result:any){if(result.task_id){const [kind,id]=result.task_id.split(':');localStorage.setItem(kind==='plan'?'stock-plan-target':'stock-analysis-target',id)}navigate(result.url?.slice(1)||'analysis')}
  const running=current?.runs?.find((r:any)=>active(r.status));
  const visible=sessions.filter(s=>(!filter||s.kind===filter||(filter==='stock'&&s.security_key?.includes('|stock|'))||(filter==='fund'&&(/\|(fund|etf)\|/.test(s.security_key||'')))||(filter==='archived'&&s.status==='archived'))&&(!search||s.title.includes(search)));
  function renderMessage(m:any){
    const data=content(m.body);
    return <article className={'chat-message '+(m.role==='user'?'chat-user':'')} key={m.id}>
      <small>{m.role==='user'?'你':'持序'} · {new Date(m.created_at).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'})}{m.actual_model?' · '+m.actual_model:''}</small>
      {data?.conclusion?<><h3>{data.conclusion}</h3><p>{data.facts}</p><p><b>接下来</b><br/>{data.conditions}</p><p className="muted">{data.risks}</p>{data.task_update&&<div className="chat-task-result"><Evidence value={data.result}/><div className="actions"><button onClick={()=>openResult(data.result)}>打开完整结果页</button><button disabled={busy||!!running} onClick={()=>explainTask(data.task_update)}>解释结果</button></div><small>结果卡自动更新不调用模型；解释结果会调用对话模型。</small></div>}{data.verified_facts?.length>0&&<details className="chat-verified"><summary>核验数值与依据（{data.verified_facts.length}）</summary>{data.verified_facts.map((f:any)=><p key={f.id}>{f.display}<small>来源：{f.evidence_id}</small></p>)}</details>}{data.context_sources&&<details className="chat-references"><summary>依据与本轮上下文</summary><p>使用 {data.context_sources.message_ids?.length||0} 条消息、{data.context_sources.memory_ids?.length||0} 条已确认记忆、{data.context_sources.evidence_ids?.length||0} 份工具证据。{data.context_sources.omitted_memory_count>0&&`另有 ${data.context_sources.omitted_memory_count} 条候选记忆未装入本轮。`}{data.context_sources.memory_candidate_limit&&` 每轮最多读取 ${data.context_sources.memory_candidate_limit} 条适用的有效记忆作为候选。`}</p><details><summary>查看引用标识</summary><Facts value={data.context_sources}/></details></details>}</>:data?.action_status?<div className="chat-action-result"><b>{states[data.action_status]||data.action_status}</b> · {labels[data.tool]||data.tool}<details><summary>查看执行结果</summary><Evidence value={data.result}/></details></div>:<p>{m.body}</p>}
      <div className="chat-message-actions"><button onClick={()=>navigator.clipboard.writeText(data?.conclusion?[data.conclusion,data.facts,data.conditions,data.risks].join('\n\n'):m.body).catch(()=>E('复制失败，请手动选择文字'))}>复制</button>{m.role==='user'&&<button disabled={!!running||busy} onClick={()=>{T(m.body);CI(m.id);input.current?.focus()}}>编辑并继续</button>}</div>
    </article>
  }
  function renderRun(r:any){return <div className="chat-turn-meta" key={r.id}>
    {r.error&&<p className="notice" role="status">{r.error}</p>}
    {r.failure_details&&<p className="muted">失败阶段：{({planning:'工具规划',executing:'工具执行',answering:'回答生成'} as Record<string,string>)[r.failure_details.stage]||'处理'} · {r.failure_details.retryable?'可手动重试':'请先检查原因再重试'} · 不会自动重复调用</p>}
    {!active(r.status)&&['failed','interrupted','cancelled'].includes(r.status)&&<div className="actions"><button disabled={busy||!!running} onClick={()=>retryRun(r)}>继续未完成部分</button><button disabled={busy||!!running} onClick={()=>retryRun(r,'fresh')}>重新执行原问题</button><small>续跑优先复用有效结果；模型回答可能产生费用。</small></div>}
    {r.statistics&&<p className="muted">耗时 {r.statistics.elapsed_seconds} 秒 · 模型请求 {r.statistics.model_seconds??'未知'} 秒 · 工具 {r.statistics.tool_calls} 次 · 复用 {r.statistics.reuse_hits} 次 · 工具失败 {r.statistics.failed_tools} 项</p>}
    <p className="muted">{({auto:'按问题处理，优先已有资料',explain:'解释或计算已有资料，不启动研究或修改',refresh:'刷新行情与执行条件，不启动新研究',research:'允许新研究，优先复用有效结果'} as Record<string,string>)[content(r.request_context)?.mode||'auto']}</p>
    {r.budget?.format_fallback&&<p className="notice">本轮结构化格式未获服务支持，已按配置改用兼容方式；额外请求已计入额度，模型配置未更改。</p>}{r.budget&&<details><summary>本轮处理额度</summary><p>查询 {r.budget.tools} / {r.budget.tools_limit} · 研究任务 {r.budget.research} / {r.budget.research_limit} · 模型调用 {r.budget.model_calls} / {r.budget.model_calls_limit} · 最长 {r.budget.total_seconds_limit} 秒</p></details>}
    {active(r.status)&&<p className="chat-progress" role="status"><span className="chat-pulse"/>{states[r.status]}{r.tools.some((t:any)=>t.status==='running')?' · '+labels[r.tools.find((t:any)=>t.status==='running').tool_name]:''}</p>}
    <details className="chat-run"><summary>{active(r.status)?'查看处理过程':`${states[r.status]} · ${r.tools.length} 项查询与处理${r.reused_tools?.length?' · 复用 '+r.reused_tools.length+' 项':''}`}<span>查看依据</span></summary>
      <p className="muted">{r.usage} · {r.independent_tasks_note}</p>
      {r.budget?.model_requests?.length>0&&<details><summary>模型请求耗时与用量</summary>{r.budget.model_requests.map((m:any,i:number)=><p key={i}>{i+1}. {m.model} · {m.stage==='planning'?'规划':'回答'} · {m.elapsed_seconds} 秒 · {({compatible:'兼容',json_object:'JSON 对象',json_schema:'严格结构'} as Record<string,string>)[m.output_mode||'compatible']} · {m.tokens?.total_tokens===undefined?'用量未知':m.tokens.total_tokens+' tokens'} · {m.status==='completed'?'已响应':m.status==='unsupported_format'?'格式不支持':'未完成'}</p>)}<small>仅统计对话请求；研究任务单独计费。用量未知不表示免费。</small></details>}
      {[...r.tools,...(r.reused_tools||[])].map((t:any)=><details className="chat-tool" key={t.id}><summary>{labels[t.tool_name]||t.tool_name} · {r.reused_tools?.some((o:any)=>o.id===t.id)?'复用已有结果':states[t.status]}</summary><small>{new Date(t.created_at).toLocaleString('zh-CN')}</small><Evidence value={t.result_summary}/>{t.result_summary?.url&&<button onClick={()=>openResult(t.result_summary)}>打开完整结果页</button>}</details>)}
    </details>
    {r.confirmations.map((c:any)=><section className={'chat-confirm '+(c.status==='pending'?'':'chat-confirm-resolved')} key={c.token}>
      <div className="chat-confirm-title"><h3>{labels[c.tool_name]} · {states[c.status]}</h3><span>{c.status==='pending'?'需要你确认':'处理记录'}</span></div>
      {c.status==='pending'?<><p>影响对象：{c.new_value?.name||c.old_value?.name||(c.target_key.includes('|')?c.target_key.split('|').pop():'本会话')}</p><ChangeSummary card={c}/>{c.tool_name==='remember'&&<label>保存范围<select aria-label="保存记忆范围" value={cardScopes[c.token]||c.new_value?.scope||'session'} onChange={e=>CS({...cardScopes,[c.token]:e.target.value})}><option value="global">全局共享 · 所有会话</option><option value="session">仅当前会话</option></select></label>}{c.tool_name==='remember'&&<><label>适用对象<select aria-label="保存记忆对象" value={cardTargets[c.token]??c.new_value?.security_key??''} onChange={e=>CT({...cardTargets,[c.token]:e.target.value})}>{targetOptions(c.new_value?.security_key)}</select></label><label>偏好主题<input aria-label="保存记忆主题" maxLength={60} value={cardTopics[c.token]??c.new_value?.topic??''} onChange={e=>CP({...cardTopics,[c.token]:e.target.value})}/></label></>}<p className="muted">确认后相关旧方案需重新核对 · 有效至 {new Date(c.expires_at).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit'})}</p><div className="actions"><button className="primary" disabled={busy} onClick={()=>act(async()=>{await memoryRequest('sessions/'+sid+'/confirmations/'+c.token,{accept:true,...(c.tool_name==='remember'?{scope:cardScopes[c.token]||c.new_value?.scope||'session',security_key:cardTargets[c.token]===undefined?(c.new_value?.security_key||null):(cardTargets[c.token]||null),topic:cardTopics[c.token]??c.new_value?.topic??''}:{})})})}>确认变更</button><button disabled={busy} onClick={()=>act(async()=>{await api('sessions/'+sid+'/confirmations/'+c.token,{accept:false});await refresh()})}>取消变更</button></div></>:<details><summary>查看变更记录</summary><ChangeSummary card={c}/>{c.result_summary&&<Evidence value={c.result_summary}/>}</details>}
    </section>)}
  </div>}
  const turns:any[]=[];
  for(const m of current?.messages||[]){if(m.role==='user'||!turns.length)turns.push({id:m.id,messages:[],run:current?.runs?.find((r:any)=>r.user_message_id===m.id)});turns[turns.length-1].messages.push(m)}
  return <div className={'chat-layout '+(sidebar?'chat-sidebar-open':'chat-sidebar-closed')}>
    {sidebar&&<button className="chat-backdrop" aria-label="关闭会话列表" onClick={()=>SB(false)}/>}
    <section className="chat-sidebar card" aria-label="会话列表">
      <div className="chat-sidebar-heading"><b>你的会话</b><button aria-label="收起会话列表" onClick={()=>SB(false)}>×</button></div>
      <div className="chat-new"><button onClick={()=>create('portfolio')} disabled={busy}>组合会话</button><button onClick={()=>create('temporary')} disabled={busy}>＋ 临时问答</button></div>
      <details className="chat-new-security"><summary>与一只证券对话</summary><label>证券<select aria-label="选择会话证券" value={security} onChange={e=>SK(e.target.value)}><option value="">选择持仓或已核验候选</option>{assets.map(a=><option key={a.key} value={a.key}>{a.name} · {a.code}{a.candidate?'（候选）':''}</option>)}</select></label><button disabled={!security||busy} onClick={()=>create('security')}>进入证券会话</button></details>
      <input aria-label="搜索会话" placeholder="搜索会话" value={search} onChange={e=>Q(e.target.value)}/>
      <select aria-label="会话类型" value={filter} onChange={e=>F(e.target.value)}><option value="">全部会话</option><option value="portfolio">组合</option><option value="stock">股票</option><option value="fund">基金</option><option value="temporary">临时问答</option><option value="archived">已归档</option></select>
      <div className="chat-sessions">{visible.map(s=><button key={s.id} className={s.id===sid?'chat-selected':''} onClick={()=>{RT('');localStorage.removeItem('stock-chat-report');if(s.id!==sid){C(null);T('')}selectedSession.current=s.id;SI(s.id);SB(false);E('')}}><b>{s.title}</b><small>{s.status==='archived'?'已归档 · ':''}{new Date(s.updated_at).toLocaleDateString('zh-CN')}</small></button>)}{!visible.length&&<p className="muted">还没有会话，从一个问题开始。</p>}</div>
    </section>
    <section className="chat-main card" aria-label="对话内容">
      <div className="chat-heading"><div className="chat-title"><button className="chat-sidebar-toggle" aria-label="打开会话列表" aria-expanded={sidebar} onClick={()=>SB(!sidebar)}>☰</button><div><h2>{current?.title||'持序 · 对话助手'}</h2><small>{current?.kind==='security'?'证券研究':current?.kind==='temporary'?'临时问答':'组合研究'} · {running?states[running.status]:'一起理清下一步'}</small></div></div><button aria-label="会话设置与记忆" onClick={()=>MG(!manage)} aria-expanded={manage}>设置与记忆</button></div>
      {manage&&current&&<section className="chat-management" aria-label="会话设置">
        <label>对话模型<select value={current.model_profile_id||''} onChange={e=>act(()=>settings({model_profile_id:e.target.value||null}))}><option value="">当前全局方案</option>{profiles.map(p=><option value={p.id} key={p.id}>{p.label} · {p.model}</option>)}</select></label>
        <label>研究模型<select value={current.research_model_profile_id||''} onChange={e=>act(()=>settings({research_model_profile_id:e.target.value||null}))}><option value="">跟随对话模型</option>{profiles.map(p=><option value={p.id} key={p.id}>{p.label} · {p.model}</option>)}</select></label>
        <p className="muted">切换仅影响后续请求。历史回答保留实际模型；记忆需明确确认。</p>
        <details className="chat-memories"><summary>记忆管理（{memoryList.filter((m:any)=>m.status==='confirmed').length} 条有效）</summary>
          <p className="muted">共享范围和适用对象分别设置：全局记忆可跨会话使用；指定证券的偏好只适用于该证券，临时问答不读取证券偏好。旧记忆保持原范围和通用对象，请手动核对。冲突提示是规则筛选，不能识别所有语义矛盾。</p>
          <label>新增记忆<textarea aria-label="新增记忆" maxLength={1000} value={memoryText} onChange={e=>MT(e.target.value)} placeholder="例如：偏向长期持有，减少频繁操作"/></label>
          <label>适用范围<select aria-label="新增记忆范围" value={memoryScope} onChange={e=>MS(e.target.value)}><option value="global">全局共享 · 所有会话</option><option value="session">仅当前会话</option></select></label>
          <label>适用对象<select aria-label="新增记忆对象" value={memoryTarget} onChange={e=>MY(e.target.value)}>{targetOptions(memoryTarget)}</select></label>
          <label>偏好主题<input aria-label="新增记忆主题" maxLength={60} value={memoryTopic} onChange={e=>MTP(e.target.value)} placeholder="可选，例如交易频率；同主题会提示核对"/></label>
          <button disabled={busy||!memoryText.trim()} onClick={()=>act(async()=>{await memoryRequest('sessions/'+sid+'/memories',{text:memoryText,scope:memoryScope,security_key:memoryTarget||null,topic:memoryTopic})})}>确认添加记忆</button>
          {(['global','session'] as const).map(scope=><section key={scope}><h3>{scope==='global'?'全局记忆':'当前会话记忆'}</h3>{memoryList.filter((m:any)=>m.scope===scope).map((m:any)=><div className="chat-tool" key={m.id}><p>{m.body}</p><p className="muted">适用对象：{targetLabel(m.security_key)}{m.topic?' · 主题：'+m.topic:''}</p><small>{m.status==='confirmed'?'有效':'已停用或失效'}</small><label>适用范围<select aria-label={'记忆范围：'+m.body} value={m.scope} disabled={busy} onChange={e=>{const scope=e.target.value;act(()=>memoryRequest('sessions/'+sid+'/memories/'+m.id,{scope}))}}><option value="global">全局共享 · 所有会话</option><option value="session">仅当前会话</option></select></label><label>适用对象<select aria-label={'记忆对象：'+m.body} value={m.security_key||''} disabled={busy} onChange={e=>{const security_key=e.target.value||null;act(()=>memoryRequest('sessions/'+sid+'/memories/'+m.id,{security_key}))}}>{targetOptions(m.security_key)}</select></label><div className="actions"><button disabled={busy} onClick={()=>{const text=window.prompt('修改已确认记忆',m.body);if(text)act(()=>memoryRequest('sessions/'+sid+'/memories/'+m.id,{text}))}}>修改</button><button disabled={busy} onClick={()=>{const topic=window.prompt('修改偏好主题',m.topic||'');if(topic!==null)act(()=>memoryRequest('sessions/'+sid+'/memories/'+m.id,{topic}))}}>修改主题</button><button disabled={busy||m.status!=='confirmed'} onClick={()=>act(async()=>{await api('sessions/'+sid+'/memories/'+m.id,{invalidate:true});await refresh()})}>停用</button><button disabled={busy} onClick={()=>act(async()=>{await api('sessions/'+sid+'/memories/'+m.id,{delete:true});await refresh()})}>删除</button></div></div>)}</section>)}
        </details>
        <div className="actions"><button onClick={()=>{const title=window.prompt('会话名称',current.title);if(title)act(()=>settings({title}))}}>重命名</button><button disabled={!!running} onClick={()=>act(()=>settings({status:current.status==='active'?'archived':'active'}))}>{current.status==='active'?'归档':'恢复会话'}</button><button disabled={!!running} onClick={()=>{if(window.confirm('删除会话和仅限本会话的记忆？全局记忆、独立策略、提醒、账本及已有备份保留。'))act(async()=>{await api('sessions/'+sid+'/delete',{delete_memories:true});SI('');localStorage.removeItem('stock-chat-id');await load()})}}>删除会话</button><button onClick={()=>MG(false)}>完成</button></div>
      </section>}
      {memoryConflict&&memoryConflict.sid===sid&&<section className="chat-memory-conflict" aria-label="记忆冲突处理"><h3>保存前核对记忆</h3><p>{memoryConflict.response.message}</p><p><b>新内容</b>：{memoryConflict.body.text||memoryConflict.body.topic||'所选范围或适用对象变更'}</p>{memoryConflict.response.conflicts.map((m:any)=><p key={m.id}><b>旧内容</b>：{m.body}<small>{m.conflict_reason} · {m.scope==='global'?'全局':'当前会话'} · {targetLabel(m.security_key)}</small></p>)}<div className="actions"><button disabled={busy} onClick={()=>act(()=>memoryRequest(memoryConflict.path,{...memoryConflict.body,conflict_action:'keep_both',conflict_signature:memoryConflict.response.conflict_signature}))}>同时保留</button><button disabled={busy} onClick={()=>act(()=>memoryRequest(memoryConflict.path,{...memoryConflict.body,conflict_action:'replace',conflict_signature:memoryConflict.response.conflict_signature}))}>替换列出的旧项</button><button disabled={busy} onClick={()=>MC(null)}>取消本次保存</button></div><small>替换会停用旧记忆并保留记录；不会删除历史分析或交易。再次变化时需要重新核对。</small></section>}
      {reportTask&&<div className="notice">已带入所选研究报告，发送问题时会读取该报告。<button onClick={()=>{RT('');localStorage.removeItem('stock-chat-report')}}>取消引用</button></div>}
      {current?.linked_tasks?.some((t:any)=>t.status==='pending')&&<p className="chat-progress" role="status">独立研究仍在进行，完成后结果会自动回到聊天；停止回答不取消研究。</p>}
      {error&&<div className="notice" role="alert">{error}</div>}{pollError&&<p role="status">{pollError}</p>}
      <div className="chat-transcript" ref={transcript} onScroll={()=>{const el=transcript.current;if(el){follow.current=el.scrollHeight-el.scrollTop-el.clientHeight<100;FL(follow.current)}}}>
        {current?.has_more&&<button className="chat-load-older" disabled={busy} onClick={older}>加载更早对话与依据</button>}
        {!turns.length?<div className="chat-empty"><span className="chat-emblem">持</span><h2>今天，想先理清什么？</h2><p>查持仓、追问研究依据，或一起比较下一步。</p><div className="chat-prompts">{['今天组合有哪些需要复查的条件？','已有研究缺少哪些关键资料？','帮我看看本周基金安排'].map(t=><button key={t} onClick={()=>{T(t);input.current?.focus()}}>{t}<span>↗</span></button>)}</div><small>状态变更先确认，投资判断由你决定。</small></div>:<div className="chat-messages" aria-live="polite">{turns.map(turn=><section className="chat-turn" key={turn.id}>{turn.messages.map(renderMessage)}{turn.run&&renderRun(turn.run)}</section>)}</div>}
      </div>
      {!following&&<button className="chat-to-bottom" onClick={bottom}>↓ 回到最新消息</button>}
      <form className="chat-composer" ref={composer} onSubmit={e=>{e.preventDefault();send()}}>
        {continueId&&<p className="chat-branch">正在编辑先前的问题 · 后续旧消息不进入本轮上下文<button type="button" onClick={()=>CI(null)}>取消</button></p>}
        <label className="chat-mode">处理方式<select aria-label="处理方式" value={mode} disabled={!!running||busy} onChange={e=>MO(e.target.value)}><option value="auto">按问题处理 · 优先已有资料</option><option value="explain">解释已有资料</option><option value="refresh">刷新行情与执行条件</option><option value="research">发起新研究或方案</option></select></label>
        <p className="muted chat-mode-note">{mode==='explain'?'查询、解释或计算已有资料，不启动新研究或修改。':mode==='refresh'?'刷新公开行情或核对已有方案，不启动新研究。':mode==='research'?'允许使用所选研究模型，可能产生额外费用；有效研究优先复用。':'查询后优先解释已有结果；明确要求研究时才启动研究模型。'}对话回答使用对话模型。</p>
        <div className="chat-input-box"><textarea ref={input} aria-label="继续提问" id="chat-input" rows={2} maxLength={4000} value={text} onChange={e=>{T(e.target.value);e.target.style.height='auto';e.target.style.height=Math.min(e.target.scrollHeight,150)+'px'}} onKeyDown={e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.nativeEvent.isComposing&&window.matchMedia('(min-width: 651px)').matches){e.preventDefault();if(!busy&&!running&&text.trim()&&current?.status!=='archived')e.currentTarget.form?.requestSubmit()}}} placeholder={current?.status==='archived'?'会话已归档，请在设置中恢复':'向持序提问…'} disabled={current?.status==='archived'}/>
          {running?<button className="chat-send" type="button" aria-label="停止回答" onClick={()=>act(async()=>{await api('runs/'+running.id+'/cancel',{});await refresh()})}>■</button>:<button className="chat-send primary" aria-label="发送" disabled={busy||!text.trim()||current?.status==='archived'} type="submit">↑</button>}</div>
        <div className="chat-composer-note"><span>{running?'停止回答不会取消已启动的独立研究。':'查询按需进行 · 变更需你确认'}</span><span className="chat-key-hint">Enter 发送 · Shift + Enter 换行</span></div>
      </form>
    </section>
  </div>
}
