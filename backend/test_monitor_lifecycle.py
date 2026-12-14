import asyncio
import tempfile
import unittest
from datetime import datetime,timedelta
from unittest.mock import patch
import httpx
from app import create_app
from research import TZ

class MonitorLifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_alert_rearm_stale_rejection_and_restart(self):
        with tempfile.TemporaryDirectory() as runtime:
            app=create_app(runtime)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://testserver') as client:
                headers={'X-Stock-Client':'local-ui'}
                p=(await client.post('/api/portfolio/preview',json=dict(date='2026-11-01',cash='0',positions=[dict(code='000001',market='SZ',kind='stock',name='样例',quantity='10',unit_cost='10')]),headers=headers)).json()
                await client.post('/api/portfolio/confirm',json={'token':p['token']},headers=headers)
                version=(await client.get('/api/alerts')).json()['rules_version']
                saved=await client.post('/api/alerts/rules',json={'expected_version':version,'rules':[dict(id='test',market='SZ',kind='stock',code='000001',direction='above',threshold='11',enabled=True)]},headers=headers)
                self.assertEqual(saved.status_code,200,saved.text)
            fixed=datetime(2026,11,3,13,30,tzinfo=TZ)
            for price,age,expected in [('12',0,1),('12',0,1),('10',0,1),('12',600,1),('12',0,2)]:
                app=create_app(runtime)
                with patch('trading_calendar.TradingCalendar.refresh'),patch('app.shanghai_now',return_value=fixed),patch('app.stock_quote',return_value={'price':price,'source_time':(fixed-timedelta(seconds=age)).isoformat()}):
                    for start in app.router.on_startup:await start()
                    try:
                        await asyncio.sleep(.15)
                        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://testserver') as client:
                            response=(await client.get('/api/alerts')).json()
                            self.assertEqual(len(response['events']),expected)
                    finally:
                        for stop in app.router.on_shutdown:await stop()

if __name__=='__main__':unittest.main()
