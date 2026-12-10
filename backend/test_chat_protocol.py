"""Provider request contracts, explicit opt-in fallback and unchanged local permissions."""
import asyncio
import json
import re
import sqlite3
import unittest
from contextlib import closing
from unittest.mock import patch

import httpx
import app as application
from app import request_analysis_model as transport_request
import test_chat
from chat_protocol import contract, schema_for, response_format, explicitly_unsupported, StructuredUnsupported
from chat_tools import TOOLS,arguments_schema,validate_call
from model_errors import AnalysisRequestError


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f=test_chat.ChatTests();await self.f.asyncSetUp();self.addCleanup(self.f.doCleanups)

    async def asyncTearDown(self):await self.f.asyncTearDown()

    async def configure(self,mode='json_schema',fallback=False):
        return await self.f.post('/api/model',dict(base_url='http://localhost:9999/v1',model='mock',chat_output_mode=mode,chat_format_fallback=fallback))

    async def test_configuration_roundtrip_profiles_and_old_default(self):
        f=self.f
        self.assertEqual((await f.client.get('/api/model')).json()['chat_output_mode'],'compatible')
        selected=await self.configure(fallback=True)
        self.assertNotIn('secret',selected);self.assertTrue(selected['chat_format_fallback'])
        profile=(await f.post('/api/model-profiles/save',dict(label='严格配置')))[0]
        self.assertEqual(profile['chat_output_mode'],'json_schema')
        await self.configure('json_object')
        await f.post('/api/model-profiles/activate',dict(id=profile['id']))
        self.assertEqual((await f.client.get('/api/model')).json()['chat_output_mode'],'json_schema')
        # Missing protocol controls preserve settings only for the same model.
        same=await f.post('/api/model',dict(base_url='http://localhost:9999/v1',model='mock'))
        self.assertEqual(same['chat_output_mode'],'json_schema')
        switched=await f.post('/api/model',dict(base_url='http://localhost:9999/v1',model='another'))
        self.assertEqual(switched['chat_output_mode'],'compatible')
        for body in (dict(chat_output_mode='arbitrary'),dict(chat_format_fallback='true')):
            r=await f.client.post('/api/model',json=dict(base_url='http://localhost:9999/v1',model='mock',**body))
            self.assertEqual(r.status_code,400)

    def test_schema_is_closed_nullable_and_does_not_grant_cross_security_access(self):
        roster=[dict(key='SZ|stock|000001')]
        catalog=[dict(name=t.name,arguments_schema=arguments_schema(t)) for t in TOOLS.values()]
        schema=schema_for('planning',catalog,roster,12)
        def inspect(node):
            if isinstance(node,dict):
                if node.get('type')=='object':
                    self.assertIs(node.get('additionalProperties'),False)
                    self.assertEqual(set(node['properties']),set(node['required']))
                for v in node.values():inspect(v)
            elif isinstance(node,list):
                for v in node:inspect(v)
        inspect(schema);inspect(schema_for('answering',catalog,roster,12))
        size=next(s for s in schema['properties']['calls']['items']['anyOf'] if s['properties']['tool']['enum']==['size'])
        quantities=size['properties']['arguments']['properties']['quantities']['anyOf'][0]
        self.assertEqual(list(quantities['properties']),['SZ|stock|000001'])
        quote=next(s for s in schema['properties']['calls']['items']['anyOf'] if s['properties']['tool']['enum']==['quote'])
        self.assertEqual(quote['properties']['arguments']['properties']['key']['enum'],['SZ|stock|000001'])
        transactions=next(s for s in schema['properties']['calls']['items']['anyOf'] if s['properties']['tool']['enum']==['transactions'])
        historical_key=transactions['properties']['arguments']['properties']['key']['anyOf'][0]
        self.assertNotIn('enum',historical_key)
        self.assertTrue(re.fullmatch(historical_key['pattern'],'SZ|stock|000002'))
        self.assertFalse(re.fullmatch(historical_key['pattern'],'arbitrary-security'))
        sold=[dict(market='SZ',kind='stock',code='000002')]
        _,args=validate_call(dict(tool='transactions',arguments=dict(key='SZ|stock|000002')),dict(kind='portfolio'),sold)
        self.assertEqual(args['key'],'SZ|stock|000002')
        with self.assertRaises(ValueError):validate_call(dict(tool='transactions',arguments=args),dict(kind='security',security_key='SZ|stock|000001'),sold)
        self.assertEqual(schema_for('planning',[],[],12)['properties']['calls']['maxItems'],0)
        _,args=validate_call(dict(tool='size',arguments=dict(plan_id='x',selected=[],quantities={'SZ|stock|000001':None})),dict(kind='portfolio'),[])
        self.assertEqual(args['quantities'],{})
        with self.assertRaises(ValueError):validate_call(dict(tool='quote',arguments=dict(key='SZ|stock|000002')),dict(kind='security',security_key='SZ|stock|000001'),[dict(market='SZ',kind='stock',code='000001')])

    async def test_transport_format_and_nonchat_calls_remain_compatible(self):
        sent=[]
        class Client:
            def __init__(self,**kwargs):pass
            async def __aenter__(self):return self
            async def __aexit__(self,*args):pass
            async def post(self,url,**kwargs):
                sent.append(kwargs['json'])
                return httpx.Response(200,json=dict(model='actual',usage=dict(total_tokens=42),choices=[dict(finish_reason='stop',message=dict(content='{"ok":true}'))]))
        with patch('app.httpx.AsyncClient',Client):
            for mode in ('compatible','json_object','json_schema'):
                marker=contract.set(dict(mode=mode,stage='answering',schema=schema_for('answering',[],[],0)))
                try:await transport_request(dict(base_url='http://localhost:1',model='mock',secret=''),[dict(role='user',content='JSON')])
                finally:contract.reset(marker)
            await transport_request(dict(base_url='http://localhost:1',model='mock',secret='',chat_output_mode='json_schema'),[dict(role='user',content='research')])
        self.assertNotIn('response_format',sent[0]);self.assertEqual(sent[1]['response_format'],{'type':'json_object'})
        self.assertTrue(sent[2]['response_format']['json_schema']['strict']);self.assertNotIn('response_format',sent[3])

    async def test_strict_historical_ledger_query_keeps_local_membership_checks(self):
        f=self.f;await self.configure();s=await f.new()
        event=dict(date='2026-12-03',market='SZ',kind='stock',code='000003',name='合成已清仓',
            action='sell',quantity='100',amount='1000.01',fee='5.01',tax='0.01')
        with closing(sqlite3.connect(f.root/'app.db')) as c:
            c.execute('INSERT INTO transactions VALUES (?,?)',('historical-buy',json.dumps({**event,'action':'buy','date':'2026-12-02'})))
            c.execute('INSERT INTO transactions VALUES (?,?)',('historical-sold',json.dumps(event)));c.commit()
        original=f.patch.new;seen=[]
        async def model(config,messages):
            payload=json.loads(messages[-1]['content'])
            if 'tools' in payload:
                choices=contract.get()['schema']['properties']['calls']['items']['anyOf']
                entry=next(v for v in choices if v['properties']['tool']['enum']==['transactions'])
                spec=entry['properties']['arguments']['properties']['key']['anyOf'][0]
                self.assertTrue(re.fullmatch(spec['pattern'],'SZ|stock|000003'))
                seen.append(True)
            return await original(config,messages)
        f.next_calls=[dict(tool='transactions',arguments=dict(key='SZ|stock|000003'))]
        with patch('app.request_analysis_model',model):r=await f.done(await f.send(s))
        self.assertTrue(seen,r);self.assertEqual(r['status'],'completed',r)
        self.assertEqual(r['tools'][0]['result_summary']['total_records'],2)
        f.next_calls=[dict(tool='transactions',arguments=dict(key='SZ|stock|000004'))]
        denied=await f.done(await f.send(s,'未知证券应拒绝','unknown-ledger-security'))
        self.assertEqual(denied['status'],'failed');self.assertEqual(denied['tools'],[])
        with closing(sqlite3.connect(f.root/'app.db')) as c:
            self.assertEqual(c.execute('SELECT count(*) FROM transactions').fetchone()[0],2)

    async def test_transport_errors_never_resend_or_expose_provider_bodies(self):
        for status,error,unsupported in ((400,dict(param='response_format',code='unsupported_value'),True),(422,dict(param='response_format.type',code='not_supported'),True),(400,dict(param='response_format',code='invalid_json_schema'),False),(401,dict(param='response_format',code='unsupported_value'),False),(429,dict(param='response_format',code='unsupported_value'),False),(503,dict(param='response_format',code='unsupported_value'),False)):
            sent=[]
            class Client:
                def __init__(self,**kwargs):pass
                async def __aenter__(self):return self
                async def __aexit__(self,*args):pass
                async def post(self,*a,**kw):
                    sent.append(kw);return httpx.Response(status,json=dict(error=dict(**error,message='PRIVATE_PROVIDER_TOKEN')))
            marker=contract.set(dict(mode='json_schema',stage='answering',schema=schema_for('answering',[],[],0)))
            try:
                with patch('app.httpx.AsyncClient',Client):
                    with self.assertRaises(AnalysisRequestError) as raised:
                        await transport_request(dict(base_url='http://localhost:1',model='mock',secret=''),[])
                self.assertEqual(isinstance(raised.exception,StructuredUnsupported),unsupported)
                self.assertNotIn('PRIVATE_PROVIDER_TOKEN',str(raised.exception));self.assertEqual(len(sent),1)
            finally:contract.reset(marker)
        for payload in (dict(choices=[dict(finish_reason='stop',message=dict(refusal='PRIVATE_REFUSAL'))]),dict(choices=[dict(finish_reason='length',message=dict(content='{"partial":'))])):
            with self.assertRaises(AnalysisRequestError) as raised:application.extract_model_text(payload)
            self.assertNotIn('PRIVATE_REFUSAL',str(raised.exception))

    async def test_explicit_fallback_is_counted_once_and_does_not_mutate_profile(self):
        f=self.f;await self.configure(fallback=True);s=await f.new();original=f.patch.new;hints=[]
        async def model(config,messages):
            hint=contract.get();hints.append(hint)
            if hint:raise StructuredUnsupported()
            return await original(config,messages)
        with patch('app.request_analysis_model',model):run=await f.done(await f.send(s))
        self.assertEqual(run['status'],'completed',run);self.assertEqual(len(hints),4)
        self.assertEqual(run['budget']['model_calls'],4);self.assertTrue(hints[0]);self.assertTrue(all(h is None for h in hints[1:]))
        self.assertEqual(run['budget']['model_requests'][0]['status'],'unsupported_format')
        self.assertEqual(run['budget']['format_fallback']['from_mode'],'json_schema')
        self.assertEqual((await f.client.get('/api/model')).json()['chat_output_mode'],'json_schema')
        self.assertIsNone(contract.get())

    async def test_disabled_fallback_and_service_failures_send_once(self):
        f=self.f;await self.configure(fallback=False);s=await f.new()
        for i,error in enumerate((StructuredUnsupported(),AnalysisRequestError('HTTP 401'),AnalysisRequestError('HTTP 429',True),asyncio.TimeoutError())):
            if i:await self.configure(fallback=True)
            attempts=[]
            async def model(*args):attempts.append(True);raise error
            with patch('app.request_analysis_model',model):run=await f.done(await f.send(s,'测试失败','protocol-failure-'+str(i)))
            self.assertEqual(run['status'],'failed');self.assertEqual(len(attempts),1)
            self.assertEqual(run['budget']['model_calls'],1);self.assertNotIn('format_fallback',run['budget'])

    async def test_strict_catalog_matches_mode_and_still_validates_illegal_tools(self):
        f=self.f;await self.configure();s=await f.new();seen=[]
        async def model(config,messages):
            payload=json.loads(messages[-1]['content']);hint=contract.get();seen.append(hint)
            if 'tools' in payload:return json.dumps(dict(calls=[dict(tool='analyze',arguments={})],ready=True)),'mock'
            return json.dumps(dict(conclusion='未完成',facts='非法工具未执行',conditions='核对模式',risks='资料不足',citations=[])),'mock'
        with patch('app.request_analysis_model',model):run=await f.done(await f.post('/api/chat/sessions/'+s['id']+'/messages',dict(text='解释资料',request_id='strict-mode-check',mode='explain')))
        self.assertEqual(run['status'],'failed');self.assertEqual(run['tools'],[])
        choices=seen[0]['schema']['properties']['calls']['items']['anyOf']
        self.assertNotIn('analyze',[c['properties']['tool']['enum'][0] for c in choices])
        self.assertEqual(seen[-1]['stage'],'answering')

    async def test_connection_test_sends_selected_format_once_without_account(self):
        f=self.f;await self.configure();sent=[]
        class Client:
            def __init__(self,**kwargs):pass
            async def __aenter__(self):return self
            async def __aexit__(self,*args):pass
            async def post(self,*a,**kw):
                sent.append(kw['json']);return httpx.Response(200,json=dict(model='mock',choices=[dict(message=dict(content='{"ok":true}'))]))
        with patch('app.httpx.AsyncClient',Client):r=await f.post('/api/model/test',{})
        self.assertTrue(r['ok']);self.assertEqual(len(sent),1)
        self.assertEqual(sent[0]['response_format']['type'],'json_schema')
        self.assertNotIn('000001',json.dumps(sent));self.assertNotIn('portfolio',json.dumps(sent))
        with patch('app.httpx.AsyncClient',Client):
            await self.configure('json_object')
            r=await f.post('/api/model/test',{})
        self.assertTrue(r['ok']);self.assertEqual(sent[-1]['response_format']['type'],'json_object')

    async def test_concurrent_sessions_freeze_separate_protocols(self):
        f=self.f;await self.configure('json_schema');profile=(await f.post('/api/model-profiles/save',dict(label='严格')))[0]
        strict=await f.new('portfolio',temporary=True,model_profile_id=profile['id'])
        await self.configure('json_object');other=await f.new('portfolio',temporary=True)
        seen=[];original=f.patch.new
        async def model(config,messages):
            hint=contract.get();await asyncio.sleep(.01)
            self.assertEqual(contract.get(),hint)
            seen.append((config['chat_output_mode'],hint['mode']))
            return await original(config,messages)
        with patch('app.request_analysis_model',model):
            a,b=await asyncio.gather(f.send(strict,request_id='strict-concurrent'),f.send(other,request_id='object-concurrent'))
            results=await asyncio.gather(f.done(a),f.done(b))
        self.assertTrue(all(r['status']=='completed' for r in results),results)
        self.assertEqual(set(seen),{('json_schema','json_schema'),('json_object','json_object')})
        self.assertIsNone(contract.get())

    async def test_fallback_does_not_expand_total_model_budget(self):
        f=self.f;await self.configure(fallback=True);s=await f.new();attempts=[]
        async def model(config,messages):
            data=json.loads(messages[-1]['content']);attempts.append(contract.get())
            if contract.get():raise StructuredUnsupported()
            if 'tools' in data:
                count=min(1,data['remaining_calls'])
                return json.dumps(dict(calls=[dict(tool='portfolio',arguments={})]*count,ready=False)),'mock'
            return json.dumps(dict(conclusion='等待',facts='卡片为准',conditions='核对',risks='资料有限',citations=data['valid_citations'])),'mock'
        with patch('app.request_analysis_model',model):run=await f.done(await f.send(s))
        self.assertLessEqual(len(attempts),run['budget']['model_calls_limit'])
        self.assertEqual(len(attempts),run['budget']['model_calls'])
        self.assertEqual(sum(h is not None for h in attempts),1)
