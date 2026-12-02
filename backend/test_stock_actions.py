"""Visible stock instructions and upper-bound reduction regressions."""
import copy
import unittest
from decimal import Decimal
from unittest.mock import patch
from investment import DEFAULTS, SIZING_VERSION, key, size_plan
from plan_review import review
from test_investment import asset, proposal
import test_action_plans as fixtures


class StockSizingTests(unittest.TestCase):
    def setup_case(self):
        a=asset(quantity='14800',value='96348');a.update(price='6.51')
        p=proposal(a,'reduce','19','20');p.update(price_min='6.47',price_max='6.54')
        return a,p,{**copy.deepcopy(DEFAULTS),'stock_limit':'80','single_limit':'20'}

    def test_round_up_reduction_reaches_upper_bound(self):
        a,p,s=self.setup_case();result=size_plan([a],[p],s,'359792.01');r=result['items'][0]
        self.assertEqual(r['quantity'],'800');self.assertTrue(r['target_check']['met'])
        self.assertLessEqual(Decimal(r['after_weight']),Decimal('20'))
        self.assertEqual(r['holding_quantity'],'14800');self.assertEqual(r['after_quantity'],'14000')
        self.assertEqual(result['sizing_version'],SIZING_VERSION)

    def test_fees_require_another_lot_even_when_initial_target_is_exact(self):
        a=asset(quantity='300',value='3000');p=proposal(a,'reduce','0','20')
        result=size_plan([a],[p],DEFAULTS,'7000');row=result['items'][0]
        self.assertEqual(row['quantity'],'200');self.assertTrue(row['target_check']['met'])

    def test_previews_and_sellable_limits_never_silently_expand(self):
        a,p,s=self.setup_case()
        for caps,available in (({key(a):'700'},'14800'),(None,'700')):
            a['sellable']=available
            result=size_plan([a],[p],s,'359792.01',caps=caps);r=result['items'][0]
            self.assertEqual(r['quantity'],'700');self.assertFalse(r['target_check']['met'])
            self.assertTrue(any('目标上限' in n for n in review(result,s)['issues']))

    def test_later_fees_are_reflected_in_residual_target(self):
        a=asset(quantity='300',value='3000');b=asset('000002',quantity='100',value='1000')
        p=proposal(a,'reduce','0','20');q=proposal(b,'exit','0','0');q['priority']=2
        # Limit the first trade; the final scenario must not claim target completion.
        result=size_plan([a,b],[p,q],DEFAULTS,'6000',caps={key(a):'100'})
        self.assertFalse(result['items'][0]['target_check']['met'])
        self.assertIn('部分调整','；'.join(review(result,DEFAULTS)['issues']))


class StockActionsApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_completed_plan_can_recalculate_without_a_model_call(self):
        c=fixtures.ActionPlanTests();await c.asyncSetUp();self.addCleanup(c.doCleanups);self.addAsyncCleanup(c.asyncTearDown)
        p=await c.generated();self.assertTrue(p['resume']['finish'])
        before=(await c.client.get('/api/portfolio')).json();calls=c.calls
        with patch('app.request_analysis_model',side_effect=AssertionError('纯重算不得调用模型')):
            child=await c.post('action-plans/'+p['id']+'/retry',dict(mode='finish'));child=await c.wait(child['id'])
        self.assertEqual(child['status'],'completed',child.get('error'))
        self.assertEqual(c.calls,calls);self.assertEqual(child['parent_id'],p['id'])
        self.assertEqual(child['proposals'],p['proposals'])
        self.assertEqual(child['calculation']['sizing_version'],SIZING_VERSION)
        self.assertEqual((await c.client.get('/api/portfolio')).json(),before)
        self.assertEqual(child['calculation']['items'][0]['holding_quantity'],'100')
