"""Isolated async tests for manually triggered portfolio analysis."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from app import create_app


class AnalysisTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        history_patch=patch('app.daily_history',return_value={'status':'available','source':'模拟日线','bar_count':120})
        history_patch.start()
        self.addCleanup(history_patch.stop)
        research_patch=patch('app.collect_research',return_value={'status':'unavailable','reason':'模拟未连接'})
        research_patch.start()
        self.addCleanup(research_patch.stop)
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent.parent)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(self.temp.name)),
            base_url='http://testserver')
        self.headers = {'X-Stock-Client': 'local-ui'}
        preview = await self.post('portfolio/preview', {
            'date': '2026-11-01', 'cash': '1000',
            'positions': [{'market': 'SZ', 'kind': 'stock', 'code': '000001',
                           'name': '测试股票', 'quantity': '10', 'unit_cost': '10'}]})
        await self.post('portfolio/confirm', {'token': preview['token']})
        await self.post('model', {'base_url': 'https://example.invalid/v1', 'model': 'mock'})

    async def asyncTearDown(self):
        await self.client.aclose()
        self.temp.cleanup()

    async def post(self, path, body):
        response = await self.client.post('/api/' + path, json=body, headers=self.headers)
        self.assertLess(response.status_code, 400, response.text)
        return response.json()

    async def wait_for(self, record_id, statuses=('completed', 'failed', 'cancelled')):
        for _ in range(100):
            record = (await self.client.get('/api/analysis/' + record_id)).json()
            if record['status'] in statuses:
                return record
            await asyncio.sleep(.02)
        self.fail('分析任务没有及时结束')

    async def test_success_keeps_evidence_and_does_not_mutate_portfolio(self):
        await self.post('funds-estimate', {'amount':'50000'})
        await self.post('holding-strategies',{'plans':[dict(market='SZ',kind='stock',code='000001',
                        strategy='pending',exit_plan='break_even',note='回本退出') ]})
        async def model(config, messages):
            self.assertIn('*ST测试', messages[1]['content'])
            self.assertNotIn('测试股票', messages[1]['content'])
            self.assertIn('统一称为“可用资金”', messages[0]['content'])
            self.assertNotIn('ledger_cash', messages[1]['content'])
            self.assertNotIn('estimated_available_cash', messages[1]['content'])
            self.assertNotIn('portfolio_date', messages[1]['content'])
            self.assertNotIn('user_declared', messages[1]['content'])
            self.assertIn('不得因它早于采集日期', messages[0]['content'])
            return '基于模拟证据的分析', 'mock-actual'

        with patch('app.stock_quote', return_value={
            'code': '000001', 'name': '*ST测试', 'price': '12.34', 'source': '模拟行情',
            'source_time': '2026-11-02T10:00:00+08:00', 'retrieved_at': '2026-11-02T10:00:01+08:00'}), \
             patch('app.request_analysis_model', model):
            created = await self.post('analysis', {'scope': 'portfolio'})
            result = await self.wait_for(created['id'])

        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['result'], '基于模拟证据的分析')
        self.assertEqual(result['actual_model'], 'mock-actual')
        self.assertEqual(result['input']['assets'][0]['quote_status'], 'available')
        self.assertEqual(result['input']['assets'][0]['market_value'], '123.40')
        self.assertEqual(result['input']['research_coverage']['daily_history_available'],1)
        self.assertEqual(result['input']['assets'][0]['daily_history']['bar_count'],120)
        self.assertIn('announcement_pdfs',result['input']['assets'][0]['research'])
        self.assertIn('financial_trends',result['input']['assets'][0]['research'])
        self.assertIn('official_announcements',result['input']['assets'][0]['research'])
        self.assertIn('market_breadth',result['input']['market_context'])
        self.assertIn('macro_pmi',result['input']['market_context'])
        self.assertEqual(result['input']['assets'][0]['name'], '*ST测试')
        self.assertEqual(result['input']['assets'][0]['holding_strategy']['exit_plan'],'break_even')
        self.assertEqual(result['input']['ledger_effective_date'], '2026-11-01')
        self.assertEqual(result['input']['available_funds']['amount'], '50000')
        self.assertFalse(result['input']['available_funds']['automatically_updated_by_trades'])
        self.assertEqual((await self.client.get('/api/portfolio')).json()['snapshot']['positions'][0]['quantity'], '10')
        self.assertEqual((await self.client.get('/api/portfolio')).json()['snapshot']['positions'][0]['name'], '测试股票')
        history = (await self.client.get('/api/analysis')).json()
        self.assertEqual(history[0]['id'], created['id'])

    async def test_quote_and_model_failures_are_explicit_and_history_safe(self):
        async def model(config, messages):
            raise Exception('private transport details')

        with patch('app.stock_quote', side_effect=ValueError('offline')), \
             patch('app.request_analysis_model', model):
            created = await self.post('analysis', {'scope': 'security', 'security': {
                'market': 'SZ', 'kind': 'stock', 'code': '000001'}})
            result = await self.wait_for(created['id'], statuses=('failed',))

        self.assertEqual(result['status'], 'failed')
        self.assertNotIn('private transport details', result['error'])
        self.assertEqual(result['input']['assets'][0]['quote_status'], 'unavailable')
        self.assertIsNone(result['input']['assets'][0]['market_value'])
        self.assertEqual(len((await self.client.get('/api/analysis')).json()), 1)

    async def test_cancel_during_model_request(self):
        entered = asyncio.Event()
        async def slow_model(config, messages):
            entered.set()
            await asyncio.sleep(10)
            return 'should not finish', 'mock'

        with patch('app.stock_quote', return_value={'price': '12.34', 'source': '模拟行情'}), \
             patch('app.request_analysis_model', slow_model):
            created = await self.post('analysis', {'scope': 'portfolio'})
            await asyncio.wait_for(entered.wait(), timeout=1)
            result = await self.post('analysis/' + created['id'] + '/cancel', {})
        self.assertEqual(result['status'], 'cancelled')

    async def test_holding_strategy_is_single_and_persistent(self):
        plan=dict(market='SZ',kind='stock',code='000001',strategy='swing',exit_plan='none',note='观察趋势')
        before=(await self.client.get('/api/portfolio')).json()
        saved=await self.post('holding-strategies',{'plans':[plan]})
        self.assertEqual(saved[0]['strategy'],'swing')
        for plans in [[],[plan,plan],[dict(plan,strategy=['swing','long_term'])],
                      [dict(plan,code='999999')],[dict(plan,exit_plan='sell')]]:
            response=await self.client.post('/api/holding-strategies',json={'plans':plans},headers=self.headers)
            self.assertEqual(response.status_code,400)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(self.temp.name)),base_url='http://testserver') as client:
            self.assertEqual((await client.get('/api/holding-strategies')).json()[0]['strategy'],'swing')
        self.assertEqual((await self.client.get('/api/portfolio')).json(),before)

    async def test_fund_uses_allocation_purpose_instead_of_stock_strategy(self):
        await self.post('fund-positions',{'positions':[dict(code='000471',name='测试基金',units='100',total_cost='100',category='equity')]})
        plans=(await self.client.get('/api/holding-strategies')).json()
        fund=next(p for p in plans if p['kind']=='fund')
        fund.update(strategy='overseas',exit_plan='observe',note='补充配置')
        await self.post('holding-strategies',{'plans':plans})
        async def model(config,messages):return '模拟分析','mock'
        with patch('app.stock_quote',return_value={'price':'10'}),patch('app.fund_quote',return_value={'code':'000471','unit_nav':'1.2'}),patch('app.request_analysis_model',model):
            created=await self.post('analysis',{'scope':'portfolio'})
            result=await self.wait_for(created['id'])
        evidence=next(a for a in result['input']['assets'] if a['kind']=='fund')
        self.assertEqual(evidence['fund_allocation']['purpose'],'overseas')
        self.assertEqual(evidence['fund_allocation']['adjustment'],'observe')
        self.assertNotIn('holding_strategy',evidence)
        fund['strategy']='long_term'
        response=await self.client.post('/api/holding-strategies',json={'plans':plans},headers=self.headers)
        self.assertEqual(response.status_code,400)
        import sqlite3
        with sqlite3.connect(Path(self.temp.name)/'app.db') as c:
            c.execute("UPDATE holding_strategies SET strategy='swing',exit_plan='break_even' WHERE kind='fund'")
        migrated=next(p for p in (await self.client.get('/api/holding-strategies')).json() if p['kind']=='fund')
        self.assertEqual(migrated['strategy'],'pending')
        self.assertEqual(migrated['exit_plan'],'none')
        self.assertEqual(migrated['note'],'补充配置')
        self.assertTrue(migrated['needs_review'])

    async def test_history_failure_does_not_discard_valid_quote(self):
        async def model(config,messages):return '模拟分析','mock'
        with patch('app.daily_history',side_effect=httpx.ReadTimeout('private')),patch('app.stock_quote',return_value={'price':'10'}),patch('app.request_analysis_model',model):
            created=await self.post('analysis',{'scope':'portfolio'})
            result=await self.wait_for(created['id'])
        self.assertEqual(result['status'],'completed')
        self.assertEqual(result['input']['assets'][0]['market_value'],'100.00')
        self.assertEqual(result['input']['assets'][0]['daily_history']['status'],'unavailable')
        self.assertEqual(result['input']['research_coverage']['daily_history_available'],0)
        self.assertNotIn('private',result['input']['assets'][0]['daily_history']['reason'])


if __name__ == '__main__':
    unittest.main()
