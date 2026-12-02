import copy
import json
import unittest
from decimal import Decimal
from investment import DEFAULTS, key, rules, legal_quantity, parse_proposals, preferences, size_plan
from screening import filter_universe, verify_candidate


def asset(code='000001', quantity='0', value='0', **kwargs):
    return dict(market='SZ',kind='stock',code=code,name='测试股份',quantity=quantity,market_value=value,
        price='10',quote_usable=True,off_hours=False,sellable=quantity,**kwargs)


def proposal(a, action='buy', lo='20', hi='30'):
    return dict(key=key(a),action=action,priority=1,target_min=lo,target_max=hi,price_min='10',price_max='10',
        reason='测试证据',risks=[],invalidations=['证据发生变化'],evidence_ids=[key(a)+':financial_trends'])


class InvestmentTests(unittest.TestCase):
    def settings(self,**kwargs):
        return preferences({**copy.deepcopy(DEFAULTS), 'confirmed':True,'stock_limit':'100','single_limit':'100',
            'commission_rate':'0','transfer_rate':'0','stamp_rate':'0','commission_min':'5','fees_confirmed':True,**kwargs})
    def test_fee_boundary_keeps_reserve(self):
        a=asset();p=proposal(a,lo='80',hi='100');s=self.settings(cash_reserve='2000')
        r=size_plan([a],[p],s,'10000')
        self.assertEqual(r['items'][0]['quantity'],'700')
        self.assertEqual(r['buy_spend'],'7005.00')
        self.assertEqual(r['remaining_cash'],'2995.00')
    def test_batches_charge_minimum_per_order(self):
        a=asset();p=proposal(a,lo='80',hi='100')
        r=size_plan([a],[p],self.settings(cash_reserve='2000'),'10000',batches=2)
        row=r['items'][0]
        self.assertEqual(row['quantity'],'700');self.assertEqual(row['fees']['total'],'10.00')
        self.assertEqual([b['quantity'] for b in row['batches']],['300','400'])
        with self.assertRaises(ValueError):size_plan([a],[p],self.settings(),'10000',batches=0)
    def test_two_buys_share_one_budget(self):
        a,b=asset(),asset('000002');r=size_plan([a,b],[proposal(a,lo='50',hi='60'),proposal(b,lo='50',hi='60')],self.settings(),'10000')
        self.assertLessEqual(Decimal(r['buy_spend']),Decimal('10000'))
        self.assertEqual(r['items'][0]['quantity'],'500')
        self.assertEqual(r['items'][1]['quantity'],'400')
    def test_later_fees_cannot_breach_earlier_weight(self):
        a,b=asset(),asset('000002')
        for x in (a,b):x['price']='0.01'
        ps=[proposal(a,lo='20',hi='20'),proposal(b,lo='20',hi='20')]
        for p in ps:p.update(price_min='0.01',price_max='0.01')
        result=size_plan([a,b],ps,self.settings(single_limit='20'),'100')
        total=Decimal('100')-Decimal(result['fees'])
        for item in result['items']:
            self.assertLessEqual(Decimal(item['quantity'])*Decimal('.01'),total*Decimal('.2'))
    def test_market_value_and_budget_price_are_distinct(self):
        a=asset();p=proposal(a,lo='20',hi='30');p['price_max']='11'
        result=size_plan([a],[p],self.settings(),'10000')
        item=result['items'][0]
        self.assertEqual(item['quantity'],'200')
        final_total=Decimal('10000')-Decimal(result['buy_spend'])+Decimal(item['quantity'])*10
        self.assertEqual(item['after_weight'],format((Decimal(item['quantity'])*10/final_total*100).quantize(Decimal('.01')),'f'))
    def test_unfilled_sell_not_used_for_buys(self):
        a,b=asset(quantity='1000',value='10000'),asset('000002')
        r=size_plan([a,b],[proposal(a,'exit','0','0'),proposal(b,lo='50',hi='60')],self.settings(),'0')
        self.assertEqual(r['conditional_sell_proceeds'],'9995.00')
        self.assertEqual(r['buy_spend'],'0.00')
    def test_t_plus_one_sellable(self):
        a=asset(quantity='500',value='5000');a['sellable']='100'
        r=size_plan([a],[proposal(a,'exit','0','0')],self.settings(),'0')
        self.assertEqual(r['items'][0]['quantity'],'100')
    def test_unknown_sellable_blocks(self):
        a=asset(quantity='500',value='5000');a['sellable']=None
        self.assertIn('可卖',size_plan([a],[proposal(a,'exit','0','0')],self.settings(),'0')['items'][0]['note'])
    def test_missing_one_valuation_blocks_full_portfolio(self):
        a,b=asset(),asset('000002');b['market_value']=None
        r=size_plan([a,b],[proposal(a)],self.settings(),'10000')
        self.assertFalse(r['complete_valuation']);self.assertEqual(r['items'][0]['quantity'],'0')
    def test_partial_reduction_of_overweight_is_allowed(self):
        a=asset(quantity='1000',value='10000');a['sellable']='100'
        r=size_plan([a],[proposal(a,'reduce','0','20')],self.settings(single_limit='20'),'0')
        self.assertEqual(r['items'][0]['quantity'],'100')
    def test_special_board_and_odd_lot(self):
        a=asset();a.update(market='SH',code='688001');r=rules(a)
        self.assertEqual(legal_quantity(201,r),201)
        self.assertEqual(legal_quantity(199,r),0)
        self.assertEqual(legal_quantity(75,r,True,Decimal(75)),75)
        self.assertIsNone(rules(dict(market='SH',kind='etf',code='510300')))
    def test_unconfirmed_board_and_bad_tick(self):
        a=asset();a['code']='300001'
        self.assertEqual(size_plan([a],[proposal(a)],self.settings(),'10000')['items'][0]['status'],'blocked')
        a=asset();p=proposal(a);p['price_min']='9.999'
        self.assertIn('报价单位',size_plan([a],[p],self.settings(),'10000')['items'][0]['note'])
    def test_cost_does_not_size_position(self):
        a=asset();p=proposal(a);base=size_plan([a],[p],self.settings(),'10000')
        a['diluted_cost']='-999';self.assertEqual(base,size_plan([a],[p],self.settings(),'10000'))
    def test_selection_does_not_expand_other_buys(self):
        a,b=asset(),asset('000002');ps=[proposal(a,'buy','50','60'),proposal(b,'buy','50','60')];s=self.settings()
        base=size_plan([a,b],ps,s,'10000');caps={r['key']:r['quantity'] for r in base['items']}
        chosen=size_plan([a,b],ps,s,'10000',[key(b)],caps)
        self.assertEqual(chosen['items'][1]['quantity'],base['items'][1]['quantity'])
    def test_bad_model_output_rejected(self):
        a=asset();p=proposal(a);ids={key(a):set(p['evidence_ids'])}
        self.assertEqual(len(parse_proposals(json.dumps(dict(summary='摘要',suggestions=[p])),[a],ids)['suggestions']),1)
        for field,value in [('target_min','NaN'),('key','SZ|stock|999999'),('price_max','Infinity'),('evidence_ids',['made-up'])]:
            q=dict(p);q[field]=value
            with self.assertRaises(ValueError):parse_proposals(json.dumps(dict(summary='摘要',suggestions=[q])),[a],ids)
        p['evidence_ids']=[key(a)+':quote']
        with self.assertRaises(ValueError):
            parse_proposals(json.dumps(dict(summary='摘要',suggestions=[p])),[a],{key(a):set(p['evidence_ids'])})
    def test_duplicate_and_exit_not_zero_rejected(self):
        a=asset();p=proposal(a);ids={key(a):set(p['evidence_ids'])}
        with self.assertRaises(ValueError):parse_proposals(json.dumps(dict(summary='摘要',suggestions=[p,p])),[a],ids)
        p['action']='exit'
        with self.assertRaises(ValueError):parse_proposals(json.dumps(dict(summary='摘要',suggestions=[p])),[a],ids)
    def test_deterministic_order_and_nonfinite_settings(self):
        a,b=asset(),asset('000002');ps=[proposal(a),proposal(b)];s=self.settings()
        self.assertEqual(size_plan([a,b],ps,s,'10000'),size_plan([a,b],list(reversed(ps)),s,'10000'))
        with self.assertRaises(ValueError):self.settings(single_limit='NaN')
    def test_screening_dates_missing_and_risk(self):
        from datetime import datetime
        from research import TZ
        raw=dict(f12='000001',f13=0,f14='测试',f2=10,f6=50000000,f9=10,f23=1,f26=20000101,f100='测试行业',f124=int(datetime(2026,11,4,15,1,tzinfo=TZ).timestamp()))
        result=filter_universe(dict(rows=[raw],count=1,retrieved_at='now'),self.settings(),set(),'2026-11-04')
        self.assertEqual(result['passed_initial'],1)
        for field,value in [('f14','*ST测试'),('f9','-'),('f124',0)]:
            item={**raw,field:value};r=filter_universe(dict(rows=[item],count=1,retrieved_at='now'),self.settings(),set(),'2026-11-04')
            self.assertEqual(r['passed_initial'],0)
        c=result['shortlist'][0]
        verified=verify_candidate(c,dict(status='available',reports=[dict(report_date='2026-09-30',published_date='2026-11-05',values={'加权ROE百分比':'15','归母净利润元':'1000'})]),{})
        self.assertFalse(verified['screen_eligible'])
        verified=verify_candidate(c,dict(status='available',reports=[dict(report_date='2026-09-30',published_date='2026-10-30',values={'加权ROE百分比':'15','归母净利润元':'1000'})]),{})
        self.assertTrue(verified['screen_eligible'])
        self.assertEqual(verified['financial_report_date'],'2026-09-30')


if __name__=='__main__':unittest.main()
