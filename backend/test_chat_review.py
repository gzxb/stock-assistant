"""Review regressions for compatibility and changing account inputs."""
import asyncio
import json
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch

from model_errors import AnalysisRequestError
import test_chat_completion


class ReviewTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=test_chat_completion.CompletionTests.asyncSetUp
    asyncTearDown=test_chat_completion.CompletionTests.asyncTearDown
    async def test_etf_is_counted_as_a_fund_in_portfolio_coverage(self):
        f=self.f
        preview=await f.post('/api/portfolio/preview',dict(date='2026-12-01',cash='10000',positions=[
            dict(market='SH',kind='etf',code='510300',name='合成ETF',quantity='100',unit_cost='4')]))
        await f.post('/api/portfolio/confirm',dict(token=preview['token']))
        await f.post('/api/fund-positions',dict(positions=[dict(code='000470',name='合成基金',units='100',total_cost='100',category='bond')]))
        s=await f.new();r=await f.done(await f.send(s))
        coverage=r['tools'][0]['result_summary']['coverage']
        self.assertEqual(coverage['total'],2)
        self.assertEqual(coverage['funds'],2)
        self.assertEqual(coverage['stocks']+coverage['funds'],coverage['total'])

    async def test_restore_recovers_pending_notices_without_model_or_relaunch(self):
        f=self.f;s=await f.new();f.next_calls=[]
        r=await f.done(await f.send(s))
        with closing(sqlite3.connect(f.root/'app.db')) as c:
            c.execute('INSERT INTO chat_task_links(session_id,task_id,run_id,created_at,updated_at) VALUES (?,?,?,?,?)',
                (s['id'],'analysis:restored-task',r['id'],'now','now'));c.commit()
        backup=(await f.client.get('/api/backup')).content
        with closing(sqlite3.connect(f.root/'app.db')) as c:
            c.execute('DELETE FROM chat_task_links');c.commit()
        read=next(route for route in f.app.routes if getattr(route,'path',None)=='/api/analysis/{record_id}' and 'GET' in route.methods)
        read.endpoint=lambda record_id:dict(status='completed',scope='portfolio',input={},result='合成备份结果',requested_at='2026-12-08')
        calls=len(f.calls)
        response=await f.client.post('/api/backup/restore',content=backup)
        self.assertEqual(response.status_code,200,response.text)
        for _ in range(30):
            detail=f.app.state.chat['detail'](s['id'])
            if detail['linked_tasks'][0]['notified']:break
            await asyncio.sleep(.03)
        self.assertEqual(detail['linked_tasks'][0]['notified'],1)
        self.assertEqual(sum('task_update' in m['body'] for m in detail['messages']),1)
        self.assertEqual(len(f.calls),calls)

    async def test_restore_marks_unowned_running_research_interrupted(self):
        f=self.f
        with closing(sqlite3.connect(f.root/'app.db')) as c:
            c.execute("INSERT INTO analyses(id,status,requested_at,scope,purpose,input_json,model,base_url) VALUES ('restored-running','analyzing','2026-12-08','portfolio','analysis','{}','mock','http://localhost:9999/v1')")
            c.execute("INSERT INTO settings VALUES ('action-plan:restored-running',?)",(json.dumps(dict(id='restored-running',status='collecting')),))
            c.commit()
        response=await f.client.get('/api/backup')
        self.assertEqual(response.status_code,200)
        restored=await f.client.post('/api/backup/restore',content=response.content)
        self.assertEqual(restored.status_code,200,restored.text)
        with closing(sqlite3.connect(f.root/'app.db')) as c:
            self.assertEqual(c.execute("SELECT status FROM analyses WHERE id='restored-running'").fetchone()[0],'interrupted')
            self.assertEqual(json.loads(c.execute("SELECT body FROM settings WHERE id='action-plan:restored-running'").fetchone()[0])['status'],'interrupted')
        self.assertFalse(f.calls)

    async def test_changed_account_cannot_be_reported_as_a_completed_check(self):
        f=self.f;s=await f.new();original=f.patch.new
        changed=False
        async def changing(config,messages):
            nonlocal changed
            data=json.loads(messages[-1]['content'])
            if 'tools' not in data and not changed:
                changed=True
                await f.post('/api/funds-estimate',dict(amount='4567'))
            return await original(config,messages)
        with patch('app.request_analysis_model',changing):r=await f.done(await f.send(s))
        self.assertEqual(r['status'],'failed')
        self.assertEqual(r['failure_details']['kind'],'account_changed')
        self.assertIn('账户输入已变化',f.app.state.chat['detail'](s['id'])['messages'][-1]['body'])

    async def test_quote_cache_refresh_does_not_invalidate_account_evidence(self):
        f=self.f;s=await f.new()
        f.next_calls=[dict(tool='portfolio',arguments={}),dict(tool='quote',arguments=dict(key='SZ|stock|000001'))]
        r=await f.done(await f.send(s))
        self.assertEqual(r['status'],'completed',r)
        self.assertEqual([t['status'] for t in r['tools']],['completed','completed'])

    async def test_resume_rereads_if_account_changes_during_later_tool(self):
        f=self.f;s=await f.new();await f.post('/api/funds-estimate',dict(amount='100'))
        read=next(route for route in f.app.routes if getattr(route,'path',None)=='/api/alerts' and 'GET' in route.methods)
        original_read=read.endpoint
        async def changing():
            await f.post('/api/funds-estimate',dict(amount='1234'))
            return original_read()
        read.endpoint=changing
        f.next_calls=[dict(tool='portfolio',arguments={}),dict(tool='alerts',arguments={})]
        original_model=f.patch.new
        async def failing(config,messages):
            if 'tools' not in json.loads(messages[-1]['content']):raise AnalysisRequestError('timeout',True)
            return await original_model(config,messages)
        with patch('app.request_analysis_model',failing):r=await f.done(await f.send(s))
        read.endpoint=original_read;f.next_calls=[]
        resumed=await f.done(await f.post('/api/chat/runs/'+r['id']+'/retry',dict(request_id='resume-mixed-facts')))
        self.assertEqual(resumed['status'],'completed',resumed)
        portfolio=next((t for t in resumed['tools'] if t['tool_name']=='portfolio'),None)
        self.assertIsNotNone(portfolio,'Old portfolio facts must not inherit a newer tool input version')
        self.assertEqual(portfolio['result_summary']['funds']['amount'],'1234')
