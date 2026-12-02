import unittest
from decimal import Decimal
from app import normalize
from transactions import apply_transaction

class TransactionTests(unittest.TestCase):
    def test_separate_sell_tax_and_dividend_tax(self):
        s=normalize(dict(date='2026-10-27',cash='10000',positions=[]))
        e=dict(date='2026-10-28',action='buy',market='SH',kind='stock',code='600036',quantity='100',amount='1000',fee='5',tax='1')
        s=apply_transaction(s,e)
        self.assertIsNone(s['cash']);self.assertEqual(s['cash_flow'],'-1006')
        e.update(date='2026-10-29',action='sell',quantity='40',amount='480',fee='5',tax='2')
        s=apply_transaction(s,e)
        self.assertEqual(s['cash_flow'],'-533')
        self.assertEqual(Decimal(s['realized_pnl']),Decimal('70.6'))
        e.update(action='dividend',quantity='0',amount='10',fee='0',tax='2')
        s=apply_transaction(s,e)
        self.assertEqual(s['cash_flow'],'-525');self.assertEqual(s['dividends'],'8')
        e['tax']='11'
        with self.assertRaises(ValueError):apply_transaction(s,e)
    def test_total_cost_and_sell(self):
        s=normalize(dict(date='2026-10-28',cash='10000',positions=[dict(market='SH',kind='stock',code='600036',quantity='3',cost_mode='total',total_cost='10')]))
        self.assertEqual(s['positions'][0]['total_cost'],'10')
        e=dict(id='1',date='2026-10-29',action='sell',market='SH',kind='stock',code='600036',quantity='1',amount='5',fee='0')
        s=apply_transaction(s,e)
        self.assertEqual(s['cash_flow'],'5')
        self.assertEqual(Decimal(s['positions'][0]['total_cost'])+Decimal(s['realized_pnl']),Decimal('8.333333333333333333333333334'))
        e.update(date='2026-10-30',quantity='2',amount='10');s=apply_transaction(s,e)
        self.assertEqual(s['positions'],[]);self.assertEqual(Decimal(s['realized_pnl']),Decimal(5))
    def test_buy_fee_sell_dividend(self):
        s=normalize(dict(date='2026-10-27',cash='10000',positions=[]))
        e=dict(date='2026-10-28',action='buy',market='SH',kind='stock',code='600036',quantity='100',amount='1000',fee='5')
        s=apply_transaction(s,e)
        e.update(date='2026-10-29',action='sell',quantity='40',amount='480');s=apply_transaction(s,e)
        self.assertEqual(Decimal(s['realized_pnl']),Decimal(73));self.assertEqual(Decimal(s['positions'][0]['total_cost']),Decimal(603))
        e.update(action='dividend',quantity='0',amount='10',fee='0');s=apply_transaction(s,e)
        self.assertEqual(Decimal(s['cash_flow']),Decimal(-520));self.assertEqual(s['dividends'],'10')
    def test_snapshot_boundary_and_independent_cash(self):
        s=normalize(dict(date='2026-10-28',cash='0',positions=[]))
        e=dict(date='2026-10-28',action='buy',market='SZ',kind='stock',code='000001',amount='100',quantity='10',fee='0')
        with self.assertRaises(ValueError):apply_transaction(s,e)
        e.update(date='2026-10-29')
        after=apply_transaction(s,e)
        self.assertIsNone(after['cash']);self.assertEqual(after['cash_flow'],'-100')
        for action in ('deposit','withdraw','rights'):
            with self.assertRaisesRegex(ValueError,'交易类型无效'):
                apply_transaction(s,dict(e,action=action))
