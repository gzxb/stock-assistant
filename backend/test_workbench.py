import asyncio
import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from app import create_app,shanghai_now,ClosingConnection
from assessments import parse
from analysis_pipeline import analyze

def sample(strategy='swing'):
    return dict(strategy=strategy,adjustment='none',reason='样例趋势依据',support=['已知依据'],risks=['反向风险'],
        watch=['观察经营变化'],invalidations=['依据失效'],missing=[],report='模拟报告',
        price_alert=dict(direction='below',threshold='8.50',evidence='当前实际报价与用户观察价格'))

class WorkbenchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)/'app.db'
        self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(self.temp.name)),base_url='http://testserver')
        self.headers={'X-Stock-Client':'local-ui'}
        preview=await self.post('portfolio/preview',dict(date='2026-11-01',cash='0',positions=[dict(market='SZ',kind='stock',code='000001',name='样例',quantity='10',unit_cost='10')]))
        await self.post('portfolio/confirm',dict(token=preview['token']))
        self.asset=dict(market='SZ',kind='stock',code='000001',name='样例',quantity='10')
        self.body=dict(key='SZ|stock|000001',record_id='fixture')
        self.evidence=dict(captured_at=shanghai_now().isoformat(),assets=[self.asset],analysis_pipeline=dict(stages=[dict(id='security',status='completed',asset=self.asset,assessment=sample(),finished_at=shanghai_now().isoformat())]))
        with sqlite3.connect(self.path,factory=ClosingConnection) as c:
            c.execute('INSERT INTO analyses(id,status,scope,requested_at,model,base_url,input_json) VALUES (?,?,?,?,?,?,?)',
                ('fixture','completed','security',shanghai_now().isoformat(),'mock','https://example.invalid/v1',json.dumps(self.evidence)))
    async def asyncTearDown(self):await self.client.aclose();self.temp.cleanup()
    async def post(self,path,body):
        r=await self.client.post('/api/'+path,json=body,headers=self.headers);self.assertEqual(r.status_code,200,r.text);return r.json()
    async def test_adopt_watch_alert_no_account_mutation(self):
        before=(await self.client.get('/api/portfolio')).json()
        self.assertEqual(len((await self.client.get('/api/assessments')).json()),1)
        await self.post('assessments/adopt',self.body)
        self.assertEqual((await self.client.get('/api/holding-strategies')).json()[0]['strategy'],'swing')
        for _ in range(2):await self.post('assessments/watch',self.body);await self.post('assessments/alert',self.body)
        rows=(await self.client.get('/api/watch-items')).json();self.assertEqual(len(rows),2)
        await self.post('watch-items/update',dict(id=rows[0]['id'],done=True))
        self.assertEqual(len((await self.client.get('/api/alerts')).json()['rules']),1)
        self.assertEqual(before,(await self.client.get('/api/portfolio')).json())
    async def test_changed_holdings_and_invalid_adoption_rejected(self):
        with sqlite3.connect(self.path,factory=ClosingConnection) as c:
            self.evidence['analysis_pipeline']['stages'][0]['asset']['quantity']='11'
            c.execute('UPDATE analyses SET input_json=?',(json.dumps(self.evidence),))
        r=await self.client.post('/api/assessments/adopt',json=self.body,headers=self.headers)
        self.assertEqual(r.status_code,400)
        bad=sample('pending')
        with self.assertRaises(ValueError):parse(json.dumps(bad),self.asset)
        bad=sample('defensive')
        with self.assertRaises(ValueError):parse(json.dumps(bad),self.asset)
    async def test_profiles_never_expose_keys_and_switch_explicitly(self):
        await self.post('model',dict(base_url='https://example.invalid/v1',model='first'))
        first=(await self.post('model-profiles/save',dict(label='一')))[0]
        self.assertNotIn('secret',first)
        await self.post('model',dict(base_url='https://example.invalid/v1',model='second'))
        await self.post('model-profiles/activate',dict(id=first['id']))
        self.assertEqual((await self.client.get('/api/model')).json()['model'],'first')
        await self.post('model-profiles/delete',dict(id=first['id']))
        self.assertEqual((await self.client.get('/api/model')).json()['model'],'first')
    async def test_desktop_heartbeat(self):
        self.assertFalse((await self.client.get('/api/desktop/status')).json()['connected'])
        await self.post('desktop/heartbeat',{})
        self.assertTrue((await self.client.get('/api/desktop/status')).json()['connected'])
    async def test_desktop_notifications_persist_and_validate(self):
        self.assertTrue((await self.client.get('/api/desktop/status')).json()['notifications_enabled'])
        await self.post('desktop/notifications',dict(enabled=False))
        other=httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(self.temp.name)),base_url='http://testserver')
        async with other:
            self.assertFalse((await other.get('/api/desktop/status')).json()['notifications_enabled'])
        bad=await self.client.post('/api/desktop/notifications',json=dict(enabled='false'),headers=self.headers)
        self.assertEqual(bad.status_code,400)
        self.assertFalse((await self.client.get('/api/desktop/status')).json()['notifications_enabled'])
        await self.post('desktop/notifications',dict(enabled=True))
        self.assertTrue((await self.client.get('/api/desktop/status')).json()['notifications_enabled'])
    async def test_backup_restore_preserves_workbench(self):
        await self.post('assessments/watch',self.body)
        backup=await self.client.get('/api/backup');self.assertEqual(backup.status_code,200)
        before=(await self.client.get('/api/watch-items')).json()
        await self.post('watch-items/update',dict(id=before[0]['id'],done=True))
        r=await self.client.post('/api/backup/restore',content=backup.content,headers={**self.headers,'Content-Type':'application/octet-stream'})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual((await self.client.get('/api/watch-items')).json(),before)
        self.assertTrue(list((Path(self.temp.name)/'backups').glob('*.db')))

class ReuseTests(unittest.IsolatedAsyncioTestCase):
    async def test_frozen_retry_and_material_change(self):
        assets=[dict(market='SZ',kind='stock',code=str(i),name=str(i),quantity='10',price='10',research={}) for i in range(2)]
        evidence=dict(captured_at='2026-11-03',assets=assets,market_context={});calls=[]
        async def request(config,messages):
            payload=json.loads(messages[1]['content'].split('\n\n',1)[1]);calls.append(payload)
            return (json.dumps(sample()) if len(payload.get('assets',[]))==1 else '摘要'),'mock'
        await analyze(evidence,{},'','',request,lambda e:None)
        cached=copy.deepcopy(evidence['analysis_pipeline']['stages']);calls.clear()
        await analyze(evidence,{},'','',request,lambda e:None,cached)
        self.assertEqual(len(calls),1)
        self.assertEqual(sum(s.get('reused',False) for s in evidence['analysis_pipeline']['stages']),3)
        calls.clear();evidence['assets'][0]['price']='11'
        await analyze(evidence,{},'','',request,lambda e:None,cached)
        self.assertEqual(len(calls),2)

if __name__=='__main__':unittest.main()
