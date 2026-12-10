"""Paged audit history, verified numeric slots and explicit operation modes."""
import json
import sqlite3
import time
import unittest
from contextlib import closing
from unittest.mock import patch

import test_chat
from chat_facts import registry
from chat_validation import answer


class OptimizationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f=test_chat.ChatTests();await self.f.asyncSetUp();self.addCleanup(self.f.doCleanups)

    async def asyncTearDown(self):await self.f.asyncTearDown()

    async def test_long_history_pages_include_old_runs_and_evidence_with_equal_timestamps(self):
        f=self.f;s=await f.new();r=await f.done(await f.send(s))
        with closing(sqlite3.connect(f.root/'app.db')) as c:
            for i in range(300):
                user='old-user-'+str(i);run='old-run-'+str(i);tool='old-tool-'+str(i)
                c.execute('INSERT INTO chat_messages VALUES (?,?,?,?,?,?,?)',(user,s['id'],'user','合成问题'+str(i),'completed',None,'2026-12-08T01:00:00+08:00'))
                c.execute('INSERT INTO chat_messages VALUES (?,?,?,?,?,?,?)',('old-answer-'+str(i),s['id'],'assistant','合成回答'+str(i),'completed','mock','2026-12-08T01:00:00+08:00'))
                c.execute("INSERT INTO chat_runs(id,session_id,request_id,user_message_id,status,input_version,model_profile_id,model_revision,created_at,finished_at) VALUES (?,?,?,?,'completed','v','mock','v',?,?)",(run,s['id'],'old-request-'+str(i),user,'2026-12-08T01:00:00+08:00','2026-12-08T01:00:00+08:00'))
                c.execute("INSERT INTO chat_tool_calls(id,session_id,run_id,ordinal,plan_round,tool_name,tool_version,permission,arguments_summary,result_summary,evidence_ids,input_version,status,created_at) VALUES (?,?,?,1,1,'portfolio',1,'read','{}',?,?,'v','completed','2026-12-08T01:00:00+08:00')",(tool,s['id'],run,json.dumps({'note':'合成依据'+str(i)}),json.dumps([s['id']+':'+tool])))
            c.commit()
        started=time.perf_counter()
        page=(await f.client.get('/api/chat/sessions/'+s['id']+'/timeline')).json()
        page_seconds=time.perf_counter()-started
        self.assertEqual(len(page['messages']),24);self.assertEqual(len(page['runs']),12)
        self.assertNotIn('memories',page)
        compact_size=len(json.dumps(page,ensure_ascii=False))
        all_size=len(json.dumps(f.app.state.chat['detail'](s['id']),ensure_ascii=False))
        self.assertLess(compact_size,all_size//3)
        seen=[]
        while True:
            seen.extend(m['id'] for m in page['messages'])
            for run in page['runs']:
                self.assertIn(run['user_message_id'],[m['id'] for m in page['messages']])
                self.assertEqual(len(run['tools']),1)
            if not page['has_more']:break
            page=(await f.client.get('/api/chat/sessions/'+s['id']+'/timeline',params={'before':page['before']})).json()
        self.assertEqual(len(seen),602);self.assertEqual(len(set(seen)),602)
        self.assertIn(r['user_message_id'],seen)
        print('Long-chat sample: initial_bytes='+str(compact_size)+', legacy_bytes='+str(all_size)+', initial_seconds='+str(round(page_seconds,4)))

    async def test_changes_are_small_and_track_new_messages_and_confirmation_resolution(self):
        f=self.f;s=await f.new();path='/api/chat/sessions/'+s['id']
        first=(await f.client.get(path+'/changes')).json()
        self.assertLess(len(json.dumps(first)),200)
        self.assertFalse(first['pending'])
        f.next_calls=[dict(tool='strategy',arguments=dict(key='SZ|stock|000001',strategy='swing'))]
        run=await f.done(await f.send(s))
        second=(await f.client.get(path+'/changes')).json()
        self.assertNotEqual(first['token'],second['token'])
        await f.post(path+'/confirmations/'+run['confirmations'][0]['token'],dict(accept=False))
        third=(await f.client.get(path+'/changes')).json()
        self.assertNotEqual(second['token'],third['token'])
        repeated=(await f.client.get(path+'/changes')).json()
        self.assertEqual(third,repeated)
        other=await f.new('temporary')
        await f.post('/api/chat/sessions/'+other['id']+'/memories',dict(text='跨会话全局偏好'))
        memory_change=(await f.client.get(path+'/changes')).json()
        self.assertNotEqual(third['token'],memory_change['token'])

    async def test_numeric_fact_slots_render_exact_values_and_persist_provenance(self):
        f=self.f;s=await f.new();await f.post('/api/funds-estimate',dict(amount='1234.56'))
        original=f.patch.new
        async def numeric(config,messages):
            data=json.loads(messages[-1]['content'])
            if 'tools' in data:return await original(config,messages)
            fact=next(item for item in data['verified_facts'] if '可用资金' in item['label'])
            from model_metrics import capture
            capture({'usage':{'prompt_tokens':100,'completion_tokens':20,'total_tokens':120,'secret':'must not persist'}})
            return json.dumps(dict(conclusion='已核对资金资料',facts='可用资金为[[fact:'+fact['id']+']]。',conditions='核对后再安排',risks='不等于收益',citations=[fact['evidence_id']])),'mock-numeric'
        with patch('app.request_analysis_model',numeric):run=await f.done(await f.send(s))
        self.assertEqual(run['status'],'completed',run)
        reply=json.loads(f.app.state.chat['detail'](s['id'])['messages'][-1]['body'])
        self.assertIn('1234.56 元',reply['facts']);self.assertNotIn('[[fact:',reply['facts'])
        self.assertIn('截至',reply['facts']);self.assertEqual(len(reply['verified_facts']),1)
        self.assertIn('120 tokens',run['usage']);self.assertIn('部分请求',run['usage'])
        self.assertNotIn('must not persist',json.dumps(run))
        self.assertEqual(len(run['budget']['model_requests']),3)
        self.assertTrue(all(m['elapsed_seconds']>=0 for m in run['budget']['model_requests']))

    async def test_explain_and_refresh_cannot_launch_research_even_when_model_requests_it(self):
        f=self.f;s=await f.new();f.next_calls=[dict(tool='analyze',arguments={})]
        for mode in ('explain','refresh'):
            run=await f.post('/api/chat/sessions/'+s['id']+'/messages',dict(text='核对资料',request_id='mode-deny-'+mode,mode=mode))
            done=await f.done(run)
            self.assertEqual(done['tools'],[])
            self.assertEqual(done['status'],'failed')
            catalogs=[json.loads(m[-1]['content'])['tools'] for _,m in f.calls if 'tools' in json.loads(m[-1]['content'])]
            self.assertTrue(all('analyze' not in {t['name'] for t in cat} for cat in catalogs))
        f.next_calls=[dict(tool='quote',arguments=dict(key='SZ|stock|000001'))]
        refreshed=await f.done(await f.post('/api/chat/sessions/'+s['id']+'/messages',dict(text='刷新行情',request_id='mode-refresh-quote',mode='refresh')))
        self.assertEqual(refreshed['status'],'completed',refreshed)
        self.assertEqual(refreshed['budget']['research'],0)
        self.assertEqual(json.loads(refreshed['request_context'])['mode'],'refresh')

    async def test_paginated_pending_task_and_numeric_repair_remain_available(self):
        f=self.f;s=await f.new();run=await f.done(await f.send(s));original=f.patch.new
        with closing(sqlite3.connect(f.root/'app.db')) as c:
            for i in range(55):
                c.execute('INSERT INTO chat_task_links(session_id,task_id,run_id,status,notified,created_at,updated_at) VALUES (?,?,?,?,?,?,?)',
                    (s['id'],'analysis:old-'+str(i),run['id'],'pending' if i==0 else 'completed',0 if i==0 else 1,'2026-12-'+str(i).zfill(2),'now'))
            c.commit()
        page=(await f.client.get('/api/chat/sessions/'+s['id']+'/timeline')).json()
        self.assertEqual(len(page['linked_tasks']),50)
        self.assertTrue(any(t['notified']==0 for t in page['linked_tasks']))
        attempts=[]
        async def repaired(config,messages):
            data=json.loads(messages[-1]['content'])
            if 'tools' in data:return await original(config,messages)
            attempts.append(messages[0]['content'])
            fact=data['verified_facts'][0]
            return json.dumps(dict(conclusion='数量核对',facts='100元' if len(attempts)==1 else '[[fact:'+fact['id']+']]',conditions='复查',risks='资料有限',citations=data['valid_citations'])),'mock'
        with patch('app.request_analysis_model',repaired):result=await f.done(await f.send(s,request_id='repair-numeric-slot'))
        self.assertEqual(result['status'],'completed',result)
        self.assertEqual(len(attempts),2)
        self.assertIn('校验原因',attempts[-1])

    def test_unverified_raw_values_unknown_slots_missing_citation_and_nonfinite_are_rejected(self):
        out=dict(tool='quote',status='completed',evidence_id='own',result=dict(as_of='2026-12-08',security_key='SH|etf|510300',quote=dict(price='4.123',source_time='2026-12-08')))
        facts=registry([out])
        base=dict(conclusion='等待',facts='[[fact:F1]]',conditions='核对',risks='资料有限',citations=['own'])
        self.assertIn('4.123 元',answer(json.dumps(base),['own'],numeric_facts=facts)['facts'])
        for change in (dict(facts='买入100股'),dict(facts='[[fact:F99]]'),dict(facts='[[fact:bad]]'),dict(citations=[])):
            with self.assertRaises(ValueError):answer(json.dumps({**base,**change}),['own'],numeric_facts=facts)
        out['result']['quote']['price']='NaN'
        self.assertEqual(registry([out]),[])
        out['result']['quote']=dict(price='4.123',change_pct='1.25',source_time='2026-12-08')
        self.assertIn('1.25 %',registry([out])[1]['display'])
        calculation=dict(tool='size',status='completed',evidence_id='size-own',result=dict(task_id='plan:synthetic',validity='valid',as_of='2026-12-08',calculation_scope=dict(selected=['SH|etf|510300']),result=dict(calculation=dict(buy_spend='100.01',remaining_cash='899.99'))))
        self.assertEqual(len(registry([calculation])),2)
        self.assertIn('899.99 元',registry([calculation])[1]['display'])
