"""Explicit 1101/1201/1202 -> 1203 snapshots and offline promotion with rollback."""
import argparse
import os
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path
from datetime import datetime, timezone

from chat_schema import SCHEMA, SCHEMA_1202, UPGRADE_1203, UPGRADE_1204, VERSION, validate as validate_candidate
from storage_schema import validate as validate_legacy


def _check(connection):
    if connection.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
        raise ValueError('数据库完整性检查失败')


def _snapshot(source, destination):
    deadline = time.monotonic() + 30

    def progress(status, remaining, total):
        if time.monotonic() > deadline:
            raise ValueError('数据库快照超时，请停止写入后重试；原库未替换')

    source.backup(destination, pages=256, progress=progress, sleep=0.05)


def _publish(pending, target):
    # Windows rename refuses an existing destination. On POSIX use link to
    # obtain the same no-overwrite behavior (rename there would overwrite).
    if os.name == 'nt':
        os.rename(pending, target)
    else:
        os.link(pending, target)
        pending.unlink()


def prepare_candidate(source, output):
    """Return candidate/rollback paths; preserve the source, including WAL data.

    Callers must choose a NEW output path. The rollback file is a coherent SQLite
    backup of the same snapshot used for migration, not a copy of the main file.
    A failure may retain a valid rollback backup; retry with a new output name.
    """
    source = Path(source).resolve(strict=True)
    output = Path(output).resolve()
    with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as check:
        source_version = check.execute('PRAGMA user_version').fetchone()[0]
    rollback = output.with_name(output.name + '.before-'+str(source_version)+'.db')
    if source == output or output.exists() or rollback.exists():
        raise ValueError('候选库和升级前备份必须使用新的文件路径')
    if not output.parent.is_dir():
        raise ValueError('候选目录不存在')
    # Reserve room for snapshot, rollback and candidate plus SQLite overhead.
    size = source.stat().st_size
    wal = Path(str(source) + '-wal')
    if wal.exists():
        size += wal.stat().st_size
    if shutil.disk_usage(output.parent).free < size * 3 + 16 * 1024 * 1024:
        raise ValueError('磁盘空间不足，当前数据库未更改')
    fd, name = tempfile.mkstemp(prefix='migration-', suffix='.pending', dir=output.parent)
    os.close(fd)
    pending = Path(name)
    try:
        with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True, timeout=5)) as src:
            with closing(sqlite3.connect(pending)) as dest:
                # SQLite backup includes committed WAL pages and takes one snapshot.
                _snapshot(src, dest)
                _check(dest)
                if source_version in (1201,1202,1203):validate_candidate(dest, version=source_version)
                else:validate_legacy(dest, expected_version=1101)
        _publish(pending, rollback)
        with closing(sqlite3.connect(rollback.as_uri() + '?mode=ro', uri=True)) as src:
            with closing(sqlite3.connect(pending)) as dest:
                _snapshot(src, dest)
                dest.execute('PRAGMA foreign_keys=ON')
                # Explicit transaction also rolls back DDL if interrupted.
                migration = SCHEMA
                if source_version == 1201:
                    table = SCHEMA_1202[SCHEMA_1202.index('CREATE TABLE chat_tool_calls ('):SCHEMA_1202.index('CREATE TABLE chat_memories (')]
                    migration = 'ALTER TABLE chat_tool_calls RENAME TO old_chat_tool_calls;\n' + table + '\nINSERT INTO chat_tool_calls SELECT * FROM old_chat_tool_calls;\nDROP TABLE old_chat_tool_calls;'
                    migration += UPGRADE_1203+UPGRADE_1204
                elif source_version == 1202:migration = UPGRADE_1203+UPGRADE_1204
                elif source_version == 1203:migration = UPGRADE_1204
                # Keep both DDL and settings-memory conversion in one transaction.
                dest.executescript('BEGIN IMMEDIATE;\n' + migration)
                from chat_memory import migrate_settings
                migrate_settings(dest)
                from chat_index import backfill
                backfill(dest)
                dest.execute('PRAGMA user_version=' + str(VERSION))
                dest.commit()
                validate_candidate(dest)
                _check(dest)
        _publish(pending, output)
        return dict(candidate=str(output), rollback=str(rollback), version=VERSION,
                    promoted=False)
    finally:
        if pending.exists():
            pending.unlink()


def upgrade_offline(path):
    """Upgrade before application connections/jobs exist; retain the old snapshot.

    Windows refuses replacement while another process holds the database open.
    SQLite exclusive locking/checkpoint rejects active readers or writers first.
    """
    path=Path(path)
    if not path.exists():return None
    with closing(sqlite3.connect(path,timeout=0)) as source:
        tables=source.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone()
        version=source.execute('PRAGMA user_version').fetchone()[0]
        if not tables:
            if version!=0:raise ValueError('数据库格式不匹配，空库带有未知版本，当前数据未更改')
            return None
        if version==VERSION:
            _check(source)
            validate_candidate(source)
            return None
        if version not in (1101,1201,1202,1203):
            raise ValueError('数据库格式不匹配，当前数据未更改')
        if version in (1201,1202,1203):validate_candidate(source,version=version)
        else:validate_legacy(source,expected_version=1101)
        source.execute('BEGIN EXCLUSIVE')
        source.rollback()
        checkpoint=source.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
        if checkpoint and checkpoint[0]:raise ValueError('数据库正在使用，请停止旧服务后升级')
        source.execute('PRAGMA journal_mode=DELETE')
    stamp=datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')
    folder=path.parent/'backups';folder.mkdir(exist_ok=True)
    output=folder/('upgrade-'+str(VERSION)+'-'+stamp+'.db')
    result=prepare_candidate(path,output)
    try:
        output.replace(path)
    except OSError:
        raise ValueError('数据库仍在使用或无法替换；原库与升级前副本保留，请停止旧服务后重试')
    result.update(promoted=True,database=str(path.resolve()))
    return result


def main():
    parser = argparse.ArgumentParser(description='生成 v1.2 候选库与升级前回退副本，不替换原库')
    parser.add_argument('--source', required=True)
    parser.add_argument('--output', required=True)
    args = parser.parse_args()
    try:
        result = prepare_candidate(args.source, args.output)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, '迁移候选生成失败：' + str(exc) + '\n')
    print('候选库：' + result['candidate'])
    print('升级前副本：' + result['rollback'])
    print('原库未替换；旧程序不能读取1203候选库。')


if __name__ == '__main__':
    main()
