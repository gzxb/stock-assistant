"""Local browser fixture. Explicit execution only; synthetic account/model, no network."""
import asyncio
import json
import sys
from pathlib import Path
from fastapi.testclient import TestClient
import uvicorn
import app as application


def serve():
    folder=Path(sys.argv[1]).resolve();folder.mkdir(parents=True,exist_ok=True)
    logic_mode=len(sys.argv)>3 and sys.argv[3]=='logic'
    application.stock_quote=lambda code,market:dict(code=code,name='合成证券',price='10.00',previous_close='10',change_pct='0',source='离线验收',source_time=application.shanghai_now().isoformat(),retrieved_at=application.shanghai_now().isoformat())
    application.fund_quote=lambda code:dict(code=code,name='合成基金',unit_nav='1',nav_date=application.shanghai_now().date().isoformat(),source='离线验收')
    async def mock(config,messages):
        payload=json.loads(messages[-1]['content'])
        recent=payload['context']['recent_messages']
        user=next((m for m in reversed(recent) if m['role']=='user'),{})
        text=user.get('body','')
        from chat_protocol import contract,StructuredUnsupported
        if '格式不支持' in text and contract.get():raise StructuredUnsupported()
        if '模拟鉴权失败' in text:
            from model_errors import AnalysisRequestError
            raise AnalysisRequestError('模型服务返回 HTTP 401：密钥无效或鉴权失败',False)
        if '慢一点' in text:await asyncio.sleep(30)
        if 'tools' in payload:
            calls=[]
            if '预算比较' in text:
                if payload['round']==1:calls=[dict(tool='portfolio',arguments={}),dict(tool='report',arguments=dict(task_id='plan:browser-budget'))]
                elif payload['round']==2:
                    facts=payload['verified_facts'];cash=next(f['id'] for f in facts if f.get('category')=='cash');spend=next(f['id'] for f in facts if f.get('category')=='spending')
                    calls=[dict(tool='calculate',arguments=dict(operation='budget',operands=[cash,spend]))]
            elif '规划失败' in text:
                calls=[dict(tool='portfolio',arguments={})] if payload['round']==1 else [dict(tool='task',arguments={})]
            elif payload['round']==1:
                if '未完成原因' in text:calls=[dict(tool='portfolio',arguments={}),dict(tool='task',arguments=dict(task_id='plan:unknown'))]
                elif '提醒' in text:calls=[dict(tool='alert',arguments=dict(key='SZ|stock|000001',direction='above',threshold='12.34',enabled=True))]
                elif '记住' in text:calls=[dict(tool='remember',arguments=dict(kind='preference',text='保留底仓',source_message_id=user['id']))]
                elif '查询交易' in text:calls=[dict(tool='transactions',arguments={})]
                elif '刷新行情' in text:calls=[dict(tool='quote',arguments=dict(key='SZ|stock|000001'))]
                elif '完成后' in text:calls=[dict(tool='analyze',arguments={})]
                else:calls=[dict(tool='portfolio',arguments={})]
            return json.dumps(dict(calls=calls,ready=True)),'mock-browser'
        if '模拟限流' in text and not payload['context'].get('resume'):
            from model_errors import AnalysisRequestError
            raise AnalysisRequestError('模型服务返回 HTTP 429：额度不足或请求限流',True)
        if '预算比较' in text:
            fact=next(f for f in payload['verified_facts'] if f['label']=='预算缺口')
            return json.dumps(dict(conclusion='预算比较已完成',facts='所列预计支出对应缺口为[[fact:'+fact['id']+']]。',conditions='核对资料后再安排',risks='资金缺口不是投资收益',citations=payload['valid_citations']),ensure_ascii=False),'mock-browser'
        if '核验数值' in text:
            fact=next(f for f in payload['verified_facts'] if f['label']=='持仓总数')
            return json.dumps(dict(conclusion='持仓数量已核对',facts='当前持仓为[[fact:'+fact['id']+']]。',conditions='数量以本次查询为准',risks='身份核对不表示研究完整',citations=[fact['evidence_id']]),ensure_ascii=False),'mock-browser'
        return json.dumps(dict(conclusion='当前先核对持仓与复查条件',facts='事实和采用策略见本轮证据卡。',conditions='资料更新或提醒触发时再复查。',risks='缺少新研究时不直接形成交易方向。',citations=payload['valid_citations']),ensure_ascii=False),'mock-browser'
    application.request_analysis_model=mock
    app=application.create_app(folder)
    @app.post('/api/test/long-chat')
    async def seed_long_chat():
        # Explicit browser fixture only; this endpoint is never installed by create_app.
        import sqlite3
        from contextlib import closing
        sid='synthetic-long-chat'
        with closing(sqlite3.connect(folder/'app.db')) as c:
            c.execute('PRAGMA foreign_keys=ON')
            c.execute('DELETE FROM chat_sessions WHERE id=?',(sid,))
            c.execute("INSERT INTO chat_sessions VALUES (?,'portfolio',NULL,'长会话验收',NULL,'active',1,'2026-12-08','2026-12-08')",(sid,))
            for i in range(45):
                mid='fixture-user-'+str(i);rid='fixture-run-'+str(i)
                c.execute('INSERT INTO chat_messages VALUES (?,?,?,?,?,?,?)',(mid,sid,'user','历史问题 '+str(i),'completed',None,'2026-12-08T10:00:00+08:00'))
                c.execute('INSERT INTO chat_messages VALUES (?,?,?,?,?,?,?)',('fixture-answer-'+str(i),sid,'assistant','历史回答 '+str(i),'completed','offline-mock','2026-12-08T10:00:00+08:00'))
                c.execute("INSERT INTO chat_runs(id,session_id,request_id,user_message_id,status,input_version,model_profile_id,model_revision,created_at,finished_at) VALUES (?,?,?,?,'completed','v','current','v','2026-12-08T10:00:00+08:00','2026-12-08T10:00:00+08:00')",(rid,sid,rid,mid))
                c.execute("INSERT INTO chat_tool_calls(id,session_id,run_id,ordinal,plan_round,tool_name,tool_version,permission,arguments_summary,result_summary,input_version,status,created_at) VALUES (?,?,?,1,1,'history',1,'read','{}',?,'v','completed','2026-12-08T10:00:00+08:00')",('fixture-tool-'+str(i),sid,rid,json.dumps(dict(note='历史依据 '+str(i)),ensure_ascii=False)))
            c.commit()
        return dict(id=sid)
    seed_route=app.router.routes.pop()
    app.router.routes.insert(next(i for i,r in enumerate(app.router.routes) if getattr(r,'path',None)==''),seed_route)
    # Short synthetic task for verifying completion delivery without research I/O.
    import time
    fake_task={}
    async def launch(request):
        fake_task['started']=time.monotonic()
        return dict(id='browser-completion',status='queued')
    def task_result(record_id):
        if record_id!='browser-completion':raise ValueError('合成任务不存在')
        return dict(id=record_id,status='completed' if time.monotonic()-fake_task.get('started',0)>1 else 'analyzing',result_status='partial' if logic_mode else 'completed',
                    scope='portfolio',input={},result='合成结果：资料与条件仍需核对',requested_at=application.shanghai_now().isoformat())
    next(r for r in app.routes if getattr(r,'path',None)=='/api/analysis' and 'POST' in r.methods).endpoint=launch
    next(r for r in app.routes if getattr(r,'path',None)=='/api/analysis/{record_id}' and 'GET' in r.methods).endpoint=task_result
    next(r for r in app.routes if getattr(r,'path',None)=='/api/action-plans/{identity}' and 'GET' in r.methods).endpoint=lambda identity:dict(id=identity,status='completed',validity='valid',created_at=application.shanghai_now().isoformat(),calculation=dict(buy_spend='1000.11',fees='5.01'),stages=[])
    if logic_mode:
        now=application.shanghai_now().isoformat()
        weekly=dict(status='allocated',total='1000',execution_status='blocked',blocked_amount='1000',items=[dict(key='OTC|fund|000470',amount='1000',execution=dict(status='blocked',note='公开规则显示暂停申购；当前不能按此执行。',checked_at=now))])
        next(r for r in app.routes if getattr(r,'path',None)=='/api/action-plans/{identity}' and 'GET' in r.methods).endpoint=lambda identity,stamp=now:dict(id=identity,status='completed',validity='valid',created_at=stamp,execution_calculated_at=stamp,calculation=dict(buy_spend='100',remaining_cash='9900'),execution_calculation=dict(buy_spend='200',remaining_cash='9800',fund_weekly=weekly),stages=[])
    # No schedule, calendar refresh or public data background calls in browser fixtures.
    app.router.on_startup=[h for h in app.router.on_startup if h.__module__=='chat']
    client=TestClient(app)
    headers={'X-Stock-Client':'local-ui'}
    client.post('/api/model',json=dict(base_url='http://localhost:9999/v1',model='offline-mock',api_key=''),headers=headers)
    p=client.post('/api/portfolio/preview',json=dict(date='2026-12-01',cash='10000',positions=[dict(market='SZ',kind='stock',code='000001',name='合成证券',quantity='100',unit_cost='10')]),headers=headers).json()
    client.post('/api/portfolio/confirm',json=dict(token=p['token']),headers=headers)
    client.post('/api/fund-positions',json=dict(positions=[dict(code='00047'+str(i),name='合成基金'+str(i),units='100',total_cost='100',category='bond') for i in range(7)]),headers=headers)
    from trading_calendar import TradingCalendar
    import sqlite3
    from contextlib import closing
    now=application.shanghai_now();calendar=TradingCalendar()
    day=now.date().isoformat() if calendar.is_trading_day(now.date()) is True and now.hour>=16 else calendar.previous(now.date())
    candidate=dict(market='SZ',kind='stock',code='000003',name='合成候选',candidate=True,quantity='0',market_value='0',screen_eligible=True,industry='合成行业')
    with closing(sqlite3.connect(folder/'app.db')) as c:
        with c:c.execute("INSERT OR REPLACE INTO settings VALUES ('screen-result',?)",(json.dumps(dict(date=day,candidates=[candidate],universe_count=1,passed_initial=1,missing_count=0,excluded={},note='离线验收',explanation='合成候选')),))
    client.close()
    uvicorn.run(app,host='127.0.0.1',port=int(sys.argv[2]),log_level='warning')


if __name__=='__main__':serve()
