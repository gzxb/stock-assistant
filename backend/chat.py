"""Persistent chat API and controlled bridges to existing application services."""
import asyncio
import json
import secrets
import sqlite3
from datetime import timedelta, datetime
from fastapi import Request
from investment import digest, key, dec
from chat_tools import ServiceAdapter, validate_call
from chat_context import compact, tool_summary
from chat_memory import save as save_memory_record
from chat_memory import conflict_check, target as memory_target, topic as memory_topic
from chat_index import discussions
from chat_allocation import fund_recommendation
from business_state import current_calculation, calculation_summary, result_status
from model_errors import AnalysisRequestError, ChatModelFailure
from chat_orchestrator import run as orchestrate

ACTIVE=('queued','planning','executing','answering')
CONFIRMATION_VERSION=2


def install(app,db,assets,read_model,request_model,transaction_connection,frozen_model,shared_tasks,calendar,clock):
    service=ServiceAdapter(app)
    tasks={}
    monitors={}
    slots=None
    def now():return clock().isoformat()
    def uid():return secrets.token_urlsafe(18)
    def rows(c,sql,args=()):
        cur=c.execute(sql,args)
        return [dict(zip([x[0] for x in cur.description],r)) for r in cur.fetchall()]
    def session(identity):
        with db() as c:found=rows(c,'SELECT * FROM chat_sessions WHERE id=?',(identity,))
        if not found:raise ValueError('会话不存在')
        s=found[0]
        with db() as c:r=c.execute('SELECT body FROM settings WHERE id=?',('chat-research:'+identity,)).fetchone()
        s['research_model_profile_id']=json.loads(r[0]) if r else None
        return s
    def memories(c,sid):
        return rows(c,"SELECT m.*,t.security_key,t.topic FROM chat_memories m LEFT JOIN chat_memory_targets t ON t.memory_id=m.id WHERE m.scope='global' OR m.session_id=? ORDER BY m.created_at,m.rowid",(sid,))
    def save_memory(c,value):
        save_memory_record(c,value)
    def memory_scope(value):
        if value not in ('global','session'):raise ValueError('记忆范围无效')
        return value
    def run_record(identity):
        with db() as c:found=rows(c,'SELECT * FROM chat_runs WHERE id=?',(identity,))
        if not found:raise ValueError('请求不存在')
        r=found[0]
        if r.get('error') and r['error'].startswith('{'):
            failure=json.loads(r['error']);r['error']=failure['message'];r['failure_type']=failure['type']
            r['planning_diagnostics']=failure.get('planning_diagnostics',[])
            r['failure_details']=failure.get('failure_details')
            r['budget']=failure.get('budget')
            r['facts_version']=failure.get('facts_version')
            r['carried_tool_ids']=failure.get('carried_tool_ids',[])
        with db() as c:
            r['tools']=rows(c,'SELECT * FROM chat_tool_calls WHERE run_id=? ORDER BY ordinal',(identity,))
            r['reused_tools']=[]
            for tool_id in r.get('carried_tool_ids',[])[:24]:
                r['reused_tools']+=rows(c,'SELECT * FROM chat_tool_calls WHERE id=? AND session_id=?',(tool_id,r['session_id']))
            r['confirmations']=rows(c,'SELECT * FROM chat_confirmations WHERE run_id=? ORDER BY created_at',(identity,))
        for item in r['tools']+r['reused_tools']:
            for field in ('arguments_summary','result_summary','evidence_ids'):
                item[field]=json.loads(item[field]) if item[field] else None
        tokens=[t['result_summary'].get('confirmation_token') for t in r['tools']+r['reused_tools'] if isinstance(t.get('result_summary'),dict)]
        with db() as c:
            for token in tokens:
                if token and token not in {a['token'] for a in r['confirmations']}:
                    r['confirmations']+=rows(c,'SELECT * FROM chat_confirmations WHERE token=? AND session_id=?',(token,r['session_id']))
        for item in r['confirmations']:
            for field in ('old_value','new_value','result_summary'):
                value=json.loads(item[field]) if item[field] else None
                if field=='new_value' and item['tool_version']==CONFIRMATION_VERSION:value=value['change']
                item[field]=scoped_value(session(r['session_id']),item['tool_name'],value)
        r['usage']='用量未知'
        metrics=(r.get('budget') or {}).get('model_requests',[])
        measured=[m['tokens']['total_tokens'] for m in metrics if type((m.get('tokens') or {}).get('total_tokens')) is int]
        if measured:r['usage']='模型已报告 '+str(sum(measured))+' tokens'+('（部分请求，其余用量未知）' if len(measured)<len(metrics) else '（对话请求，不含独立研究）')
        r['elapsed_seconds']=round(max(0,(datetime.fromisoformat(r['finished_at'] or now())-datetime.fromisoformat(r['created_at'])).total_seconds()),2)
        r['independent_tasks_note']='停止回答不会取消已经启动的分析或操作方案，请到对应页面管理。'
        r['statistics']=dict(tool_calls=len(r['tools']),reuse_hits=len(r['reused_tools'])+sum(bool((t.get('result_summary') or {}).get('reused_in_run')) for t in r['tools']),
            failed_tools=sum(t['status']=='failed' for t in r['tools']),elapsed_seconds=r['elapsed_seconds'],
            model_seconds=round(sum(m.get('elapsed_seconds',0) for m in metrics),3),
            failure_type=r.get('failure_type') or (r.get('failure_details') or {}).get('kind'))
        return r
    def update_run(identity,status,error=None,failure_type=None,planning_diagnostics=None,failure_details=None,budget=None,facts_version=None,carried_tool_ids=None):
        with db() as c:previous=c.execute('SELECT error FROM chat_runs WHERE id=?',(identity,)).fetchone()
        old=json.loads(previous[0]) if previous and previous[0] and previous[0].startswith('{') else {}
        metadata=dict(planning_diagnostics=planning_diagnostics if planning_diagnostics is not None else old.get('planning_diagnostics',[]),
                      failure_details=failure_details if failure_details is not None else old.get('failure_details'),
                      budget=budget if budget is not None else old.get('budget'),
                      facts_version=facts_version if facts_version is not None else old.get('facts_version'),
                      carried_tool_ids=carried_tool_ids if carried_tool_ids is not None else old.get('carried_tool_ids',[]))
        if failure_type or any(metadata.values()):
            error=json.dumps(dict(message=error,type=failure_type,**metadata),ensure_ascii=False)
        with db() as c:
            c.execute('UPDATE chat_runs SET status=?,error=?,finished_at=? WHERE id=?',
                (status,error,now() if status not in ACTIVE else None,identity))
    def message(sid,body,status='completed',actual_model=None):
        with db() as c:
            c.execute('INSERT INTO chat_messages VALUES (?,?,?,?,?,?,?)',(uid(),sid,'assistant',body,status,actual_model,now()))
            c.execute('UPDATE chat_sessions SET updated_at=? WHERE id=?',(now(),sid))
    def version():
        with db() as c:
            # Include account state, selected plans, cached prices and confirmed settings;
            # model switches do not invalidate an already frozen chat run.
            payload=[c.execute('SELECT * FROM '+t+' ORDER BY rowid').fetchall()
                     for t in ('snapshots','transactions','fund_positions','holding_strategies','alert_rules')]
            payload.append(c.execute("SELECT id,body FROM settings WHERE id NOT LIKE 'profile:%' AND id NOT LIKE 'chat-research:%' AND id!='model' AND id NOT LIKE 'chat-memory:%' ORDER BY id").fetchall())
        return digest([clock().date().isoformat(),payload])
    def account_version():
        # User-controlled financial inputs, excluding caches and job progress
        # written by read tools themselves. This guards mixed-time evidence.
        with db() as c:
            payload=[c.execute('SELECT * FROM '+t+' ORDER BY rowid').fetchall()
                     for t in ('snapshots','transactions','fund_positions','holding_strategies','alert_rules')]
            payload.append(c.execute("SELECT id,body FROM settings WHERE id IN ('funds_estimate','ledger_opening','investment-preferences','fund-recurring','sellable-overrides','fund-execution-change','selected-action-plan') ORDER BY id").fetchall())
        return digest([clock().date().isoformat(),payload])
    def model(profile):
        if not profile:return read_model()
        with db() as c:r=c.execute("SELECT body FROM settings WHERE id=? AND id LIKE 'profile:%'",(profile,)).fetchone()
        if not r:raise ValueError('模型方案已不存在')
        return json.loads(r[0])
    def scoped(s,args):
        current=available_assets()
        target=args.get('key') or s.get('security_key')
        if s['kind']=='temporary':return []
        if not target:return assets()[1]
        result=[a for a in current if not target or key(a)==target]
        if target and not result:raise ValueError('该证券已不在当前持仓中')
        return result
    def scope_check(s,args):
        allowed=available_assets()
        if args.get('tool')=='transactions':
            with db() as c:allowed+=[json.loads(r[0]) for r in c.execute('SELECT body FROM transactions')]
        return validate_call(args,s,allowed)
    def available_assets():
        current=assets()[1];held={key(a) for a in current}
        return current+[a for a in app.state.action_features['candidate_assets']() if key(a) not in held]
    def scoped_value(s,name,value):
        """Business services may return the whole account; chat only exposes its object."""
        if s['kind']!='security' or value is None:return value
        target=s['security_key']
        if name=='strategy' and isinstance(value,list):return [r for r in value if key(r)==target]
        if name=='alert' and isinstance(value,dict) and 'rules' in value:
            return dict(rules=[r for r in value['rules'] if key(r)==target])
        if name=='watch' and isinstance(value,list):return [r for r in value if ':'+target+':' in r.get('id','')]
        if name=='fund_execution' and isinstance(value,dict):
            if 'execution' in value:
                return dict(execution=scoped_value(s,name,value['execution']),funds=[r for r in value.get('funds',[]) if r.get('key')==target])
            if 'items' in value:
                return {**{k:v for k,v in value.items() if k not in ('items','total')},'items':[r for r in value['items'] if r.get('key')==target]}
        if name=='feedback' and isinstance(value,dict):
            if 'calculation' in value:
                return dict(id=value.get('id'),status=value.get('status'),calculation=dict(items=[r for r in value['calculation'].get('items',[]) if r.get('key')==target]))
            if any('|' in k for k in value):return {k:v for k,v in value.items() if k==target}
        return value
    def known_task(s,identity,reference_run=None):
        with db() as c:linked=c.execute('SELECT 1 FROM chat_task_links WHERE session_id=? AND task_id=?',(s['id'],identity)).fetchone()
        if linked:return identity
        with db() as c:items=c.execute("SELECT result_summary FROM chat_tool_calls WHERE session_id=? AND status='completed' AND tool_name IN ('plan','analyze','retry_task')",(s['id'],)).fetchall()
        if any(json.loads(r[0] or '{}').get('task_id')==identity for r in items):return identity
        # Only explicit, program-generated references returned in this run grant
        # access. A model-supplied identifier or an older chat cannot grant it.
        if reference_run and s['kind']=='portfolio' and isinstance(identity,str) and identity.startswith('plan:'):
            with db() as c:references=c.execute("SELECT result_summary FROM chat_tool_calls WHERE session_id=? AND run_id=? AND tool_name='history' AND status='completed'",(s['id'],reference_run)).fetchall()
            if any(t.get('task_id')==identity for r in references for t in json.loads(r[0] or '{}').get('referenced_plans',[])):
                return identity
        raise ValueError('请先在本轮查询历史方案；只能继续处理本会话任务或本轮已返回的方案')
    def plan_access(p):
        refresh=p.get('execution_refresh') or {}
        allowed=bool(refresh.get('allowed'))
        return dict(task_id='plan:'+p['id'],plan_id=p['id'],created_at=p['created_at'],
            status=p['status'],validity=p.get('validity'),
            next_action='refresh_plan' if allowed else 'plan',
            refresh_allowed=allowed,requires_research=bool(refresh.get('requires_research')) or not allowed,
            reason=refresh.get('note') or p.get('validity_note') or ('可核对最新执行条件' if allowed else '请重新生成当日方案'))

    async def report(s,identity,offset=0,limit=12):
        import re
        if not isinstance(identity,str) or not re.fullmatch(r'(analysis|plan):[A-Za-z0-9_-]{1,120}',identity):raise ValueError('报告标识无效')
        if s['kind']=='temporary':raise ValueError('临时问答不读取账户报告')
        kind,record_id=identity.split(':',1);target=s.get('security_key')
        if kind=='analysis':
            r=await service.call('/api/analysis/{record_id}',record_id=record_id)
            evidence=r.get('input') or {}
            if target:
                if r.get('scope')!='security' or key(r.get('security') or {})!=target:raise ValueError('报告不属于本证券')
                evidence={'assets':[a for a in evidence.get('assets',[]) if key(a)==target],
                    'analysis_pipeline':{'stages':[x for x in evidence.get('analysis_pipeline',{}).get('stages',[]) if x.get('asset') and key(x['asset'])==target]}}
            return dict(task_id=identity,status=r['status'],result_status=r.get('result_status',r['status']),result=r.get('result'),error=r.get('error'),
                        report_at=r.get('requested_at'),evidence=compact(evidence),url='#analysis',note='所选历史报告，不代表当前行情或授权写入')
        r=await service.call('/api/action-plans/{identity}',identity=record_id)
        if target:
            stages=[x for x in r.get('stages',[]) if x.get('key')==target]
            if not stages:raise ValueError('方案不包含本证券')
            r=dict(id=r['id'],status=r['status'],created_at=r['created_at'],validity=r.get('validity'),stages=stages,
                calculation=dict(items=[x for x in current_calculation(r).get('items',[]) if x.get('key')==target]))
        return dict(task_id=identity,status=r['status'],plan=compact(r),plan_calculation=calculation_summary(r) if not target else None,fund_recommendation=fund_recommendation(r,offset,min(limit,12)),url='#actions',note='所选方案；执行条件需重新核对，不授予写入权限')

    async def follow_tasks(s,identity):
        """Persist one completion notice, without another model call or relaunch."""
        delay=.2
        while True:
            await asyncio.sleep(delay);delay=2
            with db() as c:found=rows(c,'SELECT * FROM chat_task_links WHERE session_id=? AND task_id=?',(s['id'],identity))
            if not found or found[0]['notified']:return
            try:result=await report(s,identity)
            except ValueError:
                result=dict(task_id=identity,status='failed',error='任务已不可读取，请在原功能页核对',url='#analysis' if identity.startswith('analysis:') else '#actions')
            except Exception:
                # A transient service read must not manufacture a terminal result.
                continue
            if result['status'] not in ('completed','failed','cancelled','interrupted'):continue
            status=result['status'];finished=now()
            with db() as c:
                c.execute('BEGIN IMMEDIATE')
                changed=c.execute('UPDATE chat_task_links SET status=?,result_summary=?,notified=1,updated_at=? WHERE session_id=? AND task_id=? AND notified=0',
                    (status,json.dumps(tool_summary('report',result,10000),ensure_ascii=False),finished,s['id'],identity)).rowcount
                if changed:
                    outcome=result.get('result_status',status)
                    conclusion='研究部分完成，存在缺项，请查看原因' if outcome=='partial' else '账户已变化，研究仅供历史参考，请重新核对' if outcome=='stale' else '研究任务已完成，可查看结果' if status=='completed' else '研究任务未完成，请查看原因'
                    body=json.dumps(dict(conclusion=conclusion,
                        facts='结果已自动带回本会话，原研究没有重复启动。',conditions='展开结果卡查看；需要进一步解释可点击“解释结果”。',
                        risks='历史研究与当前执行条件需分别核对。',task_update=identity,task_status=status,result=tool_summary('report',result,10000)),ensure_ascii=False)
                    c.execute('INSERT INTO chat_messages VALUES (?,?,?,?,?,?,?)',(uid(),s['id'],'assistant',body,'completed',None,finished))
                    c.execute('UPDATE chat_sessions SET updated_at=? WHERE id=?',(finished,s['id']))
            return

    def monitor(s,identity):
        token=(s['id'],identity)
        if token in monitors:return
        work=asyncio.create_task(follow_tasks(s,identity));monitors[token]=work
        def forget(done):
            if monitors.get(token) is done:monitors.pop(token)
        work.add_done_callback(forget)

    def link_task(s,identity,rid):
        with db() as c:c.execute('INSERT OR IGNORE INTO chat_task_links(session_id,task_id,run_id,created_at,updated_at) VALUES (?,?,?,?,?)',(s['id'],identity,rid,now(),now()))
        monitor(s,identity)
    async def read_tool(s,name,args,run_id):
        if name=='transactions':
            from chat_ledger import project
            return project(await service.call('/api/transactions'),args,now())
        if name=='report':
            return await report(s,args['task_id'],args.get('offset',0),args.get('limit',12))
        current=scoped(s,args)
        target=args.get('key') or s.get('security_key')
        if name=='portfolio':
            strategies=await service.call('/api/holding-strategies')
            valuation=await service.call('/api/dashboard') if not target or target in {key(a) for a in assets()[1]} else {'rows':[]}
            held=[a for a in current if not a.get('candidate')]
            roster=[dict(key=key(a),name=a.get('name','')) for a in held]
            result=dict(as_of=now(),coverage=dict(total=len(held),stocks=sum(a.get('kind')=='stock' for a in held),
                funds=sum(a.get('kind') in ('fund','etf') for a in held),listed=min(len(held),60),omitted=max(0,len(held)-60),
                scope='single_security' if target else 'all_holdings',identity_complete=len(held)<=60,
                verification='持仓身份已核对；不代表行情、净值或研究均完整'),roster=roster[:60],assets=current,
                strategies=[p for p in strategies if not target or key(p)==target],
                valuation_rows=[r for r in valuation.get('rows',[]) if not target or key(r)==target])
            if not target:
                result['valuation_summary']={k:v for k,v in valuation.items() if k not in ('rows','latest')}
                result['funds']=valuation['cash']
                result['constraints']=await service.call('/api/investment')
                result['fund_week']=await service.call('/api/fund-execution')
                from chat_allocation import check as allocation_check
                held_keys={key(a) for a in held}
                result['allocation_check']=allocation_check([r for r in valuation.get('rows',[]) if key(r) in held_keys],result['funds'],
                    result['constraints']['preferences'],await service.call('/api/fund-recurring'),result['as_of'])
            else:result['note']=('该证券为已核验候选，尚未持有。' if any(a.get('candidate') for a in current) else '')+'单证券资料；需要组合资金或权衡请进入组合会话。'
            return result
        if name=='history':
            with db() as c:history=rows(c,'SELECT id,status,scope,security,requested_at,purpose,input_json FROM analyses ORDER BY requested_at DESC LIMIT 100')
            previous=calendar.previous(clock().date())
            result=[];historical={};previous_recap=None
            for r in history:
                evidence=json.loads(r.pop('input_json') or '{}')
                r['result_status']=result_status(evidence) if r['status']=='completed' else r['status']
                for a in evidence.get('assets',[]):
                    if target and key(a)!=target:continue
                    if key(a) not in historical:
                        closes=[dict(date=b['date'],close=b['close']) for b in a.get('daily_history',{}).get('bars',[])
                            if previous and b.get('date','')<=previous and b.get('close') is not None][-20:]
                        if closes:historical[key(a)]=dict(key=key(a),historical_closes=closes)
                stages=evidence.get('analysis_pipeline',{}).get('stages',[])
                selected=[dict(id=x.get('id'),asset=x.get('asset'),assessment=x.get('assessment'),
                    finished_at=x.get('finished_at'),status=x.get('status')) for x in stages
                    if x.get('asset') and (not target or key(x['asset'])==target)]
                if target and not selected:continue
                r['securities']=selected
                if target:
                    r['evidence']=[dict(security_key=key(a),captured_at=evidence.get('captured_at'),
                        quote=a.get('quote'),research=a.get('research'),
                        daily_history={k:v for k,v in a.get('daily_history',{}).items() if k!='bars'})
                        for a in evidence.get('assets',[]) if key(a)==target]
                r['previous_trading_day']=str(previous) if previous else None
                r['is_previous_recap']=bool(previous and r['purpose']=='recap' and r['requested_at'][:10]==str(previous))
                if r['is_previous_recap'] and r['result_status']=='completed' and previous_recap is None:previous_recap=r
                if len(result)<6:result.append(r)
            plans=await service.call('/api/action-plans')
            if target:
                plans=[dict(id=p['id'],status=p['status'],created_at=p['created_at'],validity=p.get('validity'),
                    stages=[x for x in p.get('stages',[]) if x.get('key')==target],
                    calculation=dict(items=[x for x in current_calculation(p).get('items',[]) if x.get('key')==target]))
                    for p in plans['plans'] if any(x.get('key')==target for x in p.get('stages',[]))][:3]
            else:plans=plans['plans'][:3]
            basis_key='daily-basis:'+clock().date().isoformat()
            with db() as c:
                saved=c.execute('SELECT body FROM settings WHERE id=?',(basis_key,)).fetchone()
                basis=json.loads(saved[0]) if saved else None
                if not basis or basis.get('date')!=previous:
                    basis=dict(date=previous,created_at=now(),kind='historical_facts',record_id=None,report=None,
                        assets=list(historical.values()),note='仅截取已保存历史日线，不代表昨日持仓或建议；没有日线时保持缺项。')
                    c.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(basis_key,json.dumps(basis,ensure_ascii=False)))
                else:
                    known={a.get('key') for a in basis.get('assets',[])}
                    additional=[a for k,a in historical.items() if k not in known]
                    if additional:
                        basis.setdefault('assets',[]).extend(additional)
                        c.execute('UPDATE settings SET body=? WHERE id=?',(json.dumps(basis,ensure_ascii=False),basis_key))
            if target:
                basis={**basis,'report':None,'assets':[a for a in basis.get('assets',[]) if a.get('key')==target]}
            return dict(as_of=now(),referenced_plans=[plan_access(p) for p in plans] if not target else [],
                records=result,plans=compact(plans),previous_recap=previous_recap,
                historical_basis=basis,
                note='缺少上一交易日复盘时使用可用历史日线事实；不把今日资料混入昨日判断。')
        if name=='alerts':
            alerts=await service.call('/api/alerts')
            watches=await service.call('/api/watch-items')
            return dict(as_of=now(),rules=[r for r in alerts['rules'] if not target or key(r)==target],
                watches=[w for w in watches if not target or ':'+target+':' in w.get('id','')])
        if name=='quote':
            a=current[0]
            q=await app.state.chat_quote(a,True)
            return dict(as_of=now(),security_key=key(a),quote=q)
        if name=='analyze':
            purpose=args.get('purpose','analysis')
            if purpose not in ('analysis','recap'):raise ValueError('分析类型无效')
            body=dict(scope='security' if target else 'portfolio',purpose=purpose)
            if target:body['security']={k:current[0][k] for k in ('market','kind','code','name')}
            if target and current[0].get('candidate'):body['candidate']=True
            record=await service.call('/api/analysis',body)
            link_task(s,'analysis:'+record['id'],run_id)
            return dict(task_id='analysis:'+record['id'],status=record['status'],url='#analysis',
                note='独立任务已启动；停止回答不取消此任务。')
        if name=='plan':
            record=await service.call('/api/action-plans',dict(candidates=args.get('candidates',[])))
            link_task(s,'plan:'+record['id'],run_id)
            return dict(task_id='plan:'+record['id'],status=record['status'],url='#actions',note='独立任务，使用现有研究复用及预算。')
        if name=='candidates':
            return await service.call('/api/candidates')
        if name in ('size','refresh_plan'):
            identity=args.get('plan_id')
            known_task(s,'plan:'+str(identity),run_id)
            current_plan=await service.call('/api/action-plans/{identity}',identity=identity)
            access=plan_access(current_plan)
            if (name=='refresh_plan' and not access['refresh_allowed']) or (name=='size' and (current_plan.get('validity')!='valid' or current_plan.get('status')!='completed')):
                return dict(status='blocked',task_id='plan:'+identity,error=access['reason'],
                    next_action='plan',requires_research=True,url='#actions',
                    note='旧方案仅供历史参考；请使用plan生成当日方案，原服务会复用仍有效的研究。本次未刷新或试算旧方案。')
            if name=='refresh_plan':
                result=await service.call('/api/action-plans/{identity}/recheck',{},identity=identity)
            else:
                result=await service.call('/api/action-plans/{identity}/preview',
                    {k:v for k,v in args.items() if k!='plan_id'},identity=identity)
                result.pop('token',None)
            from chat_plan_evidence import normalize
            return normalize(name,dict(task_id='plan:'+identity,result=result,url='#actions',as_of=now(),
                validity=current_plan.get('validity'),calculation_scope={k:v for k,v in args.items() if k!='plan_id'}))
        if name in ('task','retry_task'):
            identity=known_task(s,args.get('task_id'),run_id if name=='task' else None)
            kind,record_id=identity.split(':',1)
            if kind=='analysis':
                r=await service.call('/api/analysis/{record_id}'+('/retry' if name=='retry_task' else ''),
                    {} if name=='retry_task' else None,record_id=record_id)
                if name=='retry_task':
                    identity='analysis:'+r['id'];link_task(s,identity,run_id)
                evidence=r.get('input') or {}
                if target:
                    if r.get('scope')!='security' or key(r.get('security') or {})!=target:raise ValueError('任务证券不匹配')
                    evidence={'analysis_pipeline':{'stages':[x for x in evidence.get('analysis_pipeline',{}).get('stages',[]) if x.get('asset') and key(x['asset'])==target]}}
                return dict(task_id=identity,id=record_id,status=r['status'],result_status=r.get('result_status',r['status']),result=r.get('result'),error=r.get('error'),evidence=compact(evidence),url='#analysis')
            if s['kind']=='security':raise ValueError('组合方案请进入组合会话')
            retry_body=None
            if name=='retry_task':
                previous=await service.call('/api/action-plans/{identity}',identity=record_id)
                options=previous.get('resume') or {}
                mode=next((m for m in ('failed','summary','finish','affected') if options.get(m)),None)
                if not mode:raise ValueError('方案没有可恢复阶段，请查看方案当前状态')
                retry_body=dict(mode=mode)
            r=await service.call('/api/action-plans/{identity}'+('/retry' if name=='retry_task' else ''),retry_body,identity=record_id)
            if name=='retry_task':
                identity='plan:'+r['id'];link_task(s,identity,run_id)
            return dict(task_id=identity,status=r['status'],plan=compact(r),plan_calculation=calculation_summary(r),fund_recommendation=fund_recommendation(r),url='#actions')
        raise ValueError('工具不可用')

    async def prepare(s,name,args,run_id):
        """Build a reviewable action using the existing service's accepted inputs."""
        target=args.get('key') or s.get('security_key') or s['id']
        if name in ('strategy','alert','adopt','fund_execution') and target not in {key(a) for a in assets()[1]}:
            raise ValueError('此工具仅用于已登记持仓；候选只可研究，不自动新增持仓或策略')
        if name=='strategy':
            existing=await service.call('/api/holding-strategies')
            old=next((a for a in existing if key(a)==target),None)
            if not old:raise ValueError('持仓策略不存在')
            new={**old,**{k:v for k,v in args.items() if k in ('strategy','exit_plan','note')}}
            fund=old['kind'] in ('fund','etf')
            if new['strategy'] not in (('pending','defensive','broad_market','overseas','sector') if fund else ('pending','long_term','short_term','swing','exit')):raise ValueError('策略无效')
            if new['exit_plan'] not in (('none','maintain','observe','redeem') if fund else ('none','break_even','swing_recovery')):raise ValueError('退出偏好无效')
            if not isinstance(new['note'],str) or len(new['note'])>1000:raise ValueError('策略备注无效')
            return target,old,new
        if name=='alert':
            existing=(await service.call('/api/alerts'))['rules']
            rid=args.get('rule_id')
            old=next((r for r in existing if r['id']==rid and key(r)==target),None) if rid else None
            if rid and not old:raise ValueError('提醒不存在或证券不匹配')
            if old:old={k:v for k,v in old.items() if k!='triggered'}
            a=scoped(s,args)[0]
            new={**(old or {k:a[k] for k in ('market','kind','code','name')}),
                 **{k:v for k,v in args.items() if k in ('direction','threshold','enabled')}}
            new.setdefault('enabled',True)
            if type(new['enabled']) is not bool:raise ValueError('提醒开关无效')
            if new.get('direction') not in ('above','below'):raise ValueError('提醒方向无效')
            new['threshold']=str(dec(new.get('threshold'),dec('0.0001'),dec('1000000')))
            return target,old,new
        if name=='watch':
            old=next((w for w in await service.call('/api/watch-items') if w['id']==args.get('id')),None)
            if not old or type(args.get('done')) is not bool:raise ValueError('待办或状态无效')
            if s['kind']=='security' and ':'+s['security_key']+':' not in old.get('id',''):raise ValueError('待办证券不匹配')
            return target,old,dict(id=old['id'],done=args['done'])
        if name=='adopt':
            existing=await service.call('/api/assessments')
            a=next((a for a in existing if a['key']==target and a['record_id']==args.get('record_id')),None)
            if not a:raise ValueError('评估已更新')
            old=next((p for p in await service.call('/api/holding-strategies') if key(p)==target),None)
            return target,old,dict(key=target,record_id=a['record_id'],assessment=a['assessment'])
        if name=='feedback':
            known_task(s,'plan:'+str(args.get('plan_id')))
            if args.get('state') not in ('unselected','selected','submitted','ignored'):raise ValueError('反馈状态无效')
            with db() as c:r=c.execute('SELECT body FROM settings WHERE id=?',('action-feedback:'+args['plan_id'],)).fetchone()
            return target,json.loads(r[0]) if r else {},args
        if name=='fund_execution':
            old=(await service.call('/api/fund-execution'))['execution']
            a=scoped(s,args)[0]
            if a['kind']!='fund':raise ValueError('仅支持场外基金本周已投金额')
            amount=str(dec(args.get('amount'),dec(0),dec('10000000')))
            if dec(amount)!=dec(amount).quantize(dec('.01')):raise ValueError('金额最多两位小数')
            items=[r for r in old['items'] if r['key']!=target]+[dict(key=target,amount=amount)]
            return target,old,dict(week=old['week'],expected_revision=old['revision'],items=items)
        if name=='remember':
            if args.get('kind') not in ('preference','decision','follow_up'):raise ValueError('记忆类型无效')
            text=args.get('text')
            with db() as c:r=c.execute("SELECT body FROM chat_messages WHERE id=? AND session_id=? AND role='user'",(args.get('source_message_id'),s['id'])).fetchone()
            if not isinstance(text,str) or not 1<=len(text)<=1000 or not r or text not in r[0]:
                raise ValueError('只能记住本会话用户明确表达的原文')
            subject=memory_target(args.get('security_key',s.get('security_key')))
            if s['kind']=='security' and subject not in (None,s['security_key']):raise ValueError('证券会话不能为其他证券保存记忆')
            if subject and subject not in {key(a) for a in available_assets()}:raise ValueError('请从当前持仓或已核验候选选择记忆对象')
            return target,None,{**args,'scope':memory_scope(args.get('scope','global')),'security_key':subject,'topic':memory_topic(args.get('topic',''))}
        raise ValueError('禁止的写入工具')

    async def execute_write(s,name,target,new):
        if name=='strategy':
            plans=await service.call('/api/holding-strategies')
            return await service.call('/api/holding-strategies',dict(plans=[new if key(p)==target else p for p in plans]))
        if name=='alert':
            current=await service.call('/api/alerts')
            rules=current['rules']
            rid=new.get('id')
            rules=[new if r['id']==rid else r for r in rules]
            if not rid:rules.append(new)
            return await service.call('/api/alerts/rules',dict(rules=rules,expected_version=current['rules_version']))
        if name=='watch':return await service.call('/api/watch-items/update',new)
        if name=='adopt':return await service.call('/api/assessments/adopt',{k:new[k] for k in ('key','record_id')})
        if name=='feedback':
            return await service.call('/api/action-plans/{identity}/feedback',new,identity=new['plan_id'])
        if name=='fund_execution':return await service.call('/api/fund-execution',new)
        if name=='remember':
            scope=memory_scope(new.get('scope','session'))
            value=dict(id=uid(),session_id=s['id'],source_message_id=new['source_message_id'],kind=new['kind'],body=new['text'],
                status='confirmed',created_at=now(),expires_at=None,invalidation_reason=None,scope=scope,security_key=new.get('security_key'),topic=new.get('topic',''))
            with db() as c:
                conflict=conflict_check(c,value,memories(c,s['id']),new,now())
                if conflict:return conflict
                save_memory(c,value)
            return dict(ok=True,scope=scope,memory_id=value['id'])
        raise ValueError('禁止的写入工具')

    async def confirmation_change(s,name,args,run_id):
        target,old,new=await prepare(s,name,args,run_id)
        related_state=None
        if name in ('strategy','alert','adopt','fund_execution'):
            related_state=next((a for a in assets()[1] if key(a)==target),None)
        elif name=='feedback' and new['state']=='submitted':
            with db() as c:
                related_state=c.execute("SELECT id,body FROM settings WHERE id IN (?, 'selected-action-plan') ORDER BY id",
                    ('action-plan:'+new['plan_id'],)).fetchall()
        return target,old,new,digest([target,old,new,related_state])

    async def confirmation_current(s,card):
        if card['tool_version']==1:return card['input_version']==version()
        if card['tool_version']!=CONFIRMATION_VERSION:return False
        try:
            args=json.loads(card['new_value'])['arguments']
            _,_,_,current=await confirmation_change(s,card['tool_name'],args,card['run_id'])
            return current==card['input_version']
        except ValueError:
            return False

    async def reuse_confirmation(s,token):
        with db() as c:cards=rows(c,'SELECT * FROM chat_confirmations WHERE token=? AND session_id=?',(token,s['id']))
        if not cards:return False
        card=cards[0]
        return card['status']=='applied' or (
            card['status']=='pending' and card['expires_at']>now() and await confirmation_current(s,card))

    async def invoke(s,name,args,run_id):
        tool,args=scope_check(s,dict(tool=name,arguments=args))
        if tool.permission!='write':return await read_tool(s,name,args,run_id)
        token=uid()
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            marker=transaction_connection.set(c)
            try:
                target,old,new,basis=await confirmation_change(s,name,args,run_id)
                payload=dict(arguments=args,change=new)
                c.execute('INSERT INTO chat_confirmations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (token,s['id'],run_id,name,CONFIRMATION_VERSION,target,json.dumps(old,ensure_ascii=False),
                     json.dumps(payload,ensure_ascii=False),basis,'pending',now(),(clock()+timedelta(minutes=15)).isoformat(),None,None))
            finally:
                transaction_connection.reset(marker)
        return dict(confirmation_token=token,status='pending',target=target,old=scoped_value(s,name,old),new=scoped_value(s,name,new),
            note='等待用户确认，尚未执行；执行后现有方案需重新核对。')

    async def resolve(sid,token,accepted,scope=None,memory_options=None):
        s=session(sid)
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            marker=transaction_connection.set(c)
            try:
                found=rows(c,'SELECT * FROM chat_confirmations WHERE token=? AND session_id=?',(token,sid))
                if not found:raise ValueError('确认卡不存在')
                card=found[0]
                if card['status']!='pending':return dict(status=card['status'],result=card['result_summary'])
                if not accepted:status='rejected';result={'message':'已拒绝，未修改应用状态'}
                elif card['expires_at']<=now():status='expired';result={'message':'确认已过期，请重新提出请求'}
                elif not await confirmation_current(s,card):status='invalidated';result={'message':'这项变更所依据的数据已变化，请重新生成确认卡'}
                else:
                    c.execute('SAVEPOINT confirmed_action')
                    try:
                        payload=json.loads(card['new_value'])
                        new=payload['change'] if card['tool_version']==CONFIRMATION_VERSION else payload
                        if scope is not None:
                            if card['tool_name']!='remember':raise ValueError('此确认卡不支持记忆范围')
                            new['scope']=memory_scope(scope)
                        if card['tool_name']=='remember':
                            options=memory_options or {}
                            if 'security_key' in options:new['security_key']=memory_target(options['security_key'])
                            if 'topic' in options:new['topic']=memory_topic(options['topic'])
                            if s['kind']=='security' and new.get('security_key') not in (None,s['security_key']):raise ValueError('证券会话不能为其他证券保存记忆')
                            new.update({k:options[k] for k in ('conflict_action','conflict_signature') if k in options})
                            new.setdefault('scope','session')
                            c.execute('UPDATE chat_confirmations SET new_value=? WHERE token=?',(json.dumps(payload,ensure_ascii=False),token))
                        result=await execute_write(s,card['tool_name'],card['target_key'],new)
                        if isinstance(result,dict) and result.get('requires_conflict_choice'):
                            c.execute('ROLLBACK TO confirmed_action');c.execute('RELEASE confirmed_action')
                            return dict(result,status='pending')
                        status='applied'
                        c.execute('RELEASE confirmed_action')
                    except ValueError as exc:
                        c.execute('ROLLBACK TO confirmed_action')
                        c.execute('RELEASE confirmed_action')
                        status='invalidated';result={'message':str(exc)}
                summary=compact(scoped_value(s,card['tool_name'],result),6000)
                c.execute('UPDATE chat_confirmations SET status=?,resolved_at=?,result_summary=? WHERE token=?',
                    (status,now(),json.dumps(summary,ensure_ascii=False),token))
                message(sid,json.dumps(dict(action_status=status,tool=card['tool_name'],result=summary),ensure_ascii=False))
                return dict(status=status,result=summary)
            finally:transaction_connection.reset(marker)

    @app.get('/api/chat/sessions')
    def sessions():
        with db() as c:return rows(c,'SELECT * FROM chat_sessions ORDER BY updated_at DESC LIMIT 300')

    @app.get('/api/chat/options')
    def options():return [dict(a,key=key(a)) for a in available_assets()]

    @app.post('/api/chat/sessions')
    async def create(request:Request):
        body=await request.json();kind=body.get('kind','portfolio');security=body.get('security_key')
        if kind not in ('portfolio','security','temporary'):raise ValueError('会话类型无效')
        if kind=='security' and security not in {key(a) for a in available_assets()}:raise ValueError('请选择当前持仓或已核验候选证券')
        if kind!='security':security=None
        if kind!='temporary' and not body.get('temporary'):
            with db() as c:r=c.execute("SELECT id FROM chat_sessions WHERE kind=? AND security_key IS ? AND status='active' ORDER BY created_at LIMIT 1",(kind,security)).fetchone()
            if r:return session(r[0])
        selected=next((a for a in available_assets() if key(a)==security),None) if security else None
        title=body.get('title') or ('组合会话' if kind=='portfolio' else (str(selected.get('name') or '证券')+' · '+selected['code']) if selected else '临时问答')
        if not isinstance(title,str) or not 1<=len(title.strip())<=80:raise ValueError('名称须为1至80字')
        profile=body.get('model_profile_id')
        if profile:model(profile)
        identity=uid()
        with db() as c:c.execute('INSERT INTO chat_sessions VALUES (?,?,?,?,?,?,?,?,?)',(identity,kind,security,title.strip(),profile,'active',1,now(),now()))
        return session(identity)

    @app.get('/api/chat/sessions/{sid}')
    def detail(sid:str):
        s=session(sid)
        with db() as c:
            s['messages']=rows(c,'SELECT * FROM chat_messages WHERE session_id=? ORDER BY created_at,rowid',(sid,))
            s['memories']=memories(c,sid)
            s['linked_tasks']=rows(c,'SELECT * FROM chat_task_links WHERE session_id=? ORDER BY created_at DESC',(sid,))
            ids=c.execute('SELECT id FROM chat_runs WHERE session_id=? ORDER BY created_at DESC,rowid DESC LIMIT 30',(sid,)).fetchall()
        s['runs']=[run_record(r[0]) for r in ids]
        return s

    def context_state(sid,rid):
        s=session(sid);run=run_record(rid)
        with db() as c:
            discussion=discussions(c,sid,run)
            memories_for_model=rows(c,"SELECT m.*,t.security_key,t.topic FROM chat_memories m LEFT JOIN chat_memory_targets t ON t.memory_id=m.id WHERE (m.scope='global' OR m.session_id=?) AND m.status='confirmed' AND (m.expires_at IS NULL OR m.expires_at>?) AND (t.security_key IS NULL OR ?='portfolio' OR (?='security' AND t.security_key=?)) ORDER BY m.created_at DESC,m.rowid DESC LIMIT 200",(sid,now(),s['kind'],s['kind'],s.get('security_key')))
            memories_for_model=[m for m in memories_for_model if not m.get('security_key') or s['kind']=='portfolio' or (s['kind']=='security' and m['security_key']==s['security_key'])]
            memories_for_model.reverse()
            owned=rows(c,"SELECT task_id,status AS last_known_status,created_at FROM chat_task_links WHERE session_id=? ORDER BY notified,created_at DESC LIMIT 8",(sid,))
            # Failed launches may have a link before their tool result is saved.
            linked=rows(c,'SELECT * FROM chat_task_links WHERE session_id=? AND run_id=? ORDER BY created_at LIMIT 24',(sid,run.get('retry_of') or rid))
        s.update(messages=discussion['messages'],discussion=discussion,memories=memories_for_model,runs=[],linked_tasks=linked,owned_task_index=owned)
        return s

    def change_state(sid):
        s=session(sid)
        with db() as c:
            parts=[s['revision'],s['updated_at'],c.execute("SELECT revision FROM chat_revisions WHERE id='' ").fetchone(),c.execute('SELECT revision FROM chat_revisions WHERE id=?',(sid,)).fetchone()]
            pending=c.execute("SELECT 1 FROM chat_runs WHERE session_id=? AND status IN ('queued','planning','executing','answering') UNION ALL SELECT 1 FROM chat_task_links WHERE session_id=? AND notified=0 LIMIT 1",(sid,sid)).fetchone()
        return dict(token=digest(parts),pending=bool(pending))

    @app.get('/api/chat/sessions/{sid}/changes')
    def changes(sid:str):return change_state(sid)

    @app.get('/api/chat/sessions/{sid}/timeline')
    def timeline(sid:str,before:int=0,limit:int=12):
        if before<0 or not 1<=limit<=20:raise ValueError('历史分页参数无效')
        s=session(sid)
        with db() as c:
            # Page at user-message boundaries so every answer and its audited
            # run travel together, even when timestamps are identical.
            end=before or c.execute('SELECT coalesce(max(sequence),0)+1 FROM chat_message_lookup WHERE session_id=?',(sid,)).fetchone()[0]
            starts=c.execute("SELECT sequence FROM chat_message_lookup WHERE session_id=? AND role='user' AND sequence<? ORDER BY sequence DESC LIMIT ?",(sid,end,limit+1)).fetchall()
            start=starts[min(limit,len(starts))-1][0] if starts else 0
            s['messages']=rows(c,'SELECT l.sequence,m.* FROM chat_message_lookup l JOIN chat_messages m ON m.id=l.message_id WHERE l.session_id=? AND l.sequence>=? AND l.sequence<? ORDER BY l.sequence',(sid,start,end))
            ids=c.execute('SELECT r.id FROM chat_message_lookup l JOIN chat_runs r ON r.user_message_id=l.message_id AND r.session_id=l.session_id WHERE l.session_id=? AND l.sequence>=? AND l.sequence<? ORDER BY l.sequence DESC',(sid,start,end)).fetchall()
            s['linked_tasks']=rows(c,'SELECT * FROM chat_task_links WHERE session_id=? ORDER BY notified,created_at DESC LIMIT 50',(sid,))
            has_more=bool(start and c.execute('SELECT 1 FROM chat_message_lookup WHERE session_id=? AND sequence<? LIMIT 1',(sid,start)).fetchone())
        s.update(runs=[run_record(r[0]) for r in ids],before=start if has_more else None,has_more=has_more)
        return s

    @app.get('/api/chat/sessions/{sid}/memories')
    def list_memories(sid:str):
        session(sid)
        with db() as c:return memories(c,sid)

    @app.post('/api/chat/sessions/{sid}/settings')
    async def settings(sid:str,request:Request):
        s=session(sid);body=await request.json()
        if set(body)-{'title','status','model_profile_id','research_model_profile_id'}:raise ValueError('会话设置无效')
        title=body.get('title',s['title']);status=body.get('status',s['status'])
        if not isinstance(title,str) or not 1<=len(title.strip())<=80 or status not in ('active','archived'):raise ValueError('会话设置无效')
        profile=body.get('model_profile_id',s['model_profile_id'])
        if profile:model(profile)
        research=body.get('research_model_profile_id')
        if research:model(research)
        with db() as c:
            c.execute('UPDATE chat_sessions SET title=?,status=?,model_profile_id=?,revision=revision+1,updated_at=? WHERE id=?',(title,status,profile,now(),sid))
            if 'research_model_profile_id' in body:
                c.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('chat-research:'+sid,json.dumps(research)))
        return session(sid)

    @app.post('/api/chat/sessions/{sid}/delete')
    async def delete(sid:str,request:Request):
        body=await request.json();s=detail(sid)
        if any(r['status'] in ACTIVE for r in s['runs']):raise ValueError('请先停止本会话运行')
        if any(m['status']=='confirmed' and m['scope']=='session' for m in s['memories']) and body.get('delete_memories') is not True:
            raise ValueError('会话含已确认记忆，请明确同意删除这些记忆；独立策略和提醒将保留')
        with db() as c:
            c.execute('DELETE FROM chat_sessions WHERE id=?',(sid,))
            c.execute('DELETE FROM settings WHERE id=?',('chat-research:'+sid,))
        return dict(ok=True,note='已删除会话专属消息与记忆；全局记忆、独立策略、提醒、账本和已有备份仍保留。')

    @app.post('/api/chat/sessions/{sid}/messages')
    async def submit(sid:str,request:Request,resume=None):
        s=session(sid);body=await request.json()
        text=body.get('text');request_id=body.get('request_id')
        parent=body.get('parent_message_id')
        focus={}
        mode=body.get('mode','auto')
        if mode not in ('auto','explain','refresh','research'):raise ValueError('处理方式无效')
        if mode!='auto':focus['mode']=mode
        if body.get('report_task_id'):
            await report(s,body['report_task_id'])
            focus.update(report_task_id=body['report_task_id'],answer_only=body.get('answer_only') is True)
        if resume:focus['resume_run_id']=resume
        if parent:
            with db() as c:found=c.execute('SELECT 1 FROM chat_messages WHERE id=? AND session_id=?',(parent,sid)).fetchone()
            if not found:raise ValueError('继续消息不属于当前会话')
        if not isinstance(text,str) or not 1<=len(text.strip())<=4000:raise ValueError('消息须为1至4000字')
        if not isinstance(request_id,str) or not 8<=len(request_id)<=100:raise ValueError('缺少有效请求标识')
        with db() as c:old=c.execute('SELECT id,user_message_id,parent_message_id,request_context FROM chat_runs WHERE session_id=? AND request_id=?',(sid,request_id)).fetchone()
        if old:
            with db() as c:old_text=c.execute('SELECT body FROM chat_messages WHERE id=?',(old[1],)).fetchone()[0]
            if old_text!=text.strip() or old[2]!=parent or json.loads(old[3])!=focus:raise ValueError('请求标识已用于另一条消息')
            return run_record(old[0])
        if s['status']!='active':raise ValueError('请先恢复归档会话')
        config=model(s['model_profile_id'])
        if not config:raise ValueError('请先保存模型配置')
        with db() as c:research=c.execute('SELECT body FROM settings WHERE id=?',('chat-research:'+sid,)).fetchone()
        research_config=model(json.loads(research[0])) if research and json.loads(research[0]) else config
        mid=uid();rid=uid()
        try:
            with db() as c:
                c.execute('BEGIN IMMEDIATE')
                c.execute('INSERT INTO chat_messages VALUES (?,?,?,?,?,?,?)',(mid,sid,'user',text.strip(),'completed',None,now()))
                c.execute('INSERT INTO chat_runs(id,session_id,request_id,user_message_id,status,input_version,model_profile_id,model_revision,created_at,parent_message_id,retry_of,request_context) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                    (rid,sid,request_id,mid,'queued',version(),s['model_profile_id'] or 'current',digest(config),now(),parent,resume,json.dumps(focus,ensure_ascii=False)))
                c.execute('UPDATE chat_sessions SET updated_at=? WHERE id=?',(now(),sid))
        except sqlite3.IntegrityError:raise ValueError('同一会话已有请求正在执行，请等待或停止')
        task=asyncio.create_task(worker(s,rid,config,research_config))
        tasks[rid]=task
        task.add_done_callback(lambda t:tasks.pop(rid,None))
        return run_record(rid)

    @app.get('/api/chat/runs/{rid}')
    def progress(rid:str):return run_record(rid)

    @app.post('/api/chat/runs/{rid}/cancel')
    async def cancel(rid:str):
        r=run_record(rid)
        if r['status'] in ACTIVE:
            with db() as c:c.execute('UPDATE chat_runs SET cancel_requested=1 WHERE id=?',(rid,))
            if rid in tasks:
                tasks[rid].cancel()
                await asyncio.gather(tasks[rid],return_exceptions=True)
            if run_record(rid)['status'] in ACTIVE:update_run(rid,'cancelled')
        return run_record(rid)

    @app.post('/api/chat/runs/{rid}/retry')
    async def retry(rid:str,request:Request):
        r=run_record(rid)
        if r['status'] not in ('failed','interrupted','cancelled'):raise ValueError('仅重试未完成请求')
        body=await request.json()
        if body.get('mode','resume') not in ('resume','fresh'):raise ValueError('重试方式无效')
        with db() as c:text=c.execute('SELECT body FROM chat_messages WHERE id=?',(r['user_message_id'],)).fetchone()[0]
        class RetryPayload:
            async def json(self):
                old_focus=json.loads(r['request_context'])
                return dict(text=text,request_id=body.get('request_id'),parent_message_id=r['user_message_id'],
                    report_task_id=old_focus.get('report_task_id'),answer_only=old_focus.get('answer_only',False),mode=old_focus.get('mode','auto'))
        return await submit(r['session_id'],RetryPayload(),resume=rid if body.get('mode','resume')=='resume' else None)

    @app.post('/api/chat/sessions/{sid}/confirmations/{token}')
    async def confirm(sid:str,token:str,request:Request):
        b=await request.json()
        if type(b.get('accept')) is not bool:raise ValueError('请明确确认或拒绝')
        return await resolve(sid,token,b['accept'],b.get('scope'),b)

    @app.post('/api/chat/sessions/{sid}/memories')
    async def add_memory(sid:str,request:Request):
        s=session(sid);b=await request.json()
        text=b.get('text');scope=memory_scope(b.get('scope','global'))
        if set(b)-{'text','scope','security_key','topic','conflict_action','conflict_signature'} or not isinstance(text,str) or not 1<=len(text.strip())<=1000:raise ValueError('记忆须为1至1000字')
        subject=memory_target(b.get('security_key'))
        if subject and subject not in {key(a) for a in available_assets()}:raise ValueError('请选择当前持仓或已核验候选证券')
        if s['kind']=='security' and subject not in (None,s['security_key']):raise ValueError('证券会话不能为其他证券保存记忆')
        value=dict(id=uid(),session_id=sid,source_message_id=None,kind='preference',body=text.strip(),scope=scope,
            status='confirmed',created_at=now(),expires_at=None,invalidation_reason=None,security_key=subject,topic=memory_topic(b.get('topic','')))
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            conflict=conflict_check(c,value,memories(c,sid),b,now())
            if conflict:return conflict
            save_memory(c,value)
        return dict(ok=True,memory=value)

    @app.post('/api/chat/sessions/{sid}/memories/{mid}')
    async def memory(sid:str,mid:str,request:Request):
        s=session(sid);b=await request.json()
        if len(set(b)&{'delete','invalidate','text','scope','security_key','topic'})!=1 or set(b)-{'delete','invalidate','text','scope','security_key','topic','conflict_action','conflict_signature'}:raise ValueError('记忆操作无效')
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            value=next((m for m in memories(c,sid) if m['id']==mid),None)
            if not value:raise ValueError('记忆不存在')
            if b.get('delete') is True:
                c.execute('DELETE FROM chat_memories WHERE id=?',(mid,))
                return dict(ok=True)
            if b.get('invalidate') is True:value.update(status='invalidated',invalidation_reason='用户主动停用')
            elif isinstance(b.get('text'),str) and 1<=len(b['text'].strip())<=1000:value['body']=b['text'].strip()
            elif 'scope' in b:
                value.setdefault('source_session_id',value['session_id'])
                value['scope']=memory_scope(b['scope'])
                if value['scope']=='session':value['session_id']=sid
            elif 'security_key' in b:
                subject=memory_target(b['security_key'])
                if subject and subject!=value.get('security_key') and subject not in {key(a) for a in available_assets()}:raise ValueError('请选择当前持仓或已核验候选证券')
                if s['kind']=='security' and subject not in (None,s['security_key']):raise ValueError('证券会话不能为其他证券保存记忆')
                value['security_key']=subject
            elif 'topic' in b:value['topic']=memory_topic(b['topic'])
            else:raise ValueError('记忆操作无效')
            if value['status']=='confirmed':
                conflict=conflict_check(c,value,memories(c,sid),b,now())
                if conflict:return conflict
            save_memory(c,value)
        return dict(ok=True)

    async def worker(s,rid,config,research_config):
        nonlocal slots
        if slots is None:slots=asyncio.Semaphore(2)
        async with slots:
            try:
                s={**s,'available_securities':[dict(key=key(a),name=a.get('name','')) for a in available_assets()
                    if s['kind']=='portfolio' or (s['kind']=='security' and key(a)==s['security_key'])][:60]}
                await asyncio.wait_for(orchestrate(s,rid,config,research_config,db,lambda identity:context_state(identity,rid),run_record,update_run,
                    message,invoke,scope_check,request_model,frozen_model,clock,reuse_confirmation,current_version=version,account_version=account_version),timeout=420)
            except asyncio.CancelledError:
                update_run(rid,'cancelled')
                with db() as c:c.execute("UPDATE chat_tool_calls SET status='cancelled',finished_at=? WHERE run_id=? AND status IN ('queued','running')",(now(),rid))
                raise
            except Exception as exc:
                record=run_record(rid);stage=record['status']
                reason=str(exc) if isinstance(exc,(AnalysisRequestError,ChatModelFailure)) else '本轮达到总耗时上限' if isinstance(exc,asyncio.TimeoutError) else '内部处理异常，请查看本地服务日志'
                failure=getattr(exc,'details',dict(stage=stage,reason=reason,retryable=isinstance(exc,asyncio.TimeoutError) or bool(getattr(exc,'retryable',False)),kind=type(exc).__name__))
                update_run(rid,'failed',('工具规划' if stage=='planning' else '回答生成' if stage=='answering' else '处理')+'失败：'+reason+'。已取得的工具结果仍可查看；不会自动重试或重复启动研究。',type(exc).__name__,failure_details=failure)
                refs=[e for t in record['tools']+record['reused_tools'] for e in (t.get('evidence_ids') or [])]
                coverages=[(t.get('result_summary') or {}).get('coverage') for t in record['tools']+record['reused_tools'] if t['tool_name']=='portfolio' and t['status']=='completed']
                coverage=next((c for c in coverages if c and c.get('scope')=='all_holdings'),None)
                facts=('持仓身份：共'+str(coverage['total'])+'只，其中基金'+str(coverage['funds'])+'只，股票'+str(coverage['stocks'])+'只。' if coverage else '')+'已取得的事实保留在本轮工具卡；未完成部分未当作已核对。'
                message(s['id'],json.dumps(dict(conclusion='本轮未完成：'+reason,facts=facts,conditions='可查看成功结果后手动重试。',risks='模型未完成回答，未自动重复调用。',citations=refs),ensure_ascii=False),status='failed')
                with db() as c:c.execute("UPDATE chat_tool_calls SET status='failed',finished_at=? WHERE run_id=? AND status IN ('queued','running')",(now(),rid))

    async def reset_followups():
        pending=list(monitors.values())
        monitors.clear()
        for task in pending:task.cancel()
        with db() as c:
            links=rows(c,"""SELECT s.id,s.kind,s.security_key,l.task_id FROM chat_task_links l
                JOIN chat_sessions s ON s.id=l.session_id WHERE l.notified=0""")
        for item in links:monitor(item,item['task_id'])
        if pending:await asyncio.gather(*pending,return_exceptions=True)

    @app.on_event('startup')
    async def startup():
        with db() as c:
            c.execute("UPDATE chat_runs SET status='interrupted',finished_at=?,error='服务重启中断，可安全重新发送' WHERE status IN ('queued','planning','executing','answering')",(now(),))
            c.execute("UPDATE chat_tool_calls SET status='interrupted',finished_at=? WHERE status IN ('queued','running')",(now(),))
            c.execute("UPDATE chat_confirmations SET status='invalidated',resolved_at=? WHERE status='pending'",(now(),))
        await reset_followups()

    @app.on_event('shutdown')
    async def shutdown():
        pending=list(tasks.values())+list(monitors.values())
        for task in pending:task.cancel()
        if pending:await asyncio.gather(*pending,return_exceptions=True)

    app.state.chat=dict(detail=detail,context=context_state,invoke=invoke,resolve=resolve,version=version,busy=lambda:bool(tasks),report=report,reset_followups=reset_followups)
