import copy
import unittest
from datetime import datetime, timedelta
from investment import DEFAULTS, preferences
from operation_strategy import resolve
from research import TZ
from test_workbench import sample


class OperationStrategyTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,11,4,10,tzinfo=TZ)
        self.asset=dict(market='SZ',kind='stock',code='000001',quantity='100',total_cost='800')
        self.recommendation=dict(record_id='latest',captured_at=self.now.isoformat(),asset=copy.deepcopy(self.asset),assessment=sample())
        self.recommendation['assessment']['strategy']='swing'

    def test_confirmed_strategy_and_ai_disagreement_are_distinct(self):
        basis=resolve(self.asset,dict(strategy='long_term',exit_plan='none',note='持有两年'),self.recommendation,self.now)
        self.assertEqual(basis['effective_strategy'],'long_term')
        self.assertEqual(basis['source'],'confirmed')
        self.assertEqual(basis['recommendation']['strategy'],'swing')
        self.assertTrue(basis['conflict'])
        self.assertEqual(basis['confirmed']['note'],'持有两年')

    def test_pending_uses_ai_without_adoption(self):
        basis=resolve(self.asset,{},self.recommendation,self.now)
        self.assertEqual(basis['effective_strategy'],'swing')
        self.assertEqual(basis['source'],'ai_reference')
        self.assertEqual(basis['confirmed']['strategy'],'pending')

    def test_stale_future_or_changed_holding_is_not_current_strategy(self):
        for changed in ('stale','future','quantity','cost','identity'):
            rec=copy.deepcopy(self.recommendation)
            if changed=='stale':rec['captured_at']=(self.now-timedelta(days=8)).isoformat()
            if changed=='future':rec['captured_at']=(self.now+timedelta(days=1)).isoformat()
            if changed=='quantity':rec['asset']['quantity']='200'
            if changed=='cost':rec['asset']['total_cost']='900'
            if changed=='identity':rec['asset']['code']='000002'
            self.assertIsNone(resolve(self.asset,{},rec,self.now)['recommendation'])

    def test_funds_keep_allocation_and_candidates_keep_template(self):
        fund={**self.asset,'kind':'etf'}
        self.assertEqual(resolve(fund,dict(strategy='defensive'),None,self.now)['effective_strategy'],'defensive')
        self.assertEqual(resolve(fund,dict(strategy='swing'),self.recommendation,self.now)['effective_strategy'],'pending')
        for template,strategy in [('quality','long_term'),('swing','swing')]:
            basis=resolve({**self.asset,'candidate':True,'template':template},{},None,self.now)
            self.assertEqual(basis['effective_strategy'],strategy)
            self.assertEqual(basis['source'],'screen_template')

    def test_legacy_global_horizon_is_ignored(self):
        settings=preferences({**DEFAULTS,'horizon':'short','confirmed':True})
        self.assertNotIn('horizon',settings)
        self.assertTrue(settings['confirmed'])
