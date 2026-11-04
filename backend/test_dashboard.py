import unittest
from decimal import Decimal
from dashboard import daily_pnl
from dashboard import quote_period
from trading_calendar import TradingCalendar,TZ
from datetime import datetime
class DashboardTests(unittest.TestCase):
 def test_refresh_periods(self):
  cal=TradingCalendar()
  def period(h,m,s=0,kind='stock'):return quote_period(datetime(2026,11,4,h,m,s,tzinfo=TZ),kind,cal)
  self.assertEqual(period(10,0,1),period(10,0,20))
  self.assertNotEqual(period(10,0,1),period(10,0,31))
  self.assertEqual(period(12,0),period(12,50))
  self.assertNotEqual(period(12,50),period(13,0))
  self.assertEqual(period(15,5),period(22,0))
  self.assertNotEqual(period(15,4),period(15,5))
  self.assertNotEqual(period(19,0,kind='fund'),period(19,30,kind='fund'))
 def test_hold(self):self.assertEqual(daily_pnl('100','12','10',[]),Decimal('200'))
 def test_buy_and_sell(self):
  trades=[dict(action='buy',quantity='50',amount='550',fee='2'),dict(action='sell',quantity='20',amount='240',fee='1',tax='1')]
  self.assertEqual(daily_pnl('130','12','10',trades),Decimal('246'))
 def test_sold_out(self):self.assertEqual(daily_pnl('0','12','10',[dict(action='sell',quantity='100',amount='1200',fee='5')]),Decimal('195'))
 def test_dividend_and_tax(self):self.assertEqual(daily_pnl('100','9','10',[dict(action='dividend',amount='100',tax='10')]),Decimal('-10'))
 def test_new_buy_not_cash_gain(self):self.assertEqual(daily_pnl('100','10','9',[dict(action='buy',quantity='100',amount='1000',fee='5')]),Decimal('-5'))
