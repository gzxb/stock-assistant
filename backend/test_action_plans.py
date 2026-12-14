import asyncio
import copy
import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
import httpx
from app import ClosingConnection, create_app
from investment import DEFAULTS, key
from research import TZ


def model_result(payload, data):
    if 'security_proposals' in payload:
        data={**data,'portfolio_decisions':[dict(key=r['key'],decision='observe' if r['key'] in payload.get('unavailable_security_keys',[]) else 'keep',priority=r['priority'],portfolio_note='模拟组合取舍',fund_weight=r.get('fund_weight',0)) for r in data['suggestions']]}
        data.pop('suggestions')
    return json.dumps(data,ensure_ascii=False)


class ActionPlanTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.now=datetime(2026,11,4,10,0,tzinfo=TZ)
        self.patches=[patch('app.shanghai_now',side_effect=lambda:self.now),
            patch('app.stock_quote',side_effect=lambda code,market:dict(code=code,name='测试股份',price='10',previous_close='9.9',source='模拟',source_time=self.now.isoformat(),retrieved_at=self.now.isoformat())),
            patch('app.collect_research',side_effect=lambda name,*args:dict(status='available',reports=[dict(report_date='2026-09-30',published_date='2026-10-30',values={'归母净利润元':'1000'})]) if name=='financial_trends' else dict(status='unavailable',reason='离线测试')),
            patch('app.daily_history',return_value=dict(status='unavailable',reason='离线测试')),
            patch('app.execution_prices',return_value=dict(status='unavailable',reason='离线测试')),
            patch('app.request_analysis_model',side_effect=self.model)]
        for p in self.patches:p.start();self.addCleanup(p.stop)
        self.app=create_app(self.temp.name)
        self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url='http://testserver')
        self.headers={'X-Stock-Client':'local-ui'};self.calls=0
        preview=await self.post('portfolio/preview',dict(date='2026-11-01',cash='0',positions=[dict(market='SZ',kind='stock',code='000001',name='测试股份',quantity='100',unit_cost='8')]))
        await self.post('portfolio/confirm',dict(token=preview['token']))
        await self.post('funds-estimate',dict(amount='10000'))
        await self.post('model',dict(base_url='https://example.invalid/v1',model='mock'))
        await self.post('investment',{**copy.deepcopy(DEFAULTS),'confirmed':True,'stock_limit':'90','single_limit':'80'})
    async def asyncTearDown(self):
        await self.client.aclose();self.temp.cleanup()
    async def model(self,config,messages):
        self.calls+=1
        a=dict(market='SZ',kind='stock',code='000001')
        return json.dumps(dict(summary='保留现金，分条件加仓。',suggestions=[dict(key=key(a),action='add',priority=1,target_min='30',target_max='40',price_min='9',price_max='11',reason='测试报价证据',risks=['价格波动'],invalidations=['事实变化'],evidence_ids=[key(a)+':financial_trends'])])), 'mock'
    async def post(self,path,body):
        from test_write_support import prepare_write
        body=await prepare_write(self.client,path,body)
        r=await self.client.post('/api/'+path,json=body,headers=self.headers)
        self.assertLess(r.status_code,400,r.text);return r.json()
    async def wait(self,identity):
        for _ in range(200):
            p=(await self.client.get('/api/action-plans/'+identity)).json()
            if p['status'] not in ('queued','collecting','analyzing'):return p
            await asyncio.sleep(.01)
        self.fail('任务未结束')
    async def generated(self):
        p=await self.post('action-plans',{});p=await self.wait(p['id'])
        self.assertEqual(p['status'],'completed',p.get('error'));return p
    async def test_generate_reuse_preview_no_ledger_mutation(self):
        before=(await self.client.get('/api/portfolio')).json()
        payloads=[]
        async def capture(config,messages):
            payloads.append(json.loads(messages[-1]['content'].split('\n')[-1]))
            return await self.model(config,messages)
        correlations=dict(items=[dict(left='其他基金甲',right='其他基金乙')])
        with patch('fund_risk.comparisons',return_value=correlations),patch('app.request_analysis_model',side_effect=capture):
            p=await self.generated()
        self.assertNotIn('fund_comparisons',payloads[0]['market_context'])
        self.assertEqual(len(p['calculation']['items']),1)
        self.assertGreater(int(p['calculation']['items'][0]['quantity']),0)
        duplicate=await self.post('action-plans',{});self.assertEqual(p['id'],duplicate['id']);self.assertEqual(self.calls,1)
        pv=await self.post('action-plans/'+p['id']+'/preview',dict(selected=['SZ|stock|000001']))
        self.assertTrue(pv['selectable']);await self.post('action-plans/'+p['id']+'/select',dict(token=pv['token']))
        self.assertEqual(before,(await self.client.get('/api/portfolio')).json())
    async def test_cash_or_preferences_change_invalidates_plan(self):
        p=await self.generated();await self.post('funds-estimate',dict(amount='9000'))
        current=(await self.client.get('/api/action-plans/'+p['id'])).json()
        self.assertEqual(current['validity'],'review')
        r=await self.client.post('/api/action-plans/'+p['id']+'/preview',json=dict(selected=['SZ|stock|000001']),headers=self.headers)
        self.assertEqual(r.status_code,400)
    async def test_transaction_invalidates_cash_and_feedback_link(self):
        p=await self.generated()
        t=await self.post('transactions/preview',dict(date='2026-11-04',market='SZ',kind='stock',code='000001',action='buy',quantity='100',amount='1000',fee='5',tax='0'))
        confirmed=await self.post('transactions/confirm',dict(token=t['token']))
        current=(await self.client.get('/api/investment')).json();self.assertFalse(current['cash']['confirmed'])
        linked=await self.post('action-plans/'+p['id']+'/feedback',dict(key='SZ|stock|000001',state='unselected',record_id=confirmed['record']['record_id']))
        self.assertEqual(linked['calculation']['items'][0]['feedback']['filled_quantity'],'100')
        r=await self.client.post('/api/action-plans/'+p['id']+'/feedback',json=dict(key='SZ|stock|000001',state='unselected',record_id=confirmed['record']['record_id']),headers=self.headers)
        self.assertEqual(r.status_code,400)
    async def test_unknown_candidate_cannot_bypass_screen(self):
        r=await self.client.post('/api/action-plans',json=dict(candidates=['SZ|stock|000002']),headers=self.headers)
        self.assertEqual(r.status_code,400);self.assertEqual(self.calls,0)
    async def test_unconfirmed_cash_fails_before_task_and_can_confirm_same_amount(self):
        import sqlite3
        with sqlite3.connect(Path(self.temp.name)/'app.db',factory=ClosingConnection) as c:
            c.execute("UPDATE settings SET body=? WHERE id='funds_estimate'",(json.dumps(dict(amount='10000',updated_at=self.now.isoformat(),transaction_version=None)),))
        before=(await self.client.get('/api/action-plans')).json()['plans']
        with patch('app.stock_quote',side_effect=AssertionError('应在获取行情前阻止')):
            response=await self.client.post('/api/action-plans',json={},headers=self.headers)
        self.assertEqual(response.status_code,400)
        self.assertIn('尚未确认',response.json()['detail'])
        self.assertEqual(self.calls,0)
        self.assertEqual((await self.client.get('/api/action-plans')).json()['plans'],before)
        cash=(await self.client.get('/api/funds-estimate')).json()
        await self.post('funds-estimate',dict(amount=cash['amount'],expected_transaction_version=cash['current_transaction_version']))
        result=await self.generated()
        self.assertEqual(result['snapshot']['cash']['amount'],'10000')
    async def test_duplicate_requests_and_late_price_check(self):
        a,b=await asyncio.gather(self.post('action-plans',{}),self.post('action-plans',{}))
        self.assertEqual(a['id'],b['id']);p=await self.wait(a['id'])
        self.assertEqual(p['status'],'completed')
        self.now+=timedelta(minutes=4)
        old=(await self.client.get('/api/action-plans/'+p['id'])).json()
        self.assertEqual(old['validity'],'review');self.assertFalse(old['input_changed'])
        with patch('app.stock_quote',return_value=dict(code='000001',name='测试股份',price='99',source='模拟',source_time=self.now.isoformat())):
            pv=await self.post('action-plans/'+p['id']+'/preview',dict(selected=['SZ|stock|000001']))
        self.assertFalse(pv['selectable'])
    async def test_submitted_requires_selected_plan(self):
        p=await self.generated()
        path='action-plans/'+p['id'];asset='SZ|stock|000001'
        r=await self.client.post('/api/'+path+'/feedback',headers=self.headers,json=dict(key=asset,state='submitted'))
        self.assertEqual(r.status_code,400)
        preview=await self.post(path+'/preview',dict(selected=[asset]))
        await self.post(path+'/select',dict(token=preview['token']))
        await self.post(path+'/feedback',dict(key=asset,state='submitted'))
        r=await self.client.post('/api/'+path+'/select',headers=self.headers,json=dict(token=preview['token']))
        self.assertEqual(r.status_code,400)
        before=(await self.client.get('/api/transactions')).json()
        self.now+=timedelta(microseconds=1)
        fresh=await self.generated()
        self.assertNotEqual(fresh['id'],p['id'])
        self.assertEqual((await self.post('action-plans',{}))['id'],fresh['id'])
        self.now+=timedelta(microseconds=1)
        retry=await self.post(path+'/retry',dict(mode='finish'))
        self.assertEqual((await self.wait(retry['id']))['status'],'completed')
        old=(await self.client.get('/api/'+path)).json()
        self.assertEqual(old['execution_calculation']['items'][0]['feedback']['state'],'submitted')
        self.assertEqual((await self.client.get('/api/action-plans')).json()['selected']['id'],p['id'])
        self.assertEqual((await self.client.get('/api/transactions')).json(),before)
    async def test_refresh_preserves_concurrent_selection_and_fill_quantity(self):
        plan=await self.generated()
        path='action-plans/'+plan['id']
        asset='SZ|stock|000001'
        preview=await self.post(path+'/preview',dict(selected=[asset],quantities={asset:'100'}))
        entered=threading.Event();release=threading.Event()

        def slow_quote(code,market):
            entered.set()
            if not release.wait(10):raise TimeoutError('test quote was not released')
            return dict(code=code,price='10',previous_close='10',source_time=self.now.isoformat())

        with patch('app.stock_quote',side_effect=slow_quote):
            recheck=asyncio.create_task(self.post(path+'/recheck',{}))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait,5))
                await self.post(path+'/select',dict(token=preview['token']))
            finally:
                release.set()
                refreshed=await recheck
        self.assertEqual(refreshed['selected_calculation']['items'][0]['quantity'],'100')
        self.assertEqual(refreshed['execution_calculation']['items'][0]['quantity'],'200')
        trade=await self.post('transactions/preview',dict(date='2026-11-04',market='SZ',kind='stock',code='000001',action='buy',quantity='100',amount='1000',fee='5',tax='0'))
        confirmed=await self.post('transactions/confirm',dict(token=trade['token']))
        linked=await self.post(path+'/feedback',dict(key=asset,state='unselected',record_id=confirmed['record']['record_id']))
        self.assertEqual(linked['execution_calculation']['items'][0]['feedback']['state'],'completed')

    async def test_submission_requires_current_execution_conditions(self):
        plan=await self.generated()
        path='action-plans/'+plan['id']
        asset='SZ|stock|000001'
        preview=await self.post(path+'/preview',dict(selected=[asset]))
        await self.post(path+'/select',dict(token=preview['token']))
        current=(await self.client.get('/api/'+path)).json()
        self.assertTrue(current['execution_calculation']['items'][0]['feedback']['can_submit'])
        with patch('app.stock_quote',return_value=dict(code='000001',price='99',source_time=self.now.isoformat())):
            refreshed=await self.post(path+'/recheck',{})
        row=refreshed['execution_calculation']['items'][0]
        self.assertEqual(row['quantity'],'0')
        self.assertFalse(row['feedback']['can_submit'])
        response=await self.client.post('/api/'+path+'/feedback',json=dict(key=asset,state='submitted'),headers=self.headers)
        self.assertEqual(response.status_code,400)
        self.assertIn('重新预演',response.json()['detail'])

    async def test_reminder_requires_real_price_interval(self):
        p=await self.generated()
        await self.post('action-plans/'+p['id']+'/reminder',dict(key='SZ|stock|000001',direction='below',threshold='11'))
        r=await self.client.post('/api/action-plans/'+p['id']+'/reminder',headers=self.headers,json=dict(key='SZ|stock|000001',direction='below',threshold='99'))
        self.assertEqual(r.status_code,400)
        alerts=(await self.client.get('/api/alerts')).json();self.assertEqual(len(alerts['rules']),1)
        rule=alerts['rules'][0]
        # Exercise the same guards used by the monitor, without waiting for a timer.
        features=self.app.state.action_features
        self.assertTrue(features['alert_valid'](rule))
        self.assertFalse(features['alert_quote_valid'](rule,dict(price='99')))
        await self.post('alerts/'+rule['id']+'/snooze',dict(minutes=30))
        self.assertFalse(features['alert_valid'](rule))
        self.now+=timedelta(minutes=31)
        self.assertTrue(features['alert_valid'](rule))
        await self.post('action-plans/'+p['id']+'/feedback',dict(key='SZ|stock|000001',state='ignored'))
        self.assertFalse(features['alert_valid'](rule))
    async def test_screen_failure_is_not_empty_success(self):
        with patch('action_plans.fetch_universe',side_effect=ValueError('数据样本失败')):
            await self.post('candidates',dict(template='quality'))
            for _ in range(100):
                d=(await self.client.get('/api/candidates')).json()
                if d['status']['status']=='failed':break
                await asyncio.sleep(.01)
        self.assertEqual(d['status']['status'],'failed');self.assertIsNone(d['result'])
    async def test_missing_quote_blocks_quantity_not_research(self):
        with patch('app.stock_quote',side_effect=ValueError('offline')):
            async def model(config,messages):
                return json.dumps(dict(summary='行情不足',suggestions=[dict(key='SZ|stock|000001',action='observe',priority=1,reason='无报价',risks=[],invalidations=[],evidence_ids=[])])),'mock'
            with patch('app.request_analysis_model',model):
                p=await self.generated();self.assertEqual(p['calculation']['buy_spend'],'0.00')

    async def test_per_security_strategy_reaches_both_model_layers(self):
        stocks=[dict(market='SZ',kind='stock',code=code,name=code,quantity='100',unit_cost='8') for code in ('000001','000002','000003')]
        p=await self.post('portfolio/preview',dict(date='2026-11-01',cash='0',positions=stocks))
        await self.post('portfolio/confirm',dict(token=p['token']))
        strategies=(await self.client.get('/api/holding-strategies')).json()
        expected=dict(zip(('000001','000002','000003'),('long_term','short_term','swing')))
        for s in strategies:s.update(strategy=expected[s['code']],note='逐证券策略')
        strategies=await self.post('holding-strategies',dict(plans=strategies))
        await self.post('funds-estimate',dict(amount='10000'))
        payloads=[]
        async def model(config,messages):
            payload=json.loads(messages[-1]['content'].rsplit('\n',1)[1]);payloads.append(payload)
            from test_exit_decisions import exit_review
            return model_result(payload,dict(summary='分别按持仓策略研究',suggestions=[dict(key=a['key'],action='observe' if a['strategy_basis']['effective_strategy']=='exit' else 'hold',priority=1,
                reason='保留各证券策略',risks=[],invalidations=[],evidence_ids=[],
                **(dict(exit_review=exit_review('observe')) if a['strategy_basis']['effective_strategy']=='exit' else {})) for a in payload['assets']])),'mock'
        with patch('app.request_analysis_model',model):
            plan=await self.generated()
            self.assertEqual(len(payloads),4)
            for payload in payloads:
                self.assertNotIn('horizon',payload['preferences'])
                for a in payload['assets']:
                    self.assertEqual(a['strategy_basis']['effective_strategy'],expected[a['code']])
                    self.assertEqual(a['holding_strategy']['strategy'],expected[a['code']])
            strategies[0]['strategy']='exit'
            await self.post('holding-strategies',dict(plans=strategies))
            old=(await self.client.get('/api/action-plans/'+plan['id'])).json()
            self.assertTrue(old['input_changed'])
            payloads.clear()
            new=await self.generated()
            changed=[a for payload in payloads for a in payload['assets'] if a['code']=='000001']
            self.assertTrue(changed)
            self.assertTrue(all(a['strategy_basis']['effective_strategy']=='exit' for a in changed))
            item=next(a for a in new['calculation']['items'] if a['code']=='000001')
            self.assertEqual(item['strategy_basis']['effective_strategy'],'exit')

    async def test_new_ai_strategy_invalidates_plan_without_adopting(self):
        import sqlite3
        from test_workbench import sample
        plan=await self.generated()
        a=plan['snapshot']['assets'][0]
        evidence=dict(captured_at=self.now.isoformat(),assets=[a],analysis_pipeline=dict(stages=[dict(
            id='asset',status='completed',asset=a,assessment=sample('short_term'),finished_at=self.now.isoformat())]))
        with sqlite3.connect(Path(self.temp.name)/'app.db',factory=ClosingConnection) as c:
            c.execute('INSERT INTO analyses(id,status,scope,requested_at,model,base_url,input_json) VALUES (?,?,?,?,?,?,?)',
                ('fresh-assessment','completed','security',self.now.isoformat(),'mock','https://example.invalid/v1',json.dumps(evidence)))
        options=(await self.client.get('/api/action-plans/strategies')).json()
        basis=options[0]['strategy_basis']
        self.assertEqual(basis['effective_strategy'],'short_term')
        self.assertEqual(basis['source'],'ai_reference')
        self.assertEqual(basis['confirmed']['strategy'],'pending')
        old=(await self.client.get('/api/action-plans/'+plan['id'])).json()
        self.assertTrue(old['input_changed'])
        self.assertEqual((await self.client.get('/api/holding-strategies')).json()[0]['strategy'],'pending')


if __name__=='__main__':unittest.main()
