"""Regression cases from the post-fix audit; only synthetic data and models."""
import asyncio
import json
import unittest
from datetime import timedelta
from unittest.mock import patch
import test_action_plans as fixtures
from business_state import quote_valid
from chat_allocation import fund_recommendation
from chat_calculations import calculate
from chat_context import tool_summary,model_payload,MAX_CONTEXT
from chat_facts import registry
from trading_calendar import TradingCalendar

AT='2026-11-04T10:00:00+08:00'


def plan(identity='p'):
    return dict(id=identity,status='completed',validity='valid',created_at=AT,
                execution_calculated_at=AT,calculation=dict(buy_spend='100',remaining_cash='900'),
                execution_calculation=dict(buy_spend='200',remaining_cash='800',combined_buy_budget='550',
                    fund_weekly=dict(status='allocated',total='350',execution_status='blocked',blocked_amount='350',
                        items=[dict(key='OTC|fund|'+str(i).zfill(6),amount=str(amount),
                                    execution=dict(status='blocked',note='暂停申购',checked_at=AT))
                               for i,amount in enumerate((100,200,50))])))


def output(name,result,evidence='e'):
    return dict(tool=name,status='completed',evidence_id=evidence,result=result)


class FollowupFactsTests(unittest.TestCase):
    def test_refresh_latest_amount_blocker_and_date_survive_two_compressions(self):
        p=plan();p['execution_calculated_at']='2026-11-04T10:01:00+08:00'
        p['stages']=[dict(result='长研究'*1000)]*12
        value=dict(task_id='plan:p',result=p,as_of=AT)
        for limit in (10000,700):value=tool_summary('refresh_plan',value,limit)
        facts=registry([output('refresh_plan',value)])
        spend=next(f for f in facts if f['label']=='方案预计买入支出')
        self.assertEqual(spend['value'],'200');self.assertEqual(spend['as_of'],'2026-11-04T10:01:00')
        self.assertEqual(value['fund_recommendation']['blocked_amount'],'350')
        self.assertEqual(value['fund_recommendation']['execution_status'],'blocked')
        p['validity']='review'
        self.assertEqual(registry([output('refresh_plan',dict(result=p,as_of=AT))]),[])

    def test_remaining_cash_rejects_same_spend_and_allows_new_fund_spend(self):
        facts=registry([output('report',dict(plan=plan()))])
        cash=next(f for f in facts if f['label']=='方案计算剩余资金')
        spend=next(f for f in facts if f['label']=='方案预计买入支出')
        with self.assertRaisesRegex(ValueError,'来源存在重叠'):
            calculate(dict(operation='budget',operands=[cash['id'],spend['id']]),facts,AT)
        fund=next(f for f in facts if f['security']=='OTC|fund|000000')
        result=calculate(dict(operation='budget',operands=[cash['id'],fund['id']]),facts,AT)
        self.assertEqual(result['values'][0]['value'],'700')
        derived=registry([output('calculate',result)])[0];derived['id']='F99'
        with self.assertRaises(ValueError):calculate(dict(operation='budget',operands=['F99',fund['id']]),facts+[derived],AT)

    def test_distinct_items_sum_but_total_item_and_combined_total_overlap(self):
        facts=registry([output('report',dict(plan=plan()))])
        items=[f for f in facts if f['label']=='有效方案基金建议投入，非已执行']
        summed=calculate(dict(operation='sum',operands=[f['id'] for f in items[:2]]),facts,AT)
        self.assertEqual(summed['values'][0]['value'],'300')
        derived=registry([output('calculate',summed,'sum')])[0];derived['id']='F99'
        self.assertEqual(calculate(dict(operation='sum',operands=['F99',items[2]['id']]),facts+[derived],AT)['values'][0]['value'],'350')
        for label in ('有效方案本周基金建议剩余投入，非已执行','方案含基金预计支出'):
            total=next(f for f in facts if f['label']==label)
            with self.assertRaises(ValueError):calculate(dict(operation='sum',operands=[total['id'],items[0]['id']]),facts,AT)

    def test_omitted_fund_items_still_overlap_total_on_reread(self):
        p=plan();summary=tool_summary('report',dict(plan=p),700)
        summary['fund_recommendation']['items']=[];summary['fund_recommendation']['omitted_items']=3
        facts=registry([output('report',summary,'short'),output('report',dict(plan=p),'full')])
        total=next(f for f in facts if f['evidence_id']=='short' and f['category']=='spending')
        item=next(f for f in facts if f['security']=='OTC|fund|000000')
        with self.assertRaises(ValueError):calculate(dict(operation='sum',operands=[total['id'],item['id']]),facts,AT)

    def test_preview_scope_survives_and_overlaps_whole_plan_spend(self):
        value=dict(task_id='plan:p',validity='valid',as_of=AT,
                   calculation_scope=dict(selected=['SZ|stock|000001'],budget='500',batches=2),
                   result=dict(selectable=False,note='条件尚未满足',calculation=dict(buy_spend='50',remaining_cash='950')))
        value=tool_summary('size',value,700)
        summary=value['plan_calculation']
        self.assertEqual(summary['scope'],'preview');self.assertFalse(summary['selectable'])
        self.assertEqual(summary['selection']['budget'],'500')
        unknown={k:v for k,v in value.items() if k not in ('plan_calculation','validity')}
        self.assertEqual(registry([output('size',unknown)]),[])
        facts=registry([output('size',value,'preview'),output('report',dict(plan=plan()),'full')])
        spends=[f for f in facts if f['label']=='方案预计买入支出']
        self.assertIn('局部试算',spends[0]['display'])
        with self.assertRaises(ValueError):calculate(dict(operation='sum',operands=[f['id'] for f in spends]),facts,AT)

    def test_many_long_reports_fit_whole_payload_preserving_totals_and_blockers(self):
        outputs=[]
        for i in range(24):
            p=plan('p'+str(i));weekly=p['execution_calculation']['fund_weekly']
            weekly.update(reason='基'*500,comparison_reason='比'*500,risk_reason='险'*500)
            weekly['items']=[dict(key='OTC|fund|'+str(j).zfill(6),amount='1000',reason='理'*220,note='备'*220,
                execution=dict(status='blocked',note='暂停申购'*50,checked_at=AT)) for j in range(12)]
            outputs.append(output('report',tool_summary('report',dict(plan=p),10000),'e'+str(i)))
        facts=registry(outputs)
        base=dict(recent_messages=[dict(body='问题'*1800)],available_securities=[dict(key='OTC|fund|'+str(i).zfill(6)) for i in range(60)])
        payload=model_payload(base,outputs,facts,{},dict(tools=[dict(description='工具说明'*100)]*12))
        self.assertLessEqual(len(json.dumps(payload,ensure_ascii=False)),MAX_CONTEXT)
        self.assertEqual(payload['verified_facts'],facts)
        for out in payload['tool_results']:
            weekly=out['result']['fund_recommendation']
            self.assertEqual(weekly['blocked_amount'],'350');self.assertEqual(weekly['execution_status'],'blocked')
            self.assertEqual(weekly['total'],'350')
            self.assertGreater(weekly['omitted_items'],0)
            self.assertIn('不能据此认定可执行',weekly['detail_note'])

    def test_common_quote_validator_rejects_nonpositive_and_nonfinite_price(self):
        now=fixtures.datetime(2026,11,4,10,0,tzinfo=fixtures.TZ);cal=TradingCalendar()
        for kind in ('stock','fund'):
            for price in ('-10','0','NaN','Infinity',None):
                quote=dict(price=price,unit_nav=price,source_time=AT,nav_date='2026-11-04')
                self.assertFalse(quote_valid(dict(kind=kind),quote,now,cal)[0])
            self.assertTrue(quote_valid(dict(kind=kind),dict(price='10',unit_nav='1',source_time=AT,nav_date='2026-11-04'),now,cal)[0])


class FollowupRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f=fixtures.ActionPlanTests();await self.f.asyncSetUp();self.addCleanup(self.f.doCleanups)

    async def asyncTearDown(self):await self.f.asyncTearDown()

    async def test_real_recheck_response_keeps_new_amount_through_chat_compression(self):
        f=self.f;p=await f.generated();f.now+=timedelta(minutes=1)
        with patch('app.stock_quote',side_effect=lambda code,market:dict(code=code,name='合成股份',price='10.5',source='模拟',source_time=f.now.isoformat())):
            refreshed=await f.post('action-plans/'+p['id']+'/recheck',{})
        self.assertNotEqual(refreshed['calculation']['buy_spend'],refreshed['execution_calculation']['buy_spend'])
        value=dict(task_id='plan:'+p['id'],result=refreshed,as_of=AT)
        for limit in (10000,700):value=tool_summary('refresh_plan',value,limit)
        facts=registry([output('refresh_plan',value)])
        self.assertEqual(next(f['value'] for f in facts if f['label']=='方案预计买入支出'),refreshed['execution_calculation']['buy_spend'])

    async def test_analysis_and_dashboard_reject_same_invalid_quote(self):
        import inspect
        f=self.f
        route=next(r.endpoint for r in f.app.routes if r.path=='/api/analysis' and 'POST' in r.methods)
        closed=lambda fn,name:inspect.getclosurevars(fn).nonlocals[name]
        collect=closed(closed(route,'run_analysis'),'collect_analysis_input');assets=closed(route,'analysis_assets')
        for price in ('-10','0','NaN','Infinity'):
            with patch('app.stock_quote',return_value=dict(code='000001',name='合成股份',price=price,source_time=AT)):
                evidence=await collect('probe','portfolio',None,*assets())
                dashboard=(await f.client.get('/api/dashboard?force=true')).json()
            self.assertFalse(evidence['assets'][0]['quote_usable'])
            self.assertIsNone(evidence['assets'][0]['market_value'])
            self.assertIsNone(dashboard['rows'][0]['market_value'])

    async def test_fund_report_pagination_returns_requested_item_with_blocker(self):
        f=self.f;s=await f.post('chat/sessions',dict(kind='portfolio'))
        route=next(r for r in f.app.routes if r.path=='/api/action-plans/{identity}' and 'GET' in r.methods)
        route.endpoint=lambda identity:plan(identity)
        result=await f.app.state.chat['invoke'](s,'report',dict(task_id='plan:synthetic',offset=1,limit=1),'audit')
        weekly=result['fund_recommendation']
        self.assertEqual(weekly['items'][0]['key'],'OTC|fund|000001')
        self.assertEqual(weekly['items'][0]['execution']['note'],'暂停申购')
        self.assertEqual(weekly['next_offset'],2);self.assertEqual(weekly['total_items'],3)
        self.assertEqual(weekly['total'],'350')
        value=tool_summary('report',result,1100)
        self.assertEqual(value['fund_recommendation']['items'][0]['key'],'OTC|fund|000001')

    async def test_multi_report_chat_finishes_with_bounded_payload_and_no_research(self):
        f=self.f;s=await f.post('chat/sessions',dict(kind='portfolio'))
        route=next(r for r in f.app.routes if r.path=='/api/action-plans/{identity}' and 'GET' in r.methods)
        def report(identity):
            p=plan(identity);weekly=p['execution_calculation']['fund_weekly']
            weekly.update(reason='基'*500,comparison_reason='比'*500,risk_reason='险'*500)
            weekly['items']=[dict(key='OTC|fund|'+str(j).zfill(6),amount='1000',reason='理'*220,note='备'*220,
                execution=dict(status='blocked',note='暂停申购'*50,checked_at=AT)) for j in range(12)]
            return p
        route.endpoint=report;payloads=[]
        async def model(config,messages):
            payload=json.loads(messages[-1]['content']);payloads.append(payload)
            self.assertLessEqual(len(messages[-1]['content']),MAX_CONTEXT)
            if 'tools' in payload:
                calls=[dict(tool='report',arguments=dict(task_id='plan:synthetic'+str(i))) for i in range(5)] if payload['round']==1 else []
                return json.dumps(dict(calls=calls)),'mock'
            return json.dumps(dict(conclusion='方案比较已完成',facts='建议金额仍受申购条件限制。',
                conditions='逐项核对执行限制',risks='不自动交易',citations=payload['valid_citations'])),'mock'
        with patch('app.request_analysis_model',model):
            run=await f.post('chat/sessions/'+s['id']+'/messages',dict(text='比较现有方案',request_id='multi-report-audit',mode='explain'))
            for _ in range(300):
                run=(await f.client.get('/api/chat/runs/'+run['id'])).json()
                if run['status'] not in ('queued','planning','executing','answering'):break
                await asyncio.sleep(.01)
        self.assertEqual(run['status'],'completed',run)
        self.assertEqual(run['budget']['research'],0)
        self.assertEqual(len(run['tools']),5)
        self.assertTrue(all(t['status']=='completed' for t in run['tools']))
        for result in payloads[-1]['tool_results']:
            weekly=result['result']['fund_recommendation']
            self.assertEqual(weekly['execution_status'],'blocked')
            self.assertEqual(weekly['blocked_amount'],'350')

    async def test_chat_sums_selected_funds_and_renders_program_amount(self):
        f=self.f;s=await f.post('chat/sessions',dict(kind='portfolio'))
        route=next(r for r in f.app.routes if r.path=='/api/action-plans/{identity}' and 'GET' in r.methods)
        route.endpoint=lambda identity:plan(identity)
        async def model(config,messages):
            payload=json.loads(messages[-1]['content'])
            if 'tools' in payload:
                if payload['round']==1:calls=[dict(tool='report',arguments=dict(task_id='plan:synthetic'))]
                elif payload['round']==2:
                    items=[f['id'] for f in payload['verified_facts'] if f['label']=='有效方案基金建议投入，非已执行'][:2]
                    calls=[dict(tool='calculate',arguments=dict(operation='sum',operands=items))]
                else:calls=[]
                return json.dumps(dict(calls=calls)),'mock'
            fact=next(f for f in payload['verified_facts'] if f['label']=='所选预计支出合计')
            return json.dumps(dict(conclusion='合计已核对',facts='所选建议合计[[fact:'+fact['id']+']]。',
                conditions='仍受申购限制',risks='不自动交易',citations=payload['valid_citations'])),'mock'
        with patch('app.request_analysis_model',model):
            run=await f.post('chat/sessions/'+s['id']+'/messages',dict(text='合计所选两只基金',request_id='fund-sum-audit',mode='explain'))
            for _ in range(300):
                run=(await f.client.get('/api/chat/runs/'+run['id'])).json()
                if run['status'] not in ('queued','planning','executing','answering'):break
                await asyncio.sleep(.01)
        self.assertEqual(run['status'],'completed',run)
        self.assertEqual(run['tools'][-1]['result_summary']['values'][0]['value'],'300')
        reply=json.loads(f.app.state.chat['detail'](s['id'])['messages'][-1]['body'])
        self.assertIn('300 元',reply['facts'])


if __name__=='__main__':unittest.main()
