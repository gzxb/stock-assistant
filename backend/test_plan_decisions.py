import copy
import json
import unittest
from datetime import date

from fund_recurring import calculate, settings
from investment import DEFAULTS, key, parse_proposals, size_plan
from test_fund_recurring import fund, proposal
from test_investment import asset
from portfolio_decisions import parse as parse_portfolio
from plan_review import presentation


class DecisionTests(unittest.TestCase):
    def test_incomplete_allocation_overrides_pause_wording_without_rewriting_research(self):
        plan=dict(summary='基金本周暂停',calculation=dict(items=[dict(kind='stock',name='测试股票',action='reduce',quantity='8000')],
            fund_weekly=dict(status='incomplete',status_note='分配未完成，0元不代表本周不宜定投。')))
        before=copy.deepcopy(plan);display=presentation(plan)
        self.assertIn('分配未完成',display['display_summary'])
        self.assertIn('本次拟减持8000股',display['display_summary'])
        self.assertNotIn('本周暂停',display['display_summary'])
        self.assertEqual(display['summary_source'],'calculation');self.assertEqual(plan,before)
        plan['calculation']['fund_weekly']['status']='paused'
        self.assertEqual(presentation(plan)['display_summary'],plan['summary'])

    def budget(self, suggestions, **changes):
        args=dict(plan=settings(dict(enabled=True,allow_pause=False)),budget=dict(adjustment_pct='-50',reason='组合判断'),
            assets=[fund()],proposals=suggestions,cash='50000',preferences={**copy.deepcopy(DEFAULTS),'cash_reserve':'30000'},today=date(2026,11,5))
        args.update(changes)
        return calculate(**args)

    def test_zero_weight_is_not_an_authorized_pause(self):
        result=self.budget([proposal(fund(),action='observe',fund_weight='0',fund_decision='insufficient_data')])
        self.assertEqual(result['target_amount'],'500.00')
        self.assertEqual(result['total'],'0.00')
        self.assertEqual(result['status'],'incomplete')
        self.assertIn('尚不能判断',result['items'][0]['note'])
        no_add=proposal(fund(),action='observe',fund_weight='0',fund_decision='no_add')
        self.assertEqual(self.budget([no_add])['status'],'needs_confirmation')
        self.assertEqual(self.budget([no_add],plan=settings(dict(enabled=True)))['status'],'paused')

    def test_cash_and_data_blocks_and_partial_allocation(self):
        p=proposal(fund(),fund_decision='invest')
        self.assertEqual(self.budget([p],cash='30000')['status'],'cash_blocked')
        self.assertEqual(self.budget([p],assets=[fund(quote_usable=False)])['status'],'incomplete')
        other=fund('000002')
        result=self.budget([p,proposal(other,action='observe',fund_weight='0',fund_decision='insufficient_data')],assets=[fund(),other])
        self.assertEqual(result['status'],'partial')
        self.assertEqual(result['total'],'500.00')
        self.assertEqual(self.budget([p])['status'],'allocated')

    def test_summary_omission_keeps_research_without_restoring_buy_weight(self):
        a=fund();old=proposal(a,reason='具体的单基金研究',fund_weight='80',fund_decision='invest')
        result=parse_portfolio(json.dumps(dict(summary='汇总漏项',portfolio_decisions=[],fund_weekly=dict(adjustment_pct=0,reason='基准'))),[a],[old],True)
        p=result['suggestions'][0]
        self.assertEqual(p['reason'],'具体的单基金研究')
        self.assertEqual(p['evidence_ids'],old['evidence_ids'])
        self.assertTrue(p['summary_omitted'])
        self.assertEqual(p['fund_weight'],'0')
        self.assertEqual(self.budget([p])['status'],'incomplete')
        with self.assertRaises(ValueError):
            parse_portfolio(json.dumps(dict(summary='越权',portfolio_decisions=[dict(key=key(a),decision='keep',priority=1,evidence_ids=['invented'])])),[a],[old],False)

    def test_exit_direction_does_not_produce_orders_without_execution_prices(self):
        a=asset(quantity='100',value='1000');k=key(a)
        from test_exit_decisions import exit_review
        p=dict(key=k,action='observe',direction='exit',priority=1,reason='退出依据',risks=[],invalidations=[],evidence_ids=[k+':financial_trends'],exit_review=exit_review())
        parsed=parse_proposals(json.dumps(dict(summary='退出但价格待核对',suggestions=[p])),[a],{k:set(p['evidence_ids'])})
        item=size_plan([a],parsed['suggestions'],copy.deepcopy(DEFAULTS),'50000')['items'][0]
        self.assertEqual(item['direction'],'exit')
        self.assertEqual(item['status'],'waiting_review')
        self.assertEqual(item['quantity'],'0')
        self.assertEqual(item['amount'],'0.00')
        a['strategy_basis']=dict(confirmed=dict(strategy='exit'))
        observed={**parsed['suggestions'][0],'direction':'observe'}
        confirmed=size_plan([a],[observed],copy.deepcopy(DEFAULTS),'50000')['items'][0]
        self.assertEqual(confirmed['status'],'waiting_review')
        self.assertIn('等待',confirmed['note'])
        p['action']='exit'
        with self.assertRaises(ValueError):parse_proposals(json.dumps(dict(summary='退出',suggestions=[p])),[a],{k:set(p['evidence_ids'])})

    def test_fund_decision_requires_consistent_weight_and_evidence(self):
        a=fund();p=proposal(a,fund_weight='0',fund_decision='no_add',evidence_ids=[])
        data=dict(summary='无证据不应判断不宜追加',suggestions=[p],fund_weekly=dict(adjustment_pct=0,reason='基准'))
        with self.assertRaises(ValueError):parse_proposals(json.dumps(data),[a],{key(a):set()},True)
        p.update(fund_decision='insufficient_data',fund_weight='10')
        with self.assertRaises(ValueError):parse_proposals(json.dumps(data),[a],{key(a):set()},True)
