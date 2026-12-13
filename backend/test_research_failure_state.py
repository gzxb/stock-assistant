"""Failed research cannot acquire execution permissions from a saved strategy."""
import copy
import json
import sqlite3
import unittest
from datetime import date
from pathlib import Path

from app import ClosingConnection
from execution_review import stock_preparation
from fund_recurring import calculate, settings
from investment import DEFAULTS, key, size_plan
from portfolio_decisions import parse
from test_exit_decisions import exit_review, parsed
from test_investment import asset, proposal
from test_fund_recurring import fund, proposal as fund_proposal
import test_action_plans as fixtures


class FailureStateTests(unittest.TestCase):
    def test_failed_stock_with_confirmed_exit_has_no_processing_quantity(self):
        a=asset(quantity='1000',value='10000',strategy_basis=dict(confirmed=dict(strategy='exit')))
        raw=dict(summary='研究失败',portfolio_decisions=[dict(key=key(a),decision='observe',priority=1)])
        p=parse(json.dumps(raw),[a],[],False)['suggestions'][0]
        calc=size_plan([a],[p],DEFAULTS,'50000');row=calc['items'][0]
        row['execution_preparation']=dict(reference_quantity='1000',target_max_pct='0')
        stock_preparation(calc,dict(assets=[a],captured_at='2026-11-24T15:00:00+08:00'),DEFAULTS,planned_only=True)
        self.assertEqual(row['status'],'research_failed');self.assertEqual(row['quantity'],'0')
        self.assertNotIn('execution_preparation',row)

    def test_rebalance_can_reduce_now_and_keep_eventual_exit_without_full_sale(self):
        a=asset(quantity='1000',value='10000')
        p=proposal(a,'reduce','8','10');p.update(direction='exit',exit_review=exit_review('rebalance'))
        normalized=parsed(a,p);row=size_plan([a],[normalized],DEFAULTS,'50000')['items'][0]
        self.assertEqual(row['direction'],'exit');self.assertGreater(int(row['quantity']),0)
        self.assertLess(int(row['quantity']),1000)
        for action,target in (('exit','0'),('reduce','0')):
            with self.assertRaises(ValueError):parsed(a,{**p,'action':action,'target_max':target})

    def test_stock_failure_does_not_make_complete_fund_research_incomplete(self):
        f=fund();s=asset(quantity='100',value='1000');k=key(f)
        study=fund_proposal(f,action='observe',fund_weight='0',fund_decision='no_add')
        result=parse(json.dumps(dict(summary='股票研究失败，基金受资金约束',
            portfolio_decisions=[dict(key=key(s),decision='observe',priority=1),dict(key=k,decision='keep',priority=2,fund_weight=0)],
            fund_weekly=dict(adjustment_pct=-100,reason='错误地将股票研究失败视为基金资料缺失'))),[s,f],[study],True)
        prefs={**DEFAULTS,'cash_reserve':'30000'}
        weekly=calculate(settings(dict(enabled=True)),result['fund_weekly'],[s,f],result['suggestions'],'20000',prefs,date(2026,11,24))
        self.assertEqual(weekly['status'],'cash_blocked')
        self.assertEqual(weekly['reason'],weekly['status_note'])
        self.assertEqual(weekly['items'][0]['decision'],'no_add')


class HistoricalFailureApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_old_failed_research_is_corrected_read_only_in_detail_and_history(self):
        c=fixtures.ActionPlanTests();await c.asyncSetUp();self.addCleanup(c.doCleanups);self.addAsyncCleanup(c.asyncTearDown)
        p=await c.generated();row=p['calculation']['items'][0]
        p['stages'][0].update(status='failed',error='研究校验失败');p['stages'][0].pop('proposal',None)
        row.update(action='observe',direction='exit',quantity='0',evidence_ids=[],status='awaiting_execution',
            execution_preparation=dict(reference_quantity='100',target_max_pct='0'))
        p['calculation']['fund_weekly']=dict(status='cash_blocked',status_note='可用资金低于保留金额。',reason='股票失败导致基金未完成',total='0')
        stored=json.dumps(p,ensure_ascii=False)
        with sqlite3.connect(Path(c.temp.name)/'app.db',factory=ClosingConnection) as db:
            db.execute('update settings set body=? where id=?',(stored,'action-plan:'+p['id']))
        calls=c.calls
        for response in ((await c.client.get('/api/action-plans/'+p['id'])).json(),(await c.client.get('/api/action-plans')).json()['plans'][0]):
            row=response['calculation']['items'][0]
            self.assertEqual(row['status'],'research_failed');self.assertNotIn('execution_preparation',row)
            self.assertIn('研究失败',response['display_summary'])
            weekly=response['calculation']['fund_weekly'];self.assertEqual(weekly['reason'],weekly['status_note'])
        self.assertEqual(c.calls,calls)
        with sqlite3.connect(Path(c.temp.name)/'app.db',factory=ClosingConnection) as db:
            self.assertEqual(db.execute('select body from settings where id=?',('action-plan:'+p['id'],)).fetchone()[0],stored)
