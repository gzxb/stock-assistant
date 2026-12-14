import unittest

from investment import key
from dashboard import review_items
from portfolio_review import build, for_security
from thesis_tracking import research_changes, review_queue
from review_evidence import compare, from_assets


class PortfolioReviewTests(unittest.TestCase):
    def test_review_order_breaches_and_disclosures(self):
        large=dict(market='SZ',kind='stock',code='000001',name='集中持仓',quantity='100',
                   market_value='5000',quote_usable=True,industry='银行')
        other={**large,'code':'000002','name':'其余持仓','market_value':'1000','industry':'房地产'}
        candidate={**large,'code':'000003','quantity':'0','candidate':True,'quote_usable':False}
        known=dict(market='OTC',kind='fund',code='000004',name='直持基金',quantity='100',market_value='2000',quote_usable=True)
        unknown={**known,'code':'000005','name':'联接基金','market_value':'1500'}
        settings=dict(confirmed=True,cash_reserve='800',stock_limit='55',single_limit='35',industry_limit='45')
        disclosures=[dict(key=key(known),allocation_date='2026-09-30',equity_pct='40',bond_pct='50'),
                     dict(key=key(unknown),allocation_date='2026-09-30',equity_pct='99',unknown_exposure=True)]
        now='2026-11-04T10:00:00+08:00'
        review=build([candidate,unknown,other,large,known],dict(amount='500',confirmed=True),settings,disclosures,now)
        self.assertEqual(review['cash_headroom'],'0.00')
        self.assertEqual(review['stock_weight_pct'],'60.00')
        self.assertEqual(review['disclosed_equity_pct'],'68.00')
        self.assertEqual(review['disclosed_bond_pct'],'10.00')
        self.assertEqual(review['known_unpenetrated_fund_value'],'1500.00')
        self.assertEqual([row['key'] for row in review['priorities']],[key(large),key(other),key(unknown),key(known),key(candidate)])
        self.assertEqual({issue['code'] for issue in review['issues']},{'stock_over_limit','industry_over_limit','cash_below_reserve'})
        queue=dict(theses=[],changed=[],alerts=[],watches=0,pending=0)
        breaches=[item for item in review_items(queue,review,set(),live=True) if item['code']=='single_over_limit']
        self.assertEqual([item['id'] for item in breaches],[key(large)])
        isolated=for_security(review,key(candidate))
        self.assertNotIn('000001',str(isolated))
        self.assertNotIn('target_min',str(review))
        incomplete=build([{**large,'quote_usable':False}],dict(amount='500',confirmed=False),settings,[],now)
        self.assertIsNone(incomplete['stock_weight_pct'])
        self.assertIsNone(incomplete['cash'])
        self.assertIsNone(incomplete['cash_headroom'])
        self.assertEqual(incomplete['priorities'][0]['reasons'],['估值待核对'])
        self.assertEqual({issue['code'] for issue in incomplete['issues']},{'cash_unconfirmed','valuation_incomplete'})

    def test_comparisons_ignore_reused_dates_and_cross_source_labels(self):
        original=dict(kind='plan',id='old',key='SZ|stock|000001',name='样例',at='2026-11-03T10:00:00+08:00',
                      direction='observe',thesis='观察依据')
        reused={**original,'id':'new-plan'}
        analysis={**original,'kind':'analysis','id':'analysis','at':'2026-11-04T10:00:00+08:00','direction':'swing'}
        held={original['key']}
        self.assertEqual(research_changes([analysis,reused,original],held,'2026-11-03'),[])
        new={**original,'id':'new','at':'2026-11-04T09:00:00+08:00','direction':'reduce'}
        change=research_changes([analysis,new,reused,original],held,'2026-11-03')[0]
        self.assertEqual((change['previous'],change['current']['direction']),('observe','reduce'))
        repeated={**new,'id':'repeated','at':'2026-11-04T10:00:00+08:00'}
        self.assertEqual(research_changes([repeated,new,original],held,'2026-11-03')[0]['current']['id'],'repeated')
        following_day={**new,'id':'following-day','at':'2026-11-05T10:00:00+08:00'}
        self.assertEqual(research_changes([following_day,repeated,new,original],held,'2026-11-04'),[])

    def test_evidence_comparison_ignores_quotes_dates_and_stale_disclosures(self):
        asset=dict(market='SZ',kind='stock',code='000001',quote={'price':'10'})
        report=dict(report_date='2026-09-30',published_date='2026-10-20',values={'营业收入元':'1000.00'})
        official=dict(status='available',items=[dict(article_id='1',date='2026-10-20',title='三季报',url='https://example.invalid/1')])
        finance=dict(status='available',reports=[report])
        old=from_assets([{**asset,'research':dict(financial_trends=finance,official_announcements=official)}],'2026-10-22')[key(asset)]
        equal={**report,'values':{'营业收入元':'1000'}}
        new=from_assets([{**asset,'quote':{'price':'50'},'research':dict(financial_trends={**finance,'reports':[equal]},
                         official_announcements={**official,'retrieved_at':'2026-10-23'})}],'2026-10-23')[key(asset)]
        self.assertEqual(compare(old,new,'2026-10-22'),[])
        unavailable={**finance,'stale':True}
        future=dict(article_id='2',date='2026-10-29',title='未来公告')
        addition=dict(article_id='3',date='2026-10-23',title='新增公告',url='javascript:alert(1)')
        current=from_assets([{**asset,'research':dict(financial_trends=unavailable,official_announcements={
            **official,'items':official['items']+[future,addition]})}],'2026-10-23')[key(asset)]
        changes=compare(old,current,'2026-10-22')
        self.assertEqual([(row['kind'],row['label'],row['date'],row['url'],row['risk_keywords']) for row in changes],
                         [('announcement','新增公告','2026-10-23',None,[])])
        routine=[dict(id=str(i),date='2026-10-23',title='一般公告',url=None) for i in range(4,8)]
        risk=dict(id='8',date='2026-10-23',title='收到行政处罚决定书',url=None)
        disclosed=compare(old,dict(announcements=routine+[risk]),'2026-10-22')
        self.assertEqual(disclosed[0]['risk_keywords'],['处罚'])

    def test_home_priority_separates_confirmed_constraints_from_data_gaps(self):
        portfolio=dict(issues=[dict(code=code,text=code) for code in (
            'cash_unconfirmed','valuation_incomplete','stock_over_limit','industry_over_limit')],priorities=[])
        change=dict(name='样例',facts=[],direction_changed=True,direction_event='transition',baseline=dict(id='old'),
                    previous='hold',previous_adjustment=None,
                    current=dict(key='SZ|stock|000001',kind='analysis',direction='reduce'))
        queue=dict(theses=[],changed=[change],alerts=[],watches=1,pending=1)
        items=review_items(queue,portfolio,set(),live=True)
        self.assertEqual([item['code'] for item in items if item['priority']<3],
                         ['stock_over_limit','industry_over_limit'])
        self.assertEqual([item['kind'] for item in items if item['priority']>=3],
                         ['research','constraint','constraint','watch','pending'])

    def test_tracked_plan_can_use_a_newer_analysis_as_its_evidence_baseline(self):
        old=dict(kind='plan',id='p',key='SZ|stock|000001',name='样例',direction='hold',thesis='原判断',
                 at='2026-11-03',facts=dict(financial=dict(period='2026-06-30',values={'归母净利润':'1000'})))
        recent={**old,'kind':'analysis','id':'a','direction':'swing','at':'2026-11-04',
                'facts':dict(financial=dict(period='2026-09-30',values={'归母净利润':'800'}))}
        track=dict(id='t',origin=old,closed=False,revision=0,reviews=[],review_on='2026-11-06',
                   trigger='财报披露',next_step='核对利润')
        queue=review_queue([track],[recent,old],[],'2026-11-04')
        self.assertEqual(queue[0]['suggested_source']['id'],'a')
        self.assertFalse(queue[0]['changed']['direction_changed'])
        self.assertTrue(queue[0]['changed']['facts'])
        track['reviews']=[dict(source=recent)]
        self.assertEqual(review_queue([track],[recent,old],[],'2026-11-04'),[])

    def test_financial_updates_compare_the_same_reporting_period(self):
        asset=dict(market='SZ',kind='stock',code='000001')
        def facts(reports):
            return from_assets([{**asset,'research':{'financial_trends':dict(status='available',reports=reports)}}],
                               '2026-11-04')[key(asset)]
        old=facts([dict(report_date='2026-06-30',published_date='2026-08-01',values={'归母净利润元':'5000'})])
        current=dict(report_date='2026-09-30',published_date='2026-11-02',
                     values={'归母净利润元':'3000','经营现金流元':'50','营业收入元':'6000'})
        base=dict(report_date='2025-09-30',published_date='2025-11-02',
                  values={'归母净利润元':'2000','经营现金流元':'-25'})
        change=compare(old,facts([current,base]),'2026-11-01')[0]
        self.assertEqual((change['comparison'],change['before_date'],change['date']),
                         ('year_over_year','2025-09-30','2026-09-30'))
        self.assertEqual(change['values'],[
            dict(label='归母净利润（累计，元）',before='2000',after='3000',yoy_pct='50.00'),
            dict(label='经营现金流（累计，元）',before='-25',after='50'),
            dict(label='营业收入（累计，元）',after='6000')])
        for unusable in ({**base,'published_date':'2026-11-05'},{**base,'report_date':'2025-06-30'}):
            missing=compare(old,facts([current,unusable]),'2026-11-01')[0]
            self.assertIsNone(missing['before_date'])
            self.assertTrue(all('before' not in row and 'yoy_pct' not in row for row in missing['values']))
        revised={**current,'values':{'归母净利润元':'2800'}}
        correction=compare(facts([current]),facts([revised]),'2026-11-01')[0]
        self.assertEqual(correction['comparison'],'same_period_update')
        self.assertEqual(correction['values'],[dict(label='归母净利润（累计，元）',before='3000',after='2800')])
