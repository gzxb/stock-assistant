"""Focused studies receive their own text budget and actual price paths."""
import copy
import json
import unittest
from unittest.mock import patch

from execution_prices import load
from investment_reasoning import parse_holding
from exit_decisions import ExitDecisionError
from research_sources import model_evidence, select_stock_documents
from test_investment_reasoning import holding
from test_investment import asset,proposal
from investment import key,parse_proposals
import test_action_plans as fixtures


class FocusedEvidenceTests(unittest.TestCase):
    def test_document_selection_balances_financial_explanation_and_risk(self):
        items=[dict(title=title,date='2026-12-01',risk_keywords=['担保'] if '担保' in title else []) for title in
               ('董事变更','担保进展','担保变动','第三季度报告','业绩说明会答复','一般公告')]
        selected=select_stock_documents(items)
        self.assertEqual(len(selected),5)
        self.assertTrue(all(any(word in i['title'] for i in selected) for word in ('董事','季度','说明会','担保')))
        self.assertEqual(select_stock_documents([]),[])

    def test_actual_sessions_survive_model_projection_without_adjusted_bars(self):
        response=type('Response',(),dict(raise_for_status=lambda self:None,json=lambda self:{'data':{'sz000001':{'day':[
            ['2026-11-02','9','10','11','8','100'],['2026-11-03','10','11','12','9','120']]}}}))()
        with patch('execution_prices.httpx.get',return_value=response):source=load('000001','SZ')
        self.assertEqual(len(source['recent_sessions']),2)
        projected=model_evidence(dict(execution_prices=source,daily_history=dict(bars=source['recent_sessions'])))
        self.assertEqual(projected['execution_prices']['recent_sessions'],source['recent_sessions'])
        self.assertNotIn('bars',projected['daily_history'])

    def test_insufficient_classification_distinguishes_data_gap_from_unfavorable_evidence(self):
        a=asset();p=proposal(a,action='observe');review=holding(a)
        review.update(status='insufficient',insufficiency_kind='evidence_unfavorable',missing_data=[])
        self.assertEqual(parse_holding(review,p)['insufficiency_kind'],'evidence_unfavorable')
        review.update(insufficiency_kind='data_gap',missing_data=['说明会实际问答未取得'])
        self.assertEqual(parse_holding(review,p)['missing_data'],review['missing_data'])
        review['missing_data']=[]
        with self.assertRaises(ExitDecisionError):parse_holding(review,p)

    def test_provider_sibling_classification_is_validated_and_inherited(self):
        a=asset();p=proposal(a,action='observe');p['holding_review']=holding(a)
        p['holding_review']['status']='insufficient'
        p.update(insufficiency_kind='evidence_unfavorable',missing_data=[])
        result=parse_proposals(json.dumps(dict(summary='依据待确认',suggestions=[p])),[a],{key(a):set(p['evidence_ids'])})
        self.assertEqual(result['suggestions'][0]['holding_review']['insufficiency_kind'],'evidence_unfavorable')


class FocusedEvidenceApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_security_text_is_projected_from_raw_evidence_with_own_budget(self):
        c=fixtures.ActionPlanTests();await c.asyncSetUp();self.addCleanup(c.doCleanups);self.addAsyncCleanup(c.asyncTearDown)
        await c.post('fund-positions',dict(positions=[dict(code='000471',name='测试基金',category='bond',units='100',total_cost='100')]))
        captured=[]
        def research(name,*args):
            if name=='financial_trends':return dict(status='available')
            if name=='announcement_pdfs':return dict(status='available',items=[dict(title='季度报告',pages=[dict(page=i+1,text='经营与风险资料'*600) for i in range(8)]) for _ in range(3)])
            return dict(status='unavailable')
        async def model(config,messages):
            payload=json.loads(messages[1]['content'].rsplit('\n',1)[1]);captured.append(payload)
            if 'security_proposals' in payload:
                return json.dumps(dict(summary='保留原研究',portfolio_decisions=[dict(key=a['key'],decision='keep',priority=1) for a in payload['assets']])),'mock'
            a=payload['assets'][0]
            return json.dumps(dict(summary='研究',suggestions=[dict(key=a['key'],action='observe',priority=1,reason='观察经营变化',risks=[],invalidations=[],evidence_ids=[])])),'mock'
        with patch('app.collect_research',side_effect=research),patch('app.fund_quote',return_value=dict(code='000471',unit_nav='1',nav_date='2026-11-03')),patch('app.request_analysis_model',model):
            p=await c.generated()
        self.assertEqual(p['status'],'completed')
        stock=next(x for x in captured if len(x['assets'])==1 and x['assets'][0]['kind']=='stock')
        docs=stock['assets'][0]['research']['announcement_pdfs']['items']
        total=sum(len(page['text']) for doc in docs for page in doc['pages'])
        self.assertGreater(total,15000);self.assertLessEqual(total,30000)
        self.assertEqual(len(stock['assets']),1)
        self.assertEqual(len(stock['decision_framework']['stocks']),1)
