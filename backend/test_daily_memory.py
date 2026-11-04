import copy,json,sqlite3,tempfile,unittest
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
from daily_memory import attach_memory,ResearchCache
from analysis_pipeline import analyze
from test_workbench import sample

class MemoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=self.tmp.name+'/test.db'
        self.now=datetime(2026,11,3,10,tzinfo=timezone(timedelta(hours=8)))
        with self.db() as c:
            c.execute('CREATE TABLE settings(id TEXT PRIMARY KEY,body TEXT)')
            c.execute('CREATE TABLE analyses(id TEXT,status TEXT,input_json TEXT,result TEXT,purpose TEXT,model TEXT,base_url TEXT,requested_at TEXT)')
        self.config=dict(model='mock',base_url='local')
        self.e=dict(captured_at=self.now.isoformat(),assets=[dict(market='SZ',kind='stock',code='000001',quantity='10',total_cost='100',quote={'price':'12'},research={'announcements':{'status':'available','items':[]}},daily_history={'bars':[{'date':'2026-11-02','close':'11'},{'date':'2026-11-03','close':'12'}]})],market_context={})
    def tearDown(self):self.tmp.cleanup()
    @contextmanager
    def db(self):
        c=sqlite3.connect(self.path)
        try:
            with c:yield c
        finally:c.close()
    def seed(self):
        prior=copy.deepcopy(self.e)
        prior['analysis_pipeline']={'stages':[dict(status='completed',asset=self.e['assets'][0],assessment=sample())]}
        with self.db() as c:c.execute('INSERT INTO analyses VALUES (?,?,?,?,?,?,?,?)',('old','completed',json.dumps(prior),'report','analysis','mock','local',self.now.isoformat()))
    async def test_basis_excludes_today_and_quotes(self):
        attach_memory(self.db,self.e,'new',self.config)
        basis=self.e['daily_basis'];self.assertEqual(basis['date'],'2026-11-02')
        self.assertNotIn('2026-11-03',json.dumps(basis['assets']))
        self.assertNotIn('quote',json.dumps(basis));self.assertNotIn('quantity',json.dumps(basis))
    async def test_quick_refresh_and_invalidation(self):
        self.seed();self.e['assets'][0]['quote']['price']='12.1'
        attach_memory(self.db,self.e,'new',self.config)
        self.assertEqual(self.e['analysis_memory']['mode'],'quick')
        moved=copy.deepcopy(self.e);moved['assets'][0]['quote']['price']='13'
        attach_memory(self.db,moved,'new',self.config);self.assertEqual(moved['analysis_memory']['mode'],'full')
        for field,value in [('quantity','11'),('research',{'announcements':{'status':'available','items':[{'title':'new'}]}})]:
            changed=copy.deepcopy(self.e);changed['assets'][0][field]=value
            attach_memory(self.db,changed,'new',self.config);self.assertEqual(changed['analysis_memory']['mode'],'full')
        later=copy.deepcopy(self.e);later['captured_at']=(self.now+timedelta(hours=3)).isoformat()
        attach_memory(self.db,later,'new',self.config);self.assertEqual(later['analysis_memory']['mode'],'full')
    async def test_persistent_cache_and_expiration(self):
        calls=[]
        async def load():calls.append(1);return {'status':'available','items':[]}
        cache=ResearchCache(self.db,lambda:self.now)
        await cache.get('announcements','000001','SZ',load)
        cache.flush()
        cache=ResearchCache(self.db,lambda:self.now)
        self.assertTrue((await cache.get('announcements','000001','SZ',load))['cache_hit'])
        self.assertEqual(len(calls),1)
        self.now+=timedelta(seconds=121)
        await cache.get('announcements','000001','SZ',load);self.assertEqual(len(calls),2)

    async def test_fund_last_good_expires_without_renewal(self):
        async def good():return dict(status='available',retrieved_at=self.now.isoformat(),fields={'type':'bond'})
        async def bad():return dict(status='unavailable',reason='offline')
        cache=ResearchCache(self.db,lambda:self.now)
        first=await cache.get('fund_rules','000001','OTC',good);cache.flush()
        self.now+=timedelta(minutes=3);cache=ResearchCache(self.db,lambda:self.now)
        old=await cache.get('fund_rules','000001','OTC',bad)
        self.assertTrue(old['stale']);self.assertEqual(old['retrieved_at'],first['retrieved_at'])
        self.now+=timedelta(days=1)
        self.assertEqual((await cache.get('fund_rules','000001','OTC',bad))['status'],'unavailable')
    async def test_quick_single_model_call_current_price(self):
        self.seed();self.e['assets'][0]['quote']['price']='12.1';attach_memory(self.db,self.e,'new',self.config)
        calls=[]
        async def request(config,messages):calls.append(messages);return json.dumps(sample()),'mock'
        await analyze(self.e,self.config,'','',request,lambda e:None)
        self.assertEqual(len(calls),1);self.assertIn('12.1',calls[0][1]['content'])
        self.assertEqual(self.e['analysis_pipeline']['status'],'completed')
    async def test_quick_portfolio_uses_one_call(self):
        second=copy.deepcopy(self.e['assets'][0]);second['code']='000002';self.e['assets'].append(second)
        self.e['analysis_memory']={'mode':'quick','assessments':[]}
        calls=[]
        async def request(config,messages):calls.append(messages);return '组合更新','mock'
        await analyze(self.e,self.config,'','',request,lambda e:None)
        self.assertEqual(len(calls),1)
        self.assertEqual(self.e['analysis_pipeline']['stages'][0]['id'],'portfolio')

    async def test_single_to_portfolio_and_partial_refresh(self):
        self.e['assets'][0]['name']='A';self.seed()
        second=copy.deepcopy(self.e['assets'][0]);second.update(code='000002',name='B')
        self.e['assets'].append(second)
        attach_memory(self.db,self.e,'new',self.config)
        self.assertEqual(self.e['analysis_memory']['mode'],'incremental')
        calls=[]
        async def request(config,messages):
            payload=json.loads(messages[1]['content'].split('\n\n',1)[1]);calls.append(payload)
            return (json.dumps(sample()) if len(payload.get('assets',[]))==1 else 'summary'),'mock'
        await analyze(self.e,self.config,'','',request,lambda e:None)
        self.assertEqual(len(calls),3)
        self.assertEqual(calls[1]['assets'][0]['code'],'000002')
        reused=[s for s in self.e['analysis_pipeline']['stages'] if s.get('research_reused')]
        self.assertEqual(reused[0]['source_record_id'],'old')
        self.assertEqual(len(calls[-1]['security_reports']),2)

    async def test_portfolio_to_single_no_other_asset_leak(self):
        second=copy.deepcopy(self.e['assets'][0]);second['code']='000002'
        self.e['assets'].append(second);self.seed()
        self.e['assets']=self.e['assets'][:1]
        attach_memory(self.db,self.e,'new',self.config)
        self.assertEqual(self.e['analysis_memory']['mode'],'quick')
        self.assertEqual(len(self.e['analysis_memory']['assessments']),1)
        self.assertNotIn('000002',json.dumps(self.e))

    async def test_reused_stage_does_not_renew_research_age(self):
        self.seed()
        with self.db() as c:
            raw=c.execute('SELECT input_json FROM analyses').fetchone()[0]
            copied=json.loads(raw);copied['captured_at']=(self.now+timedelta(hours=2)).isoformat()
            copied['analysis_pipeline']['stages'][0]['research_reused']=True
            c.execute('INSERT INTO analyses VALUES (?,?,?,?,?,?,?,?)',('copy','completed',json.dumps(copied),'report','analysis','mock','local',copied['captured_at']))
        self.e['captured_at']=(self.now+timedelta(hours=3)).isoformat()
        attach_memory(self.db,self.e,'new',self.config)
        self.assertEqual(self.e['analysis_memory']['mode'],'full')
