"""Bounded indexed history, scoped memories, conflicts and versioned upgrades."""
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch

import test_chat
from app import create_app
from chat_index import discussions
from test_storage_migrations import drop_extensions
from chat_schema import validate
from storage_migrations import prepare_candidate


class Batch2Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f=test_chat.ChatTests();await self.f.asyncSetUp();self.addCleanup(self.f.doCleanups)

    async def asyncTearDown(self):await self.f.asyncTearDown()

    async def test_indexed_old_retrieval_has_bounded_context_and_constant_change_read(self):
        f=self.f;s=await f.new();sid=s['id']
        with closing(sqlite3.connect(f.root/'app.db')) as c:
            for i in range(1800):
                text='汇顶科技退出需要重新核对哪些条件' if i==0 else '一般讨论的合成问题'+str(i)
                c.execute('INSERT INTO chat_messages VALUES (?,?,?,?,?,?,?)',('old-'+str(i),sid,'user',text,'completed',None,'2026-12-09'))
                c.execute('INSERT INTO chat_messages VALUES (?,?,?,?,?,?,?)',('old-answer-'+str(i),sid,'assistant','历史助手文字不能当事实'*40,'completed',None,'2026-12-09'))
            c.commit()
        f.next_calls=[]
        started=time.perf_counter();run=await f.done(await f.send(s,'继续核对汇顶科技退出需要哪些条件','indexed-old-question'))
        elapsed=time.perf_counter()-started
        data=json.loads(f.calls[-1][1][-1]['content'])['context']
        self.assertEqual(run['status'],'completed',run)
        self.assertEqual(len(data['recent_messages']),8)
        self.assertIn('old-0',[m['id'] for m in data['retrieved_discussions']])
        self.assertLessEqual(data['discussion_index']['retrieval']['candidates'],384)
        self.assertLess(len(json.dumps(data,ensure_ascii=False)),16000)
        # The tiny polling query must not aggregate message/run/tool bodies.
        route=next(r for r in f.app.routes if getattr(r,'path',None)=='/api/chat/sessions/{sid}/changes')
        started=time.perf_counter();state=route.endpoint(sid)
        change_elapsed=time.perf_counter()-started
        self.assertLess(len(json.dumps(state)),200)
        with closing(sqlite3.connect(f.root/'app.db')) as c:
            plan=c.execute('EXPLAIN QUERY PLAN SELECT message_id,sequence FROM chat_search_terms WHERE session_id=? AND term=? AND sequence<? ORDER BY sequence DESC LIMIT 24',(sid,'退出',999999)).fetchall()
            self.assertTrue(any('INDEX' in p[3] for p in plan),plan)
            before=c.execute('SELECT revision FROM chat_revisions WHERE id=?',(sid,)).fetchone()[0]
            c.execute("UPDATE chat_messages SET body='已修改的合成讨论' WHERE id='old-0'");c.commit()
            self.assertGreater(c.execute('SELECT revision FROM chat_revisions WHERE id=?',(sid,)).fetchone()[0],before)
            self.assertFalse(c.execute("SELECT 1 FROM chat_search_terms WHERE message_id='old-0' AND term='退出'").fetchone())
        print('Indexed sample: messages=3601, model_chars='+str(len(json.dumps(data,ensure_ascii=False)))+', run_seconds='+str(round(elapsed,4))+', change_seconds='+str(round(change_elapsed,4)))

    async def test_branch_and_concurrent_notice_do_not_enter_anchored_context(self):
        f=self.f;s=await f.new();f.next_calls=[]
        first=await f.done(await f.send(s,'汇顶科技退出条件','first-old-branch'))
        await f.done(await f.send(s,'未来分支内容不得读取','future-old-branch'))
        r=await f.post('/api/chat/sessions/'+s['id']+'/messages',dict(text='重新核对汇顶科技退出',request_id='edit-old-branch',parent_message_id=first['user_message_id']))
        run=await f.done(r)
        data=json.loads(f.calls[-1][1][-1]['content'])['context']
        self.assertNotIn('未来分支内容不得读取',json.dumps(data,ensure_ascii=False))
        self.assertEqual(run['status'],'completed',run)

    async def test_security_memory_scope_and_target_are_independent(self):
        f=self.f;a=await f.new('security',security_key='SZ|stock|000001');b=await f.new('security',security_key='SZ|stock|000002');p=await f.new();temp=await f.new('temporary')
        await f.post('/api/chat/sessions/'+a['id']+'/memories',dict(text='仅A适用的长期底仓偏好',scope='global',security_key='SZ|stock|000001',topic='持有策略'))
        await f.post('/api/chat/sessions/'+p['id']+'/memories',dict(text='适用于全部证券的通用偏好',scope='global'))
        f.next_calls=[]
        for session,targeted in ((a,True),(b,False),(p,True),(temp,False)):
            run=await f.done(await f.send(session,'我的确认偏好','target-'+session['id']))
            mem=json.loads(f.calls[-1][1][-1]['content'])['context']['confirmed_memories']
            self.assertEqual(any('仅A' in m['body'] for m in mem),targeted)
            self.assertTrue(any('通用偏好' in m['body'] for m in mem))
            self.assertEqual(run['status'],'completed',run)
        await f.post('/api/chat/sessions/'+a['id']+'/delete',{})
        retained=f.app.state.chat['detail'](p['id'])['memories']
        item=next(m for m in retained if '仅A' in m['body'])
        self.assertEqual(item['security_key'],'SZ|stock|000001')
        self.assertIsNone(item['source_message_id'])

    async def test_memory_candidates_are_bounded_and_recent_ties_prefer_latest(self):
        f=self.f;s=await f.new('temporary')
        with closing(sqlite3.connect(f.root/'app.db')) as c:
            for i in range(220):
                c.execute('INSERT INTO chat_memories VALUES (?,?,?,?,?,?,?,?,?,?,?)',('mem-'+str(i),None,'global',None,None,'preference','合成偏好'+str(i),'confirmed','2026-12-09',None,None))
            c.commit()
        f.next_calls=[];r=await f.done(await f.send(s,'读取偏好','bounded-memories'))
        state=f.app.state.chat['context'](s['id'],r['id'])
        self.assertEqual(len(state['memories']),200)
        payload=json.loads(f.calls[-1][1][-1]['content'])['context']
        selected=[m['id'] for m in payload['confirmed_memories']]
        self.assertIn('mem-219',selected)
        self.assertNotIn('mem-0',[m['id'] for m in state['memories']])
        self.assertEqual(payload['selection']['memory_candidate_limit'],200)

    async def test_conflict_keep_replace_cancel_and_stale_resolution_are_atomic(self):
        f=self.f;s=await f.new();path='/api/chat/sessions/'+s['id']+'/memories'
        old=await f.post(path,dict(text='偏向长期持有',topic='持有策略'))
        proposed=dict(text='偏向短期持有',topic='持有策略')
        conflict=await f.post(path,proposed)
        self.assertTrue(conflict['requires_conflict_choice'])
        self.assertEqual(len(f.app.state.chat['detail'](s['id'])['memories']),1)
        # A concurrent edit forces a fresh review; the old signature cannot replace it.
        await f.post(path+'/'+old['memory']['id'],dict(text='偏向长期持有并先复查'))
        stale=await f.post(path,{**proposed,'conflict_action':'replace','conflict_signature':conflict['conflict_signature']})
        self.assertTrue(stale['requires_conflict_choice'])
        both=await f.post(path,{**proposed,'conflict_action':'keep_both','conflict_signature':stale['conflict_signature']})
        self.assertTrue(both['ok'])
        self.assertEqual(sum(m['status']=='confirmed' for m in f.app.state.chat['detail'](s['id'])['memories']),2)
        next_value=dict(text='先观察再决定持有周期',topic='持有策略')
        review=await f.post(path,next_value)
        saved=await f.post(path,{**next_value,'conflict_action':'replace','conflict_signature':review['conflict_signature']})
        self.assertTrue(saved['ok'])
        memories=f.app.state.chat['detail'](s['id'])['memories']
        self.assertEqual(sum(m['status']=='confirmed' for m in memories),1)
        self.assertEqual(sum(m['status']=='invalidated' for m in memories),2)
        self.assertTrue(all('用户确认' in m['invalidation_reason'] for m in memories if m['status']=='invalidated'))

    async def test_remember_confirmation_conflicts_remain_pending_until_explicit_choice(self):
        f=self.f;s=await f.new('security',security_key='SZ|stock|000001');f.next_calls=[]
        await f.post('/api/chat/sessions/'+s['id']+'/memories',dict(text='偏向长期持有',security_key=s['security_key'],topic='持有策略'))
        run=await f.done(await f.send(s,'偏向短期持有'))
        card=await f.app.state.chat['invoke'](s,'remember',dict(kind='preference',text='偏向短期持有',source_message_id=run['user_message_id'],topic='持有策略'),run['id'])
        path='/api/chat/sessions/'+s['id']+'/confirmations/'+card['confirmation_token']
        pending=await f.post(path,dict(accept=True,scope='global'))
        self.assertEqual(pending['status'],'pending')
        self.assertEqual(len(f.app.state.chat['detail'](s['id'])['memories']),1)
        result=await f.post(path,dict(accept=True,scope='global',conflict_action='replace',conflict_signature=pending['conflict_signature']))
        self.assertEqual(result['status'],'applied',result)
        again=await f.post(path,dict(accept=True))
        self.assertEqual(again['status'],'applied')
        memories=f.app.state.chat['detail'](s['id'])['memories']
        self.assertEqual(len(memories),2)
        new=next(m for m in memories if m['status']=='confirmed')
        self.assertEqual(new['security_key'],s['security_key'])


class Batch2MigrationTests(unittest.TestCase):
    def test_1203_migration_preserves_memory_and_account_and_backfills_search(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);create_app(root);path=root/'app.db'
            with closing(sqlite3.connect(path)) as c:
                drop_extensions(c);c.execute('PRAGMA user_version=1203')
                c.execute("INSERT INTO chat_sessions VALUES ('s','security','SZ|stock|000001','合成旧会话',NULL,'active',1,'now','now')")
                c.execute("INSERT INTO chat_messages VALUES ('m','s','user','汇顶科技退出讨论','completed',NULL,'now')")
                c.execute("INSERT INTO chat_memories VALUES ('old',NULL,'global','s','m','preference','旧偏好不得推断证券','confirmed','now',NULL,NULL)")
                c.execute("INSERT INTO settings VALUES ('legacy-marker','unchanged')");c.commit()
            original=path.read_bytes();result=prepare_candidate(path,root/'candidate.db')
            self.assertEqual(path.read_bytes(),original)
            with closing(sqlite3.connect(result['candidate'])) as c,closing(sqlite3.connect(result['rollback'])) as rollback:
                validate(c);self.assertEqual(rollback.execute('PRAGMA user_version').fetchone()[0],1203)
                self.assertEqual(c.execute('SELECT * FROM chat_memories').fetchall(),rollback.execute('SELECT * FROM chat_memories').fetchall())
                self.assertEqual(c.execute('SELECT * FROM settings').fetchall(),rollback.execute('SELECT * FROM settings').fetchall())
                self.assertFalse(c.execute('SELECT 1 FROM chat_memory_targets').fetchone())
                self.assertEqual(c.execute("SELECT message_id FROM chat_search_terms WHERE term='退出'").fetchone()[0],'m')
                c.execute('PRAGMA foreign_keys=ON');c.execute("DELETE FROM chat_sessions WHERE id='s'");c.commit()
                self.assertFalse(c.execute('SELECT 1 FROM chat_search_terms').fetchone())
                self.assertEqual(c.execute('SELECT count(*) FROM chat_memories').fetchone()[0],1)
            with patch('chat_index.backfill',side_effect=RuntimeError('injected index failure')):
                with self.assertRaises(RuntimeError):prepare_candidate(path,root/'broken.db')
            self.assertEqual(path.read_bytes(),original)
            self.assertFalse((root/'broken.db').exists())
            with closing(sqlite3.connect(root/'candidate.db')) as c:
                c.execute('DROP TRIGGER revision_chat_messages_insert')
                with self.assertRaisesRegex(ValueError,'revision_chat_messages_insert'):validate(c)
