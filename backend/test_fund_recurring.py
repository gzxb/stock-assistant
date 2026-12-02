import copy
import json
import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

from fund_recurring import settings,context,calculate
from investment import DEFAULTS,key,parse_proposals
import test_action_plans as fixtures


def fund(code='000471',**changes):
    return dict(dict(market='OTC',kind='fund',code=code,name='样例基金',quantity='100',market_value='100',quote_usable=True),**changes)


def proposal(a,**changes):
    return dict(dict(key=key(a),action='hold',priority=1,reason='资产配置补充',risks=[],invalidations=[],
        evidence_ids=[key(a)+':fund_profile'],fund_weight='1'),**changes)


class BudgetTests(unittest.TestCase):
    def run_budget(self,**changes):
        args=dict(plan=settings(dict(enabled=True)),budget=dict(adjustment_pct='0',reason='沿用基准'),
            assets=[fund()],proposals=[proposal(fund())],cash='10000',preferences=copy.deepcopy(DEFAULTS),today=date(2026,11,5))
        args.update(changes)
        return calculate(**args)

    def test_schedule_bounds_and_no_accumulation(self):
        plan=settings({})
        self.assertEqual(context(plan,date(2026,11,5))['scheduled_date'],'2026-11-05')
        self.assertEqual(context(plan,date(2026,11,9))['scheduled_date'],'2026-11-12')
        self.assertEqual(self.run_budget()['total'],'1000.00')
        self.assertEqual(self.run_budget(budget=dict(adjustment_pct='90',reason='增加'))['total'],'1500.00')
        self.assertEqual(self.run_budget(budget=dict(adjustment_pct='-90',reason='减少'))['total'],'500.00')
        for changes in ({'base_amount':'NaN'},{'min_amount':'1001'},{'max_amount':'999'},{'weekday':True},{'base_amount':'1.001'},{'fund_keys':['a','a']}):
            with self.assertRaises(ValueError):settings(changes)

    def test_pause_and_cash_reserve_even_below_minimum(self):
        self.assertEqual(self.run_budget(budget=dict(adjustment_pct='-100',reason='暂停'))['total'],'0.00')
        self.assertEqual(self.run_budget(plan=settings(dict(allow_pause=False)),budget=dict(adjustment_pct='-100',reason='暂停'))['total'],'500.00')
        self.assertEqual(self.run_budget(cash='600',preferences={**DEFAULTS,'cash_reserve':'450'})['total'],'150.00')
        self.assertEqual(self.run_budget(cash='0')['total'],'0.00')
        self.assertEqual(self.run_budget(preferences={**DEFAULTS,'trade_budget':'200'})['total'],'200.00')

    def test_weights_cents_and_no_sell_proceeds(self):
        assets=[fund('000001'),fund('000002'),fund('000003')]
        result=self.run_budget(assets=assets,proposals=[proposal(a) for a in assets])
        self.assertEqual([r['amount'] for r in result['items']],['333.33','333.33','333.34'])
        self.assertEqual(sum(Decimal(r['amount']) for r in result['items']),Decimal(result['total']))
        result=self.run_budget(assets=assets,proposals=[proposal(assets[0]),proposal(assets[1],action='exit'),proposal(assets[2],action='observe')],cash='200')
        self.assertEqual([r['amount'] for r in result['items']],['200.00','0.00','0.00'])

    def test_excluded_missing_evidence_stale_and_incomplete(self):
        self.assertEqual(self.run_budget(plan=settings(dict(fund_keys=['OTC|fund|000999'])))['total'],'0.00')
        self.assertEqual(self.run_budget(proposals=[proposal(fund(),evidence_ids=[])])['total'],'0.00')
        self.assertEqual(self.run_budget(assets=[fund(quote_usable=False)])['total'],'0.00')
        self.assertEqual(self.run_budget(assets=[fund(market_value=None)])['total'],'0.00')

    def test_model_output_validation(self):
        a=fund();ids={key(a):{key(a)+':fund_profile',key(a)+':quote'}}
        data=dict(summary='本周计划',suggestions=[proposal(a)],fund_weekly=dict(adjustment_pct='-20',reason='适当保留资金'))
        self.assertEqual(parse_proposals(json.dumps(data),[a],ids,True)['fund_weekly']['adjustment_pct'],'-20')
        for changes in ({'fund_weight':'NaN'},{'fund_weight':'101'},{'action':'exit'},{'evidence_ids':[key(a)+':quote']}):
            with self.assertRaises(ValueError):parse_proposals(json.dumps({**data,'suggestions':[proposal(a,**changes)]}),[a],ids,True)
        with self.assertRaises(ValueError):parse_proposals(json.dumps({**data,'fund_weekly':None}),[a],ids,True)


class RecurringApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case=fixtures.ActionPlanTests()
        await self.case.asyncSetUp()
        self.addCleanup(self.case.doCleanups)
        self.addAsyncCleanup(self.case.asyncTearDown)
        await self.case.post('fund-positions',dict(positions=[dict(code='000471',name='测试基金',category='bond',units='100',total_cost='100')]))

    async def test_saved_plan_generation_preview_and_invalidation(self):
        case=self.case
        saved=await case.post('fund-recurring',dict(enabled=True))
        self.assertEqual(saved['plan']['base_amount'],'1000.00')
        bad=await case.client.post('/api/fund-recurring',json=dict(enabled=True,fund_keys=['OTC|fund|999999']),headers=case.headers)
        self.assertEqual(bad.status_code,400)
        before=(await case.client.get('/api/fund-positions')).json()
        seen=[]
        async def model(config,messages):
            payload=json.loads(messages[-1]['content'].rsplit('\n',1)[1]);seen.append(payload)
            suggestions=[]
            for a in payload['assets']:
                p=proposal(a,evidence_ids=[key(a)+(':fund_profile' if a['kind']=='fund' else ':financial_trends')])
                if a['kind']=='stock':p.update(action='add',fund_weight='0',target_min='30',target_max='40',price_min='9',price_max='11')
                suggestions.append(p)
            return fixtures.model_result(payload,dict(summary='本周按基准投入',suggestions=suggestions,fund_weekly=dict(adjustment_pct=0,reason='沿用基准'))),'mock'
        def research(name,*args):
            return dict(status='available',source='模拟资料',published_date='2026-11-03') if name in ('fund_profile','financial_trends') else dict(status='unavailable')
        with patch('app.fund_quote',return_value=dict(code='000471',unit_nav='1',nav_date='2026-11-03')),patch('app.collect_research',side_effect=research),patch('app.request_analysis_model',model):
            plan=await case.generated()
            calc=plan['calculation'];weekly=calc['fund_weekly']
            self.assertEqual(weekly['total'],'1000.00')
            self.assertEqual(weekly['items'][0]['amount'],'1000.00')
            self.assertLessEqual(Decimal(calc['combined_buy_budget']),Decimal('10000'))
            self.assertEqual(Decimal(calc['remaining_after_funds'])+Decimal(calc['combined_buy_budget']),Decimal('10000'))
            self.assertTrue(all(p['fund_recurring']['enabled'] for p in seen))
            self.assertTrue(all('decision_framework' in p for p in seen))
            for payload in seen:
                frame=payload['decision_framework']
                self.assertEqual(len(frame['stocks'])+len(frame['funds']),len(payload['assets']))
            self.assertEqual(plan['result_status'],'needs_review')
            self.assertTrue(any('取舍' in n for n in plan['notices']))
            self.assertIn('review',calc['decision_framework'])
            self.assertEqual(len(seen),3)
            repeat=await case.post('action-plans',dict(force=True))
            repeat=await case.wait(repeat['id'])
            self.assertEqual(repeat['status'],'completed')
            self.assertEqual(len(seen),4)  # Reuse both asset studies, only resummarize the portfolio.
            self.assertEqual(repeat['calculation']['fund_weekly']['total'],'1000.00')
            preview=await case.post('action-plans/'+plan['id']+'/preview',dict(selected=['SZ|stock|000001'],budget='8000'))
            self.assertEqual(preview['calculation']['fund_weekly'],weekly)
            self.assertGreaterEqual(Decimal(preview['calculation']['remaining_after_funds']),0)
        self.assertEqual((await case.client.get('/api/fund-positions')).json(),before)
        await case.post('fund-recurring',dict(enabled=True,base_amount='1200'))
        self.assertTrue((await case.client.get('/api/action-plans/'+plan['id'])).json()['input_changed'])
        self.assertEqual(case.app.state.action_features['context']()['fund_recurring']['base_amount'],'1200.00')

    async def test_settings_survive_restart_without_cash_change(self):
        from app import create_app
        import httpx
        case=self.case
        cash=(await case.client.get('/api/funds-estimate')).json()
        await case.post('fund-recurring',dict(enabled=True,fund_keys=['OTC|fund|000471']))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(case.temp.name)),base_url='http://testserver') as client:
            data=(await client.get('/api/fund-recurring')).json()
            self.assertTrue(data['plan']['enabled'])
            self.assertEqual(data['plan']['fund_keys'],['OTC|fund|000471'])
            self.assertEqual((await client.get('/api/funds-estimate')).json(),cash)
