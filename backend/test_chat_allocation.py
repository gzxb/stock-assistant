"""Account arithmetic stays in software; private facts still require the user."""
import json
import unittest
from unittest.mock import patch
from chat_allocation import check,fund_recommendation
from chat_context import tool_summary
from chat_facts import registry
import test_chat


class AllocationTests(unittest.TestCase):
    def inputs(self):
        rows=[dict(market='SZ',kind='stock',code='000001',market_value='8000'),
              dict(market='OTC',kind='fund',code='000470',market_value='1000')]
        cash=dict(amount='3500.10',confirmed=True,confirmation_status='confirmed')
        preferences=dict(confirmed=True,cash_reserve='3000.00',stock_limit='60',single_limit='20',trade_budget=None)
        recurring=dict(plan=dict(enabled=True,base_amount='1000',min_amount='500',max_amount='1500',allow_pause=True),
                       execution=dict(total='0.00'),schedule=dict(scheduled_date='2026-12-10'))
        return rows,cash,preferences,recurring

    def test_cash_and_concentration_are_computed_without_buy_target(self):
        rows,cash,prefs,weekly=self.inputs();result=check(rows,cash,prefs,weekly,'2026-12-10')
        self.assertEqual(result['deployable_cash_ceiling'],'500.10')
        self.assertEqual(result['reserve_shortfall'],'0.00')
        self.assertEqual(result['direct_stock_pct'],'64.00')
        self.assertIs(result['stock_limit_exceeded'],True)
        self.assertEqual(result['single_stock_breaches'][0]['excess_value'],'5499.98')
        self.assertEqual(result['allocation_gap_status'],'requires_software_research')
        self.assertTrue(result['recurring']['enabled'])
        prefs['trade_budget']='200.01'
        self.assertEqual(check(rows,cash,prefs,weekly,'today')['deployable_cash_ceiling'],'200.01')
        cash['amount']='2999.99';r=check(rows,cash,prefs,weekly,'today')
        self.assertEqual(r['cash_check'],'reserve_shortfall');self.assertEqual(r['reserve_shortfall'],'0.01')

    def test_missing_values_and_unconfirmed_cash_never_become_zero_or_buy_permission(self):
        rows,cash,prefs,weekly=self.inputs();rows[1]['market_value']=None
        r=check(rows,cash,prefs,weekly,'today')
        self.assertFalse(r['complete_valuation']);self.assertIsNone(r['direct_stock_pct'])
        self.assertIsNone(r['stock_limit_exceeded']);self.assertEqual(r['single_stock_breaches'],[])
        self.assertEqual(r['deployable_cash_ceiling'],'500.10')
        cash['confirmed']=False;cash['confirmation_status']='changed';r=check(rows,cash,prefs,weekly,'today')
        self.assertEqual(r['cash_check'],'needs_user_fact');self.assertIsNone(r['deployable_cash_ceiling'])
        cash['confirmed']=True;prefs['confirmed']=False
        self.assertIsNone(check(rows,cash,prefs,weekly,'today')['stock_limit_pct'])

    def test_constraint_assessment_survives_repeated_compression_and_numeric_slots(self):
        assessment=check(*self.inputs(),'2026-12-10')
        value=dict(as_of='2026-12-10',coverage=dict(scope='all_holdings',total=2),roster=[],allocation_check=assessment,
                   assets=[dict(note='large'*1000)]*100)
        for limit in (10000,1800,700):
            value=tool_summary('portfolio',value,limit)
            self.assertEqual(value['allocation_check'],assessment)
        facts=registry([dict(tool='portfolio',status='completed',evidence_id='own',result=value)])
        self.assertTrue(any(f['value']=='500.10' and f['unit']=='元' for f in facts))
        self.assertTrue(any(f['value']=='64.00' and f['unit']=='%' for f in facts))

    def test_fund_result_survives_compression_and_invalid_plan_never_grants_amounts(self):
        plan=dict(id='current',status='completed',validity='valid',created_at='2026-12-10',
            calculation=dict(fund_weekly=dict(status='allocated',total='100.01',items=[dict(key='OTC|fund|000470',amount='100.01',decision='invest')])) )
        result=dict(plan={},fund_recommendation=fund_recommendation(plan),extra='large'*1000)
        for _ in range(2):result=tool_summary('task',result,700)
        facts=registry([dict(tool='task',status='completed',evidence_id='own',result=result)])
        self.assertEqual([f['value'] for f in facts],['100.01','100.01'])
        plan['validity']='review';result['fund_recommendation']=fund_recommendation(plan)
        self.assertEqual(registry([dict(tool='task',status='completed',evidence_id='own',result=result)]),[])


class AllocationChatTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f=test_chat.ChatTests();await self.f.asyncSetUp();self.addCleanup(self.f.doCleanups)

    async def asyncTearDown(self):await self.f.asyncTearDown()

    async def test_selected_plan_keeps_fund_decision_and_amount_without_research(self):
        f=self.f;s=await f.new()
        route=next(r for r in f.app.routes if getattr(r,'path',None)=='/api/action-plans/{identity}' and 'GET' in r.methods)
        route.endpoint=lambda identity:dict(id=identity,status='completed',validity='valid',created_at='2026-12-10',
            stages=[dict(key='SZ|stock|000001',reason='large'*1000)]*20,
            execution_calculation=dict(fund_weekly=dict(status='allocated',total='100.01',
                items=[dict(key='OTC|fund|000470',amount='100.01',decision='invest',reason='合成比较完成')])) )
        async def model(config,messages):
            data=json.loads(messages[-1]['content'])
            self.assertNotIn('tools',data)
            result=data['tool_results'][0]['result']['fund_recommendation']
            self.assertEqual(result['status'],'allocated');self.assertEqual(result['items'][0]['decision'],'invest')
            fact=next(fact for fact in data['verified_facts'] if fact['label']=='有效方案基金建议投入，非已执行')
            return json.dumps(dict(conclusion='已有方案给出基金选择和金额',facts='方案建议[[fact:'+fact['id']+']]',
                conditions='这是建议，实际执行后才更新记录',risks='需核对渠道限制',citations=data['valid_citations'])),'mock'
        with patch('app.request_analysis_model',model):
            r=await f.done(await f.post('/api/chat/sessions/'+s['id']+'/messages',dict(text='解释推荐',
                request_id='selected-fund-recommendation',report_task_id='plan:synthetic',answer_only=True)))
        self.assertEqual(r['status'],'completed',r)
        self.assertEqual(r['budget']['research'],0);self.assertEqual(r['budget']['model_calls'],1)
        self.assertIn('100.01 元',f.app.state.chat['detail'](s['id'])['messages'][-1]['body'])

    async def test_current_inputs_reach_answer_with_exact_amounts_and_no_confirmation_card(self):
        f=self.f;s=await f.new()
        await f.post('/api/investment',dict(confirmed=True,cash_reserve='3000',stock_limit='70',single_limit='20'))
        await f.post('/api/funds-estimate',dict(amount='3500.10'))
        original=f.patch.new;seen=[]
        async def model(config,messages):
            data=json.loads(messages[-1]['content'])
            if 'tools' in data:return await original(config,messages)
            a=data['tool_results'][0]['result']['allocation_check'];seen.append(a)
            fact=next(fact for fact in data['verified_facts'] if fact['label'].startswith('扣除储备'))
            return json.dumps(dict(conclusion='资金约束已由程序核算，基金选择尚需研究',
                facts='资金上限[[fact:'+fact['id']+']]',conditions='软件继续比较有效研究，不改变每周计划',
                risks='上限不是建议投入额',citations=data['valid_citations'])),'mock'
        with patch('app.request_analysis_model',model):r=await f.done(await f.send(s))
        self.assertEqual(r['status'],'completed',r);self.assertEqual(r['confirmations'],[])
        self.assertEqual(seen[0]['cash_check'],'surplus_available')
        self.assertEqual(seen[0]['cash_reserve'],'3000.00')
        self.assertIn('500.10 元',f.app.state.chat['detail'](s['id'])['messages'][-1]['body'])
        security=await f.new('security',security_key='SZ|stock|000001')
        result=await f.app.state.chat['invoke'](security,'portfolio',dict(key='SZ|stock|000001'),r['id'])
        self.assertNotIn('allocation_check',result)
