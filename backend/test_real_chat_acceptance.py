"""Paid acceptance harness itself is tested entirely with a mock model."""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from real_chat_acceptance import verify


class RealAcceptanceHarnessTests(unittest.IsolatedAsyncioTestCase):
    async def test_synthetic_only_and_bounded_protocol_recording(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'source';source.mkdir()
            with closing(sqlite3.connect(source/'app.db')) as c:
                with c:
                    c.execute('CREATE TABLE settings(id TEXT PRIMARY KEY,body TEXT)')
                    c.execute("INSERT INTO settings VALUES ('model',?)",(json.dumps(dict(model='mock',base_url='http://localhost:1',secret='')),))
                    c.execute("INSERT INTO settings VALUES ('private-marker','must not be sent')")
            before=(source/'app.db').read_bytes();captured=[]
            async def mock(config,messages):
                captured.append(messages)
                payload=json.loads(messages[-1]['content'])
                if 'tools' in payload:
                    return json.dumps(dict(calls=[dict(tool='portfolio',arguments={})] if payload['round']==1 else [])),'mock-real-fixture'
                return json.dumps(dict(conclusion='先核对',facts='见证据卡',conditions='复查',risks='资料缺失',citations=payload['valid_citations'])),'mock-real-fixture'
            output=root/'result.json'
            with patch('app.request_analysis_model',mock):
                self.assertTrue(await verify(source,output,max_calls=3))
            result=json.loads(output.read_text(encoding='utf-8'))
            self.assertEqual(result['model_calls'],3)
            self.assertTrue(result['protocol_passed'])
            self.assertEqual(len(result['synthetic_protocol_outputs']),2)
            self.assertEqual(before,(source/'app.db').read_bytes())
            self.assertNotIn('must not be sent',json.dumps(captured))
            self.assertNotIn('private-marker',json.dumps(captured))


if __name__=='__main__':unittest.main()
