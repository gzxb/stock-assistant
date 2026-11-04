import asyncio,tempfile,sqlite3,unittest
from contextlib import closing
from datetime import datetime
from unittest.mock import patch
import httpx
from app import create_app
from research import TZ
class RecapDedupTests(unittest.IsolatedAsyncioTestCase):
 async def test_manual_active_or_completed_blocks_auto(self):
  for status in ('queued','collecting','analyzing','completed'):
   with tempfile.TemporaryDirectory() as tmp:
    app=create_app(tmp)
    with closing(sqlite3.connect(tmp+'/app.db')) as c:
     with c:
      c.execute("INSERT INTO settings VALUES ('recap_schedule','{\"enabled\":true}')")
      c.execute("INSERT INTO analyses(id,status,scope,purpose,requested_at,model,base_url) VALUES (?,?,?,?,?,?,?)",('manual',status,'portfolio','recap','2026-11-04T15:10:00+08:00','mock','local'))
    start=next(f for f in app.router.on_startup if f.__name__=='start_recap_monitor')
    stop=next(f for f in app.router.on_shutdown if f.__name__=='stop_recap_monitor')
    with patch('app.shanghai_now',return_value=datetime(2026,11,4,16,tzinfo=TZ)):
     await start()
     try:
      await asyncio.sleep(.06)
      with closing(sqlite3.connect(tmp+'/app.db')) as c:
       self.assertEqual(c.execute('SELECT count(*) FROM analyses').fetchone()[0],1)
       self.assertEqual(c.execute('SELECT count(*) FROM recap_runs').fetchone()[0],0)
     finally:await stop()
 async def test_repeated_manual_returns_existing_task(self):
  with tempfile.TemporaryDirectory() as tmp:
   app=create_app(tmp)
   async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://testserver') as client:
    h={'X-Stock-Client':'local-ui'}
    await client.post('/api/model',json={'base_url':'https://example.invalid/v1','model':'mock'},headers=h)
    p=(await client.post('/api/portfolio/preview',json={'date':'2026-11-04','cash':'0','positions':[{'market':'SZ','kind':'stock','code':'000001','name':'sample','quantity':'10','unit_cost':'10'}]},headers=h)).json()
    await client.post('/api/portfolio/confirm',json={'token':p['token']},headers=h)
    with closing(sqlite3.connect(tmp+'/app.db')) as c:
     with c:c.execute("INSERT INTO analyses(id,status,scope,purpose,requested_at,model,base_url) VALUES ('active','analyzing','portfolio','recap','2026-11-04T15:10:00+08:00','mock','local')")
    for _ in range(2):
     r=await client.post('/api/analysis',json={'scope':'portfolio','purpose':'recap'},headers=h)
     self.assertEqual(r.status_code,200);self.assertEqual(r.json()['id'],'active')
