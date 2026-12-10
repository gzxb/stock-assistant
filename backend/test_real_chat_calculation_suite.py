"""The real acceptance harness itself only uses a mocked provider in tests."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
from real_chat_calculation_suite import verify_suite


class RealCalculationSuiteTests(unittest.IsolatedAsyncioTestCase):
    async def test_seven_scenarios_are_bounded_and_do_not_copy_source_account(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'source';source.mkdir();captured=[]
            with closing(sqlite3.connect(source/'app.db')) as c:
                c.execute('CREATE TABLE settings(id TEXT PRIMARY KEY,body TEXT)')
                c.execute("INSERT INTO settings VALUES ('model',?)",(json.dumps(dict(base_url='http://localhost:1',model='mock',secret='')),))
                c.execute("INSERT INTO settings VALUES ('private','NEVER_SEND_PRIVATE_SOURCE')");c.commit()
            original=(source/'app.db').read_bytes()
            async def model(config,messages):
                captured.append(messages);data=json.loads(messages[-1]['content'])
                text=next(m['body'] for m in reversed(data['context']['recent_messages']) if m['role']=='user')
                facts=data.get('verified_facts',[])
                def find(category,label=None,number=None):return next(f['id'] for f in facts if f.get('category')==category and (label is None or f['label']==label) and (number is None or f['value']==number))
                if 'tools' in data:
                    calls=[];round=data['round']
                    if data['context'].get('resume'):calls=[]
                    elif round==1:
                        if 'batch-missing' in text:calls=[dict(tool='report',arguments=dict(task_id='plan:batch-missing'))]
                        elif '两个方案' in text:calls=[dict(tool='report',arguments=dict(task_id='plan:batch-a')),dict(tool='report',arguments=dict(task_id='plan:batch-b'))]
                        elif 'budget' in text:calls=[dict(tool='portfolio',arguments={}),dict(tool='report',arguments=dict(task_id='plan:batch-a'))]
                        elif '保留持仓' in text:calls=[dict(tool='portfolio',arguments={}),dict(tool='quote',arguments=dict(key='SZ|stock|000001'))]
                        elif '刷新' in text:calls=[dict(tool='quote',arguments=dict(key='SZ|stock|000001'))]
                        else:calls=[dict(tool='portfolio',arguments={})]
                    elif round==2 and 'budget' in text:
                        calls=[dict(tool='calculate',arguments=dict(operation='budget',operands=[find('cash'),find('spending')]))]
                    elif round==2 and '两个方案' in text:
                        calls=[dict(tool='calculate',arguments=dict(operation='difference',operands=[find('spending',number='1000.11'),find('spending',number='900.01')])),dict(tool='calculate',arguments=dict(operation='difference',operands=[find('fees',number='5.01'),find('fees',number='3.00')]))]
                    return json.dumps(dict(calls=calls)),'mock'
                selected=[f for f in facts if f['label']=='预算缺口'] if 'budget' in text else [f for f in facts if f['label']=='左项减右项差额，非投资收益'] if '两个方案' in text else [f for f in facts if f.get('value') in ('1000.10','10.25')]
                return json.dumps(dict(conclusion='合成验收完成',facts='；'.join('[[fact:'+f['id']+']]' for f in selected) or '资料缺失，不猜测',conditions='核对后复查',risks='不等于投资收益',citations=data['valid_citations'])),'mock'
            with patch('app.request_analysis_model',model):result=await verify_suite(source,root/'result.json',max_calls=28)
            self.assertTrue(result['passed'],result)
            self.assertEqual(len(result['cases']),7)
            self.assertEqual(result['model_calls'],23)
            self.assertEqual(original,(source/'app.db').read_bytes())
            self.assertNotIn('NEVER_SEND_PRIVATE_SOURCE',json.dumps(captured))
            with patch('app.request_analysis_model',model):comparison=await verify_suite(source,root/'comparison.json',max_calls=4,only=['plan_comparison'])
            self.assertTrue(comparison['passed'],comparison)
            self.assertEqual(comparison['model_calls'],4)
            self.assertEqual([c['name'] for c in comparison['cases']],['plan_comparison'])
            self.assertEqual(len(comparison['responses']),4)
            for mode in ('json_schema','json_object'):
                with patch('app.request_analysis_model',model):protocol_result=await verify_suite(source,root/(mode+'.json'),max_calls=4,only=['numeric_reference','selected_report'],output_mode=mode)
                self.assertTrue(protocol_result['passed'],protocol_result)
                self.assertEqual(protocol_result['model_calls'],4)
                self.assertEqual(protocol_result['output_mode'],mode)
                self.assertEqual(original,(source/'app.db').read_bytes())
            with patch('app.request_analysis_model',model):limited=await verify_suite(source,root/'limited.json',max_calls=1)
            self.assertEqual(limited['model_calls'],1);self.assertFalse(limited['passed'])
