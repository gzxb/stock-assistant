import json
import unittest
from unittest.mock import patch
import httpx

from action_plans import failure_details
from app import request_analysis_model
from model_errors import AnalysisRequestError
import test_action_plans as fixtures


class FailureTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case=fixtures.ActionPlanTests()
        await self.case.asyncSetUp()
        self.addCleanup(self.case.doCleanups)
        self.addAsyncCleanup(self.case.asyncTearDown)
        await self.case.post('fund-positions',dict(positions=[dict(code='000471',name='测试基金',category='bond',units='100',total_cost='100')]))
        await self.case.post('fund-recurring',dict(enabled=True))

    async def generate(self,failures):
        attempts={};c=self.case
        async def model(config,messages):
            payload=json.loads(messages[-1]['content'].rsplit('\n',1)[1])
            stage='portfolio' if 'security_proposals' in payload else payload['assets'][0]['kind']
            attempts[stage]=attempts.get(stage,0)+1
            error=failures(stage,attempts[stage])
            if error:raise error
            suggestions=[]
            for a in payload['assets']:
                k=a['key'];failed=k in payload.get('unavailable_security_keys',[])
                ref=k+(':fund_profile' if a['kind']=='fund' else ':financial_trends')
                suggestions.append(dict(key=k,action='observe' if failed else 'hold',priority=1,reason='模拟研究',
                    risks=[],invalidations=[],evidence_ids=[] if failed else [ref],fund_weight='1' if a['kind']=='fund' and not failed else '0'))
            return fixtures.model_result(payload,dict(summary='模拟组合汇总',suggestions=suggestions,fund_weekly=dict(adjustment_pct=0,reason='基准',comparison_reason='同用途比较',risk_reason='组合风险'))),'mock'
        def research(name,*args):return dict(status='available') if name in ('fund_profile','financial_trends') else dict(status='unavailable')
        with patch('app.fund_quote',return_value=dict(code='000471',unit_nav='1',nav_date='2026-11-03')),patch('app.collect_research',side_effect=research),patch('app.request_analysis_model',model):
            created=await c.post('action-plans',dict(force=True));p=await c.wait(created['id'])
        return p,attempts

    async def test_transient_fund_and_summary_errors_retry_only_failed_call(self):
        p,calls=await self.generate(lambda stage,n:AnalysisRequestError('模型服务返回 HTTP 429：额度不足或请求限流',retryable=True) if stage in ('fund','portfolio') and n==1 else None)
        self.assertEqual(p['status'],'completed',p.get('error'))
        self.assertEqual(calls,dict(stock=1,fund=2,portfolio=2))
        self.assertEqual(len(p['model_retries']),2)
        self.assertEqual(p['calculation']['fund_weekly']['total'],'1000.00')

    async def test_persistent_provider_failures_keep_safe_reason_phase_and_completed_study(self):
        p,calls=await self.generate(lambda stage,n:AnalysisRequestError('模型服务返回 HTTP 503：模型服务暂不可用',retryable=True) if stage in ('fund','portfolio') else None)
        self.assertEqual(p['status'],'failed')
        self.assertIn('组合汇总失败',p['error']);self.assertIn('HTTP 503',p['error'])
        self.assertEqual(p['failure']['phase'],'portfolio');self.assertTrue(p['failure']['retryable'])
        self.assertTrue(p['finished_at'])
        self.assertEqual(calls,dict(stock=1,fund=2,portfolio=2))
        stock=next(s for s in p['stages'] if s['key'].endswith('000001'))
        fund=next(s for s in p['stages'] if s['key'].endswith('000471'))
        self.assertEqual(stock['status'],'completed');self.assertIn('HTTP 503',fund['error'])
        self.assertNotIn('calculation',p)

    async def test_authentication_failure_does_not_retry_or_hide_reason(self):
        p,calls=await self.generate(lambda stage,n:AnalysisRequestError('模型服务返回 HTTP 401：密钥无效或鉴权失败') if stage=='portfolio' else None)
        self.assertEqual(calls['portfolio'],1)
        self.assertIn('HTTP 401',p['error']);self.assertFalse(p['failure']['retryable'])

    async def test_program_failure_stores_only_locations_not_raw_exception(self):
        secret='sensitive-provider-response-and-token'
        with self.assertLogs('action_plans',level='WARNING') as logs:
            p,calls=await self.generate(lambda stage,n:TypeError(secret) if stage=='portfolio' else None)
        self.assertEqual(p['status'],'failed');self.assertEqual(calls['portfolio'],1)
        self.assertIn('组合汇总发生程序异常（TypeError）',p['error'])
        self.assertEqual(p['failure']['type'],'TypeError');self.assertTrue(p['failure']['locations'])
        self.assertNotIn(secret,json.dumps(p));self.assertNotIn(secret,' '.join(logs.output))
        self.assertTrue(p['finished_at'])

    async def test_failed_fund_no_budget_does_not_erase_other_study(self):
        p,calls=await self.generate(lambda stage,n:AnalysisRequestError('模型响应超时，可以稍后重试',retryable=True) if stage=='fund' else None)
        self.assertEqual(p['status'],'completed',p.get('error'));self.assertEqual(p['result_status'],'needs_review')
        self.assertEqual(p['calculation']['fund_weekly']['total'],'0.00')
        self.assertEqual(p['calculation']['fund_weekly']['status'],'incomplete')
        self.assertTrue(any('模型响应超时' in s.get('error','') for s in p['stages']))
        self.assertEqual(calls,dict(stock=1,fund=2,portfolio=1))


class SafeDiagnosticTests(unittest.TestCase):
    def test_exception_values_are_not_recorded(self):
        try:raise RuntimeError('SECRET')
        except RuntimeError as error:detail=failure_details(error,'portfolio')
        self.assertNotIn('SECRET',json.dumps(detail));self.assertEqual(detail['type'],'RuntimeError')
        self.assertNotIn('D:',json.dumps(detail));self.assertTrue(detail['locations'])


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_transport_disconnects_and_timeouts_are_safe_and_retryable(self):
        for error in (httpx.RemoteProtocolError,httpx.ReadError,httpx.WriteError,httpx.WriteTimeout,httpx.PoolTimeout):
            def handler(request):raise error('PRIVATE_NETWORK_DETAILS')
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler),trust_env=False)
            with patch('app.httpx.AsyncClient',return_value=client),patch('app.proxy_bypass',return_value=True):
                with self.assertRaises(AnalysisRequestError) as caught:
                    await request_analysis_model(dict(base_url='https://example.invalid/v1',model='mock'),[])
            self.assertTrue(caught.exception.retryable,error)
            self.assertNotIn('PRIVATE_NETWORK_DETAILS',str(caught.exception))
            self.assertTrue('连接中断' in str(caught.exception) or '传输超时' in str(caught.exception))


if __name__=='__main__':unittest.main()
