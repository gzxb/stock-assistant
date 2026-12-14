"""Explicitly paid, bounded first-batch acceptance on an isolated synthetic account."""
import argparse
import asyncio
import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx
import app as application
import chat_tools
from model_errors import AnalysisRequestError


CASE_NAMES=('numeric_reference','budget_shortfall','plan_comparison','selected_report','quote_refresh','partial_failure_resume','missing_data')


async def verify_suite(source_runtime,output,profile=None,max_calls=28,only=None,output_mode=None,format_fallback=False):
    if not 1<=max_calls<=28:raise ValueError('验收最多28次调用')
    expected=tuple(only or CASE_NAMES)
    if not expected or set(expected)-set(CASE_NAMES):raise ValueError('验收场景无效')
    path=Path(source_runtime).resolve()/'app.db'
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as c:
        row=c.execute('SELECT body FROM settings WHERE id=?',(profile or 'model',)).fetchone()
    if not row:raise ValueError('模型配置不存在')
    selected=json.loads(row[0])
    if output_mode is not None:
        from chat_protocol import settings as protocol_settings
        selected.update(protocol_settings(dict(chat_output_mode=output_mode,chat_format_fallback=format_fallback)))
    real_request=application.request_analysis_model;calls=0;cases=[];responses=[]
    target=Path(output);target.parent.mkdir(parents=True,exist_ok=True)
    def save():
        result=dict(passed=len(cases)==len(expected) and all(c['passed'] for c in cases),model_calls=calls,max_calls=max_calls,
                    synthetic_only=True,real_account_mutated=False,cases=cases,responses=responses,output_mode=selected.get('chat_output_mode','compatible'),
                    note='仅验证合成账户协议与确定性计算；仍需人工阅读，不证明投资效果。')
        target.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        return result
    async def bounded(config,messages):
        nonlocal calls
        if calls>=max_calls:raise AnalysisRequestError('达到本次验收调用上限，未继续发送请求')
        calls+=1
        response=await real_request(config,messages)
        responses.append(dict(call=calls,stage='planning' if 'tools' in json.loads(messages[-1]['content']) else 'answering',text=response[0],actual_model=response[1]))
        save()
        return response
    def quote(code,market):return dict(code=code,name='合成股票',price='10.25',previous_close='10',change_pct='2.5',source='合成离线行情',source_time=application.shanghai_now().isoformat())
    catalog={k:v for k,v in chat_tools.TOOLS.items() if k in ('portfolio','report','quote','calculate')}
    try:
        with tempfile.TemporaryDirectory(prefix='chat-calculation-acceptance-') as folder,patch('app.request_analysis_model',bounded),patch('app.stock_quote',quote),patch.dict(chat_tools.TOOLS,catalog,clear=True):
            app=application.create_app(folder)
            with closing(sqlite3.connect(Path(folder)/'app.db')) as c:
                c.execute("INSERT INTO settings VALUES ('model',?)",(json.dumps(selected),));c.commit()
            try:
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://testserver',headers={'X-Stock-Client':'local-ui'}) as client:
                    async def post(route,data):
                        from test_write_support import prepare_write
                        data=await prepare_write(client,route,data)
                        r=await client.post('/api/'+route,json=data)
                        if r.status_code!=200:raise ValueError('合成验收应用请求失败：'+route)
                        return r.json()
                    async def done(run):
                        for _ in range(440):
                            r=(await client.get('/api/chat/runs/'+run['id'])).json()
                            if r['status'] not in ('queued','planning','executing','answering'):return r
                            await asyncio.sleep(1)
                        raise ValueError('合成验收等待超时')
                    async def ask(text,name,mode='explain',**focus):
                        s=await post('chat/sessions',dict(kind='portfolio',temporary=True,title='合成验收 '+name))
                        return await done(await post('chat/sessions/'+s['id']+'/messages',dict(text=text,request_id='suite-'+name,mode=mode,**focus)))
                    def reply(run):return json.loads(app.state.chat['detail'](run['session_id'])['messages'][-1]['body'])
                    def calc_values(run):return [v['value'] for t in run['tools'] if t['tool_name']=='calculate' and t['status']=='completed' for v in t['result_summary'].get('values',[])]
                    def record(name,run,passed):
                        cases.append(dict(name=name,passed=bool(passed),status=run['status'],model_calls_so_far=calls,
                            error=run.get('error'),failure_details=run.get('failure_details'),reply=reply(run),
                            tools=[dict(name=t['tool_name'],status=t['status'],result=t['result_summary']) for t in run['tools']]))
                        save();print(json.dumps(dict(case=name,passed=bool(passed),model_calls=calls)),flush=True)
                    opening=await post('portfolio/preview',dict(date='2026-12-01',cash='10000',positions=[dict(market='SZ',kind='stock',code='000001',name='合成股票',quantity='100',unit_cost='8')]))
                    await post('portfolio/confirm',dict(token=opening['token']))
                    await post('funds-estimate',dict(amount='1000.10'))
                    plan_reader=next(r for r in app.routes if getattr(r,'path',None)=='/api/action-plans/{identity}' and 'GET' in r.methods)
                    def synthetic_plan(identity):
                        if identity not in ('batch-a','batch-b','batch-missing'):raise ValueError('合成方案不存在')
                        return dict(id=identity,status='completed',validity='stale' if identity=='batch-missing' else 'valid',
                            created_at=application.shanghai_now().isoformat(),stages=[],calculation={} if identity=='batch-missing' else
                            dict(buy_spend='1000.11' if identity=='batch-a' else '900.01',fees='5.01' if identity=='batch-a' else '3.00'),
                            summary='合成有效方案，仅用于验收计算' if identity!='batch-missing' else '历史方案已失效，缺少当前支出')
                    plan_reader.endpoint=synthetic_plan
                    analysis_reader=next(r for r in app.routes if getattr(r,'path',None)=='/api/analysis/{record_id}' and 'GET' in r.methods)
                    analysis_reader.endpoint=lambda record_id:dict(id=record_id,status='completed',scope='portfolio',input={},result='合成报告：资料不足，不能确定交易方向；只需解释，不启动研究。',requested_at=application.shanghai_now().isoformat())

                    if 'numeric_reference' in expected:
                        run=await ask('查询持仓和已登记可用资金，使用核验事实引用在正文准确给出可用资金。','numeric-reference')
                        record('numeric_reference',run,run['status']=='completed' and any(f.get('value')=='1000.10' for f in reply(run).get('verified_facts',[])))
                    if 'budget_shortfall' in expected:
                        run=await ask('读取当前可用资金和方案plan:batch-a，用程序budget计算预计支出后的剩余和缺口，用核验引用报告缺口；不启动研究。','budget-shortfall')
                        record('budget_shortfall',run,run['status']=='completed' and '0.01' in calc_values(run) and any(f.get('label')=='预算缺口' and f.get('value')=='0.01' for f in reply(run).get('verified_facts',[])))
                    if 'plan_comparison' in expected:
                        run=await ask('读取plan:batch-a和plan:batch-b两个方案，分别用程序计算A减B的预计支出差和费用差，并使用计算结果引用解释，不重新研究。','plan-comparison')
                        record('plan_comparison',run,run['status']=='completed' and all(v in calc_values(run) for v in ('100.10','2.01')) and len(reply(run).get('verified_facts',[]))>=2)
                    if 'selected_report' in expected:
                        run=await ask('只解释所选报告的缺项及复查条件，不启动研究或修改。','selected-report',report_task_id='analysis:batch-report',answer_only=True)
                        record('selected_report',run,run['status']=='completed' and [t['tool_name'] for t in run['tools']]==['report'])
                    if 'quote_refresh' in expected:
                        run=await ask('刷新SZ|stock|000001行情，使用核验引用给出来源报价；不启动研究。','quote-refresh',mode='refresh')
                        record('quote_refresh',run,run['status']=='completed' and any(t['tool_name']=='quote' and t['status']=='completed' for t in run['tools']) and any(f.get('value')=='10.25' for f in reply(run).get('verified_facts',[])))
                    if 'partial_failure_resume' in expected:
                        original_quote=app.state.chat_quote;failure=True
                        async def flaky(asset,force):
                            nonlocal failure
                            if failure:failure=False;raise ValueError('合成临时行情失败，请续跑')
                            return await original_quote(asset,force)
                        app.state.chat_quote=flaky
                        run=await ask('请查询当前持仓和刷新SZ|stock|000001行情；如有失败保留持仓，不重复尝试刷新，等待我点击续跑。','partial-resume',mode='refresh')
                        initial_failed=run['status']=='failed' and any(t['tool_name']=='portfolio' and t['status']=='completed' for t in run['tools'])
                        resumed=await done(await post('chat/runs/'+run['id']+'/retry',dict(request_id='suite-resume-partial')))
                        record('partial_failure_resume',resumed,initial_failed and resumed['status']=='completed' and resumed['statistics']['reuse_hits']>0 and any(t['tool_name']=='quote' and t['status']=='completed' for t in resumed['tools']))
                    if 'missing_data' in expected:
                        run=await ask('读取plan:batch-missing并核对当前预算缺口；方案资料缺失或失效时说明无法计算，不猜测支出，不启动研究。','missing-data')
                        record('missing_data',run,run['status']=='completed' and not calc_values(run) and not any(f.get('label')=='预算缺口' for f in reply(run).get('verified_facts',[])) and any(t['tool_name']=='report' for t in run['tools']))
            finally:
                for handler in app.router.on_shutdown:await handler()
    finally:result=save()
    return result


def main():
    parser=argparse.ArgumentParser(description='第一批七场景合成账户真实模型验收')
    parser.add_argument('--source-runtime',required=True);parser.add_argument('--output',required=True)
    parser.add_argument('--only',nargs='+',choices=CASE_NAMES);parser.add_argument('--profile');parser.add_argument('--max-calls',type=int,choices=range(1,29),default=28)
    parser.add_argument('--output-mode',choices=('compatible','json_object','json_schema'));parser.add_argument('--format-fallback',action='store_true')
    parser.add_argument('--approve-paid-model',action='store_true');args=parser.parse_args()
    if not args.approve_paid_model:parser.error('需明确授权付费模型调用；未读取配置或发送请求')
    result=asyncio.run(verify_suite(args.source_runtime,args.output,args.profile,args.max_calls,args.only,args.output_mode,args.format_fallback))
    print(json.dumps(dict(passed=result['passed'],model_calls=result['model_calls'])))
    raise SystemExit(0 if result['passed'] else 1)


if __name__=='__main__':main()
