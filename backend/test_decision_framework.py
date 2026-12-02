import copy
import unittest
from decision_framework import build,review
from investment import DEFAULTS,key


def stock():
    return dict(market='SH',kind='stock',code='600001',name='测试股份',market_value='600',sellable='100',strategy_basis=dict(effective_strategy='swing'))


def fund(code='000001',name='测试基金'):
    return dict(market='OTC',kind='fund',code=code,name=name,market_value='100',strategy_basis=dict(effective_strategy='broad_market'))


def research(equity='90',bond='10',fee='0.40%',name='主动基金'):
    return dict(fund_allocation=dict(status='available',latest=dict(report_date='2026-09-30',stock_weight_pct=equity,bond_weight_pct=bond)),
        fund_profile=dict(status='available',fields={'基金全称':name,'管理费率':'0.80%（每年）','托管费率':'0.20%','销售服务费率':fee}),
        fund_performance=dict(status='available',end_date='2026-11-04',fields={'样本起点':'2025-01-01','样本终点':'2026-11-04','样本最大回撤（%）':-15}))


class FrameworkTests(unittest.TestCase):
    def build(self,assets,evidence,**kwargs):
        return build(assets,dict(assets=evidence),kwargs.get('cash','200'),kwargs.get('prefs',copy.deepcopy(DEFAULTS)),'2026-11-05T13:00:00+08:00')

    def test_exposure_uses_historical_weights_without_normalizing_leverage_or_linked(self):
        a,b=fund(),fund('000002','测试ETF联接C')
        data=self.build([stock(),a,b],[{**a,'research':research('20','110')},{**b,'research':research('2','0',name='ETF联接基金')}])
        self.assertEqual(data['portfolio']['direct_stock_pct'],'60.00')
        self.assertEqual(data['portfolio']['disclosed_equity_proxy_pct'],'62.00')
        self.assertEqual(data['portfolio']['disclosed_bond_proxy_pct'],'11.00')
        self.assertEqual(data['portfolio']['unpenetrated_fund_value'],'100.00')
        self.assertEqual(data['funds'][0]['bond_pct'],'110.00')
        self.assertIsNone(data['funds'][1]['equity_pct'])

    def test_unknown_prices_and_stale_or_future_allocation(self):
        a=fund();r=research();r['fund_allocation']['stale']=True
        data=self.build([{**a,'market_value':None}],[{**a,'research':r}])
        self.assertFalse(data['portfolio']['complete_valuation'])
        self.assertIsNone(data['portfolio']['disclosed_equity_proxy_pct'])
        self.assertIsNone(data['funds'][0]['equity_pct'])
        r['fund_allocation'].pop('stale');r['fund_allocation']['latest']['report_date']='2027-01-01'
        self.assertIsNone(self.build([a],[{**a,'research':r}])['funds'][0]['equity_pct'])

    def test_fees_require_all_components_and_do_not_rank_other_purposes(self):
        a,b=fund(),fund('000002');r=research();low=research('90','0','0.00%')
        frame=self.build([a,b],[{**a,'research':r},{**b,'research':low}])
        self.assertEqual(frame['funds'][0]['fee_total_pct'],'1.40')
        result=review(frame,dict(items=[dict(key=key(a),amount='500')]))
        self.assertEqual(len(result['notes']),1)
        self.assertEqual(result['allocation_review']['known_equity_increment'],'450.00')
        frame['funds'][1]['purpose']='defensive'
        self.assertEqual(review(frame,dict(items=[dict(key=key(a),amount='500')]))['notes'],[])
        r['fund_profile']['fields'].pop('托管费率')
        self.assertIsNone(self.build([a],[{**a,'research':r}])['funds'][0]['fee_total_pct'])

    def test_financial_sector_and_publication_date_not_future(self):
        a=stock();report=dict(report_date='2026-09-30',published_date='2026-10-30',values={'归母净利润元':'100','经营现金流元':'200','加权ROE百分比':'5'},same_period_comparison={})
        r=dict(financial_trends=dict(status='available',reports=[report,{**report,'published_date':'2026-11-06','values':{'加权ROE百分比':'99'}}]),
            valuation_history=dict(status='available',industry='证券Ⅱ',end_date='2026-11-04'))
        metrics=self.build([a],[{**a,'research':r}])['stocks'][0]['metrics']
        self.assertEqual(next(m['value'] for m in metrics if m['label']=='加权ROE百分比'),'5.00')
        self.assertFalse(any('经营现金流/' in m['label'] for m in metrics))
        r['valuation_history']['industry']='半导体'
        metrics=self.build([a],[{**a,'research':r}])['stocks'][0]['metrics']
        self.assertEqual(next(m['value'] for m in metrics if '经营现金流/' in m['label']),'2.00')
        report['values']['归母净利润元']='-1'
        self.assertFalse(any('经营现金流/' in m['label'] for m in self.build([a],[{**a,'research':r}])['stocks'][0]['metrics']))

    def test_relative_momentum_requires_matching_dates(self):
        a=stock();dates=[dict(date='2026-10-%02d'%i) for i in range(1,22)]
        history=dict(status='available',end_date='2026-10-21',bars=dates,return_pct={'20':'10'})
        sector={**history,'return_pct':{'20':'3'}}
        e={**a,'daily_history':history,'research':dict(industry_history=sector)}
        metrics=self.build([a],[e])['stocks'][0]['metrics']
        self.assertEqual(next(m['value'] for m in metrics if m['label']=='20日相对行业强弱'),'7.00')
        sector['bars']=dates[1:]
        self.assertFalse(any('相对行业' in m['label'] for m in self.build([a],[e])['stocks'][0]['metrics']))

    def test_zero_limit_and_unknown_increment(self):
        a=stock();f=fund(name='ETF联接')
        frame=self.build([a,f],[{**f,'research':research()}],prefs={**DEFAULTS,'single_limit':'0'})
        self.assertEqual(frame['stocks'][0]['excess_value'],'600.00')
        result=review(frame,dict(items=[dict(key=key(f),amount='500')]))
        self.assertEqual(result['allocation_review']['unknown_increment'],'500.00')
        self.assertEqual(result['allocation_review']['known_equity_increment'],'0.00')
