"""Summary format compatibility, precise errors and bounded recovery."""
import copy
import json
import unittest
from unittest.mock import patch

from action_plans import failure_details
from investment import key
from portfolio_decisions import PortfolioDecisionError, instruction, parse
from test_investment import asset, proposal
import test_action_plans as fixtures


class SummaryParserTests(unittest.TestCase):
    def setUp(self):
        self.assets=[asset(f'{i:06d}',quantity='100',value='1000') for i in range(1,13)]
        self.studies=[proposal(a,action='hold') for a in self.assets]
        self.data=dict(summary='比较后保留研究',portfolio_decisions=[dict(key=key(a),decision='keep',priority=i+1)
            for i,a in enumerate(self.assets)])

    def run_parse(self):return parse(json.dumps(self.data),self.assets,self.studies,False)

    def test_twelve_security_rankings_keep_order_with_numeric_formats(self):
        for i,r in enumerate(self.data['portfolio_decisions']):
            r.update(priority=str(i+1) if i%2 else float(i+1),decision=' KEEP ')
        before=copy.deepcopy(self.studies)
        result=self.run_parse()
        self.assertEqual([p['priority'] for p in result['suggestions']],list(range(1,13)))
        self.assertEqual(self.studies,before)
        self.assertIn('1到12',instruction(False,12));self.assertIn('允许并列',instruction(False,12))

    def test_identical_repeated_research_is_inherited_not_rewritten(self):
        row=self.data['portfolio_decisions'][0]
        row.update({f:copy.deepcopy(self.studies[0][f]) for f in ('reason','evidence_ids','target_min','action')})
        result=self.run_parse();p=result['suggestions'][0]
        for f in ('reason','evidence_ids','target_min','action'):self.assertEqual(p[f],self.studies[0][f])
        self.assertEqual(len(result['summary_adjustments']),4)
        row['action']='buy'
        with self.assertRaises(PortfolioDecisionError) as caught:self.run_parse()
        self.assertEqual(caught.exception.details()['field'],'action')
        self.assertEqual(caught.exception.details()['security_key'],key(self.assets[0]))

    def test_invalid_fields_are_specific_and_never_store_raw_values(self):
        for field,value in (('priority',True),('priority',0),('priority',13),('priority','NaN'),('priority',1.2),
                ('decision','PRIVATE_INVALID_VALUE'),('fund_weight',101),('portfolio_note',{})):
            row=self.data['portfolio_decisions'][0];saved=copy.deepcopy(row);row[field]=value
            with self.assertRaises(PortfolioDecisionError,msg=(field,value)) as caught:self.run_parse()
            detail=failure_details(caught.exception,'portfolio')
            self.assertEqual(detail['validation']['field'],field)
            self.assertEqual(detail['validation']['security_key'],key(self.assets[0]))
            self.assertNotIn('PRIVATE_INVALID_VALUE',json.dumps(detail))
            row.clear();row.update(saved)

    def test_unknown_duplicate_and_non_scalar_keys_fail_safely(self):
        for value in ('PRIVATE_UNKNOWN_KEY',['SZ','stock','000001']):
            self.data['portfolio_decisions'][0]['key']=value
            with self.assertRaises(PortfolioDecisionError) as caught:self.run_parse()
            self.assertIsNone(caught.exception.security_key)
        self.data['portfolio_decisions'][0]['key']=key(self.assets[1])
        with self.assertRaises(PortfolioDecisionError) as caught:self.run_parse()
        self.assertEqual(caught.exception.security_key,key(self.assets[1]))

    def test_changed_evidence_and_unknown_fields_cannot_bypass_validation(self):
        row=self.data['portfolio_decisions'][0]
        for extra in ({'evidence_ids':['PRIVATE_FAKE_EVIDENCE']},{'PRIVATE_UNKNOWN_FIELD':'PRIVATE_VALUE'}):
            original=copy.deepcopy(row);row.update(extra)
            with self.assertRaises(PortfolioDecisionError) as caught:self.run_parse()
            self.assertNotIn('PRIVATE_',str(caught.exception));self.assertNotIn('PRIVATE_',json.dumps(caught.exception.details()))
            row.clear();row.update(original)


class SummaryWorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case=fixtures.ActionPlanTests();await self.case.asyncSetUp()
        self.addCleanup(self.case.doCleanups);self.addAsyncCleanup(self.case.asyncTearDown)
        c=self.case
        funds=[dict(code=f'{i:06d}',name='测试基金'+str(i),category='bond',units='100',total_cost='100') for i in range(471,482)]
        await c.post('fund-positions',dict(positions=funds));await c.post('fund-recurring',dict(enabled=True))
        self.calls=[];self.invalid=False
        for p in (patch('app.fund_quote',side_effect=lambda code:dict(code=code,unit_nav='1',nav_date='2026-11-03')),
                patch('app.collect_research',side_effect=lambda name,*args:dict(status='available') if name in ('fund_profile','financial_trends') else dict(status='unavailable')),
                patch('app.request_analysis_model',self.model)):
            p.start();self.addCleanup(p.stop)

    async def model(self,config,messages):
        # A repair prompt follows an assistant response, so take the original frozen input.
        content=next(m['content'] for m in messages if m['role']=='user')
        payload=json.loads(content.rsplit('\n',1)[1]);summary='security_proposals' in payload
        self.calls.append('portfolio' if summary else payload['assets'][0]['key'])
        weekly=dict(adjustment_pct=0,reason='沿用周基准',comparison_reason='同用途比较',risk_reason='相对现金的风险比较')
        if summary:
            rows=[dict(key=a['key'],decision='keep',priority=str(i+1),fund_weight=1 if a['kind']=='fund' else 0)
                for i,a in enumerate(payload['assets'])]
            if self.invalid:rows[-1]['decision']='PRIVATE_INVALID_VALUE'
            return json.dumps(dict(summary='按用途取舍',portfolio_decisions=rows,fund_weekly=weekly)),'mock'
        a=payload['assets'][0];fund=a['kind']=='fund'
        row=dict(key=a['key'],action='hold',priority=1,reason='有日期的经营或配置依据',risks=['市场波动'],invalidations=['新披露事实改变时复查'],
            evidence_ids=[a['key']+(':fund_profile' if fund else ':financial_trends')])
        if fund:row.update(fund_weight=1,fund_decision='invest')
        return json.dumps(dict(summary='单证券研究',suggestions=[row],**(dict(fund_weekly=weekly) if fund else {}))),'mock'

    async def test_twelve_security_generation_accepts_ranks_without_extra_calls(self):
        p=await self.case.generated()
        self.assertEqual(len(p['stages']),12);self.assertEqual(self.calls.count('portfolio'),1)
        self.assertEqual(len(self.calls),13);self.assertEqual(p['status'],'completed')
        self.assertEqual([r['priority'] for r in p['proposals']],list(range(1,13)))
        self.assertEqual(len(p['summary_adjustments']),12)

    async def test_failed_summary_preserves_studies_and_retry_only_summarizes(self):
        c=self.case;self.invalid=True
        before=(await c.client.get('/api/portfolio')).json()
        p=await c.post('action-plans',{});p=await c.wait(p['id'])
        self.assertEqual(p['status'],'failed');self.assertEqual(p['failure']['phase'],'portfolio')
        self.assertEqual(p['failure']['validation']['field'],'decision')
        self.assertTrue(all(s['status']=='completed' for s in p['stages']))
        self.assertEqual(len(p['stages']),12);self.assertNotIn('calculation',p)
        self.assertTrue(p['resume']['summary']);self.assertFalse(p['resume']['failed'])
        self.assertEqual(p['summary_repairs'][0]['validation']['field'],'decision')
        self.assertNotIn('PRIVATE_INVALID_VALUE',json.dumps(p))
        calls=len(self.calls);self.invalid=False
        child=await c.post('action-plans/'+p['id']+'/retry',dict(mode='summary'));child=await c.wait(child['id'])
        self.assertEqual(child['status'],'completed',child.get('error'))
        self.assertEqual(self.calls[calls:],['portfolio']);self.assertEqual(child['parent_id'],p['id'])
        self.assertEqual([s['proposal'] for s in child['stages']],[s['proposal'] for s in p['stages']])
        self.assertEqual((await c.client.get('/api/portfolio')).json(),before)


if __name__=='__main__':unittest.main()
