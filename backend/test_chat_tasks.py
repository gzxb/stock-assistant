"""Chat uses existing plan services and deterministic sizing without ledger writes."""
import asyncio
import json
import unittest
from unittest.mock import patch
import test_action_plans as fixtures


class ChatTaskTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fixture=fixtures.ActionPlanTests();await self.fixture.asyncSetUp()
        self.addCleanup(self.fixture.doCleanups)
        self.calls=[dict(tool='plan',arguments={})]
        self.contexts=[]
        self.second_calls=[]
        async def model(config,messages):
            try:data=json.loads(messages[-1]['content'])
            except (ValueError,TypeError):return await self.fixture.model(config,messages)
            if 'context' not in data:return await self.fixture.model(config,messages)
            self.contexts.append(data['context'])
            if 'tools' in data:return json.dumps(dict(calls=self.calls if data['round']==1 else self.second_calls if data['round']==2 else [])),'mock-chat'
            return json.dumps(dict(conclusion='请核对方案卡',facts='方案由既有服务计算。',conditions='满足条件再确认。',risks='不自动交易。',citations=data['valid_citations'])),'mock-chat'
        self.patch=patch('app.request_analysis_model',model);self.patch.start()
        self.session=await self.fixture.post('chat/sessions',dict(kind='portfolio'))

    async def asyncTearDown(self):
        for handler in self.fixture.app.router.on_shutdown:await handler()
        self.patch.stop();await self.fixture.asyncTearDown()

    async def run_chat(self,request):
        r=await self.fixture.post('chat/sessions/'+self.session['id']+'/messages',dict(text='生成或查询方案',request_id=request))
        for _ in range(300):
            r=(await self.fixture.client.get('/api/chat/runs/'+r['id'])).json()
            if r['status'] not in ('queued','planning','executing','answering'):return r
            await asyncio.sleep(.01)
        self.fail('chat did not complete')

    async def test_plan_task_size_and_feedback_reuse_services(self):
        before=(await self.fixture.client.get('/api/portfolio')).json()
        r=await self.run_chat('create-plan')
        self.assertEqual(r['status'],'completed',r)
        self.assertEqual(r['tools'][0]['status'],'completed',r)
        identity=r['tools'][0]['result_summary']['task_id'].split(':')[1]
        result=await self.fixture.wait(identity)
        self.assertEqual(result['status'],'completed',result.get('error'))
        original_calls=self.fixture.calls
        self.calls=[dict(tool='task',arguments=dict(task_id='plan:'+identity))]
        r=await self.run_chat('read-plan-task')
        self.assertEqual(r['tools'][0]['status'],'completed')
        self.assertIn('plan:'+identity,[t['task_id'] for t in self.contexts[-1]['owned_task_index']])
        self.calls=[dict(tool='size',arguments=dict(plan_id=identity,selected=['SZ|stock|000001']))]
        r=await self.run_chat('size-plan-task')
        self.assertEqual(r['tools'][0]['status'],'completed',r)
        self.assertEqual(original_calls,self.fixture.calls)
        self.calls=[dict(tool='feedback',arguments=dict(key='SZ|stock|000001',plan_id=identity,state='ignored'))]
        r=await self.run_chat('feedback-plan')
        self.assertEqual(len(r['confirmations']),1,r)
        result=await self.fixture.post('chat/sessions/'+self.session['id']+'/confirmations/'+r['confirmations'][0]['token'],dict(accept=True))
        self.assertEqual(result['status'],'applied',result)
        self.assertEqual(before,(await self.fixture.client.get('/api/portfolio')).json())

    async def test_single_analysis_preserves_identity_and_model_snapshot(self):
        import test_workbench
        original=self.fixture.model
        async def assessment(config,messages):return json.dumps(test_workbench.sample()),'mock-assessment'
        self.fixture.model=assessment
        self.calls=[dict(tool='analyze',arguments=dict(key='SZ|stock|000001'))]
        r=await self.run_chat('create-single-analysis')
        self.assertEqual(r['tools'][0]['status'],'completed',r)
        task_id=r['tools'][0]['result_summary']['task_id']
        for _ in range(300):
            record=(await self.fixture.client.get('/api/analysis/'+task_id.split(':')[1])).json()
            if record['status'] not in ('queued','collecting','analyzing'):break
            await asyncio.sleep(.01)
        self.assertEqual(record['scope'],'security')
        self.assertEqual(record['security']['code'],'000001')
        self.assertEqual(record['model'],'mock')
        self.assertEqual(record['status'],'completed',record.get('error'))
        self.calls=[dict(tool='task',arguments=dict(task_id=task_id))]
        r=await self.run_chat('read-single-analysis')
        self.assertEqual(r['tools'][0]['status'],'completed',r)
        self.fixture.model=original

    async def test_history_plan_from_other_page_can_refresh_and_size_in_same_run(self):
        p=await self.fixture.generated()  # Existing page, no chat ownership.
        identity=p['id'];before=(await self.fixture.client.get('/api/portfolio')).json()
        self.calls=[dict(tool='history',arguments={})]
        self.second_calls=[dict(tool='refresh_plan',arguments=dict(plan_id=identity)),
            dict(tool='size',arguments=dict(plan_id=identity,selected=['SZ|stock|000001']))]
        r=await self.run_chat('reference-external-plan')
        self.assertEqual(r['status'],'completed',r)
        self.assertEqual([t['status'] for t in r['tools']],['completed']*3,r)
        reference=r['tools'][0]['result_summary']['referenced_plans'][0]
        self.assertEqual(reference['plan_id'],identity)
        self.assertEqual(reference['next_action'],'refresh_plan')
        self.assertEqual(before,(await self.fixture.client.get('/api/portfolio')).json())
        self.calls=[dict(tool='feedback',arguments=dict(key='SZ|stock|000001',plan_id=identity,state='ignored'))]
        self.second_calls=[]
        r=await self.run_chat('referenced-plan-does-not-grant-write')
        self.assertEqual(r['tools'][0]['status'],'failed')
        self.assertFalse(r['confirmations'])

    async def test_expired_reference_reports_research_required_without_refresh(self):
        from datetime import timedelta
        p=await self.fixture.generated();identity=p['id']
        self.fixture.now+=timedelta(days=1)
        self.calls=[dict(tool='history',arguments={})]
        self.second_calls=[dict(tool='refresh_plan',arguments=dict(plan_id=identity))]
        calls_before=self.fixture.calls
        r=await self.run_chat('expired-plan-reference')
        self.assertEqual(r['status'],'failed',r)
        reference=r['tools'][0]['result_summary']['referenced_plans'][0]
        self.assertEqual(reference['next_action'],'plan')
        blocked=r['tools'][1]['result_summary']
        self.assertEqual(blocked['status'],'blocked')
        self.assertTrue(blocked['requires_research'])
        self.assertIn('跨交易日',blocked['error'])
        self.assertEqual(self.fixture.calls,calls_before)

    async def test_unreferenced_ids_and_other_session_history_do_not_grant_access(self):
        p=await self.fixture.generated();identity=p['id']
        self.calls=[dict(tool='task',arguments=dict(task_id='plan:'+identity))]
        r=await self.run_chat('unreferenced-plan')
        self.assertEqual(r['tools'][0]['status'],'failed')
        self.calls=[dict(tool='history',arguments={})]
        await self.run_chat('previous-run-history')
        self.calls=[dict(tool='refresh_plan',arguments=dict(plan_id=identity))]
        r=await self.run_chat('previous-run-not-a-grant')
        self.assertEqual(r['tools'][0]['status'],'failed')
        other=await self.fixture.post('chat/sessions',dict(kind='temporary'))
        with self.assertRaises(ValueError):
            await self.fixture.app.state.chat['invoke'](other,'task',dict(task_id='plan:'+identity),r['id'])

    async def test_input_change_after_reference_is_rechecked(self):
        p=await self.fixture.generated();identity=p['id']
        self.calls=[dict(tool='history',arguments={})]
        r=await self.run_chat('history-before-input-change')
        # Reuse the real run for a service-level call to simulate the input
        # changing between history and refresh within one run.
        await self.fixture.post('funds-estimate',dict(amount='9000'))
        result=await self.fixture.app.state.chat['invoke'](self.session,'refresh_plan',dict(plan_id=identity),r['id'])
        self.assertEqual(result['status'],'blocked')
        self.assertIn('可用资金',result['error'])


if __name__=='__main__':unittest.main()
