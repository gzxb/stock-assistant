"""The paid multi-scenario harness is verified entirely with a mock model."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
from real_chat_suite import verify_suite


class RealSuiteTests(unittest.IsolatedAsyncioTestCase):
    async def test_five_scenarios_are_synthetic_and_bounded(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'source';source.mkdir();captured=[]
            with closing(sqlite3.connect(source/'app.db')) as c:
                c.execute('CREATE TABLE settings(id TEXT PRIMARY KEY,body TEXT)')
                c.execute("INSERT INTO settings VALUES ('model',?)",(json.dumps(dict(base_url='http://localhost:1',model='mock',secret='')),))
                c.execute("INSERT INTO settings VALUES ('private','NEVER_SEND_SOURCE_DATA')");c.commit()
            original=(source/'app.db').read_bytes()
            async def model(config,messages):
                captured.append(messages)
                payload=json.loads(messages[-1]['content']);recent=payload['context']['recent_messages']
                user=next(m for m in reversed(recent) if m['role']=='user');text=user['body']
                if 'tools' in payload:
                    calls=[]
                    if payload['round']==1:
                        if '全部持仓' in text:calls=[dict(tool='portfolio',arguments={})]
                        elif '交易流水' in text:calls=[dict(tool='transactions',arguments={})]
                        elif '请记住' in text:calls=[dict(tool='remember',arguments=dict(kind='preference',text='我每月复查一次投资计划',source_message_id=user['id']))]
                    return json.dumps(dict(calls=calls)),'mock'
                return json.dumps(dict(conclusion='偏向长期持有，等待核对',facts='以本轮证据与确认偏好为准。',conditions='复查条件变化。',risks='资料仍可能缺失。',citations=payload['valid_citations'])),'mock'
            with patch('app.request_analysis_model',model):
                result=await verify_suite(source,root/'result.json',max_calls=12)
            self.assertTrue(result['passed'],result)
            self.assertEqual(result['model_calls'],12)
            self.assertEqual(len(result['cases']),5)
            self.assertEqual(original,(source/'app.db').read_bytes())
            self.assertNotIn('NEVER_SEND_SOURCE_DATA',json.dumps(captured))
