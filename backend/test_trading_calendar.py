import asyncio,json,tempfile,unittest
from datetime import date,datetime,timezone
from unittest.mock import patch
import httpx
from app import create_app,recap_due
from trading_calendar import TradingCalendar,parse_schedule,TZ

class CalendarTests(unittest.TestCase):
    def setUp(self):self.calendar=TradingCalendar()
    def test_holidays_and_makeup_weekends(self):
        for day in ('2026-01-01','2026-02-23','2026-04-06','2026-05-05','2026-06-19','2026-09-25','2026-10-07','2026-02-14','2026-02-28','2026-10-10'):
            self.assertFalse(self.calendar.is_trading_day(date.fromisoformat(day)),day)
            self.assertFalse(recap_due(datetime.fromisoformat(day+'T16:00:00+08:00'),True))
        self.assertTrue(self.calendar.is_trading_day(date(2026,10,8)))
    def test_previous_and_lunch_and_timezone(self):
        self.assertEqual(self.calendar.previous(date(2026,10,8)),'2026-09-30')
        self.assertEqual(self.calendar.previous(date(2026,2,24)),'2026-02-13')
        self.assertFalse(self.calendar.market_open(datetime(2026,11,3,12,tzinfo=TZ)))
        self.assertFalse(self.calendar.market_open(datetime(2026,11,3,15,0,1,tzinfo=TZ)))
        self.assertTrue(self.calendar.market_open(datetime(2026,11,3,2,tzinfo=timezone.utc)))
    def test_unknown_year_fail_closed(self):
        now=datetime(2027,1,4,16,tzinfo=TZ)
        self.assertIsNone(self.calendar.is_trading_day(now.date()))
        self.assertFalse(recap_due(now,True));self.assertFalse(self.calendar.status(now)['known'])
        self.assertIsNone(self.calendar.previous(date(2026,1,1)))
    def test_parser_rejects_partial_and_invalid_schedule(self):
        with self.assertRaises(ValueError):parse_schedule('<strong>2027年休市安排</strong>')
        names=['元旦','春节','清明节','劳动节','端午节','中秋节','国庆节']
        ranges=[(1,1,3),(2,15,23),(4,4,6),(5,1,5),(6,19,21),(9,25,27),(10,1,7)]
        html='2026年休市安排'+''.join(f'<tr><td>{n}：</td><td>{m}月{s}日（星期一）至{m}月{e}日（星期三）休市，之后开市。</td></tr>' for n,(m,s,e) in zip(names,ranges))
        parsed=parse_schedule(html);self.assertEqual(parsed['holidays'],self.calendar.years[2026]['holidays'])
    def test_refresh_failure_keeps_verified_year(self):
        with patch('trading_calendar.httpx.get',side_effect=ValueError('offline')):self.calendar.refresh()
        self.assertTrue(self.calendar.is_trading_day(date(2026,11,3)))
        self.assertIsNotNone(self.calendar.error)

class CalendarIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_holiday_skips_both_automatic_jobs(self):
        with tempfile.TemporaryDirectory() as runtime:
            app=create_app(runtime)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://testserver') as client:
                await client.post('/api/recap-schedule',json={'enabled':True},headers={'X-Stock-Client':'local-ui'})
                with patch('app.shanghai_now',return_value=datetime(2026,10,1,16,tzinfo=TZ)),patch('trading_calendar.TradingCalendar.refresh'),patch('app.stock_quote') as quote:
                    for start in app.router.on_startup:await start()
                    try:
                        await asyncio.sleep(.05)
                        state=(await client.get('/api/recap-schedule')).json()
                        self.assertFalse(state['calendar']['trading_day']);self.assertIsNone(state['last_auto_run'])
                        self.assertFalse((await client.get('/api/alerts')).json()['status']['market_open'])
                        quote.assert_not_called()
                    finally:
                        for stop in app.router.on_shutdown:await stop()
