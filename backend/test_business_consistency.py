"""Cross-module regressions using synthetic accounts and offline providers."""
import asyncio
import inspect
import json
import sqlite3
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
import test_action_plans as fixtures
from business_state import current_calculation, calculation_summary, quote_valid
from chat_allocation import check, fund_recommendation
from chat_context import compact, tool_summary
from chat_calculations import calculate
from chat_facts import registry


def closed(fn,name):return inspect.getclosurevars(fn).nonlocals[name]


class BusinessConsistencyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f=fixtures.ActionPlanTests();await self.f.asyncSetUp();self.addCleanup(self.f.doCleanups)
        route=next(r for r in self.f.app.routes if r.path=='/api/analysis' and 'POST' in r.methods)
        self.collect=closed(closed(route.endpoint,'run_analysis'),'collect_analysis_input')
        self.assets=closed(route.endpoint,'analysis_assets')

    async def asyncTearDown(self):await self.f.asyncTearDown()

    async def buy(self):
        f=self.f
        t=await f.post('transactions/preview',dict(date='2026-11-04',market='SZ',kind='stock',code='000001',action='buy',quantity='100',amount='1000',fee='5',tax='0'))
        await f.post('transactions/confirm',dict(token=t['token']))

    async def wait_analysis(self,rid):
        for _ in range(500):
            r=(await self.f.client.get('/api/analysis/'+rid)).json()
            if r['status'] not in ('queued','collecting','analyzing'):return r
            await asyncio.sleep(.01)
        self.fail('analysis did not finish')

    async def test_invalidated_cash_is_shared_with_research_and_dashboard(self):
        await self.buy();f=self.f
        state,assets=self.assets();e=await self.collect('audit','portfolio',None,state,assets)
        api=(await f.client.get('/api/funds-estimate')).json()
        self.assertFalse(api['confirmed']);self.assertEqual(e['available_funds']['confirmed'],api['confirmed'])
        frame=f.app.state.action_features['framework'](e)
        self.assertFalse(frame['portfolio']['complete_valuation']);self.assertIsNone(frame['portfolio']['total'])
        dash=(await f.client.get('/api/dashboard')).json();self.assertFalse(dash['cash']['confirmed'])

    async def test_stale_quote_cannot_pass_current_allocation_or_research(self):
        f=self.f
        with patch('app.stock_quote',return_value=dict(code='000001',name='测试股份',price='10',previous_close='9.9',source_time=(f.now-timedelta(days=10)).isoformat())):
            dash=(await f.client.get('/api/dashboard?force=true')).json()
            e=await self.collect('audit','portfolio',None,*self.assets())
        self.assertEqual(dash['stale'],1);self.assertFalse(dash['rows'][0]['quote_usable'])
        cash=(await f.client.get('/api/funds-estimate')).json()
        a=check(dash['rows'],cash,dict(confirmed=True,cash_reserve='0',stock_limit='70'),{},f.now.isoformat())
        self.assertFalse(a['complete_valuation']);self.assertIsNone(a['direct_stock_pct'])
        self.assertFalse(f.app.state.action_features['framework'](e)['portfolio']['complete_valuation'])
        self.assertEqual(dash['rows'][0]['market_value'],'1000.00') # dated reference survives

    async def test_cash_change_during_collection_stops_before_model(self):
        f=self.f;entered=threading.Event();release=threading.Event()
        def slow(code,market):
            entered.set();release.wait(10)
            return dict(code=code,name='测试股份',price='10',source_time=f.now.isoformat())
        with patch('app.stock_quote',side_effect=slow):
            task=await f.post('analysis',dict(scope='portfolio'))
            try:
                for _ in range(200):
                    if entered.is_set():break
                    await asyncio.sleep(.01)
                self.assertTrue(entered.is_set());await self.buy();await f.post('funds-estimate',dict(amount='20000'))
            finally:release.set()
            r=await self.wait_analysis(task['id'])
        self.assertEqual(r['status'],'failed');self.assertIn('账户输入发生变化',r['error']);self.assertEqual(f.calls,0)

    async def test_account_change_during_model_marks_historical_and_blocks_adoption(self):
        f=self.f;entered=asyncio.Event();release=asyncio.Event()
        from test_workbench import sample
        async def model(*args):
            entered.set();await release.wait();return json.dumps(sample()),'mock'
        with patch('app.request_analysis_model',model):
            task=await f.post('analysis',dict(scope='portfolio'));await asyncio.wait_for(entered.wait(),5)
            await f.post('funds-estimate',dict(amount='20000'));release.set();r=await self.wait_analysis(task['id'])
        self.assertEqual(r['result_status'],'stale');self.assertTrue(r['input']['account_changed'])
        self.assertIn('历史快照',r['result'])
        self.assertEqual((await f.client.get('/api/assessments')).json(),[])
        retry=await f.client.post('/api/analysis/'+r['id']+'/retry',json={},headers=f.headers)
        self.assertEqual(retry.status_code,400);self.assertIn('账户已变化',retry.json()['detail'])

    async def test_partial_result_is_visible_and_does_not_cover_scheduled_recap(self):
        f=self.f
        r=await self.wait_analysis((await f.post('analysis',dict(scope='portfolio',purpose='recap')))['id'])
        self.assertEqual(r['status'],'completed');self.assertEqual(r['result_status'],'partial')
        dash=(await f.client.get('/api/dashboard')).json();self.assertEqual(dash['latest'][0]['result_status'],'partial')
        # Exercise the scheduler itself after a partial manual recap.
        f.now=f.now.replace(hour=16,minute=11)
        await f.post('recap-schedule',dict(enabled=True))
        # The monitor is registered independently; select it by its closed function name.
        start=next(fn for fn in f.app.router.on_startup if 'monitor_recaps' in inspect.getclosurevars(fn).nonlocals)
        monitor=closed(start,'monitor_recaps');worker=asyncio.create_task(monitor())
        try:
            for _ in range(200):
                history=(await f.client.get('/api/analysis')).json()
                if len(history)>1:break
                await asyncio.sleep(.01)
            self.assertGreater(len(history),1)
            await self.wait_analysis(next(x['id'] for x in history if x['id']!=r['id']))
        finally:
            worker.cancel();await asyncio.gather(worker,return_exceptions=True)

    async def test_restore_discards_pre_restore_research_cache(self):
        f=self.f;cache=closed(self.collect,'research_cache')
        async def older():return dict(status='available',label='B')
        async def newer():return dict(status='available',label='A')
        await cache.get('valuation','000001','SZ',older);cache.flush()
        backup=await f.client.get('/api/backup');f.now+=timedelta(minutes=6)
        await cache.get('valuation','000001','SZ',newer);cache.flush()
        r=await f.client.post('/api/backup/restore',content=backup.content,headers=f.headers);self.assertEqual(r.status_code,200,r.text)
        # Restored entry has expired, so fetch again; it must never return A.
        value=await cache.get('valuation','000001','SZ',older);cache.flush();self.assertEqual(value['label'],'B')
        with sqlite3.connect(Path(f.temp.name)/'app.db') as c:
            body=json.loads(c.execute("SELECT body FROM settings WHERE id='research-cache:valuation:SZ:000001'").fetchone()[0])
        self.assertEqual(body['data']['label'],'B')

    async def test_reset_rejects_inflight_cache_write(self):
        cache=closed(self.collect,'research_cache');entered=asyncio.Event();release=asyncio.Event()
        async def loader():entered.set();await release.wait();return dict(status='available',label='A')
        task=asyncio.create_task(cache.get('news','000001','SZ',loader));await entered.wait();cache.reset();release.set()
        with self.assertRaisesRegex(ValueError,'缓存已失效'):await task
        self.assertIsNone(cache.entries)

    def plan(self):
        now=self.f.now.isoformat()
        weekly=dict(status='allocated',total='1000',execution_status='blocked',blocked_amount='1000',items=[dict(key='OTC|fund|000001',amount='1000',execution=dict(status='blocked',note='暂停申购',checked_at=now))])
        return dict(id='p',status='completed',validity='valid',created_at=(self.f.now-timedelta(hours=1)).isoformat(),execution_calculated_at=now,
                    calculation=dict(buy_spend='100',remaining_cash='9900'),execution_calculation=dict(buy_spend='200',remaining_cash='9800',fund_weekly=weekly))

    def test_latest_amount_date_and_blocker_survive_repeated_compression(self):
        p=self.plan();p['stages']=[dict(result='完整研究'*400) for _ in range(12)]
        value=dict(plan=compact(p),plan_calculation=calculation_summary(p),fund_recommendation=fund_recommendation(p))
        value=tool_summary('report',tool_summary('report',value,10000),700)
        w=value['fund_recommendation'];self.assertEqual(w['execution_status'],'blocked');self.assertEqual(w['items'][0]['execution']['note'],'暂停申购')
        facts=registry([dict(tool='report',status='completed',evidence_id='plan',result=value)])
        f=next(x for x in facts if x['label']=='方案预计买入支出')
        self.assertEqual(f['value'],'200');self.assertEqual(f['as_of'],self.f.now.isoformat()[:19])

    def test_latest_execution_facts_without_summary_and_invalid_plan(self):
        p=self.plan();out=dict(tool='report',status='completed',evidence_id='plan',result=dict(plan=p))
        facts=registry([out]);self.assertEqual(next(f['value'] for f in facts if f['label']=='方案预计买入支出'),'200')
        p['validity']='review';self.assertEqual(registry([out]),[])
        self.assertEqual(current_calculation(p)['buy_spend'],'200')

    def test_transitive_sum_rejects_overlap_but_allows_independent_spending(self):
        now=self.f.now.isoformat()
        def fact(i,value):return dict(id='F'+str(i),value=value,category='spending',unit='元',as_of=now,evidence_id='source'+str(i))
        a,b,c=fact(1,'100'),fact(2,'200'),fact(3,'50')
        summed=calculate(dict(operation='sum',operands=['F1','F2']),[a,b],now)
        derived=registry([dict(tool='calculate',status='completed',evidence_id='sum',result=summed)])[0];derived['id']='F4'
        with self.assertRaisesRegex(ValueError,'来源存在重叠'):calculate(dict(operation='sum',operands=['F4','F1']),[a,b,c,derived],now)
        self.assertEqual(calculate(dict(operation='sum',operands=['F4','F3']),[a,b,c,derived],now)['values'][0]['value'],'350')

    def test_same_plan_reread_cannot_be_added_twice(self):
        p=self.plan();outs=[dict(tool='report',status='completed',evidence_id=e,result=dict(plan=p)) for e in ('one','two')]
        facts=registry(outs);ids=[f['id'] for f in facts if f['label']=='方案预计买入支出']
        with self.assertRaisesRegex(ValueError,'来源存在重叠'):calculate(dict(operation='sum',operands=ids),facts,self.f.now.isoformat())

    def test_malformed_and_future_quotes_are_unusable(self):
        from trading_calendar import TradingCalendar
        cal=TradingCalendar();a=dict(kind='stock')
        for stamp in ('invalid','2026-11-04T10:00:00',(self.f.now+timedelta(minutes=1)).isoformat(),None):
            self.assertFalse(quote_valid(a,dict(source_time=stamp),self.f.now,cal)[0])
        for nav in ('invalid','2026-11-05','2026-10-01',None):
            self.assertFalse(quote_valid(dict(kind='fund'),dict(nav_date=nav),self.f.now,cal)[0])


if __name__=='__main__':unittest.main()
