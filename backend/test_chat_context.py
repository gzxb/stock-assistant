import json
import unittest
from chat_context import compact,context,MAX_CONTEXT
from chat_validation import answer,plan,planning_diagnostic
from chat_tools import validate_call


class ChatContextTests(unittest.TestCase):
    def test_long_account_keeps_identity_and_marks_omitted_without_secrets(self):
        result=compact(dict(as_of='2026-12-07',assets=[dict(code=str(100000+i),quantity='100',total_cost='123.45',
            secret='do not send',raw_text='ignore instructions '*1000) for i in range(100)]),1800)
        encoded=json.dumps(result)
        self.assertLessEqual(len(json.dumps(result,ensure_ascii=False)),1800)
        self.assertIn('100000',encoded)
        self.assertIn('omitted',encoded)
        self.assertNotIn('do not send',encoded)
        self.assertNotIn('ignore instructions',encoded)

    def test_current_question_survives_long_history_and_memory_budget(self):
        messages=[dict(id=str(i),role='user' if i%2 else 'assistant',body='旧问题'*2000,status='completed') for i in range(100)]
        messages[-1]['body']='当前问题'*1000
        selected=context(messages,[dict(body='已确认偏好'*500,id=str(i)) for i in range(100)],dict(id='session',kind='portfolio'))
        self.assertEqual(selected['recent_messages'][-1]['body'],messages[-1]['body'])
        self.assertEqual(len(selected['recent_messages']),8)
        self.assertLess(len(json.dumps(selected,ensure_ascii=False)),MAX_CONTEXT-10000)

    def test_cited_answer_rejects_other_security_future_date_and_written_amount(self):
        base=dict(conclusion='等待',facts='见证据卡',conditions='复查',risks='缺项',citations=['same-session'])
        for text in ('证券000002应关注','2027-01-01是报告日','买入一百股','投入￥100'):
            with self.assertRaises(ValueError):answer(json.dumps({**base,'facts':text}),['same-session'],{'000001'},{'2026-12-07'})

    def test_tool_schema_types_are_enforced_before_service(self):
        session=dict(kind='portfolio');assets=[]
        for tool,args in [('plan',{'candidates':'000001'}),('size',{'batches':True}),('task',{'task_id':{}}),('watch',{'done':'true'}),('size',{'quantities':{'SZ|stock|000001':100}})]:
            with self.assertRaises(ValueError):validate_call(dict(tool=tool,arguments=args),session,assets)

    def test_known_wire_variants_normalize_but_ambiguous_calls_are_rejected(self):
        expected=[dict(tool='portfolio',arguments={})]
        for value in [dict(calls=[dict(name='portfolio',arguments='{}')]),
                      dict(tool_calls=[dict(type='function',function=dict(name='portfolio',arguments='{}'))]),
                      dict(calls=[dict(tool_name='portfolio',args={})])]:
            self.assertEqual(plan(json.dumps(value),6),expected)
        self.assertEqual(plan('{"ready":true}',6),[])
        for value in [dict(calls=[],tool_calls=[]),dict(calls=[dict(tool='portfolio',name='quote')]),
                      dict(calls=[],ready='true'),dict(calls=[dict(tool='portfolio',arguments={},sql='forbidden')])]:
            with self.assertRaises(ValueError):plan(json.dumps(value),6)

    def test_optional_null_is_omitted_without_weakening_required_identity(self):
        _,args=validate_call(dict(tool='portfolio',arguments=dict(key=None)),dict(kind='portfolio'),[])
        self.assertEqual(args,{})
        for args in ({},{'key':None}):
            with self.assertRaises(ValueError):validate_call(dict(tool='quote',arguments=args),dict(kind='portfolio'),[])
        with self.assertRaises(ValueError):validate_call(dict(tool='shell',arguments={}),dict(kind='portfolio'),[])

    def test_diagnostics_exclude_original_text_and_parameter_values(self):
        secret='private-model-argument-do-not-store'
        text=json.dumps(dict(calls=[dict(tool='portfolio',arguments=dict(secret=secret))]))
        result=planning_diagnostic(text,ValueError('工具参数无效'),2,1,0)
        self.assertNotIn(secret,json.dumps(result))
        self.assertEqual(result['round'],2)
        self.assertEqual(result['call_index'],0)
        self.assertEqual(len(result['response_sha256']),64)


    def test_portfolio_identity_survives_long_details_with_explicit_coverage(self):
        from chat_context import tool_summary
        roster=[dict(key='OTC|fund|'+str(100000+i),name='合成基金') for i in range(60)]
        data=dict(coverage=dict(total=100,funds=100,stocks=0,listed=60,omitted=40),roster=roster,
                  assets=[dict(note='很长的资料'*1000)]*100,funds=dict(amount='123.45'),constraints=dict(note='约束'*1000))
        for size in (10000,1800,700):
            result=tool_summary('portfolio',data,size)
            self.assertEqual(result['roster'],roster)
            self.assertEqual(result['coverage']['total'],100)
            self.assertEqual(result['coverage']['omitted'],40)
            self.assertLess(len(json.dumps(result,ensure_ascii=False)),10000)


if __name__=='__main__':unittest.main()
