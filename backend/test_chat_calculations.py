"""Decimal calculations depend on current audited facts and preserve scope."""
import json
import unittest
from unittest.mock import patch

import test_chat
from chat_calculations import calculate
from chat_facts import registry
from chat_validation import answer


class CalculationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f=test_chat.ChatTests();await self.f.asyncSetUp();self.addCleanup(self.f.doCleanups)

    async def asyncTearDown(self):await self.f.asyncTearDown()

    def facts(self):return [dict(id='F1',value='1000.10',unit='元',category='cash',as_of='2026-12-09',evidence_id='cash',display='资金1000.10'),dict(id='F2',value='1000.11',unit='元',category='spending',as_of='2026-12-09',evidence_id='plan',display='支出1000.11')]

    def test_budget_and_difference_are_decimal_and_keep_unknowns(self):
        facts=self.facts();result=calculate(dict(operation='budget',operands=['F1','F2']),facts,'2026-12-09')
        self.assertEqual([v['value'] for v in result['values']],['0','0.01'])
        facts[0]['category']='spending'
        result=calculate(dict(operation='difference',operands=['F1','F2']),facts,'2026-12-09')
        self.assertEqual(result['values'][0]['value'],'-0.01')
        result=calculate(dict(operation='sum',operands=['F1','F2']),facts,'2026-12-09')
        self.assertEqual(result['values'][0]['value'],'2000.21')
        for args in (dict(operation='budget',operands=['F2','F1']),dict(operation='sum',operands=['F1','F1']),dict(operation='difference',operands=['F1','F99'])):
            with self.assertRaises(ValueError):calculate(args,facts,'2026-12-09')

    def test_different_scope_units_overlap_and_stale_plan_are_rejected(self):
        facts=self.facts()
        with self.assertRaises(ValueError):calculate(dict(operation='budget',operands=['F1','F2']),facts,'now','SZ|stock|000001')
        facts[0]['category']='fees'
        with self.assertRaises(ValueError):calculate(dict(operation='difference',operands=['F1','F2']),facts,'now')
        facts[1]['category']='fees'
        with self.assertRaises(ValueError):calculate(dict(operation='sum',operands=['F1','F2']),facts,'now')
        facts[1]['unit']='股'
        with self.assertRaises(ValueError):calculate(dict(operation='difference',operands=['F1','F2']),facts,'now')
        out=dict(tool='report',status='completed',evidence_id='old',result=dict(plan=dict(status='completed',validity='stale',created_at='2026-12-09',calculation=dict(buy_spend='200'))))
        self.assertEqual(registry([out]),[])

    def test_nonfinite_extreme_precision_and_repeated_source_are_blocked(self):
        for value in ('NaN','Infinity','1000000000000000001','0.0000000000001'):
            facts=self.facts();facts[0]['value']=value
            with self.assertRaises(ValueError):calculate(dict(operation='budget',operands=['F1','F2']),facts,'now')
        facts=self.facts();facts[0]['category']='spending';facts[1]['evidence_id']=facts[0]['evidence_id']
        with self.assertRaises(ValueError):calculate(dict(operation='sum',operands=['F1','F2']),facts,'now')

    def test_full_fact_catalog_keeps_later_budget_sources_and_stable_ids(self):
        portfolio=dict(tool='portfolio',status='completed',evidence_id='holdings',result=dict(
            as_of='2026-12-09',funds=dict(amount='1000.10',confirmed=True),valuation_rows=[
                dict(market='SZ',kind='stock',code=str(i).zfill(6),quantity='100',market_value='200',pnl='10',quote=dict(source_time='2026-12-09T10:00:00+08:00'))
                for i in range(20)]))
        report=dict(tool='report',status='completed',evidence_id='plan',result=dict(plan=dict(
            status='completed',validity='valid',created_at='2026-12-09',calculation=dict(buy_spend='1000.11'))))
        before=registry([portfolio,report])
        cash=next(f for f in before if f.get('category')=='cash')
        spend=next(f for f in before if f.get('category')=='spending')
        result=calculate(dict(operation='budget',operands=[cash['id'],spend['id']]),before,'2026-12-09')
        after=registry([portfolio,report,dict(tool='calculate',status='completed',evidence_id='calculation',result=result)])
        self.assertEqual(len(after),48)
        self.assertEqual(next(f['value'] for f in after if f['label']=='预算缺口'),'0.01')
        old={f['id']:f for f in before}
        self.assertTrue(all(f==old[f['id']] for f in after if f['id'] in old))
        shortfall=next(f for f in after if f['label']=='预算缺口')
        reply=answer(json.dumps(dict(conclusion='预算不足',facts='缺口[[fact:'+shortfall['id']+']]',
            conditions='核对来源',risks='资料有限',citations=['calculation'])),['calculation'],numeric_facts=after)
        self.assertIn('0.01 元',reply['facts'])

    def test_report_count_is_not_a_fund_unit_but_raw_financial_values_still_fail(self):
        base=dict(conclusion='比较完成',facts='比较两份现有方案及一份报告，差额见程序结果。',conditions='复查',risks='资料有限',citations=['own'])
        self.assertEqual(answer(json.dumps(base),['own'])['facts'],base['facts'])
        for text in ('买入两份基金','持有100份','差额2.01元','两股股票'):
            with self.assertRaises(ValueError):answer(json.dumps({**base,'facts':text}),['own'])

    async def test_budget_uses_current_run_facts_and_renders_with_source(self):
        f=self.f;s=await f.new();await f.post('/api/funds-estimate',dict(amount='1000.10'))
        route=next(r for r in f.app.routes if getattr(r,'path',None)=='/api/action-plans/{identity}' and 'GET' in r.methods)
        route.endpoint=lambda identity:dict(id=identity,status='completed',validity='valid',created_at='2026-12-09',calculation=dict(buy_spend='1000.11',fees='5.01'),stages=[])
        original=f.patch.new
        async def model(config,messages):
            payload=json.loads(messages[-1]['content'])
            if 'tools' in payload:
                if payload['round']==1:calls=[dict(tool='portfolio',arguments={}),dict(tool='report',arguments=dict(task_id='plan:synthetic'))]
                elif payload['round']==2:
                    cash=next(x['id'] for x in payload['verified_facts'] if x.get('category')=='cash')
                    spend=next(x['id'] for x in payload['verified_facts'] if x.get('category')=='spending')
                    calls=[dict(tool='calculate',arguments=dict(operation='budget',operands=[cash,spend]))]
                else:calls=[]
                return json.dumps(dict(calls=calls)),'mock'
            fact=next(x for x in payload['verified_facts'] if x['label']=='预算缺口')
            return json.dumps(dict(conclusion='预算不足',facts='缺口为[[fact:'+fact['id']+']]。',conditions='核对支出',risks='不代表收益',citations=payload['valid_citations'])),'mock'
        with patch('app.request_analysis_model',model):r=await f.done(await f.post('/api/chat/sessions/'+s['id']+'/messages',dict(text='比较预算',request_id='calculate-budget-test',mode='explain')))
        self.assertEqual(r['status'],'completed',r)
        self.assertEqual(r['budget']['research'],0)
        calc=r['tools'][-1]
        self.assertEqual(calc['tool_name'],'calculate');self.assertEqual(calc['result_summary']['values'][1]['value'],'0.01')
        reply=json.loads(f.app.state.chat['detail'](s['id'])['messages'][-1]['body'])
        self.assertIn('0.01 元',reply['facts']);self.assertEqual(reply['verified_facts'][0]['evidence_id'],calc['evidence_ids'][0])

    async def test_raw_numbers_and_other_run_ids_do_not_become_calculation_inputs(self):
        f=self.f;s=await f.new();f.next_calls=[dict(tool='calculate',arguments=dict(operation='budget',operands=['1000','2000']))]
        r=await f.done(await f.send(s))
        self.assertEqual(r['status'],'failed');self.assertEqual(r['tools'][0]['status'],'failed')
        self.assertIn('计算引用不存在',r['tools'][0]['result_summary']['error'])
