"""Citation failures must be repairable without relaxing factual validation."""
import json
import unittest
from unittest.mock import patch

import test_action_plans as fixtures
from investment import EvidenceReferenceError, key, parse_proposals


class EvidenceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case=fixtures.ActionPlanTests()
        await self.case.asyncSetUp()
        self.addCleanup(self.case.doCleanups)
        self.addAsyncCleanup(self.case.asyncTearDown)
        await self.case.post('fund-positions',dict(positions=[dict(code='000471',name='测试基金',category='bond',units='100',total_cost='100')]))
        await self.case.post('fund-recurring',dict(enabled=True))

    async def generate(self, broken_stage, repair, omit_fund=False):
        seen=[]
        def research(name,*args):
            if name in ('fund_profile','financial_trends','news'):
                return dict(status='available',source='测试',text='可靠性由引用规则确定')
            if name=='fund_rules':return dict(status='available',stale=True)
            return dict(status='unavailable')
        async def model(config,messages):
            payload=json.loads(messages[1]['content'].rsplit('\n',1)[1])
            stage='portfolio' if 'security_proposals' in payload else payload['assets'][0]['kind']
            seen.append((stage,len(messages)))
            self.assertEqual(payload['fund_recurring']['scope'],'all_current_funds')
            suggestions=[]
            for a in payload['assets']:
                if omit_fund and stage=='portfolio' and a['kind']=='fund':continue
                k=key(a);allowed=a['allowed_evidence_ids']
                self.assertNotIn(k+':news',allowed)
                self.assertNotIn(k+':fund_rules',allowed)
                self.assertNotIn(k+':daily_history',allowed)
                if stage=='portfolio':self.assertNotIn(k+':quote',allowed)
                if 'research' in a:
                    self.assertNotIn('evidence_id',a['research'].get('news',{}))
                    self.assertNotIn('evidence_id',a['research'].get('fund_rules',{}))
                    self.assertNotIn('evidence_id',a['daily_history'] or {})
                ref=k+(':fund_profile' if a['kind']=='fund' else ':financial_trends')
                if stage==broken_stage and (not repair or len(messages)==2):ref=k+':invented'
                failed=k in payload.get('unavailable_security_keys',[])
                suggestions.append(dict(key=k,action='observe' if failed else 'hold',priority=1,reason='依据已提供的配置事实',
                    risks=[],invalidations=[],evidence_ids=[] if failed else [ref],fund_weight=0 if failed else 1))
            result=json.loads(fixtures.model_result(payload,dict(summary='组合建议',suggestions=suggestions,fund_weekly=dict(adjustment_pct=0,reason='按基准'))))
            if stage=='portfolio' and stage==broken_stage and (not repair or len(messages)==2):result['portfolio_decisions'][0]['evidence_ids']=['invented']
            return json.dumps(result),'mock'
        with patch('app.fund_quote',return_value=dict(code='000471',unit_nav='1',nav_date='2026-11-03')), \
             patch('app.collect_research',side_effect=research), \
             patch('app.daily_history',return_value=dict(status='available',stale=True,bars=[])), \
             patch('app.request_analysis_model',model):
            p=await self.case.post('action-plans',{})
            p=await self.case.wait(p['id'])
        return p,seen

    async def test_summary_missing_fund_preserves_research_and_marks_plan_incomplete(self):
        p,seen=await self.generate(None,False,True)
        self.assertEqual(p['status'],'completed',p.get('error'))
        self.assertEqual(p['result_status'],'needs_review')
        fund=next(s for s in p['proposals'] if s['key']=='OTC|fund|000471')
        self.assertEqual(fund['reason'],'依据已提供的配置事实')
        self.assertTrue(fund['summary_omitted'])
        self.assertEqual(p['calculation']['fund_weekly']['status'],'incomplete')
        self.assertEqual(p['calculation']['fund_weekly']['total'],'0.00')
        self.assertEqual(len(seen),3)

    async def test_summary_repairs_only_summary_and_keeps_strict_whitelist(self):
        p,seen=await self.generate('portfolio',True)
        self.assertEqual(p['status'],'completed',p.get('error'))
        self.assertEqual(seen.count(('stock',2)),1)
        self.assertEqual(seen.count(('fund',2)),1)
        self.assertEqual(seen.count(('portfolio',4)),1)
        self.assertEqual(len(p['summary_repairs']),1)
        self.assertEqual(p['calculation']['fund_weekly']['total'],'1000.00')
        self.assertTrue(all(':invented' not in e for s in p['proposals'] for e in s['evidence_ids']))

    async def test_repeated_invalid_summary_stops_and_preserves_diagnostics(self):
        p,seen=await self.generate('portfolio',False)
        self.assertEqual(p['status'],'failed')
        self.assertEqual(p['failure']['validation']['field'],'evidence_ids')
        self.assertIn('不得改写单证券研究',p['error'])
        self.assertTrue(p['finished_at'])
        self.assertEqual(len(p['stages']),2)
        self.assertEqual(len(p['summary_repairs']),1)
        self.assertEqual(len(seen),4)
        self.assertNotIn('calculation',p)

    async def test_failed_fund_has_no_summary_citations_or_allocation(self):
        p,seen=await self.generate('fund',False)
        self.assertEqual(p['status'],'completed',p.get('error'))
        failed=next(s for s in p['stages'] if s['status']=='failed')
        self.assertIn(':invented',failed['error'])
        self.assertEqual(p['result_status'],'needs_review')
        self.assertTrue(any('单证券研究未完成' in n for n in p['notices']))
        self.assertEqual(p['calculation']['fund_weekly']['total'],'0.00')
        self.assertEqual(seen.count(('fund',4)),1)

    async def test_single_security_repairs_before_summary(self):
        p,seen=await self.generate('stock',True)
        self.assertEqual(p['status'],'completed',p.get('error'))
        self.assertEqual(seen.count(('stock',4)),1)
        self.assertEqual(seen.count(('portfolio',2)),1)
        self.assertEqual(len(p['evidence_errors']),1)


class ParserEvidenceTests(unittest.TestCase):
    def test_cross_security_reference_remains_invalid(self):
        a=dict(market='SZ',kind='stock',code='000001')
        p=dict(key=key(a),action='hold',priority=1,reason='测试',risks=[],invalidations=[],evidence_ids=['SZ|stock|000002:financial_trends'])
        with self.assertRaises(EvidenceReferenceError) as caught:
            parse_proposals(json.dumps(dict(summary='测试',suggestions=[p])),[a],{key(a):{key(a)+':financial_trends'}})
        self.assertEqual(caught.exception.details()['key'],key(a))
        self.assertEqual(caught.exception.details()['invalid_ids'],p['evidence_ids'])
