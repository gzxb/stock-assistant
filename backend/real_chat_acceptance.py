"""Explicit, paid, synthetic-account acceptance; never runs in unittest discovery."""
import argparse
import asyncio
import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from model_errors import AnalysisRequestError
import httpx
import app as application
import chat_tools


async def verify(source_runtime,output,profile=None,max_calls=4):
    source=Path(source_runtime).resolve()/'app.db'
    # Only read the selected protected model record. Do not copy account tables.
    with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as c:
        row=c.execute('SELECT body FROM settings WHERE id=?',(profile or 'model',)).fetchone()
    if not row:raise ValueError('所选模型配置不存在')
    config=json.loads(row[0]);config.pop('label',None)
    calls=0
    failures=[]
    protocol_outputs=[]
    real_request=application.request_analysis_model
    async def bounded(config,messages):
        nonlocal calls
        if calls>=max_calls:raise ValueError('已达到本次人工验收的模型调用上限')
        calls+=1
        try:
            result=await real_request(config,messages)
            # This explicit fixture contains only synthetic data. Keep bounded
            # model plans for diagnosing protocol failures without account facts.
            if 'tools' in json.loads(messages[-1]['content']):
                protocol_outputs.append(dict(text=result[0][:18000],actual_model=result[1]))
            return result
        except Exception as exc:
            failures.append(dict(type=type(exc).__name__,message=str(exc) if isinstance(exc,AnalysisRequestError) else '调用未完成，未保存原始错误'))
            raise
    def quote(code,market):
        return dict(code=code,name='合成验收证券',price='10',previous_close='10',change_pct='0',source='人工验收合成数据',
                    source_time=application.shanghai_now().isoformat(),retrieved_at=application.shanghai_now().isoformat())
    catalog={k:v for k,v in chat_tools.TOOLS.items() if k in ('portfolio','history','alerts')}
    with tempfile.TemporaryDirectory(prefix='stock-chat-synthetic-') as folder, \
         patch('app.request_analysis_model',bounded),patch('app.stock_quote',quote), \
         patch.dict(chat_tools.TOOLS,catalog,clear=True):
        app=application.create_app(folder)
        # No lifespan -> no scheduled calls/calendar/public research monitors.
        with closing(sqlite3.connect(Path(folder)/'app.db')) as c:
            with c:c.execute("INSERT INTO settings VALUES ('model',?)",(json.dumps(config),))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://testserver',
                                     headers={'X-Stock-Client':'local-ui'}) as client:
            async def post(path,body):
                from test_write_support import prepare_write
                body=await prepare_write(client,path,body)
                response=await client.post('/api/'+path,json=body)
                if response.status_code!=200:raise ValueError('合成验收请求未通过应用校验')
                return response.json()
            p=await post('portfolio/preview',dict(date=application.shanghai_now().date().isoformat(),cash='0',positions=[
                dict(market='SZ',kind='stock',code='000001',name='合成验收证券',quantity='100',unit_cost='8')]))
            await post('portfolio/confirm',dict(token=p['token']))
            await post('funds-estimate',dict(amount='5000'))
            session=await post('chat/sessions',dict(kind='portfolio',title='合成账户真实模型验收'))
            run=await post('chat/sessions/'+session['id']+'/messages',dict(request_id='manual-real-model-acceptance',
                text='请查询这个合成账户当前持仓与策略，并说明有哪些研究资料缺失。只查询已有事实，不启动研究，不提出状态变更。金额数量请引用程序卡片。'))
            for _ in range(250):
                run=(await client.get('/api/chat/runs/'+run['id'])).json()
                if run['status'] not in ('queued','planning','executing','answering'):break
                await asyncio.sleep(1)
            detail=(await client.get('/api/chat/sessions/'+session['id'])).json()
            protocol_passed=run['status']=='completed' and any(t['tool_name']=='portfolio' and t['status']=='completed' for t in run['tools'])
            result=dict(status=run['status'],protocol_passed=protocol_passed,model=config['model'],model_calls=calls,usage='用量未知',
                synthetic_only=True,real_account_mutated=False,
                tool_names=[t['tool_name'] for t in run['tools']],
                replies=[dict(body=m['body'],actual_model=m['actual_model']) for m in detail['messages'] if m['role']=='assistant'],
                error=run.get('error'),failures=failures,synthetic_protocol_outputs=protocol_outputs,note='协议通过不等于投资质量通过；请人工阅读合成回答。')
            for handler in app.router.on_shutdown:await handler()
    target=Path(output);target.parent.mkdir(parents=True,exist_ok=True)
    target.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:result[k] for k in ('status','protocol_passed','model','model_calls','synthetic_only')},ensure_ascii=False))
    return result['protocol_passed']


def main():
    parser=argparse.ArgumentParser(description='显式授权后，以合成账户验证真实模型；最多四次付费调用，不复制真实持仓')
    parser.add_argument('--source-runtime',required=True)
    parser.add_argument('--output',required=True)
    parser.add_argument('--profile')
    parser.add_argument('--approve-paid-model',action='store_true')
    parser.add_argument('--max-calls',type=int,choices=range(1,5),default=4)
    args=parser.parse_args()
    if not args.approve_paid_model:parser.error('必须明确授权可能付费的真实模型调用；未读取配置、未调用模型')
    try:ok=asyncio.run(verify(args.source_runtime,args.output,args.profile,args.max_calls))
    except Exception:parser.exit(1,'真实验收未完成；未输出密钥或供应商原始错误体，请先检查配置与网络。\n')
    parser.exit(0 if ok else 1)


if __name__=='__main__':main()
