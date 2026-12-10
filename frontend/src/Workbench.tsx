import React,{useEffect,useState} from 'react';
export async function workApi(path:string,body?:any){
 const r=await fetch('/api/'+path,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Stock-Client':'local-ui'},body:JSON.stringify(body)});
 const d=await r.json();if(!r.ok)throw Error(d.detail||'操作失败');return d;
}
const names:any={pending:'证据不足',long_term:'长期持有',swing:'波段持有',short_term:'短期持有',exit:'考虑退出',defensive:'稳健配置',broad_market:'宽基配置',overseas:'海外分散',sector:'行业补充'};
export function Assessment({item,onChange}:{item:any;onChange:()=>void}){
 const [message,M]=useState(''),[busy,B]=useState(false);const a=item.assessment;
 async function act(action:string){B(true);try{await workApi('assessments/'+action,{key:item.key,record_id:item.record_id});M(action==='adopt'?'已采纳策略，没有产生交易':action==='watch'?'已加入观察待办':'价格提醒已启用');onChange()}catch(e:any){M(e.message)}finally{B(false)}}
 return <div className="notice"><strong>AI建议：{names[a.strategy]}</strong><p>{a.reason}</p><small>评估 {item.assessed_at} · 证据 {item.captured_at}{item.reused?' · 复用有效评估':''}</small>
 <details><summary>依据、风险及观察条件</summary>{[['support','支持证据'],['risks','反对证据及风险'],['watch','观察条件'],['invalidations','失效条件'],['missing','缺项']].map(([key,label])=><div key={key}><strong>{label}</strong><ul>{a[key].map((t:string,i:number)=><li key={i}>{t}</li>)}</ul></div>)}</details>
 <div className="actions"><button disabled={busy||a.strategy==='pending'} onClick={()=>act('adopt')}>采纳此策略建议</button><button disabled={busy} onClick={()=>act('watch')}>加入观察待办</button></div>
 {a.price_alert&&<div><p>提醒草案：{a.price_alert.direction==='above'?'价格达到或高于':'价格达到或低于'} {a.price_alert.threshold} 元。{a.price_alert.evidence}</p><button disabled={busy} onClick={()=>act('alert')}>确认并启用这条价格提醒</button></div>}{message&&<p role="status">{message}</p>}</div>
}
export function WatchList(){
 const [rows,R]=useState<any[]>([]),[message,M]=useState('');
 async function load(){try{R(await workApi('watch-items'))}catch(e:any){M(e.message)}}
 useEffect(()=>{load()},[]);
 return <section className="card"><h2>观察待办</h2><p>来自已确认加入的 AI 观察条件；勾选表示已处理，不代表条件自动满足。每日复盘会读取这些事项。</p><button onClick={load}>刷新待办</button>{rows.map(r=><div key={r.id}><label style={{display:"flex",alignItems:"center",gap:10}}><input style={{width:"auto",margin:0}} type="checkbox" checked={r.done} onChange={async e=>{const checked=e.target.checked;R(current=>current.map(x=>x.id===r.id?{...x,done:checked}:x));try{R(await workApi('watch-items/update',{id:r.id,done:checked}))}catch(e:any){M(e.message)}}}/>{r.name} · {r.text}</label></div>)}{!rows.length&&<p>暂无待办。可从持仓策略的 AI 建议中加入。</p>}{message&&<p role="status">{message}</p>}</section>
}
export function ModelProfiles({onChange}:{onChange:()=>void}){
 const [rows,R]=useState<any[]>([]),[label,L]=useState(''),[message,M]=useState(''),[busy,B]=useState(false);
 async function load(){R(await workApi('model-profiles'))}
 useEffect(()=>{load().catch(e=>M(e.message))},[]);
 async function act(action:string,id?:string){B(true);try{await workApi('model-profiles/'+action,{id,label});await load();if(action==='activate')onChange();M(action==='activate'?'已切换；正在运行的分析仍使用启动时的配置':'操作已保存')}catch(e:any){M(e.message)}finally{B(false)}}
 return <section className="card narrow"><h2>已保存的模型配置</h2><p>先保存下面的当前模型，再以名称存为一套配置。密钥沿用本机用户加密，不回显。</p><input aria-label="配置名称" maxLength={60} value={label} onChange={e=>L(e.target.value)} placeholder="例如：日常分析"/><button disabled={busy||!label.trim()} onClick={()=>act('save')}>保存当前配置为新方案</button>{rows.map(r=><div key={r.id}><p>{r.label} · {r.model} · {r.base_url}</p><small>对话输出：{({compatible:'兼容方式',json_object:'JSON 对象',json_schema:'严格 JSON Schema'} as Record<string,string>)[r.chat_output_mode||'compatible']} · 不支持时降级：{r.chat_format_fallback?'开启':'关闭'}</small><button disabled={busy} onClick={()=>act('activate',r.id)}>切换到此配置</button><button disabled={busy} onClick={()=>{if(window.confirm('删除这套已保存方案？当前启用配置不会改变。'))act('delete',r.id)}}>删除方案</button></div>)}{message&&<p role="status">{message}</p>}</section>
}

export function DesktopStatus(){
 const [state,S]=useState<any>(null);
 useEffect(()=>{const update=()=>workApi('desktop/status').then(S).catch(()=>S(null));update();const timer=setInterval(update,30000);return()=>clearInterval(timer)},[]);
 return <section className="card narrow"><h2>后台运行与桌面通知</h2><p>{state?.connected?'托盘已连接，关闭网页后仍可接收价格提醒。':'托盘未连接。请双击项目中的 Start.cmd 启动后台托盘；仅打开网页不能保证关闭网页后的通知。'}</p><p>托盘菜单可测试通知、打开页面和重新连接。关机、休眠及后台中断期间不能保证监控；Windows 勿扰设置可能隐藏通知。退出托盘不会停止后台服务。</p></section>
}

export function ServiceStatus(){
 const [state,S]=useState<any>(null),[offline,O]=useState(false);
 useEffect(()=>{let alive=true;const update=async()=>{try{const r=await fetch('/api/desktop/status',{signal:AbortSignal.timeout(5000)});if(!r.ok)throw Error();const d=await r.json();if(alive){S(d);O(false)}}catch{if(alive)O(true)}};update();const timer=setInterval(update,15000);return()=>{alive=false;clearInterval(timer)}},[]);
 if(!offline&&(!state||state.connected))return null;
 return <div className="notice" role="alert">{offline?'后台连接已中断，页面数据可能未更新。请双击 Start.cmd 恢复服务；中断期间不会持续监控或自动复盘。':'后台在线，但桌面托盘未连接。请双击 Start.cmd 恢复关闭网页后的通知。'}</div>;
}

export function Operations(){
 const [state,S]=useState<any>(null),[error,E]=useState(''),[busy,B]=useState(false);
 useEffect(()=>{const update=()=>workApi('operations').then(S).catch(e=>E(e.message));update();const timer=setInterval(update,30000);return()=>clearInterval(timer)},[]);
 return <section className="card narrow"><h2>启动与自动备份</h2><label><input type="checkbox" style={{width:'auto'}} checked={!!state?.startup_enabled} disabled={!state||busy} onChange={async e=>{B(true);try{S(await workApi('operations/startup',{enabled:e.target.checked}));E('')}catch(e:any){E(e.message)}finally{B(false)}}}/>登录 Windows 后启动后台与托盘</label><p>开启后不自动弹出网页，可随时关闭。关机及休眠期间无法监控。</p><p>后台每天首次检查时自动备份，保留最近 14 份。最新备份：{state?.last_backup||'等待后台检查'}。备份位于 runtime/backups，包含仅原 Windows 用户可解密的模型配置。</p>{(error||state?.error)&&<p role="alert">{error||state.error}</p>}</section>;
}
