import unittest
import json
from datetime import datetime
from unittest.mock import patch
import httpx
from research import TZ
from research_sources import collect, fund_profile, fund_holdings, fund_history, financial, overlaps, relative_performance, model_evidence, _cache, valuation_history, peer_valuation, valuation_cohort, announcement_texts, linked_holdings, industry_history, benchmark, BENCHMARKS
from research_sources import fund_allocation, fof_holdings


class SourceTests(unittest.TestCase):
    def setUp(self):_cache.clear()

    def response(self, **kwargs):
        return httpx.Response(200,request=httpx.Request('GET','https://example.invalid'),**kwargs)

    def test_profile_accepts_omitted_cell_end(self):
        text='<table><th>基金代码</th><td>000471<th>基金类型</th><td>股票型</td><th>管理费率</th><td>1.2%</td></table>'
        with patch('research_sources.request',return_value=self.response(text=text)):
            result=fund_profile('000471','OTC')
        self.assertEqual(result['fields']['基金类型'],'股票型')
        with patch('research_sources.request',return_value=self.response(text=text)),self.assertRaises(ValueError):
            fund_profile('000472','OTC')

    def test_cache_keeps_original_time_and_failure_is_sanitized(self):
        with patch.dict('research_sources.LOADERS',{'income':lambda c,m:{'reports':[1]}}):
            first=collect('income','000001');second=collect('income','000001')
        self.assertEqual(first['retrieved_at'],second['retrieved_at'])
        self.assertTrue(second['cache_hit'])
        with patch.dict('research_sources.LOADERS',{'balance':lambda c,m:(_ for _ in ()).throw(httpx.ReadTimeout('secret'))}):
            failure=collect('balance','000001')
        self.assertEqual(failure['status'],'unavailable')
        self.assertNotIn('secret',str(failure))

    def test_financial_identity_and_units(self):
        payload={'result':{'data':[{'SECURITY_CODE':'000001','REPORT_DATE':'2026-09-30','TOTAL_OPERATE_INCOME':123,'PARENT_NETPROFIT':None}]}}
        with patch('research_sources.request',return_value=self.response(json=payload)):
            result=financial('000001','SZ','income')
            self.assertEqual(result['reports'][0]['values']['营业总收入'],'123')
            self.assertIsNone(result['reports'][0]['values']['归母净利润'])
            with self.assertRaises(ValueError):financial('000002','SZ','income')

    def test_partial_holdings_and_market_aware_overlap(self):
        payload={'Success':True,'Expansion':'2026-09-30','Datas':{'fundStocks':[{'GPDM':'000001','GPJC':'样例','JZBL':'5','NEWTEXCH':'0'}]}}
        with patch('research_sources.request',return_value=self.response(json=payload)):
            result=fund_holdings('000471','OTC')
        self.assertEqual(result['disclosed_stock_weight_pct'],'5')
        data=dict(status='available',**result)
        assets=[dict(kind='stock',market='SZ',code='000001'),dict(kind='fund',market='OTC',code='000471',research={'fund_holdings':data})]
        self.assertEqual(len(overlaps(assets)['direct_stock_matches']),1)
        assets[0]['market']='SH'
        self.assertEqual(overlaps(assets)['direct_stock_matches'],[])

    def test_linked_etf_overlap_is_separate_and_not_weighted_by_parent(self):
        assets=[
            dict(kind='stock',market='SZ',code='000001'),
            dict(kind='fund',market='OTC',code='022470',research={
                'linked_holdings':dict(status='available',applicable=True,target_etf='563880',
                    target_report_date='2026-09-30',parent_target_weight_pct=None,
                    target_stocks=[dict(market='SZ',code='000001',name='样例股票',weight_pct='4.2')])})]
        result=overlaps(assets)
        self.assertEqual(result['direct_stock_matches'],[])
        self.assertEqual(result['linked_etf_stock_matches'][0]['target_weight_pct'],'4.2')
        self.assertIsNone(result['linked_etf_stock_matches'][0]['parent_target_weight_pct'])

    def test_relative_performance_uses_matching_dates(self):
        a=dict(status='available',bars=[dict(date=f'2026-10-{i:02}',close=str(i)) for i in range(1,8)])
        b=dict(status='available',bars=[dict(date=f'2026-10-{i:02}',close='10') for i in range(2,9)])
        result=relative_performance(a,b)['periods']['5']
        self.assertEqual(result['start'],'2026-10-02')
        self.assertEqual(result['end'],'2026-10-07')
        self.assertEqual(result['excess_pct_points'],'250.00')

    def test_benchmark_catalog_is_explicit_and_loads_index_history(self):
        self.assertEqual(set(BENCHMARKS),{
            ('000001','SH'),('399001','SZ'),('000300','SH'),('000905','SH'),
            ('000852','SH'),('399006','SZ'),('000688','SH')})
        payload={'data':{'sh000905':{'day':[
            ['2026-10-29','100','101','102','99','1000'],
            ['2026-10-30','101','103','104','100','1200']]}}}
        with patch('research_sources.request',return_value=self.response(json=payload)) as request:
            result=benchmark('000905','SH')
        self.assertEqual(result['name'],'中证500')
        self.assertEqual(result['bar_count'],2)
        self.assertEqual(request.call_args.args[1]['param'],'sh000905,day,,,140,qfq')

    def test_benchmark_rejects_unknown_index_and_empty_history(self):
        with self.assertRaises(ValueError):benchmark('123456','SH')
        with patch('research_sources.request',return_value=self.response(json={'data':{'sz399006':{'day':[]}}})):
            with self.assertRaises(ValueError):benchmark('399006','SZ')

    def test_model_projection_keeps_metrics_and_original_evidence(self):
        original={'assets':[{'daily_history':{'bars':[1,2],'return_pct':{'20':'5'},'end_date':'2026-11-02'}}]}
        projected=model_evidence(original)
        self.assertNotIn('bars',projected['assets'][0]['daily_history'])
        self.assertEqual(projected['assets'][0]['daily_history']['return_pct'],{'20':'5'})
        self.assertEqual(original['assets'][0]['daily_history']['bars'],[1,2])

    def test_valuation_percentile_excludes_negative_values(self):
        rows=[{'SECURITY_CODE':'000001','TRADE_DATE':f'2026-10-{i:02}','PE_TTM':i if i>1 else -1,'PB_MRQ':2} for i in range(1,26)]
        with patch('research_sources.request',return_value=self.response(json={'result':{'data':rows[::-1]}})):
            result=valuation_history('000001','SZ')
        self.assertEqual(result['percentiles']['pe_ttm']['positive_samples'],24)
        self.assertEqual(result['percentiles']['pe_ttm']['percentile_pct'],'100.00')
        rows[-1]['PE_TTM']=-2
        with patch('research_sources.request',return_value=self.response(json={'result':{'data':rows[::-1]}})):
            self.assertIsNone(valuation_history('000001','SZ')['percentiles']['pe_ttm']['percentile_pct'])

    def test_peer_valuation_excludes_target_and_rejects_inconsistent_snapshot(self):
        own=dict(status='available',industry='银行',source_industry_code='475',end_date='2026-11-04')
        rows=[dict(SECURITY_CODE=f'{i+1:06}',TRADE_DATE=own['end_date'],ORIG_BOARD_CODE='475',
                   BOARD_NAME='银行',PE_TTM=pe,PB_MRQ=pb)
              for i,(pe,pb) in enumerate([(15,2),(4,1),(6,-1),(10,2),(12,3),(8,4),(-2,None)])]
        self.addCleanup(valuation_cohort.cache_clear)
        def response(data,count=len(rows)):
            return self.response(json={'result':{'data':data,'count':count}})
        with patch('research_sources.collect',return_value=own),patch('research_sources.request',return_value=response(rows)):
            result=peer_valuation('000001','SZ')
        self.assertEqual(result['peer_count'],6)
        self.assertEqual(result['metrics']['pe_ttm'],
                         dict(current='15',median='8',premium_pct='87.50',samples=5))
        self.assertEqual(result['metrics']['pb'],dict(current='2',median=None,premium_pct=None,samples=4))
        for invalid in (rows[:-1],rows[:-1]+[rows[0]],rows[:-1]+[{**rows[-1],'TRADE_DATE':'2026-11-03'}]):
            valuation_cohort.cache_clear()
            with patch('research_sources.collect',return_value=own),patch('research_sources.request',return_value=response(invalid)):
                with self.assertRaises(ValueError):
                    peer_valuation('000001','SZ')

    def test_announcement_limits_and_model_excerpt(self):
        index={'status':'available','items':[dict(article_id='AN123',url='https://example.invalid',risk_keywords=[])]}
        response=self.response(json={'data':{'art_code':'AN123','notice_content':'文'*25000}})
        with patch('research_sources.collect',return_value=index),patch('research_sources.request',return_value=response):
            result=announcement_texts('000001','SZ')
        self.assertTrue(result['items'][0]['truncated'])
        self.assertEqual(len(result['items'][0]['text']),24000)
        self.assertEqual(len(model_evidence(result)['items'][0]['text']),6000)

    def test_linked_fund_does_not_invent_parent_weight(self):
        parent={'status':'available','linked_etf':'563880','report_date':'2026-09-30'}
        child={'status':'available','url':'https://example.invalid','report_date':'2026-06-30','stocks':[{'code':'000001','weight_pct':'5'}]}
        with patch('research_sources.collect',side_effect=[parent,child]):
            result=linked_holdings('022470','OTC')
        self.assertIsNone(result['parent_target_weight_pct'])
        self.assertEqual(result['target_report_date'],'2026-06-30')

    def test_fund_history_keeps_cash_distribution_events(self):
        import json
        entries=[
            {'x':int(datetime(2024,10,30,tzinfo=TZ).timestamp()*1000),'y':1.0,'unitMoney':''},
            {'x':int(datetime(2024,11,1,tzinfo=TZ).timestamp()*1000),'y':0.95,'unitMoney':'每份派现金0.0500元'},
        ]
        js='var Data_netWorthTrend = '+json.dumps(entries)+';'
        with patch('research_sources.request',return_value=self.response(text=js)):
            result=fund_history('000471','OTC')
        self.assertEqual(result['cash_distributions'],[
            {'date':'2024-11-01','cash_per_unit':'0.0500','source_text':'每份派现金0.0500元'}])
        self.assertEqual(result['distribution_scope']['event_count'],1)

    def test_fund_history_rejects_empty_series(self):
        with patch('research_sources.request',return_value=self.response(text='var Data_netWorthTrend = [];')):
            with self.assertRaises(ValueError):fund_history('000471','OTC')

    def test_fof_disclosed_funds_validate_codes_weights_and_dates(self):
        payload={'Success':True,'Expansion':'2026-09-30','Datas':{'fundfofs':[
            {'TZJJDM':'519782','TZJJMC':'样例子基金','ZJZBL':'17.19'}]}}
        with patch('research_sources.request',return_value=self.response(json=payload)):
            result=fund_holdings('006880','OTC')
        self.assertEqual(result['disclosed_funds'][0]['weight_pct'],'17.19')
        self.assertEqual(result['disclosed_fund_weight_pct'],'17.19')
        for change in ('duplicate','self','invalid','weight','future'):
            bad=json.loads(json.dumps(payload))
            if change=='duplicate':bad['Datas']['fundfofs']*=2
            if change=='self':bad['Datas']['fundfofs'][0]['TZJJDM']='006880'
            if change=='invalid':bad['Datas']['fundfofs'][0]['TZJJDM']='abc'
            if change=='weight':bad['Datas']['fundfofs'][0]['ZJZBL']='NaN'
            if change=='future':bad['Expansion']='2099-09-30'
            with self.subTest(change=change),patch('research_sources.request',return_value=self.response(json=bad)):
                with self.assertRaises(ValueError):fund_holdings('006880','OTC')

    def test_fof_one_layer_has_bounded_requests_and_independent_failure(self):
        funds=[dict(code=f'{i:06}',name='子基金',weight_pct=str(i)) for i in range(1,8)]
        parent=dict(status='available',url='https://example.invalid',report_date='2026-09-30',
                    disclosed_funds=funds,disclosed_fund_weight_pct='28')
        child=dict(status='available',report_date='2026-06-30',stocks=[],disclosed_funds=[dict(code='006880')])
        responses=[parent,dict(status='unavailable',reason='连接失败')]+[child]*4
        with patch('research_sources.collect',side_effect=responses) as collect_mock:
            result=fof_holdings('006880','OTC')
        self.assertEqual(collect_mock.call_count,6)
        self.assertEqual(result['selected_count'],5)
        self.assertEqual(result['available_count'],4)
        self.assertEqual(result['children'][0]['code'],'000007')
        self.assertEqual(result['children'][1]['report_date'],'2026-06-30')
        self.assertEqual(result['children'][1]['nested_funds_disclosed'],1)
        self.assertNotIn('effective_weight_pct',result['children'][1])

    def test_fof_empty_disclosure_is_not_proof_of_no_exposure(self):
        parent=dict(status='available',url='https://example.invalid',report_date='2026-09-30',disclosed_funds=[])
        with patch('research_sources.collect',return_value=parent) as collect_mock:
            result=fof_holdings('000471','OTC')
        self.assertFalse(result['applicable'])
        self.assertEqual(collect_mock.call_count,1)

    def test_fof_overlaps_use_disclosed_identity_and_ignore_failed_children(self):
        child=dict(code='519782',status='available',report_date='2026-06-30',parent_weight_pct='17',
                   stocks=[dict(code='000001',market='SZ',name='样例',weight_pct='5')])
        assets=[dict(kind='stock',market='SZ',code='000001'),dict(kind='fund',market='OTC',code='519782'),
            dict(kind='fund',market='OTC',code='006880',research={
                'fund_holdings':dict(status='available',report_date='2026-09-30',
                    disclosed_funds=[dict(code='519782',name='子基金',weight_pct='17')]),
                'fof_holdings':dict(status='available',report_date='2026-09-30',children=[child,dict(child,status='unavailable')])})]
        result=overlaps(assets)
        self.assertEqual(len(result['direct_fund_matches']),1)
        self.assertEqual(len(result['fof_stock_matches']),1)
        self.assertEqual(result['fof_stock_matches'][0]['child_stock_weight_pct'],'5')
        self.assertNotIn('effective_weight_pct',result['fof_stock_matches'][0])
        assets[0]['market']='SH'
        self.assertEqual(overlaps(assets)['fof_stock_matches'],[])

    def allocation_response(self,data,code='000471'):
        return self.response(text='var fS_code = "'+code+'"; var Data_assetAllocation = '+json.dumps(data)+';')

    def test_asset_allocation_preserves_report_period_units_and_missing_values(self):
        data={'categories':['2026-06-30','2026-09-30'],'series':[
            {'name':'股票占净比','data':[89.93,89.39]},
            {'name':'现金占净比','data':[10.67,None]},
            {'name':'净资产','data':[4.0907,3.9371]}]}
        with patch('research_sources.request',return_value=self.allocation_response(data)):
            result=fund_allocation('000471','OTC')
        self.assertEqual(result['report_date'],'2026-09-30')
        self.assertEqual(result['latest']['stock_weight_pct'],'89.39')
        self.assertEqual(result['latest']['net_assets_100m_cny'],'3.9371')
        self.assertIsNone(result['latest']['cash_weight_pct'])
        self.assertNotIn('bond_weight_pct',result['latest'])
        self.assertEqual(result['reports'][0]['cash_weight_pct'],'10.67')

    def test_asset_allocation_rejects_identity_dates_and_malformed_series(self):
        good={'categories':['2026-09-30'],'series':[{'name':'股票占净比','data':[95]}]}
        bad=[self.allocation_response(good,code='000472'),
             self.allocation_response(dict(good,categories=['2026-09-30','2026-09-30'])),
             self.allocation_response(dict(good,categories=['2099-09-30'])),
             self.allocation_response(dict(good,series=[{'name':'股票占净比','data':[]}]))]
        for response in bad:
            with self.subTest(text=response.text),patch('research_sources.request',return_value=response):
                with self.assertRaises(ValueError):fund_allocation('000471','OTC')

    def test_asset_allocation_does_not_normalize_leverage_or_evaluate_scripts(self):
        data={'categories':['2026-09-30'],'series':[
            {'name':'股票占净比','data':[95]}, {'name':'现金占净比','data':[12]}]}
        with patch('research_sources.request',return_value=self.allocation_response(data)):
            self.assertEqual(fund_allocation('000471','OTC')['latest']['stock_weight_pct'],'95')
        text='var fS_code="000471"; var Data_assetAllocation = (function(){return {};})();'
        with patch('research_sources.request',return_value=self.response(text=text)):
            with self.assertRaises(ValueError):fund_allocation('000471','OTC')

    def test_industry_mapping_checks_name_and_pads_code(self):
        info={'status':'available','industry':'证券Ⅱ','source_industry_code':'473'}
        response=self.response(json={'data':{'code':'BK0473','name':'证券Ⅱ','klines':['2026-10-30,1,1,1,1,1']}})
        with patch('research_sources.collect',return_value=info),patch('research_sources.request',return_value=response) as request:
            result=industry_history('601990','SH')
            self.assertEqual(result['code'],'BK0473')
            self.assertEqual(request.call_args.args[1]['secid'],'90.BK0473')
        info['industry']='其他行业'
        with patch('research_sources.collect',return_value=info),patch('research_sources.request',return_value=response),self.assertRaises(ValueError):
            industry_history('601990','SH')
