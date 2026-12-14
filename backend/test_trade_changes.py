import sqlite3
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from fastapi.testclient import TestClient
from app import ClosingConnection, create_app


class TradeChangeTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.client=TestClient(create_app(self.temp.name))
        self.opening=dict(date='2026-10-01',cash='0',positions=[])
        p=self.post('portfolio/preview',self.opening).json()
        self.confirm('portfolio',p)

    def tearDown(self):
        self.client.close()
        self.temp.cleanup()

    def post(self,path,body):
        return self.client.post('/api/'+path,json=body,headers={'X-Stock-Client':'local-ui'})

    def confirm(self,path,preview):
        r=self.post(path+'/confirm',dict(token=preview['token']))
        self.assertEqual(r.status_code,200,r.text)
        return r.json()

    def event(self,**kwargs):
        return dict(dict(date='2026-10-02',action='buy',market='SH',kind='stock',code='600036',name='样例',quantity='100',amount='1000',fee='0',tax='0'),**kwargs)

    def add(self,**kwargs):
        p=self.post('transactions/preview',self.event(**kwargs))
        self.assertEqual(p.status_code,200,p.text)
        return self.confirm('transactions',p.json())['record']

    def snapshot(self):
        return self.client.get('/api/portfolio').json()['snapshot']

    def test_update_preserves_order_replays_cost_and_delete_replays_dividend(self):
        buy=self.add()
        self.add(action='sell',quantity='50',amount='600')
        dividend=self.add(date='2026-10-03',action='dividend',quantity='0',amount='20')
        before=self.snapshot()
        p=self.post('transactions/preview',dict(self.event(amount='1200'),edit_record_id=buy['record_id'])).json()
        self.assertEqual(self.snapshot(),before)
        self.assertEqual(Decimal(p['after']['positions'][0]['diluted_unit_cost']),Decimal('11.6'))
        result=self.confirm('transactions',p)
        self.assertEqual(result['record']['record_id'],buy['record_id'])
        self.assertEqual(len(self.client.get('/api/transactions').json()),3)
        self.assertEqual(Decimal(self.snapshot()['positions'][0]['unit_cost']),Decimal('12'))
        p=self.post('transactions/delete-preview',dict(record_id=dividend['record_id'])).json()
        self.assertEqual(self.snapshot()['dividends'],'20')
        self.confirm('transactions',p)
        self.assertEqual(Decimal(self.snapshot()['positions'][0]['diluted_unit_cost']),Decimal('12'))
        with TestClient(create_app(self.temp.name)) as restarted:
            self.assertEqual(restarted.get('/api/portfolio').json()['snapshot'],self.snapshot())
        with sqlite3.connect(Path(self.temp.name)/'app.db',factory=ClosingConnection) as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM transaction_changes').fetchone()[0],2)

    def test_reject_invalid_delete_quantity_and_date_without_changes(self):
        buy=self.add()
        self.add(date='2026-10-03',action='sell',quantity='50',amount='600')
        before=self.snapshot()
        requests=[('transactions/delete-preview',dict(record_id=buy['record_id'])),
                  ('transactions/preview',dict(self.event(quantity='40'),edit_record_id=buy['record_id'])),
                  ('transactions/preview',dict(self.event(date='2026-10-04'),edit_record_id=buy['record_id']))]
        for path,body in requests:
            r=self.post(path,body)
            self.assertEqual(r.status_code,400,r.text)
            self.assertEqual(self.snapshot(),before)

    def test_stale_and_double_confirm_rejected_and_estimate_unchanged(self):
        from test_write_support import protect_body
        saved=self.post('funds-estimate',protect_body('funds-estimate',dict(amount='500'),self.client.get('/api/funds-estimate').json()))
        self.assertEqual(saved.status_code,200,saved.text)
        buy=self.add()
        p=self.post('transactions/delete-preview',dict(record_id=buy['record_id'])).json()
        self.add()
        self.assertEqual(self.post('transactions/confirm',dict(token=p['token'])).status_code,400)
        p=self.post('transactions/delete-preview',dict(record_id=buy['record_id'])).json()
        self.confirm('transactions',p)
        self.assertEqual(self.post('transactions/confirm',dict(token=p['token'])).status_code,400)
        self.assertEqual(self.client.get('/api/funds-estimate').json()['amount'],'500')
        self.assertEqual(self.post('transactions/delete-preview',dict(record_id='missing')).status_code,400)

    def test_delete_last_trade_and_replace_opening(self):
        buy=self.add()
        p=self.post('transactions/delete-preview',dict(record_id=buy['record_id'])).json()
        self.confirm('transactions',p)
        self.assertEqual(self.snapshot()['positions'],[])
        self.assertEqual(self.snapshot()['date'],self.opening['date'])
        p=self.post('portfolio/preview',dict(self.opening,date='2026-10-02')).json()
        self.confirm('portfolio',p)
        self.assertEqual(self.snapshot()['date'],'2026-10-02')

    def test_stock_code_determines_market_and_positions_merge(self):
        self.add(code='000401',market='SH',quantity='100')
        positions=self.snapshot()['positions']
        self.assertEqual(len(positions),1)
        self.assertEqual(positions[0]['market'],'SZ')
        self.assertEqual(positions[0]['code'],'000401')
        self.add(code='000401',market='BJ',quantity='50')
        self.assertEqual(len(self.snapshot()['positions']),1)
        self.assertEqual(self.snapshot()['positions'][0]['quantity'],'150')
        records=self.client.get('/api/transactions').json()
        self.assertEqual({r['market'] for r in records}, {'SZ'})


if __name__=='__main__':unittest.main()
