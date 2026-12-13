import copy
import json
import sqlite3
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from app import ClosingConnection
from execution_review import subscription, fund_execution, price_changes, guarded, stock_preparation, previous_context, weekly_changes
from investment import DEFAULTS, key
from research import TZ
from test_investment import asset
import test_action_plans as fixtures


NOW=datetime(2026,11,5,14,0,tzinfo=TZ)


def public_rules(**changes):
    return dict(dict(status='available',retrieved_at=NOW.isoformat(),fields={'申购状态':'开放申购','申购起点':'10元','日累计申购限额':'无限额','定投状态':'不支持定投'}),**changes)


class ExecutionTests(unittest.TestCase):
    def test_public_rules_do_not_assume_personal_channel_or_automatic_investment(self):
        check=subscription(public_rules(),'500',NOW)
        self.assertEqual(check['status'],'public_checked')
        self.assertIn('个人渠道',check['note'])
        for fields in ({'申购状态':'开放申购'},{'申购状态':'开放申购','申购起点':'未知','日累计申购限额':'无限额'}):
            self.assertEqual(subscription(public_rules(fields=fields),'500',NOW)['status'],'pending')

    def test_stale_missing_future_and_failed_rules_are_pending(self):
        for changes in (dict(stale=True),dict(requires_current_confirmation=True),dict(status='unavailable'),dict(retrieved_at=None),
                dict(retrieved_at=(NOW-timedelta(days=1)).isoformat()),dict(retrieved_at=(NOW+timedelta(minutes=2)).isoformat()),dict(retrieved_at='2026-11-05T14:00:00')):
            self.assertEqual(subscription(public_rules(**changes),'500',NOW)['status'],'pending')

    def test_limits_minimum_and_paused_no_rerouting(self):
        def check(state='开放申购',minimum='10元',limit='无限额',planned='500'):
            return subscription(public_rules(fields={'申购状态':state,'申购起点':minimum,'日累计申购限额':limit}),planned,NOW)['status']
        self.assertEqual(check(state='暂停申购'),'blocked')
        self.assertEqual(check(minimum='1000元'),'blocked')
        self.assertEqual(check(limit='100元'),'blocked')
        self.assertEqual(check(limit='0.05万元'),'public_checked')
        self.assertEqual(check(limit='1亿元'),'public_checked')
        self.assertEqual(check(limit='0元'),'blocked')
        self.assertEqual(check(limit='未知'),'pending')

    def test_readiness_sums_do_not_change_plan_amounts(self):
        funds=[dict(market='OTC',kind='fund',code=str(i),subscription_rules=public_rules(**c)) for i,c in enumerate(({},dict(stale=True),dict(fields={'申购状态':'暂停申购'})))]
        weekly=dict(total='1500.00',items=[dict(key=key(a),amount='500.00') for a in funds])
        fund_execution(weekly,funds,NOW)
        self.assertEqual([weekly[k] for k in ('public_checked_amount','pending_amount','blocked_amount')],['500.00']*3)
        self.assertEqual(weekly['total'],'1500.00')
        fund_execution(weekly,funds,NOW,True)
        self.assertEqual(weekly['pending_amount'],'1500.00')

    def test_reference_exit_and_overweight_reduction_never_place_orders(self):
        a=asset(quantity='14800',value='96940');a.update(price='6.55',quote=dict(source_time=NOW.isoformat()))
        snap=dict(assets=[a],captured_at=NOW.isoformat())
        row=dict(key=key(a),action='observe',direction='reduce',quantity='0',target_max=None)
        calc=dict(reference_total='461488.13',items=[row])
        stock_preparation(calc,snap,DEFAULTS)
        self.assertEqual(row['execution_preparation']['reference_quantity'],'800')
        self.assertEqual(row['quantity'],'0')
        row.update(direction='exit');a.update(quantity='3300',sellable='3300')
        stock_preparation(calc,snap,DEFAULTS)
        self.assertEqual(row['execution_preparation']['reference_quantity'],'3300')
        a['sellable']='50';stock_preparation(calc,snap,DEFAULTS)
        self.assertEqual(row['execution_preparation']['reference_quantity'],'50')
        self.assertTrue(any('不足以一次' in s for s in row['execution_preparation']['checks']))
        a['quote_usable']=False;stock_preparation(calc,snap,DEFAULTS)
        self.assertIsNone(row['execution_preparation']['reference_quantity'])

    def test_within_cap_does_not_cancel_fundamental_reduction_or_invent_target(self):
        a=asset(quantity='100',value='1000');snap=dict(assets=[a],captured_at=NOW.isoformat())
        row=dict(key=key(a),action='observe',direction='reduce',quantity='0',target_max=None)
        stock_preparation(dict(reference_total='10000',items=[row]),snap,DEFAULTS)
        self.assertIsNone(row['execution_preparation']['reference_quantity'])
        self.assertIn('不能据此撤销',row['execution_preparation']['checks'][0])
        self.assertEqual(row['direction'],'reduce')

    def test_eventual_exit_never_expands_this_partial_sale(self):
        a=asset(quantity='24400',value='81008');a.update(price='3.32')
        row=dict(key=key(a),action='reduce',direction='exit',quantity='8000',target_max='12')
        calc=dict(reference_total='455625.28',items=[row]);snap=dict(assets=[a],captured_at=NOW.isoformat())
        stock_preparation(calc,snap,DEFAULTS)
        prep=row['execution_preparation']
        self.assertEqual((prep['direction'],prep['final_direction']),('reduce','exit'))
        self.assertEqual((prep['reference_quantity'],prep['target_max_pct']),('8000','12'))
        self.assertEqual(prep['reference_value'],'26560.00')
        self.assertEqual(row['quantity'],'8000')
        # Read-time repair uses the saved plan, including a deliberately smaller preview.
        row['quantity']='3000';stock_preparation(calc,snap,{**DEFAULTS,'single_limit':'5'},planned_only=True)
        self.assertEqual(row['execution_preparation']['reference_quantity'],'3000')
        self.assertEqual(row['execution_preparation']['target_max_pct'],'12')

    def test_waiting_exit_review_does_not_display_a_full_sale(self):
        a=asset(quantity='1000',value='10000')
        row=dict(key=key(a),action='observe',direction='exit',quantity='0',target_max='0',exit_review=dict(mode='observe'))
        calc=dict(reference_total='60000',items=[row]);snap=dict(assets=[a],captured_at=NOW.isoformat())
        stock_preparation(calc,snap,DEFAULTS)
        self.assertIsNone(row['execution_preparation']['reference_quantity'])
        self.assertIn('本次先等待',row['execution_preparation']['checks'][0])

    def test_material_quote_guard_keeps_exit_and_research_immutable(self):
        a=asset(quantity='100',value='1000');original=dict(assets=[a],captured_at=NOW.isoformat())
        new=copy.deepcopy(original);new['assets'][0].update(price='10.30',market_value='1030')
        changes=price_changes(original,new);self.assertTrue(changes['material'])
        p=[dict(key=key(a),action='exit',direction='exit')]
        self.assertEqual(guarded(p,{key(a)})[0],dict(key=key(a),action='observe',direction='exit'))
        self.assertEqual(p[0]['action'],'exit')
        new['assets'][0]['price']='10.29';self.assertFalse(price_changes(original,new)['material'])

    def test_same_week_changes_use_last_completed_not_execution_or_new_facts(self):
        prior=dict(id='a',status='completed',created_at=NOW.isoformat(),versions=dict(cash='a'),research_captured_at='old',
            calculation=dict(fund_weekly=dict(week='2026-11-02',total='500',items=[dict(key='fund1',name='基金一',amount='500')],reason='原建议')))
        self.assertIsNone(previous_context([prior],'new','2026-11-09'))
        incomplete=copy.deepcopy(prior);incomplete['calculation']['fund_weekly'].update(status='incomplete',reason='本周暂停',status_note='分配未完成')
        context=previous_context([incomplete],'new','2026-11-02')
        self.assertEqual((context['status'],context['reason']),('incomplete','分配未完成'))
        before=previous_context([dict(prior,status='failed'),prior],'new','2026-11-02')
        weekly=dict(total='500',items=[dict(key='fund2',name='基金二',amount='500')])
        diff=weekly_changes(before,weekly,dict(cash='b'),'重新权衡，不声称有新事实','new')
        self.assertTrue(diff['changed']);self.assertEqual(len(diff['items']),2)
        self.assertEqual(diff['input_changes'],['资金','研究资料采集时间（不代表事实一定变化）'])
        self.assertFalse(diff['reason_missing'])
        self.assertTrue(weekly_changes(before,weekly,dict(cash='a'),'','old')['reason_missing'])
        same=weekly_changes(before,prior['calculation']['fund_weekly'],dict(cash='a'),'','old')
        self.assertFalse(same['changed']);self.assertFalse(same['reason_missing'])


class ExecutionApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case=fixtures.ActionPlanTests()
        await self.case.asyncSetUp()
        self.addCleanup(self.case.doCleanups)
        self.addAsyncCleanup(self.case.asyncTearDown)

    async def test_saved_partial_exit_and_incomplete_fund_are_projected_without_writes(self):
        c=self.case;p=await c.generated();p['versions']['exit_decision']='exit-decisions-1'
        row=p['calculation']['items'][0]
        p['snapshot']['assets'][0].update(quantity='1000',sellable='1000',market_value='10000')
        row.update(action='reduce',direction='exit',quantity='500',target_min='4',target_max='5',
            execution_preparation=dict(direction='exit',reference_quantity='1000',target_max_pct='0'))
        p['summary']='基金本周暂停'
        p['calculation']['fund_weekly']=dict(status='incomplete',status_note='基金分配未完成，不代表建议暂停。',total='0')
        stored=json.dumps(p,ensure_ascii=False)
        with sqlite3.connect(Path(c.temp.name)/'app.db',factory=ClosingConnection) as db:
            db.execute('UPDATE settings SET body=? WHERE id=?',(stored,'action-plan:'+p['id']))
        before=(await c.client.get('/api/portfolio')).json();calls=c.calls
        with patch('app.request_analysis_model',side_effect=AssertionError('读取方案不能调用模型')):
            current=(await c.client.get('/api/action-plans/'+p['id'])).json()
            history=(await c.client.get('/api/action-plans')).json()['plans'][0]
        self.assertEqual(c.calls,calls);self.assertTrue(current['input_changed'])
        prep=current['calculation']['items'][0]['execution_preparation']
        self.assertEqual((prep['reference_quantity'],prep['direction'],prep['target_max_pct']),('500','reduce','5'))
        self.assertIn('分配未完成',current['display_summary']);self.assertNotIn('本周暂停',history['display_summary'])
        self.assertEqual(current['summary'],p['summary'])
        with sqlite3.connect(Path(c.temp.name)/'app.db',factory=ClosingConnection) as db:
            self.assertEqual(db.execute('SELECT body FROM settings WHERE id=?',('action-plan:'+p['id'],)).fetchone()[0],stored)
        self.assertEqual((await c.client.get('/api/portfolio')).json(),before)

    async def test_compatible_rule_update_can_refresh_without_promoting_old_research(self):
        c=self.case;p=await c.generated();calls=c.calls
        p['versions']['evidence_policy']='2026-11-05-decision-framework'
        p['versions'].pop('execution');p.pop('research_snapshot');p.pop('research_notices')
        p['notices']=['原研究生成时的行情提示']
        before=copy.deepcopy(p)
        with sqlite3.connect(Path(c.temp.name)/'app.db',factory=ClosingConnection) as db:
            db.execute('UPDATE settings SET body=? WHERE id=?',(json.dumps(p),'action-plan:'+p['id']))
        state=(await c.client.get('/api/action-plans/'+p['id'])).json()
        self.assertTrue(state['input_changed']);self.assertTrue(state['execution_refresh']['allowed'])
        self.assertTrue(state['execution_refresh']['requires_research'])
        self.assertIn('规则已更新',state['validity_note']);self.assertNotIn('持仓',state['validity_note'])
        with patch('app.stock_quote',return_value=dict(code='000001',price='10.10',source_time=c.now.isoformat())):
            refreshed=await c.post('action-plans/'+p['id']+'/recheck',{})
        self.assertEqual(c.calls,calls)
        self.assertEqual(refreshed['versions'],before['versions'])
        self.assertEqual(refreshed['snapshot'],before['snapshot'])
        self.assertEqual(refreshed['proposals'],before['proposals'])
        self.assertEqual(refreshed['summary'],before['summary'])
        self.assertEqual(refreshed['validity'],'review')
        calc=refreshed['execution_calculation']
        self.assertTrue(calc['research_review_required'])
        self.assertEqual(calc['reference_total'],'11010.00')
        self.assertEqual(calc['buy_spend'],'0.00')
        self.assertTrue(all(r['quantity']=='0' for r in calc['items']))
        self.assertTrue(any('暂不开放交易预演' in n for n in refreshed['notices']))
        self.assertNotIn('原研究生成时的行情提示',refreshed['notices'])
        self.assertEqual(refreshed['historical_notices'],before['notices'])
        rejected=await c.client.post('/api/action-plans/'+p['id']+'/preview',json=dict(selected=['SZ|stock|000001']),headers=c.headers)
        self.assertEqual(rejected.status_code,400)

    async def test_refresh_disabled_reasons_and_backend_guard_match(self):
        c=self.case;p=await c.generated()
        for field in ('ledger','cash','preferences','sellable','strategies','fund_recurring','framework','rules'):
            changed=copy.deepcopy(p);changed['versions'][field]='changed'
            with sqlite3.connect(Path(c.temp.name)/'app.db',factory=ClosingConnection) as db:
                db.execute('UPDATE settings SET body=? WHERE id=?',(json.dumps(changed),'action-plan:'+p['id']))
            current=(await c.client.get('/api/action-plans/'+p['id'])).json()
            self.assertFalse(current['execution_refresh']['allowed'],field)
            with patch('app.stock_quote',side_effect=AssertionError('必须在刷新前拦截')):
                response=await c.client.post('/api/action-plans/'+p['id']+'/recheck',json={},headers=c.headers)
            self.assertEqual(response.status_code,400)
            self.assertEqual(response.json()['detail'],current['execution_refresh']['note'])
        with sqlite3.connect(Path(c.temp.name)/'app.db',factory=ClosingConnection) as db:
            db.execute('UPDATE settings SET body=? WHERE id=?',(json.dumps(p),'action-plan:'+p['id']))
            db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('action-feedback:'+p['id'],json.dumps({'SZ|stock|000001':dict(state='submitted')})))
        current=(await c.client.get('/api/action-plans/'+p['id'])).json()
        self.assertFalse(current['execution_refresh']['allowed']);self.assertIn('待记账',current['execution_refresh']['note'])
        with sqlite3.connect(Path(c.temp.name)/'app.db',factory=ClosingConnection) as db:
            db.execute('DELETE FROM settings WHERE id=?',('action-feedback:'+p['id'],))
        c.now+=timedelta(days=1)
        current=(await c.client.get('/api/action-plans/'+p['id'])).json()
        self.assertFalse(current['execution_refresh']['allowed']);self.assertIn('跨交易日',current['execution_refresh']['note'])

    async def test_end_refresh_recalculates_after_long_model_without_more_calls(self):
        c=self.case;initial=c.now
        async def model(config,messages):
            result=await c.model(config,messages);c.now+=timedelta(minutes=5);return result
        def quote(code,market):
            return dict(code=code,price='10' if c.now==initial else '10.10',source_time=c.now.isoformat())
        with patch('app.request_analysis_model',model),patch('app.stock_quote',side_effect=quote) as quotes:
            p=await c.generated()
            self.assertEqual(c.calls,1);self.assertGreaterEqual(quotes.call_count,2)
            self.assertEqual(p['snapshot']['assets'][0]['price'],'10.10')
            self.assertEqual(p['research_snapshot']['assets'][0]['price'],'10')
            self.assertEqual(p['calculation']['reference_total'],'11010.00')
            self.assertEqual(p['calculation']['quote_refresh']['items'][0]['change_pct'],'1.00')
            self.assertEqual(p['validity'],'valid')

    async def test_recheck_does_not_call_model_rewrite_research_or_holdings(self):
        c=self.case;p=await c.generated();calls=c.calls
        before=(await c.client.get('/api/portfolio')).json()
        c.now+=timedelta(minutes=4)
        with patch('app.stock_quote',return_value=dict(code='000001',price='10.20',source_time=c.now.isoformat())):
            fresh=await c.post('action-plans/'+p['id']+'/recheck',{})
        self.assertEqual(c.calls,calls);self.assertEqual(fresh['summary'],p['summary'])
        self.assertEqual(fresh['snapshot'],p['snapshot'])
        self.assertEqual(fresh['execution_calculation']['reference_total'],'11020.00')
        self.assertEqual(fresh['validity'],'valid')
        self.assertEqual(before,(await c.client.get('/api/portfolio')).json())
        pv=await c.post('action-plans/'+p['id']+'/preview',dict(selected=['SZ|stock|000001']))
        await c.post('action-plans/'+p['id']+'/recheck',{})
        invalid=await c.client.post('/api/action-plans/'+p['id']+'/select',json=dict(token=pv['token']),headers=c.headers)
        self.assertEqual(invalid.status_code,400)
        await c.post('funds-estimate',dict(amount='9999'))
        response=await c.client.post('/api/action-plans/'+p['id']+'/recheck',json={},headers=c.headers)
        self.assertEqual(response.status_code,400)

    async def test_material_change_or_failed_quote_preserves_research_blocks_orders(self):
        c=self.case
        async def model(config,messages):
            result=await c.model(config,messages);c.now+=timedelta(minutes=4);return result
        initial=c.now
        with patch('app.request_analysis_model',model),patch('app.stock_quote',side_effect=lambda code,market:dict(code=code,price='10' if c.now==initial else '11',source_time=c.now.isoformat())):
            p=await c.generated()
        self.assertTrue(p['calculation']['quote_refresh']['material'])
        self.assertEqual(p['proposals'][0]['action'],'add')
        self.assertEqual(p['calculation']['buy_spend'],'0.00')
        with patch('app.stock_quote',side_effect=ValueError('offline')):
            c.now+=timedelta(minutes=1);fresh=await c.post('action-plans/'+p['id']+'/recheck',{})
        self.assertEqual(fresh['status'],'completed')
        self.assertIsNone(fresh['execution_calculation']['reference_total'])
        self.assertEqual(fresh['execution_calculation']['buy_spend'],'0.00')

    async def test_weekly_change_context_and_fresh_public_rules_rechecked_without_model(self):
        c=self.case
        await c.post('fund-positions',dict(positions=[dict(code='000471',name='测试基金',category='bond',units='100',total_cost='100')]))
        await c.post('fund-recurring',dict(enabled=True))
        payloads=[];adjustment='0'
        async def model(config,messages):
            payload=json.loads(messages[-1]['content'].rsplit('\n',1)[1]);payloads.append(payload)
            suggestions=[dict(key=a['key'],action='hold',priority=1,reason='本周配置依据',risks=[],invalidations=[],
                evidence_ids=[a['key']+(':fund_profile' if a['kind']=='fund' else ':financial_trends')],
                fund_weight='1' if a['kind']=='fund' else '0') for a in payload['assets']]
            return fixtures.model_result(payload,dict(summary='本周计划',suggestions=suggestions,fund_weekly=dict(adjustment_pct=adjustment,reason='保留资金',comparison_reason='比较同用途',risk_reason='对比现金',change_reason='重新权衡，未证明新事实变化'))),'mock'
        def research(name,*args):
            if name=='fund_rules':return public_rules(retrieved_at=c.now.isoformat())
            return dict(status='available') if name in ('fund_profile','financial_trends') else dict(status='unavailable')
        with patch('app.fund_quote',return_value=dict(code='000471',unit_nav='1',nav_date='2026-11-03')),patch('app.collect_research',side_effect=research),patch('app.request_analysis_model',model):
            p=await c.generated()
            self.assertEqual(p['calculation']['fund_weekly']['public_checked_amount'],'1000.00')
            self.assertTrue(all('previous_weekly_plan' not in a for a in payloads if a.get('scope')=='security'))
            adjustment='-50'
            repeat=await c.post('action-plans',dict(force=True));repeat=await c.wait(repeat['id'])
            self.assertEqual(repeat['status'],'completed',repeat.get('error'))
            self.assertEqual(payloads[-1]['previous_weekly_plan']['id'],p['id'])
            changes=repeat['calculation']['fund_weekly']['changes']
            self.assertTrue(changes['changed']);self.assertFalse(changes['reason_missing'])
            self.assertEqual(changes['current_total'],'500.00')
            calls=len(payloads)
            with patch('app.collect_research',return_value=public_rules(retrieved_at=c.now.isoformat(),stale=True)):
                rechecked=await c.post('action-plans/'+repeat['id']+'/recheck',{})
            self.assertEqual(len(payloads),calls)
            weekly=rechecked['execution_calculation']['fund_weekly']
            self.assertEqual(weekly['pending_amount'],'500.00')
            self.assertEqual(weekly['total'],'500.00')
            await c.post('fund-recurring',dict(enabled=True,allow_pause=False))
            changed=(await c.client.get('/api/action-plans/'+repeat['id'])).json()
            self.assertFalse(changed['execution_refresh']['allowed'])
            self.assertIn('允许本周暂停投入：开启 → 关闭',changed['execution_refresh']['note'])


if __name__=='__main__':unittest.main()
