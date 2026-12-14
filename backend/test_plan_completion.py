"""Frozen resumes, weekly execution and safe arithmetic previews."""
import asyncio
import copy
import json
import sqlite3
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from app import ClosingConnection, extract_model_text, create_app
from fund_recurring import calculate, settings
from investment import DEFAULTS, key, size_plan
from model_errors import AnalysisRequestError
from portfolio_decisions import parse
from test_fund_recurring import fund, proposal
from test_investment import asset, proposal as stock_proposal
import test_action_plans as fixtures


class CompactTests(unittest.TestCase):
    def test_inherit_research_and_prevent_permission_escalation(self):
        a=fund();p=proposal(a,fund_decision='invest');p.update(direction='hold')
        data=dict(summary='保留研究',portfolio_decisions=[dict(key=key(a),decision='keep',priority=2,fund_weight=10)],fund_weekly=dict(adjustment_pct=0,reason='基准'))
        result=parse(json.dumps(data),[a],[p],True)['suggestions'][0]
        for field in ('reason','evidence_ids','risks','invalidations'):self.assertEqual(result[field],p[field])
        bad=copy.deepcopy(data);bad['portfolio_decisions'][0]['evidence_ids']=['invented']
        with self.assertRaises(ValueError):parse(json.dumps(bad),[a],[p],True)
        with self.assertRaises(ValueError):parse(json.dumps(data),[a],[{**p,'fund_decision':'insufficient_data'}],True)
        with self.assertRaises(ValueError):parse(json.dumps(data),[a],[],True)
        data['portfolio_decisions'][0].update(decision='observe',fund_weight=0,portfolio_note='组合保留现金')
        result=parse(json.dumps(data),[a],[p],True)['suggestions'][0]
        self.assertEqual(result['action'],'observe');self.assertEqual(result['fund_weight'],'0')

    def test_finished_reason_rejects_even_parseable_truncated_json(self):
        for reason in ('length','max_tokens','content_filter'):
            with self.assertRaises(AnalysisRequestError):extract_model_text(dict(choices=[dict(finish_reason=reason,message=dict(content='{}'))]))
        self.assertEqual(extract_model_text(dict(choices=[dict(finish_reason='stop',message=dict(content='{}'))])),'{}')

    def test_weekly_execution_uses_total_budget_and_current_cash_once(self):
        a=fund();b=fund('000002');plan=settings(dict(enabled=True))
        def run(items,**kw):
            return calculate(plan,dict(adjustment_pct=0,reason='基准'),[a,b],[proposal(a),proposal(b)],'5000',DEFAULTS,date(2026,11,5),dict(items=items),**kw)
        result=run([dict(key=key(a),amount='600')])
        self.assertEqual(result['total'],'400.00');self.assertEqual(result['weekly_total'],'1000.00')
        amounts={r['key']:r['amount'] for r in result['items']}
        self.assertEqual(amounts[key(a)],'0.00');self.assertEqual(amounts[key(b)],'400.00')
        result=run([dict(key='OTC|fund|removed',amount='1200')])
        self.assertEqual(result['status'],'fulfilled');self.assertEqual(result['total'],'0.00')
        self.assertEqual(result['executed_total'],'1200.00')

    def test_confirmed_exit_cannot_be_overridden_by_add_proposal(self):
        a=asset(strategy_basis=dict(confirmed=dict(strategy='exit')))
        result=size_plan([a],[stock_proposal(a)],DEFAULTS,'10000')['items'][0]
        self.assertEqual(result['quantity'],'0');self.assertEqual(result['status'],'blocked')
        self.assertIn('已确认策略为退出',result['note'])


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case=fixtures.ActionPlanTests();await self.case.asyncSetUp()
        self.addCleanup(self.case.doCleanups);self.addAsyncCleanup(self.case.asyncTearDown)
        c=self.case
        await c.post('fund-positions',dict(positions=[dict(code='000471',name='测试基金',category='bond',units='100',total_cost='100')]))
        await c.post('fund-recurring',dict(enabled=True))
        self.calls=[];self.collects=0;self.fail_fund=False;self.fail_summary=False;self.delay_fund=None
        def research(name,*args):return dict(status='available') if name in ('fund_profile','financial_trends') else dict(status='unavailable')
        self.patches=[patch('app.fund_quote',return_value=dict(code='000471',unit_nav='1',nav_date='2026-11-03')),
                      patch('app.collect_research',side_effect=research),patch('app.request_analysis_model',self.model)]
        for p in self.patches:p.start();self.addCleanup(p.stop)

    async def model(self,config,messages):
        payload=json.loads(messages[1]['content'].rsplit('\n',1)[1]);stage='portfolio' if 'security_proposals' in payload else payload['assets'][0]['kind']
        self.calls.append(stage)
        if stage=='fund' and self.delay_fund:await self.delay_fund.wait()
        if (stage=='fund' and self.fail_fund) or (stage=='portfolio' and self.fail_summary):raise AnalysisRequestError('模拟服务不可用')
        rows=[]
        for a in payload['assets']:
            failed=a['key'] in payload.get('unavailable_security_keys',[])
            rows.append(dict(key=a['key'],action='observe' if failed else 'hold',priority=1,reason='冻结资料研究',risks=[],invalidations=[],
                evidence_ids=[] if failed else [a['key']+(':fund_profile' if a['kind']=='fund' else ':financial_trends')],fund_weight=0 if failed else 1))
        return fixtures.model_result(payload,dict(summary='紧凑组合',suggestions=rows,fund_weekly=dict(adjustment_pct=0,reason='基准',comparison_reason='比较',risk_reason='风险'))),'mock'

    async def test_failed_only_resume_preserves_success_and_freezes_collection(self):
        c=self.case;self.fail_fund=True
        p=await c.generated();self.assertTrue(p['resume']['failed']);before=len(self.calls)
        self.fail_fund=False
        with patch('app.collect_research',side_effect=AssertionError('续跑不得重新采集整套资料')):
            child=await c.post('action-plans/'+p['id']+'/retry',dict(mode='failed'));child=await c.wait(child['id'])
        self.assertEqual(child['status'],'completed',child.get('error'));self.assertEqual(self.calls[before:],['fund','portfolio'])
        self.assertEqual(child['parent_id'],p['id']);self.assertEqual(child['calculation']['fund_weekly']['total'],'1000.00')
        self.assertEqual((await c.client.get('/api/action-plans/'+p['id'])).json()['stages'],p['stages'])
        self.assertTrue(next(s for s in child['stages'] if s['key'].endswith('000001'))['resumed'])

    async def test_summary_retry_reuses_both_studies_after_restart(self):
        import httpx
        c=self.case;self.fail_summary=True
        p=await c.post('action-plans',{});p=await c.wait(p['id']);self.assertEqual(p['status'],'failed')
        self.fail_summary=False;before=len(self.calls)
        app=create_app(c.temp.name)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url='http://testserver') as client:
            r=await client.post('/api/action-plans/'+p['id']+'/retry',json=dict(mode='summary'),headers=c.headers)
            self.assertEqual(r.status_code,200,r.text);identity=r.json()['id']
            for _ in range(200):
                child=(await client.get('/api/action-plans/'+identity)).json()
                if child['status'] not in ('queued','collecting','analyzing'):break
                await asyncio.sleep(.01)
        self.assertEqual(child['status'],'completed',child.get('error'));self.assertEqual(self.calls[before:],['portfolio'])
        c.now+=timedelta(hours=3)
        r=await c.client.post('/api/action-plans/'+p['id']+'/retry',json=dict(mode='summary'),headers=c.headers)
        self.assertEqual(r.status_code,400);self.assertIn('超过2小时',r.json()['detail'])

    async def test_completed_stages_saved_before_other_security_finishes(self):
        c=self.case;self.delay_fund=asyncio.Event()
        p=await c.post('action-plans',{})
        for _ in range(200):
            live=(await c.client.get('/api/action-plans/'+p['id'])).json()
            if any(s['status']=='completed' for s in live.get('stages',[])):break
            await asyncio.sleep(.01)
        self.assertEqual(live['status'],'analyzing');self.assertTrue(any(s['status']=='completed' for s in live['stages']))
        try:
            await c.post('action-plans/'+p['id']+'/cancel',{});p=await c.wait(p['id'])
        finally:self.delay_fund.set()
        self.assertEqual(p['status'],'cancelled');self.delay_fund=None
        child=await c.post('action-plans/'+p['id']+'/retry',dict(mode='failed'));child=await c.wait(child['id'])
        self.assertEqual(child['status'],'completed',child.get('error'))
        self.assertEqual(self.calls.count('stock'),1)

    async def test_execution_edit_undo_revision_cash_and_no_ledger_mutation(self):
        c=self.case;p=await c.generated()
        before={k:(await c.client.get('/api/'+k)).json() for k in ('portfolio','transactions','fund-positions')}
        initial=(await c.client.get('/api/fund-execution')).json()['execution'];cash=(await c.client.get('/api/funds-estimate')).json()
        body=dict(week=initial['week'],expected_revision=0,items=[dict(key='OTC|fund|000471',amount='600')])
        saved=await c.post('fund-execution',body);self.assertEqual(saved['execution']['total'],'600.00')
        self.assertFalse((await c.client.get('/api/investment')).json()['cash']['confirmed'])
        self.assertFalse((await c.client.get('/api/funds-estimate')).json()['confirmed'])
        self.assertTrue((await c.client.get('/api/action-plans/'+p['id'])).json()['input_changed'])
        stale=await c.client.post('/api/fund-execution',json=body,headers=c.headers);self.assertEqual(stale.status_code,400)
        from test_write_support import protect_body
        stale_cash=await c.client.post('/api/funds-estimate',json=protect_body('funds-estimate',dict(amount='9400'),cash),headers=c.headers)
        self.assertEqual(stale_cash.status_code,400)
        await c.post('funds-estimate',dict(amount='9400'))
        self.assertTrue((await c.client.get('/api/investment')).json()['cash']['confirmed'])
        new=await c.generated();self.assertEqual(new['calculation']['fund_weekly']['total'],'400.00')
        self.assertEqual(new['calculation']['fund_weekly']['executed_total'],'600.00')
        for k,value in before.items():self.assertEqual((await c.client.get('/api/'+k)).json(),value)
        body.update(expected_revision=1,items=[]);undo=await c.post('fund-execution',body)
        self.assertEqual(undo['execution']['total'],'0.00');self.assertEqual(undo['execution']['revision'],2)
        self.assertFalse((await c.client.get('/api/funds-estimate')).json()['confirmed'])
        # No-op saves do not invalidate a newly confirmed cash value.
        await c.post('funds-estimate',dict(amount='10000'));body['expected_revision']=2
        await c.post('fund-execution',body);self.assertTrue((await c.client.get('/api/funds-estimate')).json()['confirmed'])
        with sqlite3.connect(Path(c.temp.name)/'app.db',factory=ClosingConnection) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM transactions").fetchone()[0],0)

    async def test_input_or_model_changes_block_resume(self):
        c=self.case;p=await c.generated()
        await c.post('model',dict(base_url='https://example.invalid/v1',model='changed'))
        r=await c.client.post('/api/action-plans/'+p['id']+'/retry',json=dict(mode='summary'),headers=c.headers)
        self.assertEqual(r.status_code,400);self.assertIn('模型配置',r.json()['detail'])

    async def test_old_missing_version_is_rule_update_not_execution_change(self):
        c=self.case;p=await c.generated()
        old=copy.deepcopy(p);old['versions'].pop('fund_execution')
        with sqlite3.connect(Path(c.temp.name)/'app.db',factory=ClosingConnection) as db:
            db.execute('UPDATE settings SET body=? WHERE id=?',(json.dumps(old),'action-plan:'+p['id']))
        current=(await c.client.get('/api/action-plans/'+p['id'])).json()
        self.assertIn('规则已更新',current['validity_note']);self.assertNotIn('本周基金执行金额',current['validity_note'])
        listed=(await c.client.get('/api/action-plans')).json()['plans'][0]
        self.assertEqual(listed['validity_note'],current['validity_note'])
        self.assertNotIn('evidence',listed);self.assertNotIn('snapshot',listed)

    async def test_finish_retry_reuses_parsed_summary_without_model_call(self):
        c=self.case
        with patch('action_plans.size_plan',side_effect=ValueError('模拟计算阶段失败')):
            p=await c.post('action-plans',{});p=await c.wait(p['id'])
        self.assertEqual(p['status'],'failed');self.assertTrue(p['resume']['finish']);calls=len(self.calls)
        with patch('app.request_analysis_model',side_effect=AssertionError('不得调用模型')):
            child=await c.post('action-plans/'+p['id']+'/retry',dict(mode='finish'));child=await c.wait(child['id'])
        self.assertEqual(child['status'],'completed',child.get('error'));self.assertEqual(len(self.calls),calls)

    async def test_removed_fund_execution_is_not_lost_by_other_edits(self):
        c=self.case;initial=(await c.client.get('/api/fund-execution')).json()['execution']
        await c.post('fund-execution',dict(week=initial['week'],expected_revision=0,items=[dict(key='OTC|fund|000471',amount='600')]))
        await c.post('fund-positions',dict(positions=[]))
        current=(await c.client.get('/api/fund-execution')).json()
        self.assertTrue(current['funds'][0]['inactive']);self.assertEqual(current['execution']['total'],'600.00')
        await c.post('fund-execution',dict(week=initial['week'],expected_revision=1,items=[dict(key='OTC|fund|000471',amount='600')]))
        self.assertEqual((await c.client.get('/api/fund-execution')).json()['execution']['total'],'600.00')


class PreviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_quantity_cap_and_invalid_lot_without_model_call(self):
        c=fixtures.ActionPlanTests();await c.asyncSetUp();self.addCleanup(c.doCleanups);self.addAsyncCleanup(c.asyncTearDown)
        p=await c.generated();calls=c.calls;k='SZ|stock|000001'
        pv=await c.post('action-plans/'+p['id']+'/preview',dict(selected=[k],quantities={k:'100'}))
        self.assertTrue(pv['selectable']);self.assertEqual(pv['calculation']['items'][0]['quantity'],'100')
        bad=await c.post('action-plans/'+p['id']+'/preview',dict(selected=[k],quantities={k:'101'}))
        self.assertFalse(bad['selectable']);self.assertNotIn('token',bad);self.assertEqual(c.calls,calls)
        r=await c.client.post('/api/action-plans/'+p['id']+'/preview',json=dict(selected=[k],quantities={k:'1000000'}),headers=c.headers)
        self.assertEqual(r.status_code,400)


if __name__=='__main__':unittest.main()
