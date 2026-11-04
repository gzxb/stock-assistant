import copy
import time
import unittest
from datetime import datetime,timedelta
from unittest.mock import patch
import httpx
import research_sources as s
from research import TZ
from evidence_quality import quality
from fund_risk import performance,comparisons,dividend_records

class Improvements(unittest.TestCase):
    def setUp(self):
        s._cache.clear();s._failures.clear()

    def test_each_asset_and_document_gets_text(self):
        original={'assets':[{'research':{'announcement_texts':{'items':[{'text':'x'*24000}]},
            'announcement_pdfs':{'items':[{'pages':[{'text':'风险'*2000} for _ in range(12)]} for _ in range(3)]}}} for _ in range(12)],
            'market_context':{'text':'y'*10000}}
        saved=copy.deepcopy(original);result=s.model_evidence(original)
        def count(v):
            if isinstance(v,list):return sum(map(count,v))
            if isinstance(v,dict):return sum(len(x) if k=='text' else count(x) for k,x in v.items())
            return 0
        self.assertLessEqual(count(result),36000)
        for a in result['assets']:
            for doc in a['research']['announcement_pdfs']['items']:
                self.assertTrue(all(p['text'] for p in doc['pages']))
        self.assertEqual(original,saved)

    def test_report_dates_and_stale_quality(self):
        q=quality('income',{'status':'available','reports':[{'report_date':'2026-09-30','published_date':'2026-10-31','values':{}}]})
        self.assertEqual(q['latest_source_date'],'2026-09-30')
        self.assertEqual(q['latest_published_date'],'2026-10-31')
        self.assertFalse(q['issues'])

    def test_failure_backoff_and_expiring_stale_success(self):
        key=('fund_rules','000001','OTC')
        s._cache[key]=(time.monotonic()-300,dict(status='available',retrieved_at='2026-11-01',fields={'申购状态':'开放'}))
        with patch.dict(s.LOADERS,{'fund_rules':lambda c,m:(_ for _ in ()).throw(ValueError())}):
            r=s.collect(*key)
            self.assertTrue(r['stale']);self.assertEqual(r['retrieved_at'],'2026-11-01')
            self.assertTrue(quality('fund_rules',r)['issues'])
            with patch.dict(s.LOADERS,{'fund_rules':lambda c,m:self.fail('backoff must prevent retry')}):
                self.assertEqual(s.collect(*key),r)
            s._failures.clear();s._cache[key]=(time.monotonic()-90000,s._cache[key][1])
            self.assertEqual(s.collect(*key)['status'],'unavailable')

    def test_alternate_entry(self):
        response=httpx.Response(200,text='ok',request=httpx.Request('GET','https://fundf10.eastmoney.com/jbgk_000001.html'))
        with patch.object(s,'request',side_effect=[httpx.ReadTimeout('failed'),response]) as req:
            text,meta=s.fund_page('jbgk_000001.html')
        self.assertTrue(meta['fallback_used']);self.assertEqual(req.call_count,2)
        self.assertIn('/f10/',meta['entry_url'])

    def rows(self,n=70):
        start=datetime(2025,1,1,tzinfo=TZ)
        return [dict(x=int((start+timedelta(days=i)).timestamp()*1000),y=1+i*.001+(i%3)*.003,unitMoney='') for i in range(n)]

    def test_cash_dividend_not_false_loss_and_unknown_split_rejected(self):
        rows=self.rows(2);rows[0]['y']=1;rows[1].update(y=.95,unitMoney='每份派现金0.0500元')
        r=performance(rows)
        self.assertEqual(r['fields']['样本含分红再投资收益率（%）'],0)
        self.assertEqual(r['fields']['样本最大回撤（%）'],0)
        rows[1]['unitMoney']='拆分：1.2'
        self.assertEqual(performance(rows)['status'],'unavailable')

    def test_correlations_align_endpoints_and_require_samples(self):
        p=performance(self.rows());self.assertEqual(p['status'],'available')
        assets=[dict(name=n,research={'fund_performance':copy.deepcopy(p)}) for n in ('A','B')]
        assets[1]['research']['fund_performance']['return_series'].pop(20)
        r=comparisons(assets)['items'][0]['values']
        self.assertEqual(r['收益相关系数'],1)
        self.assertEqual(r['共同日期间隔数'],68)
        assets[1]['research']['fund_performance']['return_series']=p['return_series'][:20]
        self.assertIsNone(comparisons(assets)['items'][0]['values']['收益相关系数'])

    def test_dividend_table_uses_ex_date_and_per_ten_units(self):
        html='<title>基金(000001)</title><table><tr><th>权益登记日</th><th>除息日</th><th>每10份分红</th></tr><tr><td>2025-01-01</td><td>2025-01-02</td><td>每10份派现金0.5000元</td></tr></table>'
        records=dividend_records(html,'000001')
        self.assertEqual(records,{'2025-01-02':.05})
        rows=self.rows(2);rows[0]['y']=1;rows[1].update(y=.95,unitMoney='分红：每10份派现金元')
        self.assertEqual(performance(rows,records)['fields']['样本含分红再投资收益率（%）'],0)
        with self.assertRaises(ValueError):dividend_records(html,'000002')

if __name__=='__main__':unittest.main()
