"""Partial-position recovery retains a base and checks round-trip costs."""
import json
import unittest
from investment import DEFAULTS,key,parse_proposals,size_plan
from test_investment import asset,proposal
from test_exit_decisions import exit_review


class SwingRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.a=asset(quantity='1000',value='10000',strategy_basis=dict(confirmed=dict(strategy='exit',adjustment='swing_recovery')),execution_prices=dict(status='available'))
        self.p=proposal(self.a,'reduce','0','1')
        self.p.update(direction='exit',price_min='10',price_max='10.5',exit_review=exit_review('rebound_exit'))
        self.p['evidence_ids'].append(key(self.a)+':execution_prices')
        self.p['recovery_review']=dict(status='eligible',reason='未复权结构支持有条件研究',tradable_pct='30',sell_min='10',sell_max='10.5',buyback_min='8.8',buyback_max='9',
            sell_condition='反弹确认',buyback_condition='成交后核对企稳与资金',stop_condition='风险升级停止',review_condition='三个交易日复查',opportunity_cost='卖飞和继续下跌风险',evidence_ids=[key(self.a)+':execution_prices'])

    def parsed(self):
        return parse_proposals(json.dumps(dict(summary='保留底仓做波段研究',suggestions=[self.p])),[self.a],{key(self.a):set(self.p['evidence_ids'])})['suggestions'][0]

    def test_cap_retains_base_and_checks_both_fees(self):
        row=size_plan([self.a],[self.parsed()],DEFAULTS,'50000')['items'][0]
        self.assertEqual(row['quantity'],'300');self.assertEqual(row['after_quantity'],'700')
        self.assertEqual(row['recovery_preview']['status'],'illustration')
        self.assertEqual(row['recovery_preview']['net_difference'],'278.44')
        self.assertFalse(row['target_check']['met'])

    def test_fee_gap_small_lot_and_preview_cap_do_not_expand_trade(self):
        self.p['recovery_review'].update(buyback_min='9.98',buyback_max='9.99')
        row=size_plan([self.a],[self.parsed()],DEFAULTS,'50000')['items'][0]
        self.assertEqual(row['quantity'],'0');self.assertEqual(row['recovery_preview']['status'],'fee_blocked')
        self.p['recovery_review'].update(buyback_min='8.8',buyback_max='9',tradable_pct='1')
        self.assertEqual(size_plan([self.a],[self.parsed()],DEFAULTS,'50000')['items'][0]['quantity'],'0')
        self.p['recovery_review']['tradable_pct']='30'
        self.assertEqual(size_plan([self.a],[self.parsed()],DEFAULTS,'50000',caps={key(self.a):'100'})['items'][0]['quantity'],'100')

    def test_invalid_bands_full_sleeve_and_missing_review_rejected(self):
        for field,value in (('tradable_pct','100'),('buyback_max','10.1'),('evidence_ids',[])):
            old=self.p['recovery_review'][field];self.p['recovery_review'][field]=value
            with self.assertRaises(ValueError):self.parsed()
            self.p['recovery_review'][field]=old
        self.p.pop('recovery_review')
        with self.assertRaises(ValueError):self.parsed()

    def test_watch_and_risk_exit_keep_distinct_permissions(self):
        self.p.update(action='observe',price_min=None,price_max=None)
        self.p['recovery_review'].update(status='watch',tradable_pct=None,sell_min=None,sell_max=None,buyback_min=None,buyback_max=None)
        self.assertEqual(size_plan([self.a],[self.parsed()],DEFAULTS,'50000')['items'][0]['quantity'],'0')
        self.p.update(action='exit',target_min='0',target_max='0',price_min='10',price_max='10.5',exit_review=exit_review('risk_exit'))
        self.p['recovery_review']['status']='avoid'
        self.assertEqual(size_plan([self.a],[self.parsed()],DEFAULTS,'50000')['items'][0]['quantity'],'1000')
