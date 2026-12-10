"""Flow parsing, partial sessions and model evidence boundaries."""
import copy
import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

import capital_flows as flows
from decision_framework import build
from evidence_quality import quality
from investment import DEFAULTS, key, proposal_instruction, parse_proposals
from research import TZ
from research_sources import collect, model_evidence, _cache, _failures, LOADERS


class FlowTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,2,10,tzinfo=TZ)
        self.rows=[]
        day=self.now.date()
        while len(self.rows)<25:
            if day.weekday()<5:
                self.rows.append(day.isoformat()+',100,-20,-80,40,60,2,-0.4,-1.6,0.8,1.2,10,1')
            day-=timedelta(days=1)
        self.data=dict(code='000001',name='测试股份',klines=list(reversed(self.rows)))

    def load(self,data=None,now=None):
        response=Mock();response.json.return_value=dict(data=self.data if data is None else data)
        with patch.object(flows,'request',return_value=response):
            return flows.history('0.000001','000001',as_of=now or self.now)

    def test_windows_exclude_current_partial_session_and_use_decimal(self):
        r=self.load()
        self.assertEqual(r['current_session']['session_state'],'provisional')
        for n in (5,10,20):
            w=r['windows'][str(n)]
            self.assertEqual(w['main_net_cny'],str(n*100))
            self.assertEqual(w['mean_daily_main_share_pct'],'2.00')
            self.assertEqual(w['positive_days'],n)
            self.assertEqual(w['end_date'],'2026-12-01')
            self.assertNotIn('2026-12-02',w['dates'])
            self.assertIsNone(w['aggregate_turnover_share_pct'])
        close=self.load(now=self.now.replace(hour=16))
        self.assertEqual(close['windows']['5']['end_date'],'2026-12-02')

    def test_missing_fields_and_short_samples_are_unknown_not_zero(self):
        data=copy.deepcopy(self.data);data['klines']=data['klines'][-4:]
        r=self.load(data)
        self.assertEqual(r['windows']['5']['status'],'insufficient_data')
        self.assertIsNone(r['windows']['5']['main_net_cny'])
        data=copy.deepcopy(self.data);parts=data['klines'][-2].split(',');parts[1]='-';data['klines'][-2]=','.join(parts)
        r=self.load(data)
        self.assertIsNone(r['windows']['5']['main_net_cny'])
        self.assertEqual(r['windows']['5']['mean_daily_main_share_pct'],'2.00')
        data['klines']=[row.replace(',100,',',0,',1) for row in self.data['klines']]
        self.assertEqual(self.load(data)['windows']['5']['main_net_cny'],'0')

    def test_identity_dates_schema_and_percentages_are_checked(self):
        for change in (dict(code='000002'),dict(klines=[]),dict(klines=self.data['klines']+[self.data['klines'][0]]),
                       dict(klines=['2027-01-01,1']),dict(klines=[self.rows[0].replace(',2,',',101,')])):
            with self.subTest(change=list(change)):
                with self.assertRaises(ValueError):self.load({**self.data,**change})
        with self.assertRaises(ValueError):flows.stock_flow('000001','BJ')

    def test_industry_mapping_checks_both_code_and_name(self):
        info=dict(status='available',industry='测试行业',source_industry_code='123')
        with patch.object(flows,'collect',return_value=info),patch.object(flows,'history',return_value={}) as loader:
            flows.industry_flow('000001','SZ')
            loader.assert_called_once_with('90.BK0123','BK0123','测试行业')
        response=Mock();response.json.return_value=dict(data=dict(self.data,code='BK0123'))
        with patch.object(flows,'request',return_value=response):
            with self.assertRaises(ValueError):flows.history('90.BK0123','BK0123','其他行业')

    def test_collect_caches_success_and_preserves_unavailability(self):
        source=self.load();cache_key=('capital_flow','000001','SZ');_cache.pop(cache_key,None)
        _failures.pop(cache_key,None)
        with patch.object(flows,'request') as request,patch.dict(LOADERS,{'capital_flow':lambda c,m:source}):
            first=collect(*cache_key);second=collect(*cache_key)
            self.assertEqual(first['status'],'available');self.assertTrue(second['cache_hit'])
            request.assert_not_called()
        _cache.pop(cache_key,None)
        loader=Mock(side_effect=ValueError())
        with patch.dict(LOADERS,{'capital_flow':loader}):
            self.assertEqual(collect(*cache_key)['status'],'unavailable')
            self.assertEqual(collect(*cache_key)['status'],'unavailable')
            self.assertEqual(loader.call_count,1)
        _failures.pop(cache_key,None)

    def test_frame_and_model_keep_dated_flow_metrics_and_references(self):
        a=dict(kind='stock',market='SZ',code='000001',market_value='1000')
        source=dict(self.load(),status='available')
        frame=build([a],dict(assets=[{**a,'research':{'capital_flow':source}}]),'1000',DEFAULTS,self.now.isoformat())
        metrics=frame['stocks'][0]['metrics']
        metric=next(m for m in metrics if m['label']=='个股5日主力净额')
        self.assertEqual(metric['value'],'500.00');self.assertEqual(metric['evidence_id'],key(a)+':capital_flow')
        projected=model_evidence(dict(research={'capital_flow':source}))
        self.assertIn('windows',projected['research']['capital_flow'])
        self.assertIn('不能单独支持买卖',proposal_instruction())
        self.assertIn('超过4天',' '.join(quality('capital_flow',source,self.now+timedelta(days=8))['issues']))

    def test_flow_alone_cannot_trigger_stock_trade(self):
        from test_investment import asset,proposal
        a=asset();p=proposal(a);p['evidence_ids']=[key(a)+':capital_flow',key(a)+':quote']
        with self.assertRaisesRegex(ValueError,'资金流向不能单独'):
            parse_proposals(json.dumps(dict(summary='资金买入',suggestions=[p])),[a],{key(a):set(p['evidence_ids'])})

    def test_sector_relative_metric_requires_identical_dates(self):
        a=dict(kind='stock',market='SZ',code='000001',market_value='1000')
        source=dict(self.load(),status='available');sector=copy.deepcopy(source)
        sector['windows']['5']['mean_daily_main_share_pct']='1.00'
        def frame():return build([a],dict(assets=[{**a,'research':{'capital_flow':source,'industry_capital_flow':sector}}]),'1000',DEFAULTS,self.now.isoformat())
        metric=next(m for m in frame()['stocks'][0]['metrics'] if m['label']=='5日主力占比均值相对行业')
        self.assertEqual(metric['value'],'1.00');self.assertEqual(len(metric['supporting_evidence_ids']),2)
        sector['windows']['5']['dates'][0]='2026-10-01'
        self.assertFalse(any(m['label']=='5日主力占比均值相对行业' for m in frame()['stocks'][0]['metrics']))


class FlowPlanTests(unittest.IsolatedAsyncioTestCase):
    async def test_flow_reaches_focused_operation_payload_and_failed_refresh_is_visible(self):
        import test_action_plans as fixtures
        c=fixtures.ActionPlanTests();await c.asyncSetUp();self.addCleanup(c.doCleanups);self.addAsyncCleanup(c.asyncTearDown)
        captured=[]
        async def model(config,messages):
            captured.append(json.loads(messages[-1]['content'].rsplit('\n',1)[1]))
            return await c.model(config,messages)
        def research(name,*args):
            if name=='capital_flow':return dict(status='available',end_date='2026-11-03',windows={})
            if name=='industry_capital_flow':return dict(status='unavailable',reason='离线测试')
            return dict(status='available') if name=='financial_trends' else dict(status='unavailable')
        with patch('app.collect_research',side_effect=research),patch('app.request_analysis_model',model):
            p=await c.generated()
        self.assertEqual(p['status'],'completed')
        payload=next(x for x in captured if 'security_proposals' not in x)
        research=payload['assets'][0]['research']
        self.assertEqual(research['industry_capital_flow']['status'],'unavailable')
        self.assertEqual(research['capital_flow']['evidence_id'],'SZ|stock|000001:capital_flow')
