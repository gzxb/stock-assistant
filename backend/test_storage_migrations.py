"""Migration candidates use synthetic v1.1 databases, never user runtime data."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from app import create_app
from chat_schema import validate
from storage_migrations import prepare_candidate, _publish


def drop_extensions(c):
    """Build synthetic legacy schemas for migration tests only."""
    for name, in c.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND (name LIKE 'revision_%' OR name LIKE 'chat_index_%')").fetchall():
        c.execute('DROP TRIGGER '+name)
    for table in ('chat_search_terms','chat_message_lookup','chat_revisions','chat_memory_targets'):
        c.execute('DROP TABLE IF EXISTS '+table)
    c.execute('DROP INDEX IF EXISTS chat_task_pending')


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        create_app(self.root)
        self.source = self.root / 'app.db'
        self.output = self.root / 'candidate.db'
        with closing(sqlite3.connect(self.source)) as db:
            with db:
                drop_extensions(db)
                for table in ('chat_task_links','chat_confirmations','chat_memories','chat_tool_calls','chat_runs','chat_messages','chat_sessions'):
                    db.execute('DROP TABLE '+table)
                db.execute('PRAGMA user_version=1101')
                db.execute("INSERT INTO settings VALUES ('synthetic_marker','preserve exactly')")

    def prepare(self):
        return prepare_candidate(self.source, self.output)

    def test_snapshot_preserves_every_legacy_table_and_rollback(self):
        original = self.source.read_bytes()
        result = self.prepare()
        self.assertFalse(result['promoted'])
        self.assertEqual(self.source.read_bytes(), original)
        with closing(sqlite3.connect(self.source)) as before, \
                closing(sqlite3.connect(self.output)) as after, \
                closing(sqlite3.connect(result['rollback'])) as rollback:
            validate(after)
            self.assertEqual(rollback.execute('PRAGMA user_version').fetchone()[0], 1101)
            tables = before.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            for (table,) in tables:
                # Names are fixed by the application's own synthetic schema.
                query = 'SELECT * FROM "' + table + '" ORDER BY rowid'
                self.assertEqual(before.execute(query).fetchall(), after.execute(query).fetchall())
                self.assertEqual(before.execute(query).fetchall(), rollback.execute(query).fetchall())
            self.assertEqual(after.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
        with self.assertRaisesRegex(ValueError, '新的文件路径'):
            self.prepare()

    def test_committed_wal_is_included(self):
        with closing(sqlite3.connect(self.source)) as writer:
            writer.execute('PRAGMA journal_mode=WAL')
            with writer:
                writer.execute("INSERT INTO settings VALUES ('wal_marker','committed in WAL')")
            self.assertTrue(Path(str(self.source) + '-wal').exists())
            result = self.prepare()
            for path in (self.output, result['rollback']):
                with closing(sqlite3.connect(path)) as db:
                    self.assertEqual(db.execute("SELECT body FROM settings WHERE id='wal_marker'").fetchone()[0],
                                     'committed in WAL')

    def test_invalid_legacy_versions_and_missing_structure_are_rejected(self):
        for version in (0, 1100, 1203, 9999):
            with self.subTest(version=version):
                with closing(sqlite3.connect(self.source)) as db:
                    db.execute('PRAGMA user_version=' + str(version))
                original = self.source.read_bytes()
                with self.assertRaisesRegex(ValueError, '数据库格式不匹配|对话存储结构不完整'):
                    self.prepare()
                self.assertFalse(self.output.exists())
                self.assertEqual(original, self.source.read_bytes())
        with closing(sqlite3.connect(self.source)) as db:
            with db:
                db.execute('PRAGMA user_version=1101')
                db.execute('DROP TABLE analyses')
        with self.assertRaisesRegex(ValueError, '缺少必要'):
            self.prepare()
        self.assertEqual(list(self.root.glob('migration-*')), [])

    def test_failure_keeps_original_and_valid_rollback(self):
        original = self.source.read_bytes()
        with patch('storage_migrations.validate_candidate', side_effect=ValueError('injected failure')):
            with self.assertRaisesRegex(ValueError, 'injected failure'):
                self.prepare()
        self.assertEqual(self.source.read_bytes(), original)
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.root.glob('migration-*')), [])
        rollback = self.output.with_name(self.output.name + '.before-1101.db')
        # Restore exercise: the retained backup can start the current app.
        restored = self.root / 'restored'
        restored.mkdir()
        (restored / 'app.db').write_bytes(rollback.read_bytes())
        create_app(restored)
        with closing(sqlite3.connect(restored / 'app.db')) as db:
            self.assertEqual(db.execute("SELECT body FROM settings WHERE id='synthetic_marker'").fetchone()[0],
                             'preserve exactly')

    def test_no_space_or_backup_failure_never_publishes_candidate(self):
        original = self.source.read_bytes()
        with patch('storage_migrations.shutil.disk_usage') as usage:
            usage.return_value.free = 0
            with self.assertRaisesRegex(ValueError, '磁盘空间不足'):
                self.prepare()
        with patch('storage_migrations._publish', side_effect=OSError('backup denied')):
            with self.assertRaisesRegex(OSError, 'backup denied'):
                self.prepare()
        self.assertFalse(self.output.exists())
        self.assertEqual(original, self.source.read_bytes())
        self.assertEqual(list(self.root.glob('migration-*')), [])

    def test_existing_destination_and_source_alias_are_not_overwritten(self):
        with self.assertRaises(ValueError):
            prepare_candidate(self.source, self.source)
        self.output.write_bytes(b'keep existing file')
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertEqual(self.output.read_bytes(), b'keep existing file')

    def test_cross_session_references_serial_runs_and_request_idempotency(self):
        self.prepare()
        with closing(sqlite3.connect(self.output)) as db:
            db.execute('PRAGMA foreign_keys=ON')
            with db:
                for session in ('a', 'b'):
                    db.execute("INSERT INTO chat_sessions(id,kind,title,created_at,updated_at) VALUES (?, 'portfolio', 'test', 'now', 'now')", (session,))
                    db.execute("INSERT INTO chat_messages VALUES (?,?,'user','hello','completed',NULL,'now')", ('m-' + session, session))
                def run(run_id, session, message, request):
                    db.execute("INSERT INTO chat_runs(id,session_id,request_id,user_message_id,status,input_version,model_profile_id,model_revision,created_at) VALUES (?,?,?,?,'queued','v1','mock','r1','now')",
                               (run_id, session, request, message))
                with self.assertRaises(sqlite3.IntegrityError):
                    run('bad', 'a', 'm-b', 'request')
                run('r-a', 'a', 'm-a', 'request')
                with self.assertRaises(sqlite3.IntegrityError):
                    run('duplicate', 'a', 'm-a', 'another request')
                call_sql = """INSERT INTO chat_tool_calls
                    (id,session_id,run_id,ordinal,plan_round,tool_name,tool_version,
                     permission,arguments_summary,input_version,status,created_at)
                    VALUES (?,'a','r-a',?,?,'read_portfolio',1,?,'{}','v1','queued','now')"""
                for ordinal, plan_round, permission in ((25, 1, 'read'), (1, 6, 'read'), (1, 1, 'admin')):
                    with self.assertRaises(sqlite3.IntegrityError):
                        db.execute(call_sql, ('bad', ordinal, plan_round, permission))
                db.execute(call_sql, ('call', 1, 1, 'read'))
                db.execute("UPDATE chat_runs SET status='completed' WHERE id='r-a'")
                with self.assertRaises(sqlite3.IntegrityError):
                    run('same request', 'a', 'm-a', 'request')
                run('r-b', 'b', 'm-b', 'request')
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute("INSERT INTO chat_memories VALUES ('x','a','session','a','m-b','preference','bad','confirmed','now',NULL,NULL)")
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute("INSERT INTO chat_confirmations VALUES ('token','a','r-b','save',1,'target','{}','{}','v1','pending','now','later',NULL,NULL)")
                db.execute("INSERT INTO chat_confirmations VALUES ('token','a','r-a','save',1,'target','{}','{}','v1','pending','now','later',NULL,NULL)")
                db.execute("DELETE FROM chat_sessions WHERE id='a'")
                self.assertFalse(db.execute("SELECT 1 FROM chat_confirmations WHERE session_id='a'").fetchone())
                self.assertTrue(db.execute("SELECT 1 FROM chat_runs WHERE id='r-b'").fetchone())

    def test_contract_tampering_is_rejected(self):
        self.prepare()
        with closing(sqlite3.connect(self.output)) as db:
            db.execute('DROP INDEX chat_runs_serial')
            with self.assertRaisesRegex(ValueError, 'chat_runs_serial'):
                validate(db)

    def test_interruption_leaves_recoverable_snapshot(self):
        original = self.source.read_bytes()
        with patch('storage_migrations.validate_candidate', side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.prepare()
        self.assertFalse(self.output.exists())
        self.assertEqual(original, self.source.read_bytes())
        rollback = self.output.with_name(self.output.name + '.before-1101.db')
        with closing(sqlite3.connect(rollback)) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 1101)
        self.assertEqual(list(self.root.glob('migration-*')), [])

    def test_destination_created_during_migration_is_preserved(self):
        def publish(pending, target):
            if target == self.output:
                target.write_bytes(b'concurrent writer owns this file')
            _publish(pending, target)
        with patch('storage_migrations._publish', side_effect=publish):
            with self.assertRaises(FileExistsError):
                self.prepare()
        self.assertEqual(self.output.read_bytes(), b'concurrent writer owns this file')

    def test_corrupt_source_is_not_changed(self):
        self.source.write_bytes(b'not a SQLite database')
        with self.assertRaises(sqlite3.DatabaseError):
            self.prepare()
        self.assertEqual(self.source.read_bytes(), b'not a SQLite database')
        self.assertFalse(self.output.exists())

    def test_snapshot_timeout_does_not_publish(self):
        original = self.source.read_bytes()
        with patch('storage_migrations.time.monotonic', side_effect=[0, 31]):
            with self.assertRaisesRegex(ValueError, '快照超时'):
                self.prepare()
        self.assertEqual(original, self.source.read_bytes())
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.root.glob('migration-*')), [])


    def test_1201_candidate_preserves_chat_rows_and_backup(self):
        from chat_schema import SCHEMA_1201
        with closing(sqlite3.connect(self.source)) as c:
            c.executescript(SCHEMA_1201)
            c.execute('PRAGMA user_version=1201')
            c.execute("INSERT INTO chat_sessions(id,kind,title,created_at,updated_at) VALUES ('s','portfolio','合成会话','now','now')")
            c.execute("INSERT INTO chat_messages VALUES ('m','s','user','hello','completed',NULL,'now')")
            c.execute("INSERT INTO chat_runs(id,session_id,request_id,user_message_id,status,input_version,model_profile_id,model_revision,created_at) VALUES ('r','s','request','m','completed','v','mock','1','now')")
            c.execute("INSERT INTO chat_tool_calls(id,session_id,run_id,ordinal,plan_round,tool_name,tool_version,permission,arguments_summary,input_version,status,created_at) VALUES ('t','s','r',6,2,'portfolio',1,'read','{}','v','completed','now')")
            c.commit()
        result=self.prepare()
        self.assertTrue(result['rollback'].endswith('.before-1201.db'))
        with closing(sqlite3.connect(self.source)) as before, closing(sqlite3.connect(self.output)) as after:
            validate(after)
            for table in ('chat_sessions','chat_messages','chat_runs','chat_tool_calls','settings'):
                columns=','.join(r[1] for r in before.execute('PRAGMA table_info('+table+')'))
                self.assertEqual(before.execute('SELECT '+columns+' FROM '+table).fetchall(),after.execute('SELECT '+columns+' FROM '+table).fetchall())
            after.execute("UPDATE chat_tool_calls SET ordinal=24,plan_round=5")
            self.assertEqual(after.execute('PRAGMA user_version').fetchone()[0],1204)

    def test_1202_scoped_memories_move_atomically_to_independent_table(self):
        import json
        from chat_schema import SCHEMA_1202
        with closing(sqlite3.connect(self.source)) as c:
            c.executescript(SCHEMA_1202)
            c.execute('PRAGMA user_version=1202')
            c.execute("INSERT INTO chat_sessions(id,kind,title,created_at,updated_at) VALUES ('s','temporary','memory','now','now')")
            c.execute("INSERT INTO chat_messages VALUES ('m','s','user','local','completed',NULL,'now')")
            c.execute("INSERT INTO chat_memories VALUES ('old','s','m','preference','local','confirmed','now',NULL,NULL)")
            for identity,scope in [('global','global'),('session','session')]:
                value=dict(id=identity,scope=scope,session_id='s',source_message_id='m',kind='preference',body=identity,
                    status='confirmed',created_at='now',expires_at=None,invalidation_reason=None)
                c.execute('INSERT INTO settings VALUES (?,?)',('chat-memory:'+identity,json.dumps(value)))
            c.commit()
        result=self.prepare()
        with closing(sqlite3.connect(self.output)) as c:
            validate(c)
            self.assertEqual(c.execute('SELECT id,scope FROM chat_memories ORDER BY id').fetchall(),[('global','global'),('old','session'),('session','session')])
            self.assertEqual(c.execute("SELECT count(*) FROM settings WHERE id LIKE 'chat-memory:%'").fetchone()[0],0)
            c.execute('PRAGMA foreign_keys=ON')
            c.execute("DELETE FROM chat_sessions WHERE id='s'")
            self.assertEqual(c.execute('SELECT id,source_message_id FROM chat_memories').fetchall(),[('global',None)])
        with closing(sqlite3.connect(result['rollback'])) as c:
            self.assertEqual(c.execute('PRAGMA user_version').fetchone()[0],1202)
            self.assertEqual(c.execute("SELECT count(*) FROM settings WHERE id LIKE 'chat-memory:%'").fetchone()[0],2)


if __name__ == '__main__':
    unittest.main()
