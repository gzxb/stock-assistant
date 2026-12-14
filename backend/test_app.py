import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from app import ClosingConnection, create_app, protect

class AppTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.client=TestClient(create_app(self.temp.name))
        self.headers={'X-Stock-Client':'local-ui'}
        self.body={'date':'2026-10-30','cash':'10000.50','positions':[dict(market='SZ',kind='stock',code='000001',name='样例',quantity='100',unit_cost='10.20')]}
    def tearDown(self):
        self.client.close();self.temp.cleanup()
    def post(self,path,body):
        from test_write_support import protect_body
        endpoint={'funds-estimate':'funds-estimate','alerts/rules':'alerts','holding-strategies':'holding-strategies'}.get(path)
        if endpoint:body=protect_body(path,body,self.client.get('/api/'+endpoint).json())
        return self.client.post('/api/'+path,json=body,headers=self.headers)
    def test_preview_confirm_restart_and_replay(self):
        p=self.post('portfolio/preview',self.body).json()
        self.assertIsNone(self.client.get('/api/portfolio').json()['snapshot'])
        self.assertEqual(self.post('portfolio/confirm',{'token':p['token']}).status_code,200)
        self.assertEqual(self.post('portfolio/confirm',{'token':p['token']}).status_code,400)
        with TestClient(create_app(self.temp.name)) as second:
            self.assertEqual(second.get('/api/portfolio').json()['snapshot']['positions'][0]['code'],'000001')
    def test_duplicate_positions_rejected(self):
        self.assertEqual(self.post('portfolio/preview',dict(self.body,positions=self.body['positions']*2)).status_code,400)
    def test_old_preview_invalid(self):
        a=self.post('portfolio/preview',self.body).json();b=self.post('portfolio/preview',self.body).json()
        self.post('portfolio/confirm',{'token':a['token']})
        self.assertEqual(self.post('portfolio/confirm',{'token':b['token']}).status_code,400)
    def test_retired_alert_can_be_disabled(self):
        import sqlite3
        with sqlite3.connect(Path(self.temp.name)/'app.db',factory=ClosingConnection) as c:
            c.execute('INSERT INTO alert_rules VALUES (?,?,?,?,?,?,?,?,?)',('retired','SZ','stock','000001','已清仓证券','above','11',1,0))
        current=self.client.get('/api/alerts').json()
        self.assertTrue(any(a['code']=='000001' for a in current['securities']))
        rule=current['rules'][0];rule['enabled']=False
        saved=self.post('alerts/rules',dict(rules=[rule]))
        self.assertEqual(saved.status_code,200,saved.text)
        self.assertFalse(saved.json()['rules'][0]['enabled'])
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
    def test_extra_transaction_fields_not_stored(self):
        import sqlite3,json
        opening=self.post('portfolio/preview',self.body).json()
        self.post('portfolio/confirm',{'token':opening['token']})
        event=dict(id='broker-reference',date='2026-10-31',action='buy',market='SZ',kind='stock',code='000001',amount='10',quantity='1',fee='0')
        preview=self.post('transactions/preview',event).json()
        self.post('transactions/confirm',{'token':preview['token']})
        with sqlite3.connect(Path(self.temp.name)/'app.db',factory=ClosingConnection) as c:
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
        current=self.client.get('/api/funds-estimate').json()
        self.assertEqual(current['amount'],estimate['amount'])
        self.assertEqual(current['updated_at'],estimate['updated_at'])
        self.assertFalse(current['confirmed'])
        self.assertEqual(current['confirmation_status'],'changed')
        with TestClient(create_app(self.temp.name)) as client:
            self.assertEqual(client.get('/api/funds-estimate').json(),current)
        for bad in ('-1','NaN','Infinity',''):
            self.assertEqual(self.post('funds-estimate',{'amount':bad}).status_code,400)
    def test_unconfirmed_cash_and_stale_form(self):
        import sqlite3,json
        absent=self.client.get('/api/funds-estimate').json()
        self.assertEqual(absent['confirmation_status'],'missing')
        with sqlite3.connect(Path(self.temp.name)/'app.db',factory=ClosingConnection) as c:
            c.execute("INSERT OR REPLACE INTO settings VALUES ('funds_estimate',?)",(json.dumps(dict(amount='50000',updated_at='2026-11-02T13:35:02+08:00',transaction_version=None)),))
        unconfirmed=self.client.get('/api/funds-estimate').json()
        self.assertEqual(unconfirmed['confirmation_status'],'unconfirmed')
        self.assertNotIn('交易记录已变化',unconfirmed['confirmation_note'])
        self.assertFalse(unconfirmed['confirmed'])
        stale=self.post('funds-estimate',dict(amount='50000',expected_transaction_version='stale'))
        self.assertEqual(stale.status_code,400)
        self.assertEqual(self.client.get('/api/funds-estimate').json(),unconfirmed)
        saved=self.post('funds-estimate',dict(amount=unconfirmed['amount'],expected_transaction_version=unconfirmed['current_transaction_version'])).json()
        self.assertTrue(saved['confirmed'])
        self.assertEqual(saved['amount'],'50000')
        self.assertEqual(saved,self.client.get('/api/funds-estimate').json())
        self.assertEqual(saved,self.client.get('/api/investment').json()['cash'])
        # Zero remains a valid explicit cash balance.
        zero=self.post('funds-estimate',dict(amount='0')).json()
        self.assertTrue(zero['confirmed'])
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
        with sqlite3.connect(Path(self.temp.name)/'app.db',factory=ClosingConnection) as c:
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

    def test_edit_single_fund_preserves_other_positions_and_checks_stale_edit(self):
        first=dict(code='000471',name='测试基金',category='equity',units='12.345678',total_cost='100.50')
        second=dict(code='004451',name='另一只基金',category='bond',units='200',total_cost='210')
        self.post('fund-positions',dict(positions=[first,second]))
        before=self.client.get('/api/portfolio').json()
        response=self.post('fund-positions/000471',dict(units='15.12345678',total_cost='123.4567',category='bond',expected_position=first))
        self.assertEqual(response.status_code,200,response.text)
        saved=response.json()
        self.assertEqual(saved,{**first,'units':'15.12345678','total_cost':'123.4567','category':'bond'})
        self.assertEqual(self.client.get('/api/fund-positions').json(),[saved,second])
        self.assertEqual(self.client.get('/api/portfolio').json(),before)
        stale=self.post('fund-positions/000471',dict(units='20',expected_position=first))
        self.assertEqual(stale.status_code,400);self.assertIn('其他页面更新',stale.json()['detail'])
        for invalid in ('0','-1','NaN'):
            self.assertEqual(self.post('fund-positions/000471',dict(units=invalid,expected_position=saved)).status_code,400)
        self.assertEqual(self.post('fund-positions/999999',dict(units='10',expected_position=first)).status_code,400)
        self.assertEqual(self.client.get('/api/fund-positions').json(),[saved,second])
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

if __name__=='__main__': unittest.main()
