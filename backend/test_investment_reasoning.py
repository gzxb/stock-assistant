"""Regression coverage for positive holding evidence and comparative sale choices."""
import copy
import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

from app import ClosingConnection
from exit_decisions import ExitDecisionError
from investment import key,parse_proposals
from investment_reasoning import quality_issues
from portfolio_decisions import PortfolioDecisionError,parse
from test_investment import asset,proposal
from test_exit_decisions import exit_review
import test_action_plans as fixtures


def holding(a):
    return dict(status='supported',thesis='盈利持续为正且改善，有继续持有的经营依据。',valuation='估值只在自身历史样本比较，仍需核对盈利可持续性。',
        milestone='下一期报告核对利润和现金流是否延续改善。',review_condition='下一份业绩报告或重大经营公告后复查。',
        failure_condition='利润和回款持续恶化则重新评估。',evidence_ids=[key(a)+':financial_trends'])


def comparison(assets):
    return dict(alternatives=[dict(key=key(a),tradeoff='调整可恢复约束，保留则继续承担经营风险及修复机会。',costs='卖出有费用及错失反弹的代价，个人费率须核对。') for a in assets],
        selection_reason='优先纠正单只超限，同时比较其他经营风险，未选择者仍需复查。',
        remaining_risk='仍持有事件风险及盈利承压股票，资金达标并未消除这些风险。',revisit='首笔成交后重算仓位，出现重大公告提前重评。')


class ReasoningTests(unittest.TestCase):
    def setUp(self):
        self.a=asset(quantity='1000',value='10000');self.p=proposal(self.a,action='hold')
        self.p['holding_review']=holding(self.a)

    def parsed(self):
        return parse_proposals(json.dumps(dict(summary='条件持有',suggestions=[self.p])),[self.a],{key(self.a):set(self.p['evidence_ids'])})['suggestions'][0]

    def test_positive_holding_evidence_and_time_conditions_survive_parsing(self):
        self.assertEqual(self.parsed()['holding_review'],self.p['holding_review'])
        for field in ('thesis','valuation','milestone','review_condition','failure_condition'):
            original=self.p['holding_review'][field];self.p['holding_review'][field]=''
            with self.assertRaises(ExitDecisionError,msg=field):self.parsed()
            self.p['holding_review'][field]=original

    def test_quote_only_foreign_or_insufficient_evidence_cannot_support_active_hold(self):
        for ids in ([],[key(self.a)+':quote'],['SZ|stock|000002:financial_trends']):
            self.p['holding_review']['evidence_ids']=ids
            with self.assertRaises(ExitDecisionError):self.parsed()
        self.p['holding_review']=holding(self.a);self.p['holding_review']['status']='insufficient'
        with self.assertRaises(ExitDecisionError):self.parsed()
        self.p['action']='observe';self.assertEqual(self.parsed()['holding_review']['status'],'insufficient')

    def test_comparison_must_cover_all_valid_sale_choices_without_rewriting_studies(self):
        b=asset('000002',quantity='1000',value='10000');assets=[self.a,b]
        studies=[dict(proposal(a,'reduce','8','10'),holding_review=holding(a),exit_review=exit_review('rebalance')) for a in assets]
        original=copy.deepcopy(studies)
        data=dict(summary='比较后调整',portfolio_decisions=[dict(key=key(a),decision='keep' if i==0 else 'observe',priority=i+1) for i,a in enumerate(assets)],sale_comparison=comparison(assets))
        result=parse(json.dumps(data),assets,studies,False)
        self.assertEqual(studies,original);self.assertEqual(result['suggestions'][1]['action'],'observe')
        self.assertEqual(result['suggestions'][1]['holding_review'],holding(b))
        self.assertFalse(quality_issues(result['suggestions'],result['sale_comparison'],studies))
        data['sale_comparison']['alternatives'].pop()
        with self.assertRaises(PortfolioDecisionError):parse(json.dumps(data),assets,studies,False)
        data['sale_comparison']=comparison(assets);data['sale_comparison']['alternatives'][0]['key']='unknown'
        with self.assertRaises(PortfolioDecisionError):parse(json.dumps(data),assets,studies,False)

    def test_old_reports_are_preserved_and_missing_reasoning_is_visible(self):
        old=[proposal(self.a,'reduce','8','10'),proposal(asset('000002'),'reduce','8','10')]
        before=copy.deepcopy(old)
        self.assertEqual(len(quality_issues(old)),2);self.assertEqual(old,before)


class ReasoningApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_generation_preserves_positive_thesis_and_marks_missing_reasoning(self):
        c=fixtures.ActionPlanTests();await c.asyncSetUp();self.addCleanup(c.doCleanups);self.addAsyncCleanup(c.asyncTearDown)
        async def model(config,messages):
            a=asset(quantity='100',value='1000');p=proposal(a,action='hold');p['holding_review']=holding(a)
            return json.dumps(dict(summary='以经营事实持有',suggestions=[p])),'mock'
        with patch('app.request_analysis_model',model):p=await c.generated()
        self.assertFalse(p['reasoning_issues']);self.assertEqual(p['proposals'][0]['holding_review']['status'],'supported')
        self.assertEqual(p['calculation']['items'][0]['holding_review'],p['proposals'][0]['holding_review'])
        # Existing provider output without the new fields stays readable and is flagged for review.
        with sqlite3.connect(Path(c.temp.name)/'app.db',factory=ClosingConnection) as db:
            db.execute("DELETE FROM settings WHERE id LIKE 'operation-research:%'")
        p=await c.post('action-plans',dict(force=True));p=await c.wait(p['id'])
        self.assertEqual(p['status'],'completed');self.assertTrue(p['reasoning_issues'])
        self.assertEqual(p['result_status'],'needs_review')
