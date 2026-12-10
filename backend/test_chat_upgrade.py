"""Pre-start upgrade, old backup import, lock exclusion and interrupted migration."""
import sqlite3
import tempfile
import unittest
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from app import create_app
from chat_schema import validate
from storage_migrations import upgrade_offline
from runtime_lock import runtime_lock
from test_storage_migrations import drop_extensions


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);create_app(self.root)
        self.path=self.root/'app.db'
        with closing(sqlite3.connect(self.path)) as c:
            with c:
                drop_extensions(c)
                for table in ('chat_task_links','chat_confirmations','chat_memories','chat_tool_calls','chat_runs','chat_messages','chat_sessions'):
                    c.execute('DROP TABLE '+table)
                c.execute('PRAGMA user_version=1101')
                c.execute("INSERT INTO settings VALUES ('upgrade_marker','keep me')")

    def test_prestart_upgrades_and_retains_usable_legacy_snapshot(self):
        create_app(self.root)
        with closing(sqlite3.connect(self.path)) as c:
            validate(c)
            self.assertEqual(c.execute("SELECT body FROM settings WHERE id='upgrade_marker'").fetchone()[0],'keep me')
        snapshots=list((self.root/'backups').glob('*.before-1101.db'))
        self.assertEqual(len(snapshots),1)
        with closing(sqlite3.connect(snapshots[0])) as c:
            self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0],1101)
        create_app(self.root)
        self.assertEqual(len(list((self.root/'backups').glob('*.before-1101.db'))),1)

    def test_old_backup_import_uses_same_migration_and_preserves_fallback(self):
        legacy=self.path.read_bytes()
        client=TestClient(create_app(self.root));self.addCleanup(client.close)
        response=client.post('/api/backup/restore',content=legacy,headers={'X-Stock-Client':'local-ui'})
        self.assertEqual(response.status_code,200,response.text)
        with closing(sqlite3.connect(self.path)) as c:validate(c)
        self.assertTrue(list((self.root/'backups').glob('before-restore-*.db')))

    def test_failed_replacement_retains_original_and_rollback(self):
        with patch('storage_migrations.Path.replace',side_effect=PermissionError('in use')):
            with self.assertRaisesRegex(ValueError,'仍在使用'):upgrade_offline(self.path)
        with closing(sqlite3.connect(self.path)) as c:
            self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0],1101)
        self.assertTrue(list((self.root/'backups').glob('*.before-1101.db')))

    def test_active_sqlite_writer_prevents_upgrade(self):
        with closing(sqlite3.connect(self.path)) as writer:
            writer.execute('BEGIN IMMEDIATE')
            with self.assertRaises(sqlite3.OperationalError):upgrade_offline(self.path)
            writer.rollback()
            self.assertEqual(writer.execute('PRAGMA user_version').fetchone()[0],1101)

    def test_process_lock_excludes_second_owner_and_releases(self):
        with runtime_lock(self.root):
            with self.assertRaises(ValueError):
                with runtime_lock(self.root):pass
        with runtime_lock(self.root):pass

    def test_startup_initialization_failure_restores_pre_upgrade_database(self):
        import main
        from unittest.mock import MagicMock
        with patch.dict('os.environ',{'STOCK_RUNTIME':str(self.root)}), \
             patch('main.existing_service',return_value=False), \
             patch('main.bind_local',return_value=(18773,MagicMock())), \
             patch('main.create_app',side_effect=ValueError('injected initialization failure')):
            with self.assertRaisesRegex(ValueError,'injected initialization'):main.main()
        with closing(sqlite3.connect(self.path)) as c:
            self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0],1101)
            self.assertEqual(c.execute("SELECT body FROM settings WHERE id='upgrade_marker'").fetchone()[0],'keep me')

    def test_legacy_running_service_prevents_upgrade_before_binding(self):
        import main
        with patch.dict('os.environ',{'STOCK_RUNTIME':str(self.root)}), \
             patch('main.existing_service',return_value=True),patch('main.bind_local') as bind:
            with self.assertRaisesRegex(RuntimeError,'旧服务仍在运行'):main.main()
            bind.assert_not_called()
        with closing(sqlite3.connect(self.path)) as c:self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0],1101)

    def test_empty_database_with_unknown_version_is_not_silently_recreated(self):
        other=self.root/'unknown';other.mkdir()
        with closing(sqlite3.connect(other/'app.db')) as c:c.execute('PRAGMA user_version=9999')
        original=(other/'app.db').read_bytes()
        with self.assertRaisesRegex(ValueError,'未知版本'):create_app(other)
        self.assertEqual((other/'app.db').read_bytes(),original)

    def test_force_terminated_candidate_keeps_source_and_rollback(self):
        original=self.path.read_bytes();output=self.root/'interrupted.db';ready=self.root/'ready.txt'
        script='''import sys,time
from pathlib import Path
import storage_migrations as migration
def interrupt(connection):
    Path(sys.argv[3]).write_text('ready')
    time.sleep(45)
migration.validate_candidate=interrupt
migration.prepare_candidate(sys.argv[1],sys.argv[2])
'''
        child=subprocess.Popen([sys.executable,'-c',script,str(self.path),str(output),str(ready)],cwd=Path(__file__).parent,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            deadline=time.monotonic()+10
            while not ready.exists() and child.poll() is None and time.monotonic()<deadline:time.sleep(.02)
            self.assertTrue(ready.exists(),'child migration did not reach checkpoint')
            child.kill();child.wait(timeout=5)
            self.assertEqual(original,self.path.read_bytes())
            self.assertFalse(output.exists())
            backup=output.with_name(output.name+'.before-1101.db')
            with closing(sqlite3.connect(backup)) as c:
                self.assertEqual(c.execute('PRAGMA integrity_check').fetchone()[0],'ok')
                self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0],1101)
            create_app(self.root)
        finally:
            if child.poll() is None:child.kill();child.wait(timeout=5)


if __name__=='__main__':unittest.main()
