"""Exit timing, recovery preference and evidence-backed replacement regressions."""
import copy
import json
import unittest
from datetime import datetime
from unittest.mock import patch

from exit_decisions import ExitDecisionError, recovery_context
from investment import DEFAULTS, key, parse_proposals, size_plan
from operation_strategy import resolve
from portfolio_decisions import parse as parse_portfolio
from research import TZ
from test_investment import asset, proposal
import test_action_plans as fixtures


def exit_review(mode='risk_exit', **changes):
    return dict(mode=mode,why_now='审计事项尚未消除，优先降低暴露。',
        why_wait='等待可能受益于风险化解，但未见已消除证据，回本时点未知。',
        why_partial='保留部分仍承担同一事件风险，本例优先退出；不代表所有亏损股都应全退。',
        cash_use='先留现金，暂无已比较的更优标的，不宣称必须腾钱。',
        preference_response='已比较回本等待，当前风险使本次建议提前退出。',
        review_condition='下一份正式审计进展公告公布后复查。',
        exit_trigger='若审计风险进一步恶化或流动性收缩，及时核对退出条件。',
        uncertainty='障碍可能解决且股价反弹，卖后可能上涨，不能保证低接。',
        replacement_key=None,reduction_basis=dict(target_reason='依据当前仓位及经营风险降低目标，保留部分修复机会；目标为研究判断。',
            smaller_change='少减一笔仍保留较大风险暴露，但可减少错失反弹的机会成本。',pace='本次先调整至目标，余仓待下一份正式公告再复查，不自动续卖。'),**changes)


def parsed(a,p):
    return parse_proposals(json.dumps(dict(summary='有条件调整',suggestions=[p])),[a],{key(a):set(p['evidence_ids'])})['suggestions'][0]


class ExitDecisionTests(unittest.TestCase):
    def setUp(self):
        self.a=asset(quantity='1000',value='10000',diluted_unit_cost='15')
        self.p=proposal(self.a,'exit','0','0')

    def test_missing_comparison_cannot_become_a_full_sale(self):
        with self.assertRaises(ExitDecisionError):parsed(self.a,self.p)
        self.p['exit_review']=exit_review()
        self.assertEqual(parsed(self.a,self.p)['exit_review']['mode'],'risk_exit')

    def test_technical_weakness_alone_does_not_authorize_risk_full_exit(self):
        self.p.update(exit_review=exit_review(),evidence_ids=[key(self.a)+':daily_history'])
        with self.assertRaises(ExitDecisionError):parsed(self.a,self.p)

    def test_waiting_can_preserve_exit_direction_without_selling(self):
        self.p.update(action='observe',direction='exit',exit_review=exit_review('observe'))
        p=parsed(self.a,self.p)
        r=size_plan([self.a],[p],DEFAULTS,'50000')['items'][0]
        self.assertEqual(r['status'],'waiting_review');self.assertEqual(r['quantity'],'0')
        self.assertEqual(r['recovery_context']['required_rise_pct'],'50.00')

    def test_partial_sale_can_keep_eventual_exit_direction(self):
        self.p.update(action='reduce',direction='exit',target_min='8',target_max='10',exit_review=exit_review('rebound_exit'))
        p=parsed(self.a,self.p)
        r=size_plan([self.a],[p],DEFAULTS,'50000')['items'][0]
        self.assertEqual(r['direction'],'exit');self.assertGreater(int(r['quantity']),0);self.assertLess(int(r['quantity']),1000)

    def test_rebound_full_exit_must_not_be_disguised_current_price_exit(self):
        self.p['exit_review']=exit_review('rebound_exit')
        with self.assertRaises(ExitDecisionError):parsed(self.a,self.p)
        self.p.update(price_min='11',price_max='12')
        r=size_plan([self.a],[parsed(self.a,self.p)],DEFAULTS,'50000')['items'][0]
        self.assertEqual(r['status'],'conditional');self.assertEqual(r['quantity'],'1000')

    def test_overweight_is_not_a_reason_for_full_exit(self):
        self.p['exit_review']=exit_review('rebalance')
        with self.assertRaises(ExitDecisionError):parsed(self.a,self.p)

    def test_partial_plan_cannot_be_rounded_into_a_full_sale(self):
        a=asset(quantity='100',value='1000');p=proposal(a,'reduce','0','1');p.update(direction='exit',exit_review=exit_review('rebound_exit'))
        r=size_plan([a],[parsed(a,p)],DEFAULTS,'1000')['items'][0]
        self.assertEqual(r['quantity'],'0');self.assertIn('不把分批',r['note'])
        p.update(target_max='0')
        with self.assertRaises(ValueError):parsed(a,p)

    def test_each_alternative_and_review_condition_is_required(self):
        for field in ('why_now','why_wait','why_partial','cash_use','preference_response','review_condition','exit_trigger','uncertainty'):
            p={**self.p,'exit_review':exit_review()};p['exit_review'][field]=''
            with self.assertRaises(ExitDecisionError,msg=field):parsed(self.a,p)

    def test_partial_reduction_requires_target_size_and_pacing_comparison(self):
        p={**self.p,'action':'reduce','target_min':'8','target_max':'10','exit_review':exit_review('rebound_exit')}
        self.assertEqual(parsed(self.a,p)['exit_review']['reduction_basis'],p['exit_review']['reduction_basis'])
        del p['exit_review']['reduction_basis']
        with self.assertRaises(ExitDecisionError):parsed(self.a,p)
        for field in ('target_reason','smaller_change','pace'):
            p['exit_review']=exit_review('rebound_exit');p['exit_review']['reduction_basis'][field]=''
            with self.assertRaises(ExitDecisionError,msg=field):parsed(self.a,p)

    def test_recovery_distance_does_not_invent_a_target_or_probability(self):
        self.assertEqual(recovery_context(self.a)['required_rise_pct'],'50.00')
        self.assertIsNone(recovery_context({**self.a,'diluted_unit_cost':None})['required_rise_pct'])
        self.assertEqual(recovery_context({**self.a,'diluted_unit_cost':'8'})['required_rise_pct'],'0.00')

    def test_preference_is_compared_without_changing_saved_strategy(self):
        now=datetime(2026,11,9,10,tzinfo=TZ);saved=dict(strategy='exit',exit_plan='none',note='考虑退出')
        before=copy.deepcopy(saved);basis=resolve(self.a,saved,None,now)
        self.assertEqual(saved,before);self.assertEqual(basis['exit_preference']['mode'],'compare_recovery')
        self.assertEqual(resolve(self.a,{**saved,'exit_plan':'break_even'},None,now)['exit_preference']['mode'],'break_even')


class ReplacementTests(unittest.TestCase):
    def setUp(self):
        self.a=asset(quantity='1000',value='10000');self.b=asset('000002',candidate=True,screen_eligible=True)
        self.p=proposal(self.a,'exit','0','0');self.p['exit_review']=exit_review('replacement');self.p['exit_review']['replacement_key']=key(self.b)
        self.q=proposal(self.b,lo='10',hi='15')
        self.p=parsed(self.a,self.p);self.q=parsed(self.b,self.q)
        self.rows=[dict(key=key(x),decision='keep',priority=1) for x in (self.a,self.b)]
        self.comparison=dict(target_key=key(self.b),versus_hold='候选经营及估值依据更适合当前策略，但无保证。',
            versus_cash='留现金风险更低，候选机会对应承担股价波动。',funding_reason='现有现金足以买入，卖出是替换风险暴露，并非现金不足。',risks='交易费用及卖后上涨、买后下跌均可能发生。')

    def combine(self,review=True):
        rows=copy.deepcopy(self.rows)
        if review:rows[0]['replacement_review']=self.comparison
        return parse_portfolio(json.dumps(dict(summary='比较后条件换仓',portfolio_decisions=rows)),[self.a,self.b],[self.p,self.q],False)['suggestions']

    def test_no_comparison_means_no_replacement_sale(self):
        ps=self.combine(False)
        row=size_plan([self.a,self.b],ps,DEFAULTS,'50000')['items'][0]
        self.assertEqual(row['quantity'],'0');self.assertEqual(row['status'],'waiting_review')

    def test_validated_candidates_and_cash_comparison_enable_conditional_sale(self):
        ps=self.combine();self.assertTrue(ps[0]['replacement_review']['validated'])
        calc=size_plan([self.a,self.b],ps,DEFAULTS,'50000')
        self.assertTrue(all(int(r['quantity'])>0 for r in calc['items']))

    def test_unresearched_or_unselected_candidate_cannot_enable_sale(self):
        self.q['action']='observe'
        with self.assertRaises(ValueError):self.combine()
        self.q['action']='buy';self.b['screen_eligible']=False
        with self.assertRaises(ValueError):self.combine()
        self.b['screen_eligible']=True;self.comparison['versus_cash']=''
        with self.assertRaises(ValueError):self.combine()

    def test_unfundable_or_deselected_candidate_pauses_sale_without_using_proceeds(self):
        ps=self.combine()
        for cash,selection in (('0',None),('50000',[key(self.a)])):
            calc=size_plan([self.a,self.b],ps,DEFAULTS,cash,selected=selection)
            row=next(r for r in calc['items'] if r['key']==key(self.a))
            self.assertEqual(row['quantity'],'0');self.assertEqual(row['status'],'waiting_review')
            self.assertEqual(calc['conditional_sell_proceeds'],'0.00')


class ExitPlanApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_reduction_basis_requests_a_bounded_repair(self):
        c=fixtures.ActionPlanTests();await c.asyncSetUp();self.addCleanup(c.doCleanups);self.addAsyncCleanup(c.asyncTearDown)
        calls=[]
        async def model(config,messages):
            calls.append(messages);a=asset(quantity='100',value='1000');p=proposal(a,'reduce','4','5')
            p.update(direction='exit',exit_review=exit_review('rebound_exit'))
            if len(calls)==1:del p['exit_review']['reduction_basis']
            return json.dumps(dict(summary='部分调整须说明幅度',suggestions=[p])),'mock'
        with patch('app.request_analysis_model',model):p=await c.generated()
        self.assertEqual(len(calls),2);self.assertEqual(len(p['exit_repairs']),1)
        self.assertIn('reduction_basis',p['proposals'][0]['exit_review'])

    async def test_missing_review_repairs_once_and_preserves_account_and_refresh_study(self):
        c=fixtures.ActionPlanTests();await c.asyncSetUp();self.addCleanup(c.doCleanups);self.addAsyncCleanup(c.asyncTearDown)
        plans=(await c.client.get('/api/holding-strategies')).json();plans[0].update(strategy='exit',exit_plan='break_even')
        plans=await c.post('holding-strategies',dict(plans=plans));calls=[]
        async def model(config,messages):
            calls.append(messages)
            a=asset(quantity='100',value='1000');p=proposal(a,'exit','0','0')
            if len(calls)>1:p['exit_review']=exit_review()
            return json.dumps(dict(summary='风险与等待比较',suggestions=[p])),'mock'
        before=(await c.client.get('/api/portfolio')).json()
        with patch('app.request_analysis_model',model):p=await c.generated()
        self.assertEqual(len(calls),2);self.assertEqual(len(p['exit_repairs']),1)
        self.assertEqual(p['proposals'][0]['exit_review']['mode'],'risk_exit')
        with patch('app.request_analysis_model',side_effect=AssertionError('刷新不能追加模型调用')):
            fresh=await c.post('action-plans/'+p['id']+'/recheck',{})
        self.assertEqual(fresh['proposals'],p['proposals'])
        self.assertEqual((await c.client.get('/api/portfolio')).json(),before)
        self.assertEqual((await c.client.get('/api/holding-strategies')).json(),plans)
