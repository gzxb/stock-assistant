import sqlite3,tempfile,unittest
from contextlib import closing,contextmanager
from pathlib import Path
from operations import backup
from evidence_checks import check

class FinalizationTests(unittest.TestCase):
 def test_backup_retention_and_restore_content(self):
  with tempfile.TemporaryDirectory() as tmp:
   path=Path(tmp)/'source.db'
   @contextmanager
   def db():
    with closing(sqlite3.connect(path)) as c:
     with c:yield c
   with db() as c:c.execute('CREATE TABLE example(value TEXT)');c.execute("INSERT INTO example VALUES ('saved')")
   folder=Path(tmp)/'backups';folder.mkdir();manual=folder/'manual.db';manual.write_text('preserve')
   for day in range(1,17):backup(db,folder,f'2026-10-{day:02}')
   self.assertEqual(len(list(folder.glob('auto-*.db'))),14);self.assertTrue(manual.exists())
   with closing(sqlite3.connect(folder/'auto-2026-10-16.db')) as c:self.assertEqual(c.execute('SELECT value FROM example').fetchone()[0],'saved')
   backup(db,folder,'2026-10-16');self.assertEqual(len(list(folder.glob('auto-*.db'))),14)
 def test_summary_and_identity_validation(self):
  a=dict(market='SZ',kind='stock',code='000001',market_value='12.34',quote={'code':'000001'})
  e=dict(assets=[a],valuation_summary=dict(asset_count=1,priced_count=1,known_market_value='12.34'))
  self.assertEqual(check(e)['status'],'passed')
  with self.assertRaises(ValueError):check(dict(assets=[a,a]))
  e['valuation_summary']['known_market_value']='24'
  with self.assertRaises(ValueError):check(e)
