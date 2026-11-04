import unittest
from transactions import replay

class ReplayTests(unittest.TestCase):
    def test_average_and_diluted_are_distinct(self):
        o=dict(date='2020-01-01',positions=[],cash=None,cash_flow='0',cash_unconfirmed=True)
        buy=dict(date='2020-01-02',action='buy',market='SH',kind='stock',code='600036',quantity='100',amount='1000',fee='0')
        sell=dict(buy,date='2020-01-03',action='sell',quantity='50',amount='600')
        dividend=dict(buy,date='2020-01-04',action='dividend',quantity='0',amount='20')
        s=replay(o,[buy,sell,dividend]);r=s['positions'][0]
        self.assertEqual(r['unit_cost'],'10')
        self.assertEqual(r['total_cost'],'500')
        self.assertEqual(r['net_investment'],'380')
        self.assertEqual(r['diluted_unit_cost'],'7.6')
    def test_sources_do_not_change_math_and_unknown_cash(self):
        opening=dict(date='2020-01-01',positions=[],cash=None,cash_flow='0',cash_unconfirmed=True)
        buy=dict(date='2020-01-02',action='buy',market='SH',kind='stock',code='600036',quantity='100',amount='1000',fee='5')
        sell=dict(buy,date='2020-01-03',action='sell',quantity='40',amount='480')
        a=replay(opening,[dict(buy,source='legacy_import'),sell])
        b=replay(opening,[sell,dict(buy,source='manual')])
        self.assertEqual(a,b);self.assertIsNone(a['cash'])
        self.assertEqual(a['positions'][0]['quantity'],'60')
        self.assertEqual(a['positions'][0]['total_cost'],'603')
        self.assertEqual(a['realized_pnl'],'73')
    def test_dividend_tax_preserved(self):
        o=dict(date='2020-01-01',positions=[],cash=None,cash_flow='0',cash_unconfirmed=True)
        e=dict(date='2020-01-02',action='dividend_tax',market='SH',kind='stock',code='600036',quantity='0',amount='0',fee='3')
        s=replay(o,[e]);self.assertEqual(s['dividends'],'-3');self.assertEqual(s['cash_flow'],'-3')
