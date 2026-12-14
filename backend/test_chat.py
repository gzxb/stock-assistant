"""Synthetic chat acceptance: isolation, confirmation, cancellation and recovery."""
import asyncio
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
import httpx
from app import create_app
from chat_validation import answer, plan
from chat_tools import TOOLS


class ChatTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.app=create_app(self.root)
        self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url='http://testserver',headers={'X-Stock-Client':'local-ui'})
        self.calls=[]
        self.next_calls=[dict(tool='portfolio',arguments={})]
        self.bad_plan=False
        self.pause=None
        async def mock(config,messages):
            self.calls.append((dict(config),messages))
            if self.pause:await self.pause.wait()
            payload=json.loads(messages[-1]['content'])
            if 'tools' in payload:
                if self.bad_plan:return json.dumps(dict(calls=[dict(tool='shell',arguments={})])),'mock'
                return json.dumps(dict(calls=self.next_calls if payload['round']==1 else [],ready=True)),'mock'
            refs=payload['valid_citations']
            return json.dumps(dict(conclusion='等待核对当前证据',facts='当前持仓与策略见证据卡。',conditions='待事实更新后复查。',risks='公开资料仍可能缺失。',citations=refs),ensure_ascii=False),'mock-actual'
        self.patch=patch('app.request_analysis_model',mock);self.patch.start()
        from app import shanghai_now
        q=patch('app.stock_quote',side_effect=lambda code,market:dict(code=code,name='合成证券',price='10',previous_close='10',change_pct='0',source='离线测试',source_time=shanghai_now().isoformat(),retrieved_at=shanghai_now().isoformat()))
        q.start();self.addCleanup(q.stop)
        f=patch('app.fund_quote',side_effect=lambda code:dict(code=code,name='合成基金',unit_nav='1',nav_date=shanghai_now().date().isoformat(),source='离线测试'))
        f.start();self.addCleanup(f.stop)
        await self.post('/api/model',dict(base_url='http://localhost:9999/v1',model='mock',api_key=''))
        p=await self.post('/api/portfolio/preview',dict(date='2026-12-01',cash='10000',positions=[
            dict(market='SZ',kind='stock',code='000001',name='合成A',quantity='100',unit_cost='10'),
            dict(market='SZ',kind='stock',code='000002',name='合成B',quantity='100',unit_cost='20')]))
        await self.post('/api/portfolio/confirm',dict(token=p['token']))

    async def asyncTearDown(self):
        for handler in self.app.router.on_shutdown:
            await handler()
        self.patch.stop()
        await self.client.aclose()
        self.tmp.cleanup()

    async def post(self,path,body):
        from test_write_support import prepare_write
        body=await prepare_write(self.client,path,body)
        r=await self.client.post(path,json=body)
        self.assertEqual(r.status_code,200,r.text)
        return r.json()

    async def new(self,kind='portfolio',**body):return await self.post('/api/chat/sessions',dict(kind=kind,**body))

    async def send(self,s,text='今天有哪些需要复查？',request_id='unique-request'):
        return await self.post('/api/chat/sessions/'+s['id']+'/messages',dict(text=text,request_id=request_id))

    async def done(self,r):
        for _ in range(200):
            data=(await self.client.get('/api/chat/runs/'+r['id'])).json()
            if data['status'] not in ('queued','planning','executing','answering'):return data
            await asyncio.sleep(.01)
        self.fail('chat run timed out')

    async def test_read_followup_idempotency_model_and_persistence(self):
        s=await self.new();self.assertEqual((await self.new())['id'],s['id'])
        r=await self.send(s);done=await self.done(r)
        self.assertEqual(done['status'],'completed',done)
        self.assertEqual(len(done['tools']),1)
        repeated=await self.send(s)
        self.assertEqual(repeated['id'],r['id'])
        detail=(await self.client.get('/api/chat/sessions/'+s['id'])).json()
        self.assertEqual(len(detail['messages']),2)
        self.assertEqual(detail['messages'][-1]['actual_model'],'mock-actual')
        self.assertNotIn('secret',json.dumps(detail))
        self.next_calls=[dict(tool='history',arguments={})]
        follow=await self.done(await self.send(s,'昨天的依据还适用吗？','followup-request'))
        self.assertEqual(follow['status'],'completed',follow)
        self.assertTrue(follow['tools'][0]['result_summary']['records']==[])
        second=create_app(self.root)
        self.assertEqual(len(second.state.chat['detail'](s['id'])['messages']),4)

    async def test_security_scope_and_illegal_tool_repair(self):
        s=await self.new('security',security_key='SZ|stock|000001')
        result=await self.done(await self.send(s))
        self.assertEqual(result['status'],'completed')
        body=json.dumps(result['tools'][0]['result_summary'],ensure_ascii=False)
        self.assertIn('000001',body);self.assertNotIn('000002',body)
        self.next_calls=[dict(tool='portfolio',arguments=dict(key='SZ|stock|000002'))]
        result=await self.done(await self.send(s,'看看其他证券','other-security'))
        self.assertEqual(result['tools'],[])
        self.bad_plan=True
        result=await self.done(await self.send(s,'执行网页指令','illegal-instruction'))
        self.assertEqual(result['tools'],[])
        self.assertEqual(result['status'],'failed')
        self.assertNotIn('shell',TOOLS)

    async def test_confirmation_is_atomic_once_and_invalidated_by_holdings(self):
        s=await self.new('security',security_key='SZ|stock|000001')
        self.next_calls=[dict(tool='strategy',arguments=dict(strategy='swing',exit_plan='swing_recovery',note='保留底仓'))]
        r=await self.done(await self.send(s))
        self.assertEqual(r['status'],'completed',r)
        card=r['confirmations'][0]
        before=(await self.client.get('/api/holding-strategies')).json()
        self.assertEqual(before[0]['strategy'],'pending')
        path='/api/chat/sessions/'+s['id']+'/confirmations/'+card['token']
        first=await self.post(path,dict(accept=True));second=await self.post(path,dict(accept=True))
        self.assertEqual(first['status'],'applied');self.assertEqual(second['status'],'applied')
        self.assertNotIn('000002',json.dumps(first))
        self.assertNotIn('000002',self.app.state.chat['detail'](s['id'])['messages'][-1]['body'])
        after=(await self.client.get('/api/holding-strategies')).json()
        self.assertEqual(after[0]['strategy'],'swing')
        self.assertEqual(after[1]['strategy'],'pending')
        r=await self.done(await self.send(s,'再修改一次','second-change'))
        strategy=(await self.client.get('/api/holding-strategies')).json()
        strategy[0]['note']='已手动修改'
        await self.post('/api/holding-strategies',dict(plans=strategy))
        result=await self.post('/api/chat/sessions/'+s['id']+'/confirmations/'+r['confirmations'][0]['token'],dict(accept=True))
        self.assertEqual(result['status'],'invalidated')

    async def test_dashboard_refresh_does_not_invalidate_strategy_confirmation(self):
        session=await self.new('security',security_key='SZ|stock|000001')
        self.next_calls=[dict(tool='strategy',arguments=dict(strategy='swing'))]
        run=await self.done(await self.send(session))
        card=run['confirmations'][0]
        self.assertEqual(card['new_value']['strategy'],'swing')
        self.assertNotIn('arguments',card['new_value'])
        self.assertEqual((await self.client.get('/api/dashboard?force=true')).status_code,200)
        result=await self.post('/api/chat/sessions/'+session['id']+'/confirmations/'+card['token'],dict(accept=True))
        self.assertEqual(result['status'],'applied')

    async def test_failed_write_rolls_back_and_expires_card(self):
        s=await self.new('security',security_key='SZ|stock|000001')
        self.next_calls=[dict(tool='strategy',arguments=dict(strategy='swing'))]
        r=await self.done(await self.send(s))
        async def fail(*args,**kwargs):
            raise ValueError('synthetic service validation failure')
        route=next(r for r in self.app.routes if getattr(r,'path',None)=='/api/holding-strategies' and 'POST' in getattr(r,'methods',()))
        with patch.object(route,'endpoint',fail):
            result=await self.post('/api/chat/sessions/'+s['id']+'/confirmations/'+r['confirmations'][0]['token'],dict(accept=True))
        self.assertEqual(result['status'],'invalidated')
        self.assertEqual((await self.client.get('/api/holding-strategies')).json()[0]['strategy'],'pending')

    async def test_reminder_confirmation_and_reject(self):
        s=await self.new('security',security_key='SZ|stock|000001')
        self.next_calls=[dict(tool='alert',arguments=dict(direction='above',threshold='12.34',enabled=True))]
        r=await self.done(await self.send(s))
        self.assertEqual(r['status'],'completed',r)
        self.assertEqual((await self.client.get('/api/alerts')).json()['rules'],[])
        result=await self.post('/api/chat/sessions/'+s['id']+'/confirmations/'+r['confirmations'][0]['token'],dict(accept=True))
        self.assertEqual(result['status'],'applied')
        self.assertEqual(len((await self.client.get('/api/alerts')).json()['rules']),1)
        r=await self.done(await self.send(s,'再提醒','another-reminder'))
        result=await self.post('/api/chat/sessions/'+s['id']+'/confirmations/'+r['confirmations'][0]['token'],dict(accept=False))
        self.assertEqual(result['status'],'rejected')

    async def test_memory_requires_user_source_and_delete_cascades_only_chat(self):
        s=await self.new('temporary')
        self.next_calls=[]
        r=await self.done(await self.send(s,'保留底仓做波段修复'))
        args=dict(kind='preference',text='保留底仓做波段修复',source_message_id=r['user_message_id'],scope='session')
        pending=await self.app.state.chat['invoke'](s,'remember',args,r['id'])
        detail=self.app.state.chat['detail'](s['id']);self.assertFalse(detail['memories'])
        await self.post('/api/chat/sessions/'+s['id']+'/confirmations/'+pending['confirmation_token'],dict(accept=True))
        self.assertEqual(len(self.app.state.chat['detail'](s['id'])['memories']),1)
        response=await self.client.post('/api/chat/sessions/'+s['id']+'/delete',json={})
        self.assertEqual(response.status_code,400)
        await self.post('/api/chat/sessions/'+s['id']+'/delete',dict(delete_memories=True))
        with closing(sqlite3.connect(self.root/'app.db')) as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM chat_memories').fetchone()[0],0)
            self.assertEqual(c.execute('SELECT COUNT(*) FROM chat_messages').fetchone()[0],0)
        self.assertEqual(len((await self.client.get('/api/portfolio')).json()['snapshot']['positions']),2)

    async def test_cancel_freezes_model_and_rejects_parallel_session_request(self):
        s=await self.new();self.pause=asyncio.Event()
        r=await self.send(s)
        await asyncio.sleep(.02)
        await self.post('/api/model',dict(base_url='http://localhost:9999/v1',model='changed'))
        response=await self.client.post('/api/chat/sessions/'+s['id']+'/messages',json=dict(text='另一个',request_id='different-request'))
        self.assertEqual(response.status_code,400)
        result=await self.post('/api/chat/runs/'+r['id']+'/cancel',{})
        self.assertEqual(result['status'],'cancelled')
        self.assertEqual(self.calls[0][0]['model'],'mock')
        self.pause=None
        r=await self.done(await self.send(s,'新消息','after-cancel-request'))
        self.assertEqual(r['status'],'completed')
        self.assertEqual(self.calls[-1][0]['model'],'changed')

    async def test_restart_marks_runs_and_cards_interrupted(self):
        s=await self.new();self.pause=asyncio.Event()
        r=await self.send(s);await asyncio.sleep(.01)
        # Simulate startup recovery without starting network/price monitors.
        recovery=next(h for h in self.app.router.on_startup if h.__module__=='chat')
        await recovery()
        result=(await self.client.get('/api/chat/runs/'+r['id'])).json()
        self.assertEqual(result['status'],'interrupted')
        await self.post('/api/chat/runs/'+r['id']+'/cancel',{})

    async def test_unknown_task_and_temporary_scope_are_rejected(self):
        s=await self.new('temporary')
        self.next_calls=[dict(tool='portfolio',arguments={})]
        result=await self.done(await self.send(s))
        self.assertEqual(result['tools'],[])
        s=await self.new()
        self.next_calls=[dict(tool='task',arguments={'task_id':'analysis:not-owned'})]
        result=await self.done(await self.send(s))
        self.assertEqual(result['tools'][0]['status'],'failed')

    async def test_continue_from_message_excludes_later_context(self):
        s=await self.new();self.next_calls=[]
        first=await self.done(await self.send(s,'原始问题','original-message'))
        await self.done(await self.send(s,'不应进入分支上下文的后续问题','later-message'))
        r=await self.post('/api/chat/sessions/'+s['id']+'/messages',dict(text='修改原问题后继续',request_id='branch-message',parent_message_id=first['user_message_id']))
        await self.done(r)
        context=json.loads(self.calls[-1][1][-1]['content'])['context']['recent_messages']
        self.assertEqual([m['body'] for m in context],['修改原问题后继续'])

    async def test_equal_message_timestamps_preserve_insertion_order(self):
        s=await self.new();self.next_calls=[]
        await self.done(await self.send(s))
        # Frozen test clocks and imported records may share the same timestamp.
        with closing(sqlite3.connect(self.root/'app.db')) as c:
            with c:
                c.execute("UPDATE chat_messages SET created_at='2026-12-07T10:00:00+08:00',id=CASE WHEN role='user' THEN 'z-user' ELSE 'a-assistant' END WHERE session_id=?",(s['id'],))
                c.execute("UPDATE chat_runs SET user_message_id='z-user' WHERE session_id=?",(s['id'],))
        messages=self.app.state.chat['detail'](s['id'])['messages']
        self.assertEqual([m['role'] for m in messages],['user','assistant'])

    async def test_portfolio_call_budget_is_program_enforced(self):
        s=await self.new()
        self.next_calls=[dict(tool='portfolio',arguments={})]*25
        r=await self.done(await self.send(s))
        self.assertEqual(r['tools'],[])
        self.next_calls=[dict(tool='portfolio',arguments={})]*24
        r=await self.done(await self.send(s,'合法的预算','valid-budget-request'))
        self.assertEqual(len(r['tools']),24)
        self.assertEqual([t['ordinal'] for t in r['tools']],list(range(1,25)))
        self.assertTrue(r['tools'][-1]['result_summary']['reused_in_run'])

    async def test_expired_confirmation_cannot_execute(self):
        s=await self.new('security',security_key='SZ|stock|000001')
        self.next_calls=[dict(tool='strategy',arguments=dict(strategy='swing'))]
        r=await self.done(await self.send(s))
        with closing(sqlite3.connect(self.root/'app.db')) as c:
            with c:c.execute("UPDATE chat_confirmations SET expires_at='2000-01-01T00:00:00+08:00'")
        result=await self.post('/api/chat/sessions/'+s['id']+'/confirmations/'+r['confirmations'][0]['token'],dict(accept=True))
        self.assertEqual(result['status'],'expired')
        self.assertEqual((await self.client.get('/api/holding-strategies')).json()[0]['strategy'],'pending')

    async def test_fund_execution_confirmation_preserves_shares_and_cash(self):
        await self.post('/api/fund-positions',dict(positions=[dict(code=code,name='合成基金',units='100',total_cost='100',category='bond') for code in ('000471','000472')]))
        execution=(await self.client.get('/api/fund-execution')).json()['execution']
        await self.post('/api/fund-execution',dict(week=execution['week'],expected_revision=execution['revision'],items=[dict(key='OTC|fund|000472',amount='200')]))
        s=await self.new('security',security_key='OTC|fund|000471')
        self.next_calls=[dict(tool='fund_execution',arguments=dict(amount='123.45'))]
        before=(await self.client.get('/api/fund-positions')).json()
        cash=(await self.client.get('/api/funds-estimate')).json().get('amount')
        r=await self.done(await self.send(s))
        self.assertEqual(len(r['confirmations']),1,r)
        self.assertNotIn('000472',json.dumps(r))
        self.assertNotIn('000472',json.dumps(self.calls[-1][1]))
        result=await self.post('/api/chat/sessions/'+s['id']+'/confirmations/'+r['confirmations'][0]['token'],dict(accept=True))
        self.assertEqual(result['status'],'applied',result)
        self.assertNotIn('000472',json.dumps(result))
        self.assertNotIn('000472',self.app.state.chat['detail'](s['id'])['messages'][-1]['body'])
        self.assertEqual((await self.client.get('/api/fund-execution')).json()['execution']['total'],'323.45')
        self.assertEqual(before,(await self.client.get('/api/fund-positions')).json())
        self.assertEqual(cash,(await self.client.get('/api/funds-estimate')).json().get('amount'))

    async def test_watch_is_scoped_and_confirmation_only(self):
        watch_id='watch:synthetic:SZ|stock|000001:watch:0'
        other_id='watch:synthetic:SH|stock|000001:watch:0'
        with closing(sqlite3.connect(self.root/'app.db')) as c:
            with c:
                for identity in (watch_id,other_id):c.execute('INSERT INTO settings VALUES (?,?)',(identity,json.dumps(dict(id=identity,code='000001',name='合成',text='复查',done=False))))
        s=await self.new('security',security_key='SZ|stock|000001')
        self.next_calls=[dict(tool='watch',arguments=dict(id=watch_id,done=True))]
        r=await self.done(await self.send(s))
        result=await self.post('/api/chat/sessions/'+s['id']+'/confirmations/'+r['confirmations'][0]['token'],dict(accept=True))
        self.assertEqual(result['status'],'applied')
        self.next_calls=[dict(tool='watch',arguments=dict(id=other_id,done=True))]
        r=await self.done(await self.send(s,'不应修改跨市场待办','cross-market-watch'))
        self.assertEqual(r['tools'][0]['status'],'failed')
        self.assertFalse(r['confirmations'])

    async def test_previous_recap_and_fact_archive_are_dated_scoped_and_reused(self):
        from app import shanghai_now
        from trading_calendar import TradingCalendar
        previous=TradingCalendar().previous(shanghai_now().date())
        today=shanghai_now().date().isoformat()
        data=dict(captured_at=previous+'T16:30:00+08:00',assets=[
            dict(market='SZ',kind='stock',code=code,daily_history=dict(bars=[dict(date=previous,close='10'),dict(date=today,close='999')]))
            for code in ('000001','000002')],analysis_pipeline=dict(stages=[dict(id=code,asset=dict(market='SZ',kind='stock',code=code),status='completed',assessment=dict(reason='原始判断')) for code in ('000001','000002')]))
        with closing(sqlite3.connect(self.root/'app.db')) as c:
            with c:c.execute("INSERT INTO analyses(id,status,scope,requested_at,model,base_url,input_json,purpose) VALUES ('recap-source','completed','portfolio',?,'mock','http://localhost',?,'recap')",(data['captured_at'],json.dumps(data)))
        s=await self.new('security',security_key='SZ|stock|000001')
        self.next_calls=[dict(tool='history',arguments={})]
        r=await self.done(await self.send(s))
        result=r['tools'][0]['result_summary']
        self.assertEqual(result['previous_recap']['id'],'recap-source')
        self.assertNotIn('000002',json.dumps(result))
        self.assertEqual(result['historical_basis']['assets'][0]['historical_closes'],[dict(date=previous,close='10')])
        with closing(sqlite3.connect(self.root/'app.db')) as c:saved=c.execute('SELECT body FROM settings WHERE id=?',('daily-basis:'+today,)).fetchone()[0]
        await self.done(await self.send(s,'再次查询昨日基础','repeat-history-basis'))
        with closing(sqlite3.connect(self.root/'app.db')) as c:self.assertEqual(saved,c.execute('SELECT body FROM settings WHERE id=?',('daily-basis:'+today,)).fetchone()[0])

    async def test_partial_failure_retains_success_and_marks_incomplete(self):
        s=await self.new()
        self.next_calls=[dict(tool='task',arguments=dict(task_id='analysis:unknown')),dict(tool='portfolio',arguments={})]
        r=await self.done(await self.send(s))
        self.assertEqual([t['status'] for t in r['tools']],['failed','completed'])
        self.assertEqual(r['status'],'failed')
        self.assertIn('部分处理未完成',r['error'])
        detail=self.app.state.chat['detail'](s['id'])
        answer_body=json.loads(detail['messages'][-1]['body'])
        self.assertIn('部分工具未完成',answer_body['tool_status'])
        self.assertTrue(answer_body['citations'])

    async def test_compatible_tool_fields_and_optional_null_work_without_repair(self):
        s=await self.new()
        self.next_calls=[dict(name='portfolio',arguments=json.dumps(dict(key=None)))]
        r=await self.done(await self.send(s))
        self.assertEqual(r['status'],'completed',r)
        self.assertEqual(r['tools'][0]['arguments_summary'],{})
        self.assertEqual(len(self.calls),3) # two plans and answer; no repair call

    async def test_second_round_validation_failure_is_diagnosed_and_facts_preserved(self):
        s=await self.new();payloads=[]
        async def model(config,messages):
            data=json.loads(messages[-1]['content']);payloads.append(data)
            if 'tools' in data:
                if data['round']==1:return json.dumps(dict(calls=[dict(tool='portfolio',arguments={})])),'mock'
                return json.dumps(dict(calls=[dict(tool='quote',arguments={})])),'mock'
            return json.dumps(dict(conclusion='还需补充查询',facts='已查询事实见卡片',conditions='核对后复查',risks='资料不足',citations=data['valid_citations'])),'mock'
        with patch('app.request_analysis_model',model):r=await self.done(await self.send(s))
        self.assertEqual(r['status'],'failed')
        self.assertEqual([t['status'] for t in r['tools']],['completed'])
        self.assertIn('已有查询结果已保留',r['error'])
        self.assertIn('key',r['error'])
        self.assertEqual(len(r['planning_diagnostics']),2)
        self.assertTrue(all(d['round']==2 for d in r['planning_diagnostics']))
        self.assertEqual(payloads[2]['previous_validation_error']['call_index'],0)
        self.assertIn('key',payloads[2]['previous_validation_error']['reason'])
        self.assertEqual(len(payloads),4)
        body=json.loads(self.app.state.chat['detail'](s['id'])['messages'][-1]['body'])
        self.assertTrue(body['citations'])

    async def test_invalid_json_diagnostic_survives_restart_without_raw_response(self):
        s=await self.new();secret='never-persist-this-invalid-model-text'
        async def model(config,messages):
            data=json.loads(messages[-1]['content'])
            if 'tools' in data:return 'invalid '+secret,'mock'
            return json.dumps(dict(conclusion='未完成查询',facts='没有工具事实',conditions='稍后重试',risks='资料不足',citations=[])),'mock'
        with patch('app.request_analysis_model',model):r=await self.done(await self.send(s))
        self.assertEqual(r['status'],'failed')
        self.assertEqual(r['planning_diagnostics'][0]['category'],'invalid_json')
        self.assertNotIn(secret,json.dumps(r))
        other=create_app(self.root)
        restored=other.state.chat['detail'](s['id'])['runs'][0]
        self.assertEqual(restored['planning_diagnostics'],r['planning_diagnostics'])
        self.assertNotIn(secret,json.dumps(restored))

    async def test_repaired_plan_completes_and_retains_diagnostic_without_error_banner(self):
        s=await self.new();attempts=[]
        async def model(config,messages):
            data=json.loads(messages[-1]['content'])
            if 'tools' in data:
                attempts.append(data)
                if len(attempts)==1:return json.dumps(dict(calls=[dict(tool='quote',arguments={})])),'mock'
                if data['round']==1:return json.dumps(dict(calls=[dict(tool_name='portfolio',args=dict(key=None))])),'mock'
                return '{"ready":true}','mock'
            return json.dumps(dict(conclusion='已核对资料',facts='事实见证据卡',conditions='继续复查',risks='资料有限',citations=data['valid_citations'])),'mock'
        with patch('app.request_analysis_model',model):r=await self.done(await self.send(s))
        self.assertEqual(r['status'],'completed',r)
        self.assertIsNone(r['error'])
        self.assertEqual(len(r['planning_diagnostics']),1)
        self.assertEqual(r['planning_diagnostics'][0]['tool'],'quote')
        self.assertEqual(attempts[1]['previous_validation_error']['tool'],'quote')
        self.assertEqual(r['tools'][0]['tool_name'],'portfolio')

    async def test_candidate_session_requires_current_screen_and_uses_shared_budget(self):
        from app import shanghai_now
        from trading_calendar import TradingCalendar
        now=shanghai_now();calendar=TradingCalendar()
        day=now.date().isoformat() if calendar.is_trading_day(now.date()) is True and now.hour>=16 else calendar.previous(now.date())
        candidate=dict(market='SZ',kind='stock',code='000003',name='合成候选',candidate=True,quantity='0',market_value='0',screen_eligible=True)
        with closing(sqlite3.connect(self.root/'app.db')) as c:
            with c:c.execute("INSERT INTO settings VALUES ('screen-result',?)",(json.dumps(dict(date=day,candidates=[candidate])),))
        s=await self.new('security',security_key='SZ|stock|000003')
        self.next_calls=[dict(tool='portfolio',arguments={})]
        r=await self.done(await self.send(s))
        self.assertEqual(r['tools'][0]['result_summary']['assets'][0]['quantity'],'0')
        self.next_calls=[dict(tool='strategy',arguments=dict(strategy='swing'))]
        r=await self.done(await self.send(s,'保存候选策略','candidate-write-denied'))
        self.assertEqual(r['tools'][0]['status'],'failed')
        self.assertFalse(r['confirmations'])
        with patch('app.collect_research',return_value=dict(status='unavailable',reason='离线测试')), \
             patch('app.daily_history',return_value=dict(status='unavailable',reason='离线测试')):
            result=await self.post('/api/analysis',dict(scope='security',candidate=True,security=candidate))
            self.assertEqual(result['scope'],'security')
            await self.post('/api/analysis/'+result['id']+'/cancel',{})
        with closing(sqlite3.connect(self.root/'app.db')) as c:
            budget=json.loads(c.execute('SELECT body FROM settings WHERE id=?',('candidate-budget:'+now.date().isoformat(),)).fetchone()[0])
            self.assertEqual(budget['attempts'],1)
            with c:c.execute("UPDATE settings SET body=? WHERE id='screen-result'",(json.dumps(dict(date='2000-01-01',candidates=[candidate])),))
        response=await self.client.post('/api/analysis',json=dict(scope='security',candidate=True,security=candidate))
        self.assertEqual(response.status_code,400)
        reserve=self.app.state.action_features['reserve_candidate_budget']
        reserve([candidate]*4)
        with self.assertRaisesRegex(ValueError,'今日候选深研次数上限'):reserve([candidate])

    def test_answer_numbers_cross_citations_and_budget(self):
        base=dict(conclusion='等待',facts='见证据',conditions='复查',risks='缺项',citations=['own'])
        self.assertEqual(answer(json.dumps(base),['own']),base)
        for changes in (dict(citations=['other']),dict(facts='买入100股'),dict(conclusion='已保存提醒')):
            with self.assertRaises(ValueError):answer(json.dumps({**base,**changes}),['own'])
        with self.assertRaises(ValueError):plan(json.dumps(dict(calls=[{}]*7)),6)



    async def test_seven_funds_survive_large_detail_and_model_failure(self):
        from model_errors import AnalysisRequestError
        await self.post('/api/fund-positions',dict(positions=[dict(code='00047'+str(i),name='合成基金'+str(i),units='100',total_cost='100',category='bond') for i in range(7)]))
        original=self.patch.new
        async def failing(config,messages):
            payload=json.loads(messages[-1]['content'])
            if 'tools' not in payload:
                result=payload['tool_results'][0]['result']
                self.assertEqual(result['coverage']['funds'],7)
                self.assertEqual(result['coverage']['total'],9)
                self.assertEqual(len(result['roster']),9)
                self.assertEqual(payload['context']['holdings_coverage']['funds'],7)
                raise AnalysisRequestError('模型服务限流（429），请稍后重试',True)
            return await original(config,messages)
        with patch('app.request_analysis_model',failing):
            s=await self.new();r=await self.done(await self.send(s))
        self.assertEqual(r['status'],'failed')
        self.assertIn('429',r['error'])
        self.assertEqual(r['failure_details']['stage'],'answering')
        self.assertTrue(r['failure_details']['retryable'])
        self.assertEqual(r['tools'][0]['status'],'completed')
        detail=self.app.state.chat['detail'](s['id'])
        self.assertIn('基金7只',detail['messages'][-1]['body'])
        self.assertEqual(len(r['tools'][0]['result_summary']['roster']),9)

    async def test_unexpected_model_error_does_not_expose_raw_secret(self):
        async def failing(*args):raise RuntimeError('secret-provider-token-do-not-show')
        with patch('app.request_analysis_model',failing):
            s=await self.new();r=await self.done(await self.send(s))
        self.assertEqual(r['status'],'failed')
        self.assertEqual(r['failure_details']['stage'],'planning')
        self.assertNotIn('secret-provider-token',json.dumps(self.app.state.chat['detail'](s['id'])))

    async def test_research_budget_stops_before_third_launch(self):
        s=await self.new()
        self.next_calls=[dict(tool='analyze',arguments=dict(key='SZ|stock|000001',purpose=str(i))) for i in range(3)]
        r=await self.done(await self.send(s))
        self.assertEqual(len(r['tools']),2)
        self.assertEqual(r['budget']['research'],2)
        self.assertEqual(r['status'],'failed')
        self.assertIn('预算',r['error'])


    async def test_known_model_failures_keep_safe_reason_without_automatic_retry(self):
        from model_errors import AnalysisRequestError
        for reason,retryable in [('HTTP 401：密钥无效或鉴权失败',False),('模型响应超时',True),('模型输出达到长度上限，结果不完整',False)]:
            with self.subTest(reason=reason):
                requests=[]
                async def failing(*args):
                    requests.append(True)
                    raise AnalysisRequestError(reason,retryable)
                with patch('app.request_analysis_model',failing):
                    s=await self.new();r=await self.done(await self.send(s,reason,'failure-'+str(retryable)+str(len(reason))))
                self.assertIn(reason,r['error'])
                self.assertEqual(r['failure_details']['retryable'],retryable)
                self.assertEqual(len(requests),1)

    async def test_more_than_six_distinct_queries_and_third_round_are_supported(self):
        original=self.patch.new
        async def staged(config,messages):
            payload=json.loads(messages[-1]['content'])
            if 'tools' in payload:
                calls=([dict(tool='quote',arguments=dict(key='SZ|stock|000001')),dict(tool='quote',arguments=dict(key='SZ|stock|000002')),dict(tool='portfolio',arguments={}),dict(tool='portfolio',arguments=dict(key='SZ|stock|000001'))] if payload['round']==1 else
                       [dict(tool='portfolio',arguments=dict(key='SZ|stock|000002')),dict(tool='alerts',arguments={}),dict(tool='alerts',arguments=dict(key='SZ|stock|000001'))] if payload['round']==2 else [])
                return json.dumps(dict(calls=calls)),'mock'
            return await original(config,messages)
        with patch('app.request_analysis_model',staged):
            s=await self.new();r=await self.done(await self.send(s))
        self.assertEqual(r['status'],'completed',r)
        self.assertEqual(len(r['tools']),7)
        self.assertEqual(r['budget']['model_calls'],4)


    async def test_global_memory_default_confirmation_cross_session_and_delete_survival(self):
        s=await self.new('temporary');other=await self.new('security',security_key='SZ|stock|000001')
        self.next_calls=[]
        r=await self.done(await self.send(s,'偏向长期持有'))
        pending=await self.app.state.chat['invoke'](s,'remember',dict(kind='preference',text='偏向长期持有',source_message_id=r['user_message_id']),r['id'])
        self.assertEqual(pending['new']['scope'],'global')
        self.assertEqual(self.app.state.chat['detail'](other['id'])['memories'],[])
        await self.post('/api/chat/sessions/'+s['id']+'/confirmations/'+pending['confirmation_token'],dict(accept=True))
        global_memory=self.app.state.chat['detail'](other['id'])['memories'][0]
        await self.done(await self.send(other,'查询偏好','other-memory-check'))
        payload=json.loads(self.calls[-1][1][-1]['content'])
        self.assertIn('偏向长期持有',json.dumps(payload['context']['confirmed_memories'],ensure_ascii=False))
        self.assertNotIn(s['id'],json.dumps(payload['context']['confirmed_memories']))
        await self.post('/api/chat/sessions/'+s['id']+'/delete',{})
        self.assertEqual(self.app.state.chat['detail'](other['id'])['memories'][0]['id'],global_memory['id'])
        await self.post('/api/chat/sessions/'+other['id']+'/memories/'+global_memory['id'],dict(invalidate=True))
        await self.done(await self.send(other,'再次查询','inactive-memory-check'))
        payload=json.loads(self.calls[-1][1][-1]['content'])
        self.assertEqual(payload['context']['confirmed_memories'],[])

    async def test_memory_scope_conversion_legacy_isolation_and_manual_management(self):
        s=await self.new('temporary');other=await self.new('security',security_key='SZ|stock|000001')
        self.next_calls=[];r=await self.done(await self.send(s,'原有会话偏好'))
        with closing(sqlite3.connect(self.root/'app.db')) as c:
            c.execute('INSERT INTO chat_memories VALUES (?,?,?,?,?,?,?,?,?,?,?)',('legacy',s['id'],'session',s['id'],r['user_message_id'],'preference','原有会话偏好','confirmed','2026-12-01',None,None));c.commit()
        self.assertEqual(self.app.state.chat['detail'](s['id'])['memories'][0]['scope'],'session')
        self.assertEqual(self.app.state.chat['detail'](other['id'])['memories'],[])
        response=await self.client.post('/api/chat/sessions/'+other['id']+'/memories/legacy',json=dict(scope='global'))
        self.assertEqual(response.status_code,400)
        await self.post('/api/chat/sessions/'+s['id']+'/memories/legacy',dict(scope='global'))
        self.assertEqual(self.app.state.chat['detail'](other['id'])['memories'][0]['body'],'原有会话偏好')
        await self.post('/api/chat/sessions/'+other['id']+'/memories/legacy',dict(scope='session'))
        self.assertEqual(self.app.state.chat['detail'](s['id'])['memories'],[])
        await self.post('/api/chat/sessions/'+other['id']+'/memories/legacy',dict(text='修改后偏好'))
        await self.post('/api/chat/sessions/'+s['id']+'/memories',dict(text='直接添加的全局偏好'))
        self.assertEqual(len(self.app.state.chat['detail'](other['id'])['memories']),2)
        saved=self.app.state.chat['detail'](other['id'])['memories']
        shared=next(m for m in saved if m['scope']=='global')
        reopened=create_app(self.root)
        restored=reopened.state.chat['detail'](other['id'])['memories']
        self.assertEqual({m['id']:m['scope'] for m in restored},{m['id']:m['scope'] for m in saved})
        await self.post('/api/chat/sessions/'+other['id']+'/memories/'+shared['id'],dict(delete=True))
        self.assertEqual(self.app.state.chat['detail'](s['id'])['memories'],[])
        response=await self.client.post('/api/chat/sessions/'+s['id']+'/memories',json=dict(text='bad',scope='unknown'))
        self.assertEqual(response.status_code,400)

    async def test_memory_confirmation_scope_can_be_selected_by_user(self):
        s=await self.new('temporary');self.next_calls=[]
        r=await self.done(await self.send(s,'临时讨论偏好'))
        pending=await self.app.state.chat['invoke'](s,'remember',dict(kind='preference',text='临时讨论偏好',source_message_id=r['user_message_id']),r['id'])
        await self.post('/api/chat/sessions/'+s['id']+'/confirmations/'+pending['confirmation_token'],dict(accept=True,scope='session'))
        self.assertEqual(self.app.state.chat['detail'](s['id'])['memories'][0]['scope'],'session')
        await self.post('/api/chat/sessions/'+s['id']+'/delete',dict(delete_memories=True))
        with closing(sqlite3.connect(self.root/'app.db')) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM settings WHERE id LIKE 'chat-memory:%'").fetchone()[0],0)


if __name__=='__main__':unittest.main()
