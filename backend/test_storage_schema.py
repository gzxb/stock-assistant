import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from app import create_app, ClosingConnection
from storage_schema import VERSION


class StorageTests(unittest.TestCase):
    def test_previous_format_refused_without_mutation(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'app.db'
            with sqlite3.connect(path,factory=ClosingConnection) as connection:
                connection.execute('CREATE TABLE settings(id TEXT PRIMARY KEY,body TEXT)')
                connection.execute("INSERT INTO settings VALUES ('saved','preserve')")
            original=path.read_bytes()
            with self.assertRaisesRegex(ValueError,'数据库格式不匹配'):
                create_app(folder)
            self.assertEqual(path.read_bytes(),original)

    def test_current_restore_and_version_rejection(self):
        with tempfile.TemporaryDirectory() as folder:
            client=TestClient(create_app(folder))
            headers={'X-Stock-Client':'local-ui'}
            from test_write_support import protect_body
            saved=client.post('/api/funds-estimate',json=protect_body('funds-estimate',{'amount':'1234'},client.get('/api/funds-estimate').json()),headers=headers)
            self.assertEqual(saved.status_code,200,saved.text)
            original=client.get('/api/funds-estimate').json()
            backup=client.get('/api/backup').content
            candidate=Path(folder)/'candidate.db';candidate.write_bytes(backup)
            for version in (0,VERSION+1):
                with sqlite3.connect(candidate,factory=ClosingConnection) as connection:
                    connection.execute('PRAGMA user_version='+str(version))
                response=client.post('/api/backup/restore',content=candidate.read_bytes(),headers=headers)
                self.assertEqual(response.status_code,400)
                self.assertEqual(client.get('/api/funds-estimate').json(),original)
            response=client.post('/api/backup/restore',content=backup,headers=headers)
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(client.get('/api/funds-estimate').json(),original)
            client.close()

    def test_missing_opening_does_not_guess_from_snapshots(self):
        with tempfile.TemporaryDirectory() as folder:
            client=TestClient(create_app(folder))
            with sqlite3.connect(Path(folder)/'app.db',factory=ClosingConnection) as connection:
                connection.execute('INSERT INTO snapshots(body) VALUES (?)',(json.dumps(dict(date='2026-01-01',positions=[])),))
            response=client.get('/api/portfolio')
            self.assertEqual(response.status_code,400)
            self.assertIn('持仓起点缺失',response.json()['detail'])
            client.close()
