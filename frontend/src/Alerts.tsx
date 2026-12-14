import React,{useEffect,useRef,useState} from 'react';

async function api(path:string,body?:any){
  const response=await fetch('/api/'+path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Stock-Client':'local-ui'},body:JSON.stringify(body)});
  const data=await response.json();
  if(!response.ok)throw Error(data.detail||'请求失败');
  return data;
}

type Security={market:string;kind:string;code:string;name:string;key:string};
type Rule={id:string;market:string;kind:string;code:string;name:string;direction:'above'|'below';threshold:string;enabled:boolean;triggered?:boolean};

export default function Alerts({visible}:{visible:boolean}){
  const [assets,setAssets]=useState<Security[]>([]);
  const [rules,setRules]=useState<Rule[]>([]);
  const [events,setEvents]=useState<any[]>([]);
  const [status,setStatus]=useState<any>({});
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState('');
  const [dirty,setDirty]=useState(false),[conflict,setConflict]=useState(false);
  const dirtyRef=useRef(false),savingRef=useRef(false),rulesVersion=useRef<string|null>(null),refreshVersion=useRef(0);
  const [desktop,setDesktop]=useState<any>(null);
  const [notificationBusy,setNotificationBusy]=useState(false);
  const notificationVersion=useRef(0);
  const [permission,setPermission]=useState(typeof Notification==='undefined'?'unsupported':Notification.permission);
  const seen=useRef<Set<string>|null>(null);

  function acceptRules(data:any){
    setRules(data.rules);rulesVersion.current=data.rules_version;
    dirtyRef.current=false;setDirty(false);setConflict(false);
  }
  function editRules(edit:(current:Rule[])=>Rule[]){
    dirtyRef.current=true;setDirty(true);setRules(edit);
  }
  async function refresh(reset=false){
    const request=++refreshVersion.current;
    const version=notificationVersion.current;
    const [data,desktop]=await Promise.all([api('alerts'),api('desktop/status')]);
    if(request!==refreshVersion.current)return;
    setAssets(data.securities.filter((asset:Security)=>['SH','SZ'].includes(asset.market)&&['stock','etf'].includes(asset.kind)));
    if(reset||(!dirtyRef.current&&!savingRef.current))acceptRules(data);
    else if(rulesVersion.current!==data.rules_version)setConflict(true);
    setEvents(data.events);setStatus(data.status);
    if(version===notificationVersion.current)setDesktop(desktop);
    const ids=new Set<string>(data.events.map((event:any)=>event.id));
    if(version===notificationVersion.current&&desktop.notifications_enabled&&!desktop.connected&&seen.current&&permission==='granted')data.events.filter((event:any)=>!event.acknowledged&&!seen.current!.has(event.id)).forEach((event:any)=>{
        const direction=event.direction==='above'?'达到':'跌至';
        new Notification(`${event.name||event.code} 价格提醒`,{body:`${direction} ¥${event.price}，阈值 ¥${event.threshold}`});
    });
    seen.current=ids;
  }

  useEffect(()=>{
    const load=()=>{if(!savingRef.current)refresh().catch(error=>setMessage(error.message))};
    load();const timer=setInterval(load,20000);return()=>clearInterval(timer);
  },[permission]);

  function addRule(){
    const asset=assets[0];if(!asset)return;
    editRules(current=>[...current,{id:crypto.randomUUID(),market:asset.market,kind:asset.kind,code:asset.code,name:asset.name,direction:'above',threshold:'',enabled:true}]);
  }
  function update(index:number,key:string,value:any){editRules(current=>current.map((rule,i)=>i===index?{...rule,[key]:value}:rule));}
  async function save(){
    savingRef.current=true;setBusy(true);setMessage('');
    try{const result=await api('alerts/rules',{rules,expected_version:rulesVersion.current});
      ++refreshVersion.current;acceptRules(result);setMessage('提醒规则已保存');await refresh();}
    catch(error:any){setMessage(error.message);}finally{savingRef.current=false;setBusy(false);}
  }
  async function reloadRules(){
    savingRef.current=true;setBusy(true);
    try{await refresh(true);setMessage('已重新读取保存的规则。')}catch(error:any){setMessage(error.message)}
    finally{savingRef.current=false;setBusy(false)}
  }
  async function allowNotifications(){
    if(typeof Notification==='undefined'){setPermission('unsupported');return;}
    const result=await Notification.requestPermission();setPermission(result);
    setMessage(result==='granted'?'桌面通知已开启':result==='denied'?'浏览器已禁止通知，请在浏览器设置中允许':'未开启桌面通知');
  }
  async function toggleNotifications(){
    const enabled=!desktop.notifications_enabled;
    notificationVersion.current++;setNotificationBusy(true);setMessage('');
    try{
      const result=await api('desktop/notifications',{enabled});
      notificationVersion.current++;
      setDesktop((current:any)=>({...current,...result}));
      setMessage(enabled?'桌面通知已开启':'桌面通知已关闭，提醒记录仍会保留；托盘最迟 15 秒内同步。');
    }catch(error:any){setMessage(error.message);}finally{setNotificationBusy(false);}
  }
  async function acknowledge(id:string){
    try{await api(`alerts/${id}/ack`,{});await refresh();}catch(error:any){setMessage(error.message);}
  }
  const statusText=status.running?(status.market_open?'盘中监控中':status.calendar?.known===false?'交易日历待更新，监控暂停':status.calendar?.trading_day===false?status.calendar.reason:'当前非交易时段，等待开市'):'后台监控未运行';

  return <section className="alerts-page" style={{display:visible?'block':'none'}}>
    <section className="card">
      <div className="alert-heading"><div><small>沪深股票与 ETF</small><h2>价格提醒</h2></div><span className={'monitor-status '+(status.market_open&&status.running?'live':'')}>{statusText}</span></div>
      <p className="muted">后台每 30 秒检查一次持仓报价。报价时间超过 3 分钟、缺少行情时间戳或来源不可用时，不会触发提醒。基金净值不适用于盘中提醒。</p>
      <div className="alert-controls"><button onClick={toggleNotifications} disabled={!desktop||notificationBusy}>{notificationBusy?'保存中…':desktop?.notifications_enabled?'关闭桌面通知':'开启桌面通知'}</button><span className="muted">{desktop?desktop.notifications_enabled?'桌面通知已开启':'桌面通知已关闭':'正在读取通知设置'} · 控制网页与托盘的自动通知，修改后自动保存</span></div>
      {desktop?.notifications_enabled&&<div className="alert-controls"><span className="muted">{desktop.connected?'托盘已连接，关闭网页后仍可通知':permission==='granted'?'浏览器通知已获授权，需保持网页打开':'托盘未连接，网页通知需要浏览器授权'}</span>{!desktop.connected&&permission!=='granted'&&<button onClick={allowNotifications} disabled={permission==='unsupported'}>允许浏览器通知</button>}</div>}
      {message&&<div className="notice" role="status">{message}</div>}
      {dirty&&<p role="status">有未保存的修改，自动刷新会保留输入。</p>}
      {conflict&&<p role="alert">其他页面已修改提醒规则，请重新读取后核对。当前输入已保留。</p>}
      {(dirty||conflict)&&<button disabled={busy} onClick={reloadRules}>重新读取已保存规则（放弃未保存修改）</button>}
      {assets.length===0?<p className="muted">当前没有可设置提醒的沪深股票或 ETF 持仓。</p>:<>
        <div className="alert-rules">{rules.map((rule,index)=><div className="alert-rule" key={rule.id}>
          <label>证券<select disabled={busy} value={[rule.market,rule.kind,rule.code].join('|')} onChange={event=>{const asset=assets.find(item=>item.key===event.target.value);if(asset){update(index,'market',asset.market);update(index,'kind',asset.kind);update(index,'code',asset.code);update(index,'name',asset.name);}}}>{assets.map(asset=><option key={asset.key} value={asset.key}>{asset.name||'未命名'} · {asset.code}</option>)}</select></label>
          <label>触发条件<select disabled={busy} value={rule.direction} onChange={event=>update(index,'direction',event.target.value)}><option value="above">价格达到或高于</option><option value="below">价格达到或低于</option></select></label>
          <label>价格（元）<input disabled={busy} inputMode="decimal" value={rule.threshold} onChange={event=>update(index,'threshold',event.target.value)} placeholder="例如 12.50"/></label>
          <label className="rule-toggle"><input disabled={busy} type="checkbox" checked={rule.enabled} onChange={event=>update(index,'enabled',event.target.checked)}/>启用</label>
          {rule.triggered&&<small className="triggered-label">条件已触发</small>}
          <button disabled={busy} onClick={async()=>{try{await api(`alerts/${rule.id}/snooze`,{minutes:30});setMessage('此提醒延后30分钟，届时仍需满足价格及方案条件。')}catch(e:any){setMessage(e.message)}}}>延后30分钟</button>
          <button className="remove-rule" aria-label="删除提醒" title="删除提醒" disabled={busy} onClick={()=>editRules(current=>current.filter((_,i)=>i!==index))}>×</button>
        </div>)}</div>
        <div className="actions"><button disabled={busy} onClick={addRule}>＋ 添加提醒</button><button className="primary" disabled={busy} onClick={save}>{busy?'保存中…':'保存提醒规则'}</button></div>
      </>}
      <p className="muted monitor-detail">{status.last_cycle_at?`上次检查：${new Date(status.last_cycle_at).toLocaleString('zh-CN')} · 本轮不可用报价 ${status.last_error_count||0} 个`:'后台启动后开始检查'}。价格达到阈值只提醒一次，价格返回阈值外后重新布防。</p>
    </section>
    <section className="card"><h2>提醒记录</h2>{events.length===0?<p className="muted">还没有触发记录。</p>:<div className="alert-events">{events.map(event=><article className={event.acknowledged?'acknowledged':''} key={event.id}>
      <div><strong>{event.name||event.code}</strong><span>{event.direction==='above'?'达到或高于':'达到或低于'} ¥{event.threshold}，实际 ¥{event.price}</span><small>行情时间 {event.source_time} · 触发 {new Date(event.triggered_at).toLocaleString('zh-CN')}</small></div>
      {event.acknowledged?<small>已处理</small>:<button onClick={()=>acknowledge(event.id)}>标记已处理</button>}
    </article>)}</div>}</section>
  </section>;
}
