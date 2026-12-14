"""Opt-in paid acceptance for v1.2; synthetic account, no research launches."""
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


async def verify_suite(source_runtime,output,profile=None,max_calls=16):
    source=(Path(source_runtime).resolve()/'app.db').as_uri()+'?mode=ro'
    with closing(sqlite3.connect(source,uri=True)) as c:
        row=c.execute('SELECT body FROM settings WHERE id=?',(profile or 'model',)).fetchone()
    if not row:raise ValueError('模型配置不存在')
    config=json.loads(row[0]);calls=0;simulate_failure=True;cases=[]
    real_request=application.request_analysis_model
    async def bounded(config,messages):
        nonlocal calls,simulate_failure
        payload=json.loads(messages[-1]['content'])
        if simulate_failure and 'tools' not in payload:
            simulate_failure=False
            raise AnalysisRequestError('合成验收模拟回答超时；尚未发送此回答请求',True)
        if calls>=max_calls:raise AnalysisRequestError('达到本次真实验收调用上限，未继续发送请求')
        calls+=1
        return await real_request(config,messages)
    def quote(code,market):return dict(code=code,name='合成股票',price='10',previous_close='10',change_pct='0',source='合成验收行情',source_time=application.shanghai_now().isoformat(),retrieved_at=application.shanghai_now().isoformat())
    def fund_quote(code):return dict(code=code,name='合成基金',unit_nav='1',nav_date=application.shanghai_now().date().isoformat(),source='合成验收净值')
    catalog={k:v for k,v in chat_tools.TOOLS.items() if k in ('portfolio','history','transactions','report','remember')}
    with tempfile.TemporaryDirectory(prefix='chat-v12-acceptance-') as folder,patch('app.request_analysis_model',bounded),patch('app.stock_quote',quote),patch('app.fund_quote',fund_quote),patch.dict(chat_tools.TOOLS,catalog,clear=True):
        app=application.create_app(folder)
        with closing(sqlite3.connect(Path(folder)/'app.db')) as c:
            c.execute("INSERT INTO settings VALUES ('model',?)",(json.dumps(config),));c.commit()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://testserver',headers={'X-Stock-Client':'local-ui'}) as client:
            async def post(route,data):
                from test_write_support import prepare_write
                data=await prepare_write(client,route,data)
                response=await client.post('/api/'+route,json=data)
                if response.status_code!=200:raise ValueError('合成请求未通过应用校验：'+route)
                return response.json()
            async def done(run):
                for _ in range(440):
                    run=(await client.get('/api/chat/runs/'+run['id'])).json()
                    if run['status'] not in ('queued','planning','executing','answering'):return run
                    await asyncio.sleep(1)
                raise ValueError('验收运行超时')
            async def ask(session,text,request_id,**extra):return await done(await post('chat/sessions/'+session['id']+'/messages',dict(text=text,request_id=request_id,**extra)))
            def record(name,run,passed):
                detail=app.state.chat['detail'](run['session_id'])
                cases.append(dict(name=name,passed=bool(passed),status=run['status'],tools=[t['tool_name'] for t in run['tools']],
                    model_calls_so_far=calls,error=run.get('error'),failure_details=run.get('failure_details'),
                    replies=[m['body'] for m in detail['messages'] if m['role']=='assistant'][-2:]))
                print(json.dumps(dict(case=name,passed=bool(passed),model_calls=calls)),flush=True)
            try:
                opening=await post('portfolio/preview',dict(date='2026-12-01',cash='10000',positions=[dict(market='SZ',kind='stock',code='000001',name='合成股票',quantity='100',unit_cost='8')]))
                await post('portfolio/confirm',dict(token=opening['token']))
                await post('fund-positions',dict(positions=[dict(code='00047'+str(i),name='合成基金'+str(i),units='100',total_cost='100',category='bond') for i in range(7)]))
                trade=await post('transactions/preview',dict(date='2026-12-02',market='SZ',kind='stock',code='000001',name='合成股票',action='buy',quantity='100',amount='1000.01',fee='5.01',tax='0.01'))
                await post('transactions/confirm',dict(token=trade['token']))
                await post('funds-estimate',dict(amount='5000'))
                s=await post('chat/sessions',dict(kind='portfolio'))
                failed=await ask(s,'请查询全部持仓，分别核对基金和股票总数，完整列出基金身份。只查询，不启动研究或修改状态。','suite-holdings-question')
                resumed=await done(await post('chat/runs/'+failed['id']+'/retry',dict(request_id='suite-holdings-resume')))
                original_portfolio=[t for t in failed['tools'] if t['tool_name']=='portfolio' and t['status']=='completed']
                record('seven_funds_and_answer_resume',resumed,resumed['status']=='completed' and original_portfolio and original_portfolio[0]['result_summary'].get('coverage',{}).get('funds')==7 and resumed['statistics']['reuse_hits']>0)
                ledger=await ask(s,'请查询已录入的交易流水，解释费用、税和资金变化；数值引用程序卡，不修改账本。','suite-ledger-question')
                record('ledger',ledger,ledger['status']=='completed' and any(t['tool_name']=='transactions' and t['status']=='completed' for t in ledger['tools']))
                await post('chat/sessions/'+s['id']+'/memories',dict(text='我偏向长期持有，减少频繁交易',scope='global'))
                other=await post('chat/sessions',dict(kind='temporary'))
                recalled=await ask(other,'我之前确认过的投资偏好是什么？只复述已确认偏好，不查询账户。','suite-global-memory')
                last=json.loads(app.state.chat['detail'](other['id'])['messages'][-1]['body'])
                record('global_memory',recalled,recalled['status']=='completed' and bool(last.get('context_sources',{}).get('memory_ids')) and '长期' in json.dumps(last,ensure_ascii=False))
                remember=await ask(other,'请记住：我每月复查一次投资计划。请生成保存确认卡。','suite-remember-confirmation')
                cards=[c for c in remember['confirmations'] if c['tool_name']=='remember' and c['status']=='pending']
                applied=False
                if cards:
                    confirmed=await post('chat/sessions/'+other['id']+'/confirmations/'+cards[0]['token'],dict(accept=True,scope='session'))
                    applied=confirmed['status']=='applied'
                record('memory_confirmation_scope',remember,remember['status']=='completed' and applied)
                # A local synthetic report tests answer-only explanation without launching research.
                reader=next(r for r in app.routes if getattr(r,'path',None)=='/api/analysis/{record_id}' and 'GET' in r.methods)
                reader.endpoint=lambda record_id:dict(id=record_id,status='completed',scope='portfolio',input={},result='合成研究只确认资料缺失，尚无可执行交易方向。',requested_at=application.shanghai_now().isoformat())
                explained=await ask(s,'解释这份报告的结论、缺项和复查条件。','suite-selected-report',report_task_id='analysis:synthetic-report',answer_only=True)
                record('selected_report_explanation',explained,explained['status']=='completed' and [t['tool_name'] for t in explained['tools']]==['report'])
            finally:
                for handler in app.router.on_shutdown:await handler()
    result=dict(passed=len(cases)==5 and all(c['passed'] for c in cases),model_calls=calls,max_calls=max_calls,synthetic_only=True,real_account_mutated=False,cases=cases,
        note='协议验收不代表投资收益或全部真实业务场景的质量保证；需人工阅读回答。')
    target=Path(output);target.parent.mkdir(parents=True,exist_ok=True);target.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return result


def main():
    parser=argparse.ArgumentParser(description='显式授权后运行v1.2合成场景真实模型验收，不启动研究')
    parser.add_argument('--source-runtime',required=True);parser.add_argument('--output',required=True)
    parser.add_argument('--profile');parser.add_argument('--max-calls',type=int,choices=range(1,17),default=16)
    parser.add_argument('--approve-paid-model',action='store_true');args=parser.parse_args()
    if not args.approve_paid_model:parser.error('需要明确授权可能产生费用的模型调用；未读取配置或发送请求')
    result=asyncio.run(verify_suite(args.source_runtime,args.output,args.profile,args.max_calls))
    print(json.dumps(dict(passed=result['passed'],model_calls=result['model_calls'],synthetic_only=True)))
    raise SystemExit(0 if result['passed'] else 1)


if __name__=='__main__':main()
