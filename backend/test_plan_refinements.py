"""Regressions for bounded reassessment, price evidence and the daily work list."""
import copy
import json
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import Mock, patch
from execution_prices import load, checked
from execution_review import price_changes, guarded, portfolio_crossings, fund_execution
from investment import DEFAULTS, key
from portfolio_decisions import parse
from research import TZ
from test_fund_recurring import fund, proposal
from fund_recurring import calculate, settings
import test_action_plans as fixtures


class RefinementTests(unittest.TestCase):
    def test_insufficient_data_cannot_become_a_pause_via_summary(self):
        a=fund();k=key(a)
        for decision in ('keep','observe'):
            old=proposal(a,action='observe',fund_weight='0',fund_decision='insufficient_data',evidence_ids=[k+':fund_profile'])
            result=parse(json.dumps(dict(summary='资料仍不足',portfolio_decisions=[dict(key=k,decision=decision,priority=1,fund_weight=0)],fund_weekly=dict(adjustment_pct=0,reason='基准'))),[a],[old],True)
            self.assertEqual(result['suggestions'][0]['fund_decision'],'insufficient_data')
            weekly=calculate(settings(dict(enabled=True)),result['fund_weekly'],[a],result['suggestions'],'50000',DEFAULTS,date(2026,11,5))
            self.assertEqual(weekly['status'],'incomplete')
        old['fund_decision']='no_add'
        result=parse(json.dumps(dict(summary='有依据不追加',portfolio_decisions=[dict(key=k,decision='observe',priority=1,fund_weight=0)],fund_weekly=dict(adjustment_pct=0,reason='基准'))),[a],[old],True)
        self.assertEqual(result['suggestions'][0]['fund_decision'],'no_add')

    def test_price_source_requires_unadjusted_complete_valid_bars(self):
        now=datetime(2026,11,9,10,tzinfo=TZ)
        response=Mock();response.json.return_value={'data':{'sz000001':{'qfqday':[['2026-11-06','9','10','11','8','100']]}}}
        with patch('execution_prices.httpx.get',return_value=response):
            with self.assertRaises(ValueError):load('000001','SZ')
            for bad in ('NaN','-1'):
                response.json.return_value={'data':{'sz000001':{'day':[['2026-11-06','9',bad,'11','8','100']]}}}
                with self.assertRaises((ValueError,ArithmeticError)):load('000001','SZ')
            response.json.return_value={'data':{'sz000001':{'day':[['2026-11-06','9','10','11','8','100'],['2026-11-09','10','10.5','11','9','200']]}}}
            with patch('execution_prices.datetime') as clock:
                clock.now.return_value=now
                source=load('000001','SZ')
            self.assertEqual(source['end_date'],'2026-11-06');self.assertEqual(source['latest']['close'],'10')
            calendar=Mock();calendar.previous.return_value='2026-11-06'
            a=dict(quote=dict(source_time=now.isoformat(),previous_close='10'))
            self.assertEqual(checked(source,a,'2026-11-06',calendar)['status'],'available')
            a['quote']['previous_close']='5'
            self.assertEqual(checked(source,a,'2026-11-06',calendar)['status'],'unavailable')
            self.assertEqual(checked(source,a,'2026-11-05',calendar)['status'],'unavailable')

    def test_only_changed_security_is_guarded_and_funds_are_independent(self):
        old=dict(captured_at='2026-11-09T10:00:00+08:00',cash=dict(amount='10000'),assets=[dict(market='SZ',kind='stock',code=c,price='10',market_value='1000') for c in ('000001','000002')])
        new=copy.deepcopy(old);new['assets'][0].update(price='10.3',market_value='1030')
        changed=price_changes(old,new);rows=[dict(key=key(a),action='exit',direction='exit') for a in old['assets']]
        output=guarded(rows,changed['review_keys'])
        self.assertEqual([r['action'] for r in output],['observe','exit'])
        self.assertFalse(portfolio_crossings(old,new,DEFAULTS))
        a=fund();a['subscription_rules']=dict(status='available',retrieved_at=old['captured_at'],fields={'申购状态':'开放申购','申购起点':'10元','日累计申购限额':'无限额'})
        weekly=dict(items=[dict(key=key(a),amount='1000')])
        fund_execution(weekly,[a],datetime.fromisoformat(old['captured_at']))
        self.assertEqual(weekly['execution_status'],'public_checked')
        new['assets'][0]['market_value']='3000'
        self.assertIn('000001单只仓位上限',portfolio_crossings(old,new,DEFAULTS))


class RefinementApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case=fixtures.ActionPlanTests();await self.case.asyncSetUp()
        self.addCleanup(self.case.doCleanups);self.addAsyncCleanup(self.case.asyncTearDown)
        c=self.case;self.prices={'000001':'10','000002':'10'};self.calls=[]
        rows=[dict(market='SZ',kind='stock',code=code,name=code,quantity='100',unit_cost='8') for code in self.prices]
        opening=await c.post('portfolio/preview',dict(date='2026-11-01',cash='0',positions=rows))
        await c.post('portfolio/confirm',dict(token=opening['token']))
        await c.post('fund-positions',dict(positions=[dict(code='000471',name='测试基金',category='bond',units='100',total_cost='100')]))
        await c.post('fund-recurring',dict(enabled=True));await c.post('funds-estimate',dict(amount='10000'))
        def quote(code,market):return dict(code=code,name=code,price=self.prices[code],previous_close='9.9',limit_up='11',limit_down='9',source_time=c.now.isoformat())
        def research(name,*args):
            if name=='fund_rules':return dict(status='available',retrieved_at=c.now.isoformat(),fields={'申购状态':'开放申购','申购起点':'10元','日累计申购限额':'无限额'})
            return dict(status='available') if name in ('financial_trends','fund_profile') else dict(status='unavailable')
        for p in (patch('app.stock_quote',side_effect=quote),patch('app.collect_research',side_effect=research),patch('app.fund_quote',return_value=dict(code='000471',unit_nav='1',nav_date='2026-11-03')),patch('app.request_analysis_model',self.model)):
            p.start();self.addCleanup(p.stop)

    async def model(self,config,messages):
        payload=json.loads(messages[-1]['content'].rsplit('\n',1)[1]);summary='security_proposals' in payload
        self.calls.append('portfolio' if summary else payload['assets'][0]['key'])
        suggestions=[]
        for a in payload['assets']:
            stock=a['kind']=='stock'
            from test_exit_decisions import exit_review
            suggestions.append(dict(key=a['key'],action='exit' if stock else 'hold',priority=1,
                target_min=0,target_max=0,price_min=9,price_max=11,reason='基于财务与风险的退出，或债券补充',risks=[],invalidations=[],
                evidence_ids=[a['key']+(':financial_trends' if stock else ':fund_profile')],fund_weight=0 if stock else 1,
                **(dict(exit_review=exit_review()) if stock else {})))
        return fixtures.model_result(payload,dict(summary='逐项核对',suggestions=suggestions,fund_weekly=dict(adjustment_pct=0,reason='基准',comparison_reason='同用途比较',risk_reason='风险比较'))),'mock'

    async def test_local_reassessment_preserves_other_baselines_and_fund_plan(self):
        c=self.case;p=await c.generated();initial_calls=len(self.calls)
        await c.post('action-plans/'+p['id']+'/reminder',dict(key='SZ|stock|000001',direction='above',threshold='10'))
        rule=(await c.client.get('/api/alerts')).json()['rules'][0]
        self.assertFalse(c.app.state.action_features['alert_quote_valid'](rule,dict(price='10.4')))
        c.now+=timedelta(minutes=1);self.prices.update({'000001':'10.4','000002':'10.2'})
        refreshed=await c.post('action-plans/'+p['id']+'/recheck',{})
        calc=refreshed['execution_calculation'];by={r['key']:r for r in calc['items']}
        self.assertEqual(by['SZ|stock|000001']['quantity'],'0')
        self.assertEqual(by['SZ|stock|000002']['quantity'],'100')
        self.assertEqual(calc['fund_weekly']['execution_status'],'public_checked')
        self.assertTrue(refreshed['resume']['affected'])
        self.assertFalse(c.app.state.action_features['alert_valid'](rule))
        rejected=await c.post('action-plans/'+p['id']+'/preview',dict(selected=['SZ|stock|000001']))
        self.assertFalse(rejected['selectable'])
        accepted=await c.post('action-plans/'+p['id']+'/preview',dict(selected=['SZ|stock|000002']))
        self.assertTrue(accepted['selectable'])
        child=await c.post('action-plans/'+p['id']+'/retry',dict(mode='affected'));child=await c.wait(child['id'])
        self.assertEqual(child['status'],'completed',child.get('error'))
        self.assertEqual(self.calls[initial_calls:],['SZ|stock|000001','portfolio'])
        bases={key(a):a['price'] for a in child['research_snapshot']['assets']}
        self.assertEqual(bases['SZ|stock|000001'],'10.4');self.assertEqual(bases['SZ|stock|000002'],'10')
        self.prices['000002']='10.31'
        current=await c.post('action-plans/'+child['id']+'/recheck',{})
        self.assertEqual(current['execution_calculation']['quote_refresh']['review_keys'],['SZ|stock|000002'])
        c.now+=timedelta(hours=2)
        current=(await c.client.get('/api/action-plans/'+child['id'])).json()
        self.assertFalse(current['resume']['affected'])

    async def test_today_is_read_only_and_does_not_present_old_quantities(self):
        c=self.case;p=await c.generated();calls=len(self.calls)
        today=(await c.client.get('/api/action-plans/today')).json()
        self.assertTrue(today['valid']);self.assertEqual(today['counts']['ready'],2)
        self.assertEqual(today['fund_weekly']['proposed_remaining'],'1000.00')
        self.assertEqual(len(self.calls),calls)
        self.prices['000001']='10.4'
        (await c.client.get('/api/dashboard?force=true')).raise_for_status()
        with patch('app.stock_quote',side_effect=AssertionError('今日待办不得重复联网获取行情')):
            today=(await c.client.get('/api/action-plans/today')).json()
        self.assertTrue(today['valid']);self.assertEqual(today['counts']['ready'],1)
        self.assertEqual(next(r for r in today['items'] if r['code']=='000001')['quantity'],'0')
        unchanged=(await c.client.get('/api/action-plans/'+p['id'])).json()
        self.assertNotIn('execution_calculation',unchanged)
        c.now=c.now.replace(hour=16)
        (await c.client.get('/api/dashboard?force=true')).raise_for_status()
        today=(await c.client.get('/api/action-plans/today')).json()
        self.assertTrue(today['valid']);self.assertEqual(today['counts']['ready'],0)
        self.assertEqual(next(r for r in today['items'] if r['code']=='000002')['status'],'conditional')
        c.now+=timedelta(days=5)
        today=(await c.client.get('/api/action-plans/today')).json()
        self.assertFalse(today['valid']);self.assertEqual(today['items'],[])
        self.assertIsNone(today['fund_weekly']['proposed_remaining'])
        self.assertEqual(today['fund_weekly']['week'],'2026-11-09')
        self.assertEqual(today['fund_weekly']['executed_total'],'0.00')

    async def test_actual_price_evidence_is_cached_and_kept_separate(self):
        c=self.case
        session=dict(date='2026-11-03',open='10',close='9.9',low='9.8',high='10.2',volume='100')
        source=dict(status='available',adjustment='未复权',end_date='2026-11-03',latest=session,recent_sessions=[session])
        with patch('app.execution_prices',return_value=source) as loader:
            p=await c.generated();self.assertEqual(loader.call_count,2)
            self.assertIn('SZ|stock|000001:execution_prices',p['evidence_ids']['SZ|stock|000001'])
            c.now+=timedelta(minutes=3)
            p=await c.post('action-plans',dict(force=True));p=await c.wait(p['id'])
            self.assertEqual(p['status'],'completed',p.get('error'));self.assertEqual(loader.call_count,2)
            c.now+=timedelta(minutes=118)
            p=(await c.client.get('/api/action-plans/'+p['id'])).json()
            self.assertFalse(p['resume']['summary'])
