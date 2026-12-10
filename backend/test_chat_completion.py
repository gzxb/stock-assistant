"""Completion regressions: resumes, task delivery, read-only ledger and sources."""
import asyncio
import json
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch
import test_chat
from model_errors import AnalysisRequestError
from chat_context import context


class CompletionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f=test_chat.ChatTests();await self.f.asyncSetUp()
        self.addCleanup(self.f.doCleanups)

    async def asyncTearDown(self):await self.f.asyncTearDown()

    async def test_answer_retry_uses_one_model_call_and_reuses_queries(self):
        f=self.f;s=await f.new();original=f.patch.new
        async def failing(config,messages):
            if 'tools' not in json.loads(messages[-1]['content']):raise AnalysisRequestError('HTTP 429',True)
            return await original(config,messages)
        with patch('app.request_analysis_model',failing):r=await f.done(await f.send(s))
        count=len(f.calls)
        request=dict(request_id='resume-answer-request')
        run=await f.post('/api/chat/runs/'+r['id']+'/retry',request)
        repeated=await f.post('/api/chat/runs/'+r['id']+'/retry',request)
        self.assertEqual(run['id'],repeated['id'])
        resumed=await f.done(run)
        self.assertEqual(resumed['status'],'completed',resumed)
        self.assertEqual(len(f.calls)-count,1)
        self.assertEqual(resumed['statistics']['reuse_hits'],1)
        self.assertEqual(resumed['retry_of'],r['id'])
        self.assertEqual(resumed['tools'],[])
        self.assertEqual(resumed['reused_tools'][0]['id'],r['tools'][0]['id'])
        reply=json.loads(f.app.state.chat['detail'](s['id'])['messages'][-1]['body'])
        self.assertEqual(reply['tool_status'],'已复用成功工具结果，本轮未发起新查询')
        self.assertTrue(reply['context_sources']['evidence_ids'])

    async def test_changed_account_rereads_instead_of_reusing_stale_facts(self):
        f=self.f;s=await f.new();original=f.patch.new
        async def failing(config,messages):
            if 'tools' not in json.loads(messages[-1]['content']):raise AnalysisRequestError('timeout',True)
            return await original(config,messages)
        with patch('app.request_analysis_model',failing):r=await f.done(await f.send(s))
        await f.post('/api/funds-estimate',dict(amount='1234'))
        resumed=await f.done(await f.post('/api/chat/runs/'+r['id']+'/retry',dict(request_id='resume-changed-input')))
        self.assertEqual(resumed['status'],'completed',resumed)
        self.assertNotIn('reused_from_run',resumed['tools'][0]['result_summary'])
        self.assertIn('1234',json.dumps(resumed['tools'][0]['result_summary']))

    async def test_failed_tool_resume_keeps_success_and_retries_only_failure(self):
        f=self.f;s=await f.new();attempts=[]
        route=next(r for r in f.app.routes if getattr(r,'path',None)=='/api/alerts' and 'GET' in r.methods)
        original=route.endpoint
        def flaky():
            attempts.append(True)
            if len(attempts)==1:raise ValueError('合成临时失败')
            return original()
        route.endpoint=flaky
        f.next_calls=[dict(tool='portfolio',arguments={}),dict(tool='alerts',arguments={})]
        r=await f.done(await f.send(s))
        self.assertEqual(r['status'],'failed')
        f.next_calls=[]
        resumed=await f.done(await f.post('/api/chat/runs/'+r['id']+'/retry',dict(request_id='resume-partial-tools')))
        self.assertEqual(resumed['status'],'completed',resumed)
        self.assertEqual([t['tool_name'] for t in resumed['tools']],['alerts'])
        self.assertEqual([t['tool_name'] for t in resumed['reused_tools']],['portfolio'])
        self.assertEqual(len(attempts),2)

    async def test_resume_reuses_confirmation_instead_of_preparing_it_twice(self):
        f=self.f;s=await f.new();original=f.patch.new
        async def failing(config,messages):
            data=json.loads(messages[-1]['content'])
            if 'tools' in data and data['round']==1:
                user=next(m for m in reversed(data['context']['recent_messages']) if m['role']=='user')
                return json.dumps(dict(calls=[dict(tool='remember',arguments=dict(kind='preference',text='偏向长期',source_message_id=user['id']))])),'mock'
            if 'tools' not in data:raise AnalysisRequestError('HTTP 429',True)
            return await original(config,messages)
        with patch('app.request_analysis_model',failing):r=await f.done(await f.send(s,'偏向长期'))
        token=r['confirmations'][0]['token']
        resumed=await f.done(await f.post('/api/chat/runs/'+r['id']+'/retry',dict(request_id='resume-existing-confirmation')))
        self.assertEqual(resumed['status'],'completed',resumed)
        self.assertEqual([c['token'] for c in resumed['confirmations']],[token])
        with closing(sqlite3.connect(f.root/'app.db')) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM chat_confirmations').fetchone()[0],1)
            self.assertEqual(c.execute('SELECT count(*) FROM chat_memories').fetchone()[0],0)

    async def test_ledger_filters_paginates_and_keeps_decimal_and_security_scope(self):
        f=self.f
        events=[dict(date='2026-12-02',market='SZ',kind='stock',code=code,name='合成',action='buy',quantity='100',amount='1000.01',fee='5.01',tax='0.01') for code in ('000001','000002')]
        with closing(sqlite3.connect(f.root/'app.db')) as c:
            c.executemany('INSERT INTO transactions VALUES (?,?)',[(str(i),json.dumps(e)) for i,e in enumerate(events)]);c.commit()
        s=await f.new('security',security_key='SZ|stock|000001')
        f.next_calls=[dict(tool='transactions',arguments=dict(start_date='2026-12-01',limit=1))]
        r=await f.done(await f.send(s))
        result=r['tools'][0]['result_summary']
        self.assertEqual(result['total_records'],1)
        self.assertEqual(result['totals']['net_cash_change'],'-1005.03')
        self.assertNotIn('000002',json.dumps(result))
        self.assertEqual(result['transactions'][0]['amount'],'1000.01')
        f.next_calls=[dict(tool='transactions',arguments=dict(key='SZ|stock|000002'))]
        denied=await f.done(await f.send(s,'跨证券拒绝','cross-security-ledger'))
        self.assertEqual(denied['tools'],[])
        with closing(sqlite3.connect(f.root/'app.db')) as c:self.assertEqual(c.execute('SELECT count(*) FROM transactions').fetchone()[0],2)

    async def test_task_completion_is_delivered_once_and_explained_without_relaunch(self):
        f=self.f;s=await f.new();state={'status':'queued'};launches=[]
        create=next(r for r in f.app.routes if getattr(r,'path',None)=='/api/analysis' and 'POST' in r.methods)
        read=next(r for r in f.app.routes if getattr(r,'path',None)=='/api/analysis/{record_id}' and 'GET' in r.methods)
        async def start(request):launches.append(True);return dict(id='synthetic-task',status='queued')
        def result(record_id):return dict(id=record_id,status=state['status'],scope='portfolio',input={},result='合成研究完成',requested_at='2026-12-08')
        create.endpoint=start;read.endpoint=result
        f.next_calls=[dict(tool='analyze',arguments={})]
        r=await f.done(await f.send(s))
        self.assertEqual(r['status'],'completed',r)
        state['status']='completed'
        for _ in range(60):
            d=f.app.state.chat['detail'](s['id'])
            if any('task_update' in m['body'] for m in d['messages']):break
            await asyncio.sleep(.05)
        notices=[m for m in d['messages'] if 'task_update' in m['body']]
        self.assertEqual(len(notices),1)
        self.assertEqual(d['linked_tasks'][0]['status'],'completed')
        calls=len(f.calls)
        run=await f.post('/api/chat/sessions/'+s['id']+'/messages',dict(text='解释结果',request_id='explain-synthetic-task',report_task_id='analysis:synthetic-task',answer_only=True))
        explained=await f.done(run)
        self.assertEqual(explained['status'],'completed',explained)
        self.assertEqual(len(f.calls)-calls,1)
        self.assertEqual(launches,[True])
        self.assertEqual(explained['tools'][0]['tool_name'],'report')

    def test_relevant_old_discussion_and_exact_memory_sources(self):
        messages=[dict(id=str(i),role='user',body='其他讨论',status='completed') for i in range(30)]
        messages[0]['body']='汇顶科技的回本退出条件是什么'
        messages[-1]['body']='继续讨论汇顶科技的退出条件'
        memories=[dict(id='m'+str(i),body='长期偏好'*100,scope='global',kind='preference') for i in range(30)]
        result=context(messages,memories,dict(id='s',kind='portfolio'))
        self.assertIn('0',[m['id'] for m in result['retrieved_discussions']])
        self.assertEqual(result['selection']['memory_ids'],[m['id'] for m in result['confirmed_memories']])
        self.assertGreater(result['selection']['omitted_memory_count'],0)
        self.assertEqual(result['selection']['index_message_ids'],[m['message_id'] for m in result['discussion_index']['topics']])

    async def test_pending_task_notice_recovers_after_restart_without_duplicate(self):
        from app import create_app
        f=self.f;s=await f.new();f.next_calls=[]
        run=await f.done(await f.send(s))
        with closing(sqlite3.connect(f.root/'app.db')) as c:
            c.execute('INSERT INTO chat_task_links(session_id,task_id,run_id,created_at,updated_at) VALUES (?,?,?,?,?)',
                (s['id'],'analysis:restart-task',run['id'],'now','now'));c.commit()
        reopened=create_app(f.root)
        route=next(r for r in reopened.routes if getattr(r,'path',None)=='/api/analysis/{record_id}' and 'GET' in r.methods)
        route.endpoint=lambda record_id:dict(status='completed',scope='portfolio',input={},result='合成恢复结果',requested_at='2026-12-08')
        try:
            for handler in reopened.router.on_startup:
                if handler.__module__=='chat':await handler()
            for _ in range(30):
                d=reopened.state.chat['detail'](s['id'])
                if d['linked_tasks'][0]['notified']:break
                await asyncio.sleep(.05)
            self.assertEqual(d['linked_tasks'][0]['notified'],1)
            self.assertEqual(sum('task_update' in m['body'] for m in d['messages']),1)
            for handler in reopened.router.on_startup:
                if handler.__module__=='chat':await handler()
            await asyncio.sleep(.3)
            self.assertEqual(sum('task_update' in m['body'] for m in reopened.state.chat['detail'](s['id'])['messages']),1)
        finally:
            for handler in reopened.router.on_shutdown:
                if handler.__module__=='chat':await handler()
