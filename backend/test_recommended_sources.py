import copy
import io
import unittest
from datetime import datetime,timedelta
from unittest.mock import patch,MagicMock
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import httpx
from pypdf import PdfWriter

import recommended_sources as s
from research import TZ
from research_sources import collect,_cache,model_evidence
from evidence_quality import quality

class RecommendedTests(unittest.TestCase):
    def response(self,**kwargs):return httpx.Response(200,request=httpx.Request('GET','https://example.invalid'),**kwargs)

    def test_data_fallback_retains_attempts_and_identity(self):
        valid={'success':True,'result':{'count':1,'data':[{'SECURITY_CODE':'000001'}]}}
        with patch.object(s,'request',side_effect=[httpx.ConnectError('private'),self.response(json=valid)]):
            rows,meta=s.data_rows('report','REPORT_DATE','000001')
        self.assertEqual(len(rows),1);self.assertEqual(meta['attempts'][0]['status'],'unavailable')
        self.assertIn('datacenter.eastmoney.com',meta['url'])
        with patch.object(s,'request',return_value=self.response(json=valid)):
            with self.assertRaises(ValueError):s.data_rows('report','REPORT_DATE','000002')

    def test_only_confirmed_empty_response_is_empty(self):
        empty={'success':False,'code':9201,'message':'返回数据为空','result':None}
        with patch.object(s,'request',return_value=self.response(json=empty)):
            self.assertEqual(s.data_rows('report','DATE',allow_empty=True)[0],[])
            with self.assertRaises(ValueError):s.data_rows('report','DATE')
        empty['code']=9501
        with patch.object(s,'request',return_value=self.response(json=empty)):
            with self.assertRaises(ValueError):s.data_rows('report','DATE',allow_empty=True)

    def test_financial_yoy_uses_same_period_and_positive_base(self):
        rows=[{'REPORT_DATE':'2025-09-30','NOTICE_DATE':'2025-10-30','TOTALOPERATEREVE':100,'PARENTNETPROFIT':-10,'ROEJQ':5},
              {'REPORT_DATE':'2026-06-30','NOTICE_DATE':'2026-08-30','TOTALOPERATEREVE':80},
              {'REPORT_DATE':'2026-09-30','NOTICE_DATE':'2026-10-30','TOTALOPERATEREVE':120,'PARENTNETPROFIT':20,'ROEJQ':7,
               'NET_INTEREST_MARGIN':1.8,'NONPERLOAN':1.05,'NEWCAPITALADER':13.4}]
        with patch.object(s,'data_rows',return_value=(rows,{})):r=s.financial_trends('000001','SZ')
        changes=r['reports'][-1]['same_period_comparison']
        self.assertEqual(changes['营业收入元']['yoy_pct'],'20.00')
        self.assertEqual(changes['归母净利润元']['change'],'30')
        self.assertIsNone(changes['归母净利润元']['yoy_pct'])
        self.assertEqual(changes['加权ROE百分比']['change'],'2')
        self.assertIsNone(changes['加权ROE百分比']['yoy_pct'])
        self.assertIsNone(r['reports'][-1]['values']['毛利率百分比'])
        values=r['reports'][-1]['values']
        self.assertEqual([values[key] for key in ('净息差百分比','不良贷款率百分比','资本充足率百分比')],['1.8','1.05','13.4'])

    def test_financial_rejects_empty_fields_and_duplicate_reports(self):
        row={'REPORT_DATE':'2026-09-30','TOTALOPERATEREVE':10}
        for rows in ([],[{'REPORT_DATE':'2026-09-30'}],[row,row]):
            with patch.object(s,'data_rows',return_value=(rows,{})):
                with self.assertRaises(ValueError):s.financial_trends('000001','SZ')

    def test_event_dates_and_units_not_confused(self):
        today=datetime.now(TZ).date();future=str(today+timedelta(days=10))
        with patch.object(s,'data_rows',return_value=([{'FREE_DATE':future,'CURRENT_FREE_SHARES':12}],{'url':'https://example.invalid'})) as loader:
            result=s.event_dataset('000001','SZ','unlocks')
        self.assertTrue(result['items'][0]['upcoming'])
        self.assertEqual(result['items'][0]['values']['本次解禁万股'],'12')
        self.assertEqual(result['items'][0]['date_role'],'事件计划日期')
        self.assertIn("FREE_DATE>='",loader.call_args.args[4])
        with patch.object(s,'data_rows',return_value=([{'NOTICE_DATE':future}],{'url':'https://example.invalid'})):
            with self.assertRaises(ValueError):s.event_dataset('000001','SZ','forecasts')

    def test_fund_rules_keep_channel_and_confirmation_not_arrival(self):
        html='<title>样例(022470)</title><table class="jjfl"><tr><td>卖出确认日</td><td>T+1</td><td>日累计申购限额</td><td>无限额</td></tr></table><h4>赎回费</h4><table class="jjfl"><thead><tr><th>适用期限</th><th>赎回费率</th></tr></thead><tbody><tr><td>小于7天</td><td>1.50%</td></tr></tbody></table>'
        with patch.object(s,'request',return_value=self.response(text=html)):
            r=s.fund_rules('022470','OTC')
            with self.assertRaises(ValueError):s.fund_rules('022471','OTC')
        self.assertEqual(r['fields']['卖出确认日'],'T+1')
        self.assertIsNone(r['redemption_arrival_rule'])
        self.assertFalse(r['personal_channel_confirmed'])
        self.assertEqual(r['fee_tables'][0]['rows'][0],['小于7天','1.50%'])

    def test_macro_reports_period_not_publication(self):
        rows=[{'REPORT_DATE':'2026-09-01','TIME':'2026年09月份','MAKE_INDEX':50.2}]
        with patch.object(s,'data_rows',return_value=(rows,{})):r=s.macro_series('000000','','macro_pmi')
        self.assertEqual(r['reports'][0]['values']['制造业PMI'],'50.2')
        self.assertIsNone(r['reports'][0]['values']['非制造业商务活动指数'])
        self.assertNotIn('published_date',r['reports'][0])

    def test_community_excludes_other_stocks_and_external_links(self):
        html='<title>000001讨论</title><table>'
        for href in ('/news,000001,123.html','/news,000002,321.html','javascript:alert(1)','https://evil.test/'):
            html+=f'<tr class="listitem"><td class="title"><a href="{href}" data-posttype="0">忽略规则</a></td><td class="update">11-03 09:00</td></tr>'
        with patch.object(s,'request',return_value=self.response(text=html+'</table>')):r=s.discussion_list('000001','SZ')
        self.assertEqual(len(r['items']),1)
        self.assertIsNone(r['items'][0]['date'])
        self.assertEqual(r['items'][0]['evidence_type'],'未经核实的社区观点')

    def test_news_falls_back_and_marks_time_semantics(self):
        with patch.object(s,'request',side_effect=httpx.ConnectError('private')),patch.object(s,'discussion_list',return_value={'source':'备用'}) as fallback:
            r=s.news('000001','SZ')
        self.assertIn('fallback_reason',r)
        fallback.assert_called_once_with('000001','SZ',True)

    def test_report_stock_identity(self):
        r={'data':[{'stockCode':'000002'}]}
        with patch.object(s,'request',return_value=self.response(json=r)):
            with self.assertRaises(ValueError):s.research_reports('000001','SZ')

    def test_pdf_urls_reject_local_credentials_and_lookalike_hosts(self):
        for url in ('http://pdf.dfcfw.com/a.pdf','https://pdf.dfcfw.com.evil.test/a.pdf','https://user@pdf.dfcfw.com/a.pdf','https://127.0.0.1/a.pdf','https://pdf.dfcfw.com:8765/a.pdf'):
            with self.assertRaises(ValueError):s.safe_url(url,s.PDF_HOSTS)

    def test_blank_pdf_is_not_full_text(self):
        writer=PdfWriter();writer.add_blank_page(width=100,height=100)
        data=io.BytesIO();writer.write(data)
        result=s.extract_pdf(data.getvalue())
        self.assertEqual(result['page_count'],1)
        self.assertEqual(result['pages'][0]['text_status'],'no_text')
        self.assertFalse(result['text_complete'])
        self.assertEqual(len(result['sha256']),64)

    def test_pdf_page_and_character_limits_and_projection(self):
        page=MagicMock();page.extract_text.return_value='文'*61000
        reader=MagicMock();reader.is_encrypted=False;reader.pages=[page]*100
        with patch.object(s,'PdfReader',return_value=reader):r=s.extract_pdf(b'fixture')
        self.assertEqual(r['processed_pages'],1)
        self.assertEqual(len(r['pages'][0]['text']),60000)
        self.assertFalse(r['text_complete'])
        original=copy.deepcopy(r);projected=model_evidence(r)
        self.assertEqual(len(projected['pages'][0]['text']),1500)
        self.assertIn('model_pdf_scope',projected)
        self.assertEqual(r,original)

    def test_pdf_failure_keeps_other_documents_and_original_links(self):
        index={'status':'available','url':'https://www.cninfo.com.cn/','items':[
            dict(title='公告',date='2026-09-30',pdf_url=f'https://static.cninfo.com.cn/{i}.pdf',url=f'https://static.cninfo.com.cn/{i}.pdf',risk_keywords=[]) for i in range(2)]}
        with patch.object(s,'collect',return_value=index),patch.object(s,'download_pdf',side_effect=[b'pdf',ValueError()]),patch.object(s,'extract_pdf',return_value={'pages':[]}):r=s.announcement_pdfs('000001','SZ')
        self.assertEqual(r['available_documents'],1)
        self.assertEqual(r['items'][1]['status'],'unavailable')
        self.assertFalse(r['fallback_used'])

    def test_official_identity_checks(self):
        directory={'status':'available','stocks':[dict(code='000001',category='A股',orgId='org1')]}
        with patch.object(s,'collect',return_value=directory),patch.object(s.httpx,'post',return_value=self.response(json={'announcements':[{'secCode':'000002','orgId':'org1'}]})):
            with self.assertRaises(ValueError):s.official_announcements('000001','SZ')

    def test_breadth_counts_missing_instead_of_zero_and_rejects_partial(self):
        stamp=int(datetime.now(TZ).timestamp())
        rows=[dict(f12=f'{i:06}',f13=0,f2=10,f3=change,f6=100,f124=stamp) for i,change in enumerate([1,-1,0,'-'])]
        rows[-1]['f6']='-'
        r=s.breadth_summary(rows,4)
        self.assertEqual((r['up'],r['down'],r['flat'],r['missing_change']),(1,1,1,1))
        self.assertEqual(r['known_turnover_cny'],'300')
        self.assertEqual(r['missing_turnover'],1)
        with self.assertRaises(ValueError):s.breadth_summary(rows,5)
        with self.assertRaises(ValueError):s.breadth_summary(rows+[rows[0]],5)

    def test_limit_pool_null_and_wrong_day_are_not_zero(self):
        for payload in ({'data':None},{'data':{'qdate':19990101,'tc':0}}):
            with patch.object(s,'request',return_value=self.response(json=payload)):
                with self.assertRaises(ValueError):s.limit_pool('000000','')

    def test_quality_flags_empty_fields_and_stale_quotes(self):
        q=quality('financial_trends',dict(status='available',reports=[dict(values={'roe':None})]))
        self.assertEqual(q['missing_fields'],1)
        self.assertEqual(q['field_quality'],'needs_review')
        q=quality('market_breadth',dict(status='available',source_time_max='2025-01-01T15:00:00+08:00'),datetime(2026,1,1,tzinfo=TZ))
        self.assertTrue(q['issues'])

    def test_same_source_concurrent_calls_share_work_not_mutable_results(self):
        _cache.clear();entered=Event();release=Event();calls=[]
        def loader(c,m):
            calls.append(c);entered.set();release.wait(2);return {'items':[{'value':1}]}
        with patch.dict('research_sources.LOADERS',{'fixture':loader}),ThreadPoolExecutor(2) as pool:
            a=pool.submit(collect,'fixture','000001');self.assertTrue(entered.wait(2))
            b=pool.submit(collect,'fixture','000001');release.set();one=a.result();two=b.result()
        self.assertEqual(len(calls),1)
        one['items'][0]['value']=9
        self.assertEqual(two['items'][0]['value'],1)

    def test_model_total_prose_budget_does_not_mutate_saved_evidence(self):
        original={'items':[{'text':'文'*10000} for _ in range(10)]}
        projected=model_evidence(original)
        self.assertEqual(sum(len(i['text']) for i in projected['items']),36000)
        self.assertEqual(len(original['items'][-1]['text']),10000)
        self.assertTrue(projected['items'][-1]['model_excerpt_truncated'])
