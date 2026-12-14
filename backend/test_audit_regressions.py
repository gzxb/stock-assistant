"""F01-F08: fixed review contracts over temporary accounts and simulated model inputs."""
import asyncio
import copy
import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

import test_action_plans as fixtures
from app import ClosingConnection, create_app
from analysis_pipeline import analyze
from decision_framework import build as framework
from investment import DEFAULTS
from review_evidence import from_assets
from test_workbench import sample

KEY = 'SZ|stock|000001'
OTHER = 'OTC|fund|000471'


class AuditRegressions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = fixtures.ActionPlanTests()
        await self.f.asyncSetUp()
        self.addCleanup(self.f.doCleanups)
        self.asset = dict(market='SZ', kind='stock', code='000001', name='synthetic', quantity='100')

    async def asyncTearDown(self):
        await self.f.asyncTearDown()

    async def raw(self, path, body):
        return await self.f.client.post('/api/' + path, json=body, headers=self.f.headers)

    def save(self, identity, stamp, value='80', asset=None, strategy='swing'):
        asset = asset or self.asset
        facts = {kind: dict(period='2026-09-30', published='2026-10-30', values={'profit': value})
                 for kind in ('financial', 'allocation')}
        body = dict(captured_at=stamp, assets=[asset], review_facts={KEY: facts},
                    analysis_pipeline=dict(stages=[dict(id='security', asset=asset, assessment=sample(strategy),
                        status='completed', finished_at=stamp)]))
        with sqlite3.connect(Path(self.f.temp.name) / 'app.db', factory=ClosingConnection) as c:
            c.execute("INSERT INTO analyses(id,status,scope,requested_at,model,base_url,input_json) VALUES (?,'completed','security',?,'mock','https://example.invalid',?)",
                      (identity, stamp, json.dumps(body)))

    async def track(self):
        self.save('origin', '2026-11-01T09:00:00+08:00', '100')
        return await self.f.post('thesis-reviews', dict(key=KEY, source=dict(kind='analysis', id='origin'),
            trigger='check report', next_step='check disclosure', review_on='2026-11-11'))

    async def test_f01_stale_cash_is_rejected_without_losing_newer_confirmation(self):
        old = (await self.f.client.get('/api/funds-estimate')).json()
        preconditions = {'expected_' + name + '_version': old.get('current_' + name + '_version')
                         for name in ('cash', 'transaction', 'fund_execution')}
        newer = await self.f.post('funds-estimate', dict(amount='1000', **preconditions))
        stale = await self.raw('funds-estimate', dict(amount='9500', **preconditions))
        self.assertEqual(stale.status_code, 400, stale.text)
        self.assertEqual((await self.f.client.get('/api/funds-estimate')).json(), newer)
        self.assertTrue(newer['confirmed'])
        missing = await self.raw('funds-estimate', dict(amount='9500'))
        self.assertEqual(missing.status_code, 400)

    async def test_f02_old_quick_and_full_review_do_not_confirm_new_quantity(self):
        track = await self.track()
        old = (await self.f.client.get('/api/thesis-reviews')).json()['holding_quantities'][KEY]
        trade = await self.f.post('transactions/preview', dict(date='2026-11-04', market='SZ', kind='stock',
            code='000001', action='buy', quantity='100', amount='1000', fee='0', tax='0'))
        await self.f.post('transactions/confirm', dict(token=trade['token']))
        for quick in (True, False):
            with self.subTest(quick=quick):
                response = await self.raw('thesis-reviews/' + track['id'] + '/record', dict(quick=quick,
                    revision=0, expected_quantity=old, outcome='wait',
                    reviewed_events=[], review_on='2026-11-11', trigger='check', next_step='wait',
                    evidence='observed old holdings', conclusion='wait'))
                self.assertEqual(response.status_code, 400, response.text)
                saved = (await self.f.client.get('/api/thesis-reviews')).json()['tracks'][0]
                self.assertEqual(saved['revision'], 0)
                self.assertEqual(saved['reviews'], [])
        current = (await self.f.client.get('/api/thesis-reviews')).json()['holding_quantities'][KEY]
        saved = await self.f.post('thesis-reviews/' + track['id'] + '/record', dict(quick=True, revision=0,
            expected_quantity=current, outcome='wait', reviewed_events=[], review_on='2026-11-11'))
        self.assertEqual(saved['last_quantity'], '200')

    async def test_f02_legacy_review_without_observation_preserves_quantity_baseline(self):
        track = await self.track()
        trade = await self.f.post('transactions/preview', dict(date='2026-11-04', market='SZ', kind='stock',
            code='000001', action='buy', quantity='100', amount='1000', fee='0', tax='0'))
        await self.f.post('transactions/confirm', dict(token=trade['token']))
        saved = await self.f.post('thesis-reviews/' + track['id'] + '/record', dict(quick=True, revision=0,
            outcome='wait', reviewed_events=[], review_on='2026-11-11'))
        self.assertEqual(saved.get('last_quantity', saved['origin']['quantity']), '100')
        queue = (await self.f.client.get('/api/dashboard/reviews')).json()['review_queue']['theses']
        self.assertTrue(queue[0]['holding_changed'])

    async def test_f03_security_model_input_excludes_unrelated_plan(self):
        await self.f.generated()
        await self.f.post('fund-positions', dict(positions=[dict(code='000471', name='synthetic fund',
            category='bond', units='100', total_cost='100')]))
        payloads = []
        async def capture(config, messages):
            payloads.append(json.loads(messages[-1]['content'].rsplit('\n', 1)[-1]))
            return json.dumps(sample('defensive')), 'mock'
        with patch('app.fund_quote', return_value=dict(code='000471', unit_nav='1', nav_date='2026-11-03')), patch('app.request_analysis_model', side_effect=capture):
            run = await self.f.post('analysis', dict(scope='security', security=dict(market='OTC', kind='fund', code='000471')))
            for _ in range(300):
                result = (await self.f.client.get('/api/analysis/' + run['id'])).json()
                if result['status'] not in ('queued', 'collecting', 'analyzing'):
                    break
                await asyncio.sleep(.01)
            self.assertEqual(result['status'], 'completed', result.get('error'))
        self.assertEqual(len(payloads), 1)
        self.assertEqual([a['code'] for a in payloads[0]['assets']], ['000471'])
        self.assertNotIn(KEY, json.dumps(payloads[0].get('operation_context')))
        self.assertNotIn(KEY, json.dumps(result['input'].get('operation_context')))

    async def test_f03_quick_path_has_same_context_boundary(self):
        payloads = []
        async def capture(config, messages):
            payloads.append(json.loads(messages[-1]['content'].rsplit('\n', 1)[-1]))
            return json.dumps(sample()), 'mock'
        snapshot = dict(captured_at='2026-11-04', assets=[self.asset], analysis_memory=dict(mode='quick'),
            operation_context=dict(recent=[dict(key=OTHER)]))
        await analyze(snapshot, {}, '', '', capture, lambda e: None)
        self.assertNotIn(OTHER, json.dumps(payloads[0].get('operation_context')))
        for mode in ('quick','full'):
            payloads.clear()
            snapshot.update(scope='portfolio',analysis_memory=dict(mode=mode))
            await analyze(snapshot, {}, '', '', capture, lambda e: None)
            self.assertIn(OTHER,json.dumps(payloads[0]['operation_context']))

    async def test_f04_stale_strategy_and_missing_revision_rejected(self):
        old = (await self.f.client.get('/api/holding-strategies')).json()
        changed = copy.deepcopy(old)
        changed[0].update(strategy='exit', note='new decision')
        newer = await self.f.post('holding-strategies', dict(plans=changed))
        stale = await self.raw('holding-strategies', dict(plans=old))
        self.assertEqual(stale.status_code, 400, stale.text)
        self.assertEqual((await self.f.client.get('/api/holding-strategies')).json(), newer)
        missing = copy.deepcopy(newer)
        missing[0].pop('revision', None)
        self.assertEqual((await self.raw('holding-strategies', dict(plans=missing))).status_code, 400)

    async def test_f04_stale_empty_alert_list_cannot_delete_new_rule(self):
        old = (await self.f.client.get('/api/alerts')).json()
        rule = dict(market='SZ', kind='stock', code='000001', direction='above', threshold='11', enabled=True)
        newer = await self.f.post('alerts/rules', dict(rules=[rule]))
        response = await self.raw('alerts/rules', dict(rules=[], expected_version=old.get('rules_version')))
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual((await self.f.client.get('/api/alerts')).json()['rules'], newer['rules'])
        self.assertEqual((await self.raw('alerts/rules', dict(rules=[]))).status_code, 400)

    async def test_f06_assessment_survives_other_security_history(self):
        self.save('target', '2026-11-04T09:00:00+08:00')
        for n in range(51):
            other = {**self.asset, 'code': '000002'} if n < 50 else self.asset
            self.save('other-' + str(n), f'2026-11-04T10:{n:02}:00+08:00', asset=other)
        # A failed stage cannot displace the latest usable target assessment.
        with sqlite3.connect(Path(self.f.temp.name) / 'app.db', factory=ClosingConnection) as c:
            c.execute("UPDATE analyses SET input_json=json_set(input_json,'$.analysis_pipeline.stages[0].status','failed') WHERE id='other-50'")
        rows = (await self.f.client.get('/api/assessments')).json()
        target = next((row for row in rows if row['key'] == KEY), None)
        self.assertIsNotNone(target)
        self.assertEqual(target['record_id'], 'target')

    async def test_f07_seen_identity_survives_window_shift_and_restart(self):
        await self.track()
        for n in range(50):
            self.save(f'same-{n:02}', f'2026-11-04T09:{n:02}:00+08:00', strategy='long_term')
        async def items():
            q = (await self.f.client.get('/api/dashboard/reviews')).json()['review_queue']
            return [row for row in q['items'] + q['other_items'] if row['kind'] == 'thesis']
        before = await items()
        self.assertEqual(len(before), 1)
        await self.f.post('dashboard/reviews/seen', dict(tokens=before[0]['seen_tokens']))
        self.assertEqual(await items(), [])
        self.save('same-50', '2026-11-04T09:50:00+08:00', strategy='long_term')
        self.assertEqual(await items(), [])
        # New application instance must use persisted anchors, not process memory.
        import httpx
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(self.f.temp.name)), base_url='http://testserver') as client:
            q = (await client.get('/api/dashboard/reviews')).json()['review_queue']
            self.assertEqual([r for r in q['items'] + q['other_items'] if r['kind'] == 'thesis'], [])
        self.save('revert', '2026-11-04T10:00:00+08:00', '100', strategy='long_term')
        self.save('again', '2026-11-04T10:01:00+08:00', '80', strategy='long_term')
        self.assertEqual(len(await items()), 1)

    async def test_f07_reviewed_change_stays_acknowledged_across_window(self):
        track = await self.track()
        for n in range(50):
            self.save(f'same-{n:02}', f'2026-11-04T09:{n:02}:00+08:00')
        comparison = (await self.f.client.get('/api/thesis-reviews')).json()['comparisons'][track['id']]
        await self.f.post('thesis-reviews/' + track['id'] + '/record', dict(quick=True, revision=0, outcome='wait',
            review_on='2026-11-11', reviewed_events=comparison['review_events']))
        self.save('same-50', '2026-11-04T09:50:00+08:00')
        comparisons = (await self.f.client.get('/api/thesis-reviews')).json()['comparisons']
        self.assertNotIn(track['id'], comparisons)


class FinancialDateContracts(unittest.TestCase):
    def test_f08_same_financial_dates_accepted_consistently(self):
        for published, valid in [('2026-09-01', False), ('2026-11-05', False), (None, False), ('2026-10-30', True)]:
            with self.subTest(published=published):
                asset = dict(market='SZ', kind='stock', code='000001', name='synthetic', quantity='100',
                    market_value='1000', quote_usable=True, industry='manufacturing', research=dict(financial_trends=dict(
                        status='available', reports=[dict(report_date='2026-09-30', published_date=published, values={'归母净利润元': '100'})])))
                facts = from_assets([asset], '2026-11-04')
                frame = framework([asset], dict(assets=[asset]), '10000', DEFAULTS, '2026-11-04')
                self.assertEqual('financial' in facts.get(KEY, {}), valid)
                self.assertEqual(frame['stocks'][0]['profitability']['status'] == 'available', valid)
