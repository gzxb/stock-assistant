import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from app import create_app, protect

class AppTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=Path(__file__).parent.parent)
        self.client=TestClient(create_app(self.temp.name))
        self.headers={'X-Stock-Client':'local-ui'}
        self.body={'date':'2026-10-30','cash':'10000.50','positions':[dict(market='SZ',kind='stock',code='000001',name='样例',quantity='100',unit_cost='10.20')]}
    def tearDown(self):
        self.client.close();self.temp.cleanup()
    def post(self,path,body): return self.client.post('/api/'+path,json=body,headers=self.headers)
    def test_preview_confirm_restart_and_replay(self):
        p=self.post('portfolio/preview',self.body).json()
        self.assertIsNone(self.client.get('/api/portfolio').json()['snapshot'])
        self.assertEqual(self.post('portfolio/confirm',{'token':p['token']}).status_code,200)
        self.assertEqual(self.post('portfolio/confirm',{'token':p['token']}).status_code,400)
        with TestClient(create_app(self.temp.name)) as second:
            self.assertEqual(second.get('/api/portfolio').json()['snapshot']['positions'][0]['code'],'000001')
    def test_negative_duplicate_nonfinite_rejected(self):
        for cash in ('-1','NaN','Infinity'):
            self.assertEqual(self.post('portfolio/preview',dict(self.body,cash=cash)).status_code,400)
        self.assertEqual(self.post('portfolio/preview',dict(self.body,positions=self.body['positions']*2)).status_code,400)
    def test_old_preview_invalid(self):
        a=self.post('portfolio/preview',self.body).json();b=self.post('portfolio/preview',self.body).json()
        self.post('portfolio/confirm',{'token':a['token']})
        self.assertEqual(self.post('portfolio/confirm',{'token':b['token']}).status_code,400)
    def test_origin_protection(self):
        self.assertEqual(self.client.post('/api/model',json={}).status_code,403)
        self.assertEqual(self.client.post('/api/model',json={},headers={**self.headers,'Origin':'https://evil.invalid'}).status_code,403)
    def test_price_fee_tax_settlement_and_saved_values(self):
        opening=self.post('portfolio/preview',self.body).json()
        self.post('portfolio/confirm',{'token':opening['token']})
        event=dict(date='2026-10-31',action='buy',market='SZ',kind='stock',code='000001',quantity='100',amount_mode='price',price='10.12345',fee='5',tax='1')
        r=self.post('transactions/preview',event)
        self.assertEqual(r.status_code,200,r.text)
        p=r.json();self.assertEqual(p['settlement']['amount'],'1012.35')
        self.assertEqual(p['settlement']['net'],'1018.35')
        self.assertIsNone(p['after']['cash'])
        self.post('transactions/confirm',{'token':p['token']})
        self.assertEqual(self.client.get('/api/transactions').json()[0]['tax'],'1')
    def test_manual_trades_need_no_broker_id_and_allow_identical_entries(self):
        opening=self.post('portfolio/preview',self.body).json()
        self.post('portfolio/confirm',{'token':opening['token']})
        event=dict(date='2026-10-31',action='buy',market='SZ',kind='stock',code='000001',amount='10',quantity='1',fee='0')
        for _ in range(2):
            response=self.post('transactions/preview',event)
            self.assertEqual(response.status_code,200,response.text)
            token=response.json()['token']
            self.assertEqual(self.post('transactions/confirm',{'token':token}).status_code,200)
            self.assertEqual(self.post('transactions/confirm',{'token':token}).status_code,400)
        rows=self.client.get('/api/transactions').json()
        self.assertEqual(len(rows),2)
        self.assertNotEqual(rows[0]['record_id'],rows[1]['record_id'])
        self.assertNotIn('id',rows[0])
        self.assertEqual(self.client.get('/api/portfolio').json()['snapshot']['positions'][0]['quantity'],'102')
    def test_legacy_broker_reference_not_stored(self):
        import sqlite3,json
        opening=self.post('portfolio/preview',self.body).json()
        self.post('portfolio/confirm',{'token':opening['token']})
        event=dict(id='broker-reference',date='2026-10-31',action='buy',market='SZ',kind='stock',code='000001',amount='10',quantity='1',fee='0')
        preview=self.post('transactions/preview',event).json()
        self.post('transactions/confirm',{'token':preview['token']})
        with sqlite3.connect(Path(self.temp.name)/'app.db') as c:
            self.assertNotIn('id',json.loads(c.execute('SELECT body FROM transactions').fetchone()[0]))
    def test_secret_roundtrip_and_not_returned(self):
        secret='test-only-not-a-real-secret'
        self.assertEqual(protect(protect(secret),True),secret)
        r=self.post('model',dict(base_url='https://example.invalid/v1',model='test',api_key=secret))
        self.assertEqual(r.status_code,200);self.assertNotIn(secret,r.text)
        self.assertNotIn(secret,self.client.get('/api/model').text)
        self.assertNotIn(secret.encode(),(Path(self.temp.name)/'app.db').read_bytes())
        r=self.post('model',dict(base_url='https://other.invalid/v1',model='test',api_key=''))
        self.assertFalse(r.json()['has_key'])
    def test_estimate_is_independent_and_persistent(self):
        estimate=self.post('funds-estimate',{'amount':'1'}).json()
        self.assertIn('+08:00',estimate['updated_at'])
        opening=self.post('portfolio/preview',dict(self.body,cash='0')).json()
        self.post('portfolio/confirm',{'token':opening['token']})
        event=dict(date='2026-10-31',action='buy',market='SZ',kind='stock',code='000001',amount='10000',quantity='1000',fee='5')
        preview=self.post('transactions/preview',event)
        self.assertEqual(preview.status_code,200,preview.text)
        self.post('transactions/confirm',{'token':preview.json()['token']})
        self.assertEqual(self.client.get('/api/funds-estimate').json(),estimate)
        with TestClient(create_app(self.temp.name)) as client:
            self.assertEqual(client.get('/api/funds-estimate').json(),estimate)
        for bad in ('-1','NaN','Infinity',''):
            self.assertEqual(self.post('funds-estimate',{'amount':bad}).status_code,400)
    def test_fund_positions_are_independent_and_lookup_saved_name(self):
        from unittest.mock import patch
        import httpx
        opening=self.post('portfolio/preview',self.body).json()
        self.post('portfolio/confirm',{'token':opening['token']})
        stock_before=self.client.get('/api/portfolio').json()
        fund=dict(code='000001',name='测试基金',category='equity',units='12.3456',total_cost='100.50',current_value='110')
        saved=self.post('fund-positions',{'positions':[fund]})
        self.assertEqual(saved.status_code,200,saved.text)
        expected={key:value for key,value in fund.items() if key!='current_value'}
        self.assertEqual(saved.json(),[expected])
        with patch('app.httpx.get',side_effect=httpx.ConnectError('offline')):
            self.assertEqual(self.client.get('/api/funds/name?code=000001').json(),
                             {'name':'测试基金','source':'local','unit_nav':None,'nav_date':None})
        self.assertEqual(self.client.get('/api/fund-positions').json(),[expected])
        self.assertEqual(self.client.get('/api/portfolio').json(),stock_before)
        self.assertEqual(self.post('fund-positions',{'positions':[fund,fund]}).status_code,400)
        self.assertEqual(self.post('fund-positions',{'positions':[dict(fund,units='0')]}).status_code,400)
        import sqlite3,json
        with sqlite3.connect(Path(self.temp.name)/'app.db') as c:
            persisted=json.loads(c.execute('SELECT body FROM fund_positions WHERE code=?',('000001',)).fetchone()[0])
        self.assertNotIn('current_value',persisted)

    def test_fund_lookup_returns_latest_nav_without_persisting_it(self):
        from unittest.mock import patch
        class Response:
            text='''fS_name = "测试基金"; Data_netWorthTrend = [{"x":1793491200000,"y":1.2345}];'''
            def raise_for_status(self): pass
        with patch('app.httpx.get',return_value=Response()):
            result=self.client.get('/api/funds/name?code=000002').json()
        self.assertEqual(result['name'],'测试基金')
        self.assertEqual(result['unit_nav'],'1.2345')
        self.assertEqual(result['nav_date'],'2026-11-01')
        self.assertEqual(self.client.get('/api/fund-positions').json(),[])
    def test_supplementary_tax_and_removed_cash_transfers(self):
        opening=self.post('portfolio/preview',self.body).json()
        self.post('portfolio/confirm',{'token':opening['token']})
        event=dict(date='2026-10-31',action='dividend_tax',market='SZ',kind='stock',code='000001',tax='8')
        r=self.post('transactions/preview',event)
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(r.json()['settlement']['direction'],'实际扣款')
        self.assertEqual(r.json()['settlement']['net'],'8')
        for action in ('deposit','withdraw'):
            self.assertEqual(self.post('transactions/preview',dict(event,action=action)).status_code,400)

class StrategyAllocationTests(unittest.TestCase):
    class Request:
        def __init__(self,body): self.body=body
        async def json(self): return self.body

    def setUp(self):
        import json,sqlite3
        self.temp=tempfile.TemporaryDirectory(dir=Path(__file__).parent.parent)
        self.app=create_app(self.temp.name)
        self.endpoints={(route.path,method):route.endpoint for route in self.app.routes
                         if route.path in ('/api/portfolio','/api/strategy-allocations','/api/fund-positions')
                         for method in route.methods}
        snapshot={'date':'2026-10-30','positions':[
            dict(market='SZ',kind='stock',code='000001',name='样例',quantity='100',unit_cost='10.20')
        ]}
        fund=dict(code='110022',name='测试基金',category='equity',units='12.5000',total_cost='100.50')
        with sqlite3.connect(Path(self.temp.name)/'app.db') as connection:
            connection.execute('INSERT INTO snapshots(body) VALUES (?)',(json.dumps(snapshot),))
            connection.execute('INSERT INTO fund_positions VALUES (?,?)',(fund['code'],json.dumps(fund)))

    def tearDown(self): self.temp.cleanup()

    def invoke(self,coroutine):
        try: coroutine.send(None)
        except StopIteration as completed: return completed.value
        self.fail('策略端点出现了需要外部事件循环的异步等待')

    def save(self,allocations):
        return self.invoke(self.endpoints[('/api/strategy-allocations','POST')](self.Request({'allocations':allocations})))

    def test_stock_and_fund_allocations_preserve_ledger(self):
        assets=self.endpoints[('/api/strategy-allocations','GET')]()
        stock=next(item for item in assets if item['kind']=='stock')
        fund=next(item for item in assets if item['kind']=='fund')
        saved=self.save([
            dict(market=stock['market'],kind=stock['kind'],code=stock['code'],strategies=[
                {'strategy':'long_term','quantity':'40'},{'strategy':'swing','quantity':'20'}]),
            dict(market=fund['market'],kind=fund['kind'],code=fund['code'],strategies=[
                {'strategy':'long_term','quantity':'5.25'}])
        ])
        by_code={item['code']:item for item in saved}
        self.assertEqual(by_code['000001']['assigned_quantity'],'60')
        self.assertEqual(by_code['000001']['unassigned_quantity'],'40')
        self.assertEqual(by_code['110022']['unassigned_quantity'],'7.2500')
        self.assertEqual(self.endpoints[('/api/portfolio','GET')]()['snapshot']['positions'][0]['quantity'],'100')

    def test_invalid_duplicate_and_stale_allocations_are_rejected(self):
        all_assets=self.endpoints[('/api/strategy-allocations','GET')]()
        asset=all_assets[0]
        base=dict(market=asset['market'],kind=asset['kind'],code=asset['code'])
        invalid=[
            [dict(strategy='long_term',quantity='100.01')],
            [dict(strategy='long_term',quantity='-1')],
            [dict(strategy='long_term',quantity='NaN')],
            [dict(strategy='other',quantity='1')],
            [dict(strategy='long_term',quantity='1'),dict(strategy='long_term',quantity='2')],
            [None],
        ]
        for strategies in invalid:
            with self.subTest(strategies=strategies),self.assertRaises(ValueError):
                self.save([dict(base,strategies=strategies)])
        with self.assertRaises(ValueError): self.save([None])
        with self.assertRaises(ValueError): self.save([dict(base,strategies=[]),dict(base,strategies=[])])
        with self.assertRaises(ValueError): self.save([dict(base,code='999999',strategies=[])])
        empty=[dict(market=item['market'],kind=item['kind'],code=item['code'],strategies=[])
               for item in all_assets]
        self.assertEqual(next(item for item in self.save(empty) if item['code']==asset['code'])['assigned_quantity'],'0')


if __name__=='__main__': unittest.main()
