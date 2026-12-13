import asyncio
import copy
import json
import unittest
from analysis_pipeline import analyze
from test_workbench import sample
from model_errors import AnalysisRequestError
from unittest.mock import patch,AsyncMock

class PipelineTests(unittest.IsolatedAsyncioTestCase):
    def evidence(self):
        return dict(captured_at='2026-11-03',assets=[dict(code=str(i),market='SZ',kind='stock',name='资产'+str(i),research={'financial_trends':{'status':'available'}}) for i in range(3)],market_context={})

    async def test_isolation_order_progress_and_evidence(self):
        evidence=self.evidence();saved=[];calls=[];active=0;peak=0
        evidence['decision_framework']=dict(version='test',captured_at='2026-11-03',portfolio={'total':'1000'},funds=[],instruction='日期与口径',stocks=[dict(key='SZ|stock|'+str(i),metrics=[dict(evidence_id='SZ|stock|'+str(i)+':financial_trends')]) for i in range(3)])
        evidence['portfolio_review']=dict(cash_headroom='300',priorities=[
            dict(key='SZ|stock|'+str(i),name='资产'+str(i),level='holding',reasons=[]) for i in (2,0,1)])
        async def request(config,messages):
            nonlocal active,peak
            payload=json.loads(messages[1]['content'].split('\n\n',1)[1]);calls.append(payload)
            active+=1;peak=max(peak,active);await asyncio.sleep(.01);active-=1
            return (json.dumps(sample()) if len(payload.get('assets',[]))==1 else '独立结果'),'mock'
        result,model=await analyze(evidence,{},'规则','分析',request,lambda e:saved.append(copy.deepcopy(e)))
        self.assertEqual(len(calls),5);self.assertLessEqual(peak,2)
        self.assertNotIn('assets',calls[0])
        self.assertEqual([payload['assets'][0]['code'] for payload in calls[1:4]],['2','0','1'])
        for payload in calls[1:4]:
            self.assertEqual(len(payload['assets']),1)
            self.assertIn('evidence_id',payload['assets'][0]['research']['financial_trends'])
            frame=payload['decision_framework']
            self.assertNotIn('portfolio',frame)
            self.assertEqual(len(frame['stocks']),1)
            self.assertEqual(frame['stocks'][0]['metrics'][0]['evidence_id'],'SZ:'+payload['assets'][0]['code']+':financial_trends')
            constraint=payload['portfolio_review']
            self.assertNotIn('priorities',constraint)
            self.assertEqual(constraint['priority']['key'],'SZ|stock|'+payload['assets'][0]['code'])
            self.assertEqual(constraint['cash_headroom'],'300')
        self.assertEqual(calls[-1]['decision_framework']['portfolio']['total'],'1000')
        self.assertEqual(len(calls[-1]['security_reports']),3)
        self.assertEqual(evidence['analysis_pipeline']['status'],'completed')
        self.assertNotIn('evidence_id',evidence['assets'][0]['research']['financial_trends'])
        self.assertTrue(any(s['analysis_pipeline']['stages'][-1]['status']=='running' for s in saved))

    async def test_summary_receives_existing_indicators(self):
        e=self.evidence();e['assets'][0]['daily_history']={'moving_average':{'20':'10'},'bars':[{'close':'10'}]}
        e['benchmarks']={'SH:000300':{'return_pct':{'20':'3'}}};calls=[]
        e['assets'][0]['research']['fund_history']={'return_pct':{'5':'1.23'},'bars':[{'close':'1'}]}
        async def request(config,messages):
            p=json.loads(messages[1]['content'].split('\n\n',1)[1]);calls.append(p)
            return (json.dumps(sample()) if len(p.get('assets',[]))==1 else 'summary'),'mock'
        await analyze(e,{},'','',request,lambda e:None)
        self.assertEqual(calls[-1]['assets'][0]['daily_history']['moving_average']['20'],'10')
        self.assertNotIn('bars',calls[-1]['assets'][0]['daily_history'])
        self.assertIn('SH:000300',calls[-1]['benchmarks'])
        self.assertEqual(calls[-1]['assets'][0]['research']['fund_history']['return_pct']['5'],'1.23')
        self.assertNotIn('bars',calls[-1]['assets'][0]['research']['fund_history'])

    async def test_partial_failures_are_visible(self):
        async def request(config,messages):
            p=json.loads(messages[1]['content'].split('\n\n',1)[1])
            if len(p.get('assets',[]))==1 and p['assets'][0]['code']=='1':raise ValueError('secret')
            return '结果','mock'
        e=self.evidence();r,_=await analyze(e,{},'','',request,lambda e:None)
        self.assertEqual(e['analysis_pipeline']['status'],'partial')
        self.assertIn('不完整分析',r);self.assertNotIn('secret',str(e))

    async def test_cancel_cleans_children(self):
        started=asyncio.Event();active=0
        async def request(config,messages):
            nonlocal active
            if '仅分析市场' in messages[1]['content']:return '市场','mock'
            active+=1;started.set()
            try:await asyncio.sleep(30)
            finally:active-=1
        e=self.evidence();job=asyncio.create_task(analyze(e,{},'','',request,lambda e:None))
        await started.wait();job.cancel()
        with self.assertRaises(asyncio.CancelledError):await job
        self.assertEqual(active,0);self.assertEqual(e['analysis_pipeline']['status'],'cancelled')

    async def test_transient_failure_retries_once(self):
        e=self.evidence();e['assets']=e['assets'][:1];calls=[]
        async def request(config,messages):
            calls.append(1)
            if len(calls)==1:raise AnalysisRequestError('模型服务返回 HTTP 429：额度不足或请求限流',retryable=True)
            return json.dumps(sample()),'mock'
        with patch('analysis_pipeline.asyncio.sleep',new_callable=AsyncMock):
            await analyze(e,{},'','',request,lambda e:None)
        self.assertEqual(len(calls),2)
        self.assertEqual(e['analysis_pipeline']['status'],'completed')
        self.assertEqual(e['analysis_pipeline']['stages'][0]['attempts'],2)

    async def test_public_failure_retained_no_auth_retry(self):
        for retryable,expected in ((False,1),(True,2)):
            e=self.evidence();e['assets']=e['assets'][:1];calls=[]
            async def request(config,messages):
                calls.append(1);raise AnalysisRequestError('安全错误说明',retryable=retryable)
            with patch('analysis_pipeline.asyncio.sleep',new_callable=AsyncMock):
                with self.assertRaises(ValueError):await analyze(e,{},'','',request,lambda e:None)
            self.assertEqual(len(calls),expected)
            self.assertEqual(e['analysis_pipeline']['stages'][0]['error'],'安全错误说明')

if __name__=='__main__':unittest.main()
