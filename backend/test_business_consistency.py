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
from app import ClosingConnection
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
        self.assertIsNone(dash['portfolio_review']['cash_headroom'])

    async def test_thesis_review_chain_keeps_sources_and_ledger(self):
        f=self.f;k='SZ|stock|000001';day=f.now.date().isoformat()
        plan=await f.generated()
        before=(await f.client.get('/api/portfolio')).json()
        start=dict(key=k,source=dict(kind='plan',id=plan['id']),trigger='财报公布后核对',next_step='核对利润与现金流',review_on=day)
        first=await f.post('thesis-reviews',start)
        self.assertEqual(first['origin']['id'],plan['id'])
        self.assertEqual((await f.post('thesis-reviews',start))['id'],first['id'])
        dash=(await f.client.get('/api/dashboard')).json()
        self.assertTrue(dash['review_queue']['theses'][0]['due'])
        options=(await f.client.get('/api/thesis-reviews')).json()['sources']
        self.assertEqual(options[k][0]['id'],plan['id'])
        self.assertEqual(f.calls,1)

        tomorrow=(f.now.date()+timedelta(days=1)).isoformat()
        record=dict(revision=0,outcome='wait',evidence='报告尚未公布',conclusion='等待披露',
                    next_step='查看下一份公告',trigger='正式公告发布',review_on=tomorrow)
        path='thesis-reviews/'+first['id']+'/record'
        second=await f.post(path,record)
        self.assertEqual(second['reviews'][0]['previous_trigger'],start['trigger'])
        self.assertEqual(second['origin'],first['origin'])
        self.assertEqual(second['reviews'][0]['outcome'],'wait')
        replay=await f.client.post('/api/'+path,json=record,headers=f.headers)
        self.assertEqual(replay.status_code,400)
        self.assertEqual((await f.client.get('/api/dashboard')).json()['review_queue']['thesis_count'],0)

        from test_workbench import sample
        with patch('app.request_analysis_model',return_value=(json.dumps(sample()),'mock')):
            recap=await self.wait_analysis((await f.post('analysis',dict(scope='portfolio',purpose='recap')))['id'])
        last=recap['input']['daily_recap']['tracked_theses'][0]['last_review']
        self.assertEqual((last['outcome'],last['evidence']),('wait','报告尚未公布'))
        self.assertIn('portfolio_review',recap['input'])
        closed_record=await f.post(path,{**record,'revision':1,'close':True,'outcome':'skip','conclusion':'无新增配置需求',
                                        'source':dict(kind='analysis',id=recap['id']),'evidence':''})
        self.assertTrue(closed_record['closed'])
        self.assertEqual([event['outcome'] for event in closed_record['reviews']],['wait','skip'])
        self.assertEqual(closed_record['reviews'][-1]['source']['id'],recap['id'])
        self.assertEqual((await f.client.get('/api/dashboard')).json()['review_queue']['tracked'],0)
        self.assertEqual((await f.client.get('/api/portfolio')).json(),before)

    async def test_home_evidence_and_quick_review_work_without_quotes_or_trades(self):
        from investment import key
        from review_evidence import from_assets
        from test_workbench import sample

        f=self.f
        _, assets=self.assets()
        asset=assets[0]; k=key(asset); day=f.now.date().isoformat()
        with sqlite3.connect(Path(f.temp.name)/'app.db',factory=ClosingConnection) as c:
            for identity,stamp,report_day,profit in (
                ('old','2026-11-03T10:00:00+08:00','2026-06-30','5000'),
                ('new','2026-11-04T09:00:00+08:00','2026-09-30','3000'),
            ):
                assessment={**sample(),'invalidations':['经营现金流或利润持续恶化']}
                reports=[dict(report_date=report_day,published_date=stamp[:10],values={'归母净利润元':profit})]
                if identity=='new':
                    reports.append(dict(report_date='2025-09-30',published_date='2025-11-01',values={'归母净利润元':'2000'}))
                research=dict(financial_trends=dict(status='available',url='https://example.invalid/financial',reports=reports))
                body=dict(captured_at=stamp,assets=[{**asset,'research':research}],
                          analysis_pipeline=dict(stages=[dict(id='security',asset=asset,assessment=assessment,
                                                            status='completed',finished_at=stamp)]))
                if identity=='new':
                    body['review_facts']=from_assets(body['assets'],stamp)
                    body['review_facts'][k]['financial'].pop('same_period')
                c.execute("INSERT INTO analyses(id,status,scope,requested_at,finished_at,model,base_url,input_json) VALUES (?,'completed','security',?,?,'mock','https://example.invalid',?)",
                          (identity,stamp,stamp,json.dumps(body)))
            c.execute("INSERT INTO alert_events VALUES ('alert','rule',?,'10',?,?,?,'above','9',NULL)",
                      (f.now.isoformat(),f.now.isoformat(),asset['name'],asset['code']))

        with patch('app.stock_quote',side_effect=AssertionError('本地待办不应等待行情')) as quote:
            response=await f.client.get('/api/dashboard/reviews')
            self.assertEqual(response.status_code,200,response.text)
            queue=response.json()['review_queue']
            quote.assert_not_called()
        self.assertEqual([item['kind'] for item in queue['items']],['research','alert'])
        change=queue['items'][0]['change']
        self.assertFalse(change['direction_changed'])
        self.assertEqual(change['facts'][0]['before_date'],'2025-09-30')
        self.assertEqual(change['facts'][0]['values'][0],
                         dict(label='归母净利润（累计，元）',before='2000',after='3000',yoy_pct='50.00'))
        self.assertEqual(change['facts'][0]['url'],'https://example.invalid/financial')
        self.assertEqual(change['conditions'][0],'经营现金流或利润持续恶化')

        before=(await f.client.get('/api/transactions')).json()
        tomorrow=(f.now.date()+timedelta(days=1)).isoformat()
        params=dict(key=k,source=dict(kind='analysis',id='old'),trigger='核对原判断的经营变化',
                    next_step='继续跟踪经营变化',review_on=tomorrow,
                    initial_review=dict(outcome='hold',review_on=tomorrow,source=dict(kind='analysis',id='new')))
        saved=await f.post('thesis-reviews',params)
        self.assertEqual(saved['origin']['id'],'old')
        self.assertEqual(saved['reviews'][0]['source']['id'],'new')
        self.assertEqual((await f.post('thesis-reviews',params))['revision'],1)
        self.assertEqual([item['kind'] for item in (await f.client.get('/api/dashboard/reviews')).json()['review_queue']['items']],['alert'])
        path='thesis-reviews/'+saved['id']+'/record'
        rejected=await f.client.post('/api/'+path,headers=f.headers,json=dict(quick=True,revision=1,outcome='adjust',review_on=day))
        self.assertEqual(rejected.status_code,400)
        waiting=await f.post(path,dict(quick=True,revision=1,outcome='wait',review_on=tomorrow))
        self.assertEqual(waiting['trigger'],params['trigger'])
        self.assertEqual(waiting['next_step'],params['next_step'])
        self.assertEqual([row['outcome'] for row in waiting['reviews']],['hold','wait'])
        self.assertEqual((await f.client.get('/api/transactions')).json(),before)
        self.assertEqual(f.calls,0)

    async def test_home_mark_seen_keeps_tracking_and_reopens_only_for_new_triggers(self):
        from investment import key
        from test_workbench import sample

        f=self.f
        _,assets=self.assets()
        asset=assets[0]
        day=f.now.date().isoformat()
        before=(await f.client.get('/api/transactions')).json()

        def save(identity, stamp, period, profit, announcements=()):
            reports=[dict(report_date=period,published_date=stamp[:10],values={'归母净利润元':profit})]
            official=dict(status='available',items=[dict(article_id=article,title=title,date=stamp[:10])
                                                   for article,title in announcements])
            evidence=dict(financial_trends=dict(status='available',reports=reports),official_announcements=official)
            stage=dict(id='security',asset=asset,assessment=sample(),status='completed',finished_at=stamp)
            body=dict(captured_at=stamp,assets=[{**asset,'research':evidence}],analysis_pipeline=dict(stages=[stage]))
            with sqlite3.connect(Path(f.temp.name)/'app.db',factory=ClosingConnection) as c:
                c.execute("INSERT INTO analyses(id,status,scope,requested_at,finished_at,model,base_url,input_json) VALUES (?,'completed','security',?,?,'mock','https://example.invalid',?)",
                          (identity,stamp,stamp,json.dumps(body)))

        async def queue(path='/api/dashboard/reviews'):
            result=await f.client.get(path)
            self.assertEqual(result.status_code,200,result.text)
            return result.json()['review_queue']

        path='dashboard/reviews/seen'
        save('prior','2026-11-03T10:00:00+08:00','2026-06-30','5000')
        save('first','2026-11-04T09:00:00+08:00','2026-09-30','3000')
        financial=(await queue())['items'][0]
        self.assertEqual(financial['change']['facts'][0]['kind'],'financial')
        self.assertTrue((await f.post(path,dict(tokens=financial['seen_tokens'])))['ok'])
        self.assertTrue((await f.post(path,dict(tokens=financial['seen_tokens'])))['ok'])
        self.assertFalse((await queue('/api/dashboard'))['items'])
        self.assertEqual((await f.client.get('/api/thesis-reviews')).json()['tracks'],[])
        self.assertEqual((await f.client.get('/api/transactions')).json(),before)

        save('repeat','2026-11-04T09:10:00+08:00','2026-09-30','3000.00')
        self.assertFalse((await queue())['items'])
        self.assertFalse((await queue())['other_items'])
        ordinary=(('regular','关于召开股东大会的通知'),)
        save('regular','2026-11-04T09:20:00+08:00','2026-09-30','3000',ordinary)
        result=await queue()
        self.assertFalse(result['items'])
        regular=result['other_items'][0]
        self.assertEqual(regular['reason'],'有一般披露更新')
        risky=ordinary+(('risk','关于收到行政处罚决定书的公告'),)
        save('risk','2026-11-04T09:30:00+08:00','2026-09-30','3000',risky)
        important=(await queue())['items'][0]
        self.assertIn(['处罚'],[fact['risk_keywords'] for fact in important['change']['facts']])
        await f.post(path,dict(tokens=regular['seen_tokens']))
        important=(await queue())['items'][0]
        self.assertEqual([fact['risk_keywords'] for fact in important['change']['facts']],[['处罚']])
        stale=await f.client.post('/api/'+path,headers=f.headers,json=dict(tokens=['f'*64]))
        self.assertEqual(stale.status_code,409)
        await f.post(path,dict(tokens=important['seen_tokens']))

        track=await f.post('thesis-reviews',dict(key=key(asset),source=dict(kind='analysis',id='risk'),
            trigger='有新财报时复查',next_step='核对财务变化',review_on=day))
        due=(await queue())['items'][0]
        self.assertEqual(due['reason'],'已到复查日期')
        await f.post(path,dict(tokens=due['seen_tokens']))
        self.assertFalse((await queue())['items'])
        self.assertEqual((await f.client.get('/api/thesis-reviews')).json()['tracks'],[track])
        await self.buy()
        holding=next(item for item in (await queue())['other_items'] if item['kind']=='thesis')
        self.assertEqual(holding['reason'],'持仓数量已变化')
        await f.post(path,dict(tokens=holding['seen_tokens']))
        self.assertEqual((await queue())['thesis_count'],0)

        tomorrow=(f.now.date()+timedelta(days=1)).isoformat()
        updated=await f.post('thesis-reviews/'+track['id']+'/record',
            dict(quick=True,revision=track['revision'],outcome='wait',review_on=tomorrow,
                 expected_quantity=holding['review']['holding_quantity']))
        self.assertEqual(len(updated['reviews']),1)
        f.now+=timedelta(days=1)
        self.assertEqual((await queue())['items'][0]['reason'],'已到复查日期')
        self.assertEqual(f.calls,0)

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

    async def test_dashboard_keeps_one_account_snapshot_during_quote_fetch(self):
        f=self.f
        entered=threading.Event();release=threading.Event()

        def slow_quote(code,market):
            entered.set()
            if not release.wait(10):raise TimeoutError('test quote was not released')
            return dict(code=code,name='测试股份',price='10',previous_close='10',source_time=f.now.isoformat())

        with patch('app.stock_quote',side_effect=slow_quote):
            pending=asyncio.create_task(f.client.get('/api/dashboard?force=true'))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait,5))
                await self.buy()
                await f.post('funds-estimate',dict(amount='8995'))
            finally:
                release.set()
                previous=(await pending).json()
        current=(await f.client.get('/api/dashboard')).json()
        self.assertEqual((previous['rows'][0]['quantity'],previous['cash']['amount'],previous['stock_day_pnl']),('100','10000','0.00'))
        self.assertEqual((current['rows'][0]['quantity'],current['cash']['amount'],current['stock_day_pnl']),('200','8995','-5.00'))
        self.assertTrue(previous['cash']['confirmed'])
        self.assertTrue(current['cash']['confirmed'])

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

    async def test_invalid_candidate_does_not_replace_current_database(self):
        f=self.f
        backup=await f.client.get('/api/backup')
        self.assertEqual(backup.status_code,200)
        candidate=Path(f.temp.name)/'candidate.db'
        candidate.write_bytes(backup.content)
        with sqlite3.connect(candidate,factory=ClosingConnection) as c:
            c.execute("INSERT INTO settings VALUES ('screen-status','malformed')")
        await f.post('funds-estimate',dict(amount='12345'))
        response=await f.client.post('/api/backup/restore',content=candidate.read_bytes(),headers=f.headers)
        self.assertEqual(response.status_code,400)
        cash=(await f.client.get('/api/funds-estimate')).json()
        self.assertEqual(cash['amount'],'12345')
        self.assertFalse(list((Path(f.temp.name)/'backups').glob('before-restore-*.db')))

    async def test_restore_refuses_while_screening(self):
        f=self.f
        backup=await f.client.get('/api/backup')
        entered=threading.Event();release=threading.Event()

        def fetch():
            entered.set()
            if not release.wait(10):raise TimeoutError('test screening was not released')
            return dict(count=1)

        def filter_universe(universe,preferences,held,day,template):
            return dict(date=day,excluded={},shortlist=[])

        with patch('action_plans.fetch_universe',side_effect=fetch),patch('action_plans.filter_universe',side_effect=filter_universe):
            await f.post('candidates',dict(template='quality'))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait,5))
                response=await f.client.post('/api/backup/restore',content=backup.content,headers=f.headers)
                self.assertEqual(response.status_code,400)
                self.assertIn('候选筛选',response.json()['detail'])
            finally:
                release.set()
                for handler in f.app.router.on_shutdown:await handler()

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
        with sqlite3.connect(Path(f.temp.name)/'app.db',factory=ClosingConnection) as c:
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
