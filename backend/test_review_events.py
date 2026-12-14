"""Disclosure and review regressions over synthetic snapshots and temporary accounts."""
import json
import sqlite3
import unittest
from pathlib import Path

from app import ClosingConnection
from dashboard import judgment_items
from investment import digest
from review_evidence import compare, from_assets
from thesis_tracking import research_changes, source_change, recent_sources, review_queue
import test_action_plans as fixtures
from test_workbench import sample


KEY = 'SZ|stock|000001'


def study(identity, at, direction='long_term', facts=None):
    return dict(kind='analysis', id=identity, key=KEY, name='样例证券', at=at, evidence_at=at,
                direction=direction, adjustment='none', thesis='核对经营情况', quantity='100',
                facts=facts or {}, conditions=[], invalidations=[])


def announcements(count):
    return dict(announcements=[dict(id=str(i), title='风险警示事项' + str(i),
                                   date='2026-11-04', url=None) for i in range(count)])


def report(value, field='financial'):
    return {field: dict(period='2026-09-30', published='2026-10-30', values={'指标': value})}


class ReviewEventTests(unittest.TestCase):
    def test_first_available_and_missing_data_are_distinct(self):
        financial = dict(period='2026-09-30', published='2026-10-30', values={'利润': '100'})
        allocation = dict(period='2026-09-30', values={'股票占净比': '50'})
        facts = dict(financial=financial, allocation=allocation)
        changes = compare({}, facts, '2026-11-03')
        self.assertEqual([row['comparison'] for row in changes], ['first_available'] * 2)
        self.assertTrue(all('before' not in value and 'yoy_pct' not in value
                            for row in changes for value in row['values']))
        self.assertEqual(compare(facts, {}, '2026-11-03'), [])
        older = {**financial, 'period': '2026-06-30'}
        self.assertEqual(compare(facts, dict(financial=older), '2026-11-03'), [])
        self.assertIsNotNone(source_change(study('old', '2026-11-03'), study('new', '2026-11-04', facts=facts)))

    def test_new_fields_in_same_period_have_unknown_previous_values(self):
        for kind in ('financial', 'allocation'):
            old = dict(period='2026-09-30', values={'已有指标': '100'})
            new = {**old, 'values': {**old['values'], '新增指标': '20'}}
            changes = compare({kind: old}, {kind: new}, '2026-11-03')
            self.assertEqual(changes[0]['values'], [dict(label='新增指标', after='20')])
            self.assertEqual(compare({kind: new}, {kind: new}, '2026-11-03'), [])

    def test_unusable_and_future_sources_do_not_become_facts(self):
        asset = dict(market='SZ', kind='stock', code='000001')
        report = dict(report_date='2026-09-30', published_date='2026-11-05', values={'归母净利润元': '100'})
        for source in (dict(status='unavailable', reports=[report]),
                       dict(status='available', stale=True, reports=[report]),
                       dict(status='available', reports=[report])):
            self.assertEqual(from_assets([{**asset, 'research': dict(financial_trends=source)}], '2026-11-04'), {})

    def test_first_announcements_only_include_dated_recent_additions(self):
        facts = announcements(1)
        facts['announcements'].append(dict(id='old', title='历史公告', date='2026-10-01', url=None))
        self.assertEqual([row['label'] for row in compare({}, facts, '2026-11-03')], ['风险警示事项0'])

    def test_repeated_direction_transitions_have_distinct_stable_occurrences(self):
        a = study('a', '2026-11-01T10:00:00')
        b = study('b', '2026-11-02T10:00:00', 'short_term')
        c = study('c', '2026-11-03T10:00:00')
        d = study('d', '2026-11-04T09:00:00', 'short_term')
        seen = set()
        for sources in ([b, a], [c, b, a], [d, c, b, a]):
            changes = research_changes(sources, {KEY}, '2026-11-01')
            items = judgment_items(dict(theses=[], changed=changes), seen)
            self.assertEqual(len(items), 1)
            seen.update(items[0]['seen_tokens'])
        repeat = study('repeat', '2026-11-04T09:30:00', 'short_term')
        changes = research_changes([repeat, d, c, b, a], {KEY}, '2026-11-01')
        self.assertEqual(judgment_items(dict(theses=[], changed=changes), seen), [])
        # The old unversioned direction token must not suppress a fresh occurrence.
        old_token = digest(['research', KEY, ['model', 'analysis', 'long_term', 'none', 'short_term', 'none']])
        self.assertEqual(len(judgment_items(dict(theses=[], changed=changes), {old_token})), 1)

    def test_announcement_batches_only_acknowledge_visible_items(self):
        change = source_change(study('old', '2026-11-03', facts=announcements(0)),
                               study('new', '2026-11-04', facts=announcements(6)))
        self.assertEqual(len(change['facts']), 6)
        queue = dict(theses=[], changed=[dict(name='样例', **change)])
        first = judgment_items(queue, set())[0]
        self.assertEqual(len(first['change']['facts']), 4)
        self.assertEqual(first['change']['remaining_facts'], 2)
        seen = set(first['seen_tokens'])
        second = judgment_items(queue, seen)[0]
        self.assertEqual(len(second['change']['facts']), 2)
        self.assertEqual(second['change']['remaining_facts'], 0)
        self.assertTrue(set(first['change']['review_events']).isdisjoint(second['change']['review_events']))
        seen.update(second['seen_tokens'])
        self.assertEqual(judgment_items(queue, seen), [])

    def test_untracked_sources_merge_risks_and_directions_without_duplicates(self):
        old = study('old', '2026-11-03T09:00:00', facts=announcements(0))
        analysis = study('analysis', '2026-11-04T09:00:00', 'short_term', announcements(1))
        plan_old = {**old, 'kind': 'plan', 'id': 'plan-old', 'direction': 'hold'}
        plan = {**analysis, 'kind': 'plan', 'id': 'plan-new', 'at': '2026-11-04T10:00:00',
                'direction': 'reduce', 'facts': report('80')}
        changes = research_changes([plan, analysis, plan_old, old], {KEY}, '2026-11-03')
        self.assertEqual(len(changes), 1)
        self.assertEqual({fact['kind'] for fact in changes[0]['facts']}, {'financial', 'announcement'})
        self.assertEqual(len(changes[0]['direction_changes']), 2)
        self.assertEqual({row['current']['kind'] for row in changes[0]['direction_changes']}, {'analysis', 'plan'})
        duplicate = {**plan, 'facts': {**report('80'), **announcements(1)}}
        merged = research_changes([duplicate, analysis, plan_old, old], {KEY}, '2026-11-03')[0]
        self.assertEqual(sum(fact['kind']=='announcement' for fact in merged['facts']), 1)

    def test_one_source_seen_does_not_hide_other_source_evidence(self):
        old = study('old', '2026-11-03T09:00:00', facts={**report('100'), **announcements(0)})
        plan = {**study('p', '2026-11-04T10:00:00', facts=report('80')), 'kind': 'plan'}
        analysis = study('a', '2026-11-04T09:00:00', facts={**report('100'), **announcements(1)})
        track = dict(id='t', origin=old, closed=False, reviews=[], revision=0, review_on='2026-11-11',
                     trigger='新披露', next_step='核对')
        first = review_queue([track], [plan, old], [], '2026-11-04', check_quantity=False)
        seen = set(judgment_items(dict(theses=first, changed=[]), set())[0]['seen_tokens'])
        rows = review_queue([track], [plan, analysis, old], [], '2026-11-04', check_quantity=False)
        item = judgment_items(dict(theses=rows, changed=[]), seen)[0]
        self.assertEqual([fact['kind'] for fact in item['review']['changed']['facts']], ['announcement'])
        self.assertEqual(item['review']['changed']['facts'][0]['source']['id'], 'a')


class ReviewRecordTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f = fixtures.ActionPlanTests()
        await self.f.asyncSetUp()
        self.addCleanup(self.f.doCleanups)
        self.asset = dict(market='SZ', kind='stock', code='000001', name='样例证券', quantity='100')
        self.save('old', '2026-11-03T09:00:00+08:00', announcements(0))
        self.track = await self.f.post('thesis-reviews', dict(key=KEY, source=dict(kind='analysis', id='old'),
            trigger='公告变化', next_step='核对原判断', review_on='2026-11-11'))
        self.path = 'thesis-reviews/' + self.track['id'] + '/record'

    async def asyncTearDown(self):
        await self.f.asyncTearDown()

    def save(self, identity, stamp, facts, direction='swing'):
        stage = dict(id='security', asset=self.asset, assessment={**sample(), 'strategy': direction},
                     status='completed', finished_at=stamp)
        body = dict(captured_at=stamp, review_facts={KEY: facts}, analysis_pipeline=dict(stages=[stage]))
        with sqlite3.connect(Path(self.f.temp.name) / 'app.db', factory=ClosingConnection) as connection:
            connection.execute("INSERT INTO analyses(id,status,scope,requested_at,finished_at,model,base_url,input_json) "
                               "VALUES (?,'completed','security',?,?,'mock','https://example.invalid',?)",
                               (identity, stamp, stamp, json.dumps(body)))

    async def comparison(self):
        data = (await self.f.client.get('/api/thesis-reviews')).json()
        return data['comparisons'].get(self.track['id'])

    async def test_manual_review_clears_only_displayed_events_and_preserves_ledger(self):
        self.save('new', '2026-11-04T09:00:00+08:00', announcements(1))
        events = (await self.comparison())['review_events']
        before = (await self.f.client.get('/api/portfolio')).json()
        record = dict(revision=0, outcome='hold', evidence='手工核对公告', conclusion='继续观察',
                      next_step='核对后续披露', trigger='新公告', review_on='2026-11-11', reviewed_events=events)
        saved = await self.f.post(self.path, record)
        self.assertIsNone(saved['reviews'][0]['source'])
        self.assertEqual(saved['reviews'][0]['reviewed_events'], events)
        self.assertIsNone(await self.comparison())
        self.assertEqual((await self.f.client.get('/api/portfolio')).json(), before)
        self.save('later', '2026-11-04T09:30:00+08:00', announcements(2))
        remaining = (await self.comparison())['changed']['facts']
        self.assertEqual([row['label'] for row in remaining], ['风险警示事项1'])
        replay = await self.f.client.post('/api/' + self.path, json=record, headers=self.f.headers)
        self.assertEqual(replay.status_code, 400)

    async def test_new_event_arriving_during_review_is_not_acknowledged(self):
        self.save('new', '2026-11-04T09:00:00+08:00', announcements(1))
        events = (await self.comparison())['review_events']
        self.save('concurrent', '2026-11-04T09:30:00+08:00', announcements(2))
        await self.f.post(self.path, dict(quick=True, revision=0, outcome='wait', review_on='2026-11-11',
            source=dict(kind='analysis', id='concurrent'), reviewed_events=events))
        remaining = (await self.comparison())['changed']['facts']
        self.assertEqual([row['label'] for row in remaining], ['风险警示事项1'])

    async def test_quick_review_of_one_batch_preserves_remaining_announcements(self):
        self.save('new', '2026-11-04T09:00:00+08:00', announcements(6))
        queue = (await self.f.client.get('/api/dashboard/reviews')).json()['review_queue']
        item = next(item for item in queue['items'] if item['kind'] == 'thesis')
        events = item['review']['changed']['review_events']
        self.assertEqual(len(events), 4)
        saved = await self.f.post(self.path, dict(quick=True, revision=0, outcome='hold', review_on='2026-11-11',
            source=dict(kind='analysis', id='new'), reviewed_events=events))
        self.assertEqual(len((await self.comparison())['changed']['facts']), 2)
        self.assertEqual(len(saved['reviews'][0]['reviewed_events']), 4)

    async def test_invalid_events_roll_back_and_empty_ack_does_not_clear_changes(self):
        self.save('new', '2026-11-04T09:00:00+08:00', announcements(1))
        for identities in (['0' * 64], [1], 'invalid'):
            response = await self.f.client.post('/api/' + self.path, headers=self.f.headers,
                json=dict(quick=True, revision=0, outcome='wait', review_on='2026-11-11', reviewed_events=identities))
            self.assertEqual(response.status_code, 400)
        await self.f.post(self.path, dict(quick=True, revision=0, outcome='wait', review_on='2026-11-11', reviewed_events=[]))
        self.assertEqual(len((await self.comparison())['changed']['facts']), 1)
        self.assertEqual(self.f.calls, 0)

    async def test_legacy_review_reference_still_advances_baseline(self):
        self.save('new', '2026-11-04T09:00:00+08:00', announcements(1))
        await self.f.post(self.path, dict(quick=True, revision=0, outcome='hold', review_on='2026-11-11',
            source=dict(kind='analysis', id='new')))
        self.assertIsNone(await self.comparison())

    async def test_direction_baseline_advances_independently_of_disclosure_batches(self):
        self.save('short', '2026-11-04T09:00:00+08:00', announcements(6), 'short_term')
        queue = (await self.f.client.get('/api/dashboard/reviews')).json()['review_queue']
        change = next(item['review']['changed'] for item in queue['items'] if item['kind'] == 'thesis')
        saved = await self.f.post(self.path, dict(quick=True, revision=0, outcome='wait', review_on='2026-11-11',
            reviewed_events=change['review_events']))
        self.assertEqual(saved['reviews'][0]['direction_sources'][0]['id'], 'short')
        self.assertIsNone(saved['reviews'][0]['source'])
        self.save('repeat', '2026-11-04T09:10:00+08:00', announcements(6), 'short_term')
        remaining = (await self.comparison())['changed']
        self.assertFalse(remaining['direction_changed'])
        self.assertEqual(len(remaining['facts']), 2)
        self.save('back', '2026-11-04T09:20:00+08:00', announcements(6), 'swing')
        returned = (await self.comparison())['changed']
        self.assertTrue(returned['direction_changed'])
        self.assertEqual(returned['previous'], 'short_term')
        self.assertEqual(returned['baseline']['id'], 'short')
        self.assertEqual(len(returned['facts']), 2)

    async def test_reviewing_analysis_for_plan_establishes_its_direction_baseline(self):
        plan = await self.f.generated()
        track = await self.f.post('thesis-reviews', dict(key=KEY, source=dict(kind='plan', id=plan['id']),
            trigger='新披露', next_step='核对', review_on='2026-11-11'))
        self.save('analysis-first', '2026-11-04T10:10:00+08:00', announcements(1), 'short_term')
        data = (await self.f.client.get('/api/thesis-reviews')).json()
        change = data['comparisons'][track['id']]['changed']
        self.assertFalse(change['direction_changed'])
        saved = await self.f.post('thesis-reviews/' + track['id'] + '/record',
            dict(quick=True, revision=0, outcome='wait', review_on='2026-11-11', reviewed_events=change['review_events']))
        self.assertEqual(saved['reviews'][0]['direction_sources'][0]['kind'], 'analysis')
        self.save('analysis-next', '2026-11-04T10:20:00+08:00', announcements(1), 'swing')
        data = (await self.f.client.get('/api/thesis-reviews')).json()
        changed = data['comparisons'][track['id']]['changed']
        self.assertTrue(changed['direction_changed'])
        self.assertEqual(changed['previous'], 'short_term')

    async def test_reviewed_financial_and_allocation_values_can_revert_repeatedly(self):
        for field in ('financial', 'allocation'):
            with self.subTest(field=field):
                # A separate track retains an explicit original disclosure.
                offset = 10 if field=='financial' else 20
                self.save(field+'-origin', f'2026-11-04T09:{offset:02d}:00+08:00', report('100', field))
                track = await self.f.post('thesis-reviews', dict(key=KEY,
                    source=dict(kind='analysis', id=field+'-origin'), trigger='数值修订', next_step='核对', review_on='2026-11-11'))
                fingerprints = []
                for revision, value in enumerate(('80', '100', '80')):
                    stamp = f'2026-11-04T09:{offset+revision+1:02d}:00+08:00'
                    self.save(field+str(revision), stamp, report(value, field))
                    data = (await self.f.client.get('/api/thesis-reviews')).json()
                    change = data['comparisons'][track['id']]['changed']
                    fact = next(fact for fact in change['facts'] if fact['kind']==field)
                    self.assertEqual(fact['values'], [dict(label='指标', before='100' if revision%2==0 else '80', after=value)])
                    fingerprints.append(fact['fingerprint'])
                    saved = await self.f.post('thesis-reviews/'+track['id']+'/record', dict(quick=True,
                        revision=revision, outcome='wait', review_on='2026-11-11', reviewed_events=change['review_events']))
                    self.assertEqual(saved['reviews'][-1]['evidence_updates'][0]['snapshot']['values'], {'指标': value})
                    data = (await self.f.client.get('/api/thesis-reviews')).json()
                    self.assertNotIn(track['id'], data['comparisons'])
                    self.save(field+'-repeat'+str(revision), stamp.replace(':00+', ':30+'), report(value, field))
                    data = (await self.f.client.get('/api/thesis-reviews')).json()
                    self.assertNotIn(track['id'], data['comparisons'])
                self.assertEqual(len(set(fingerprints)), 3)

    async def test_partial_review_advances_only_acknowledged_report(self):
        self.save('reports', '2026-11-04T09:00:00+08:00', {**report('100'), **report('50', 'allocation'), **announcements(1)})
        change = (await self.comparison())['changed']
        selected = next(fact for fact in change['facts'] if fact['kind']=='financial')
        from thesis_tracking import fact_event_id
        await self.f.post(self.path, dict(quick=True, revision=0, outcome='wait', review_on='2026-11-11',
            reviewed_events=[fact_event_id(selected)]))
        self.assertEqual({fact['kind'] for fact in (await self.comparison())['changed']['facts']}, {'allocation', 'announcement'})
        self.save('corrected', '2026-11-04T09:10:00+08:00', {**report('80'), **report('50', 'allocation'), **announcements(1)})
        fact = next(fact for fact in (await self.comparison())['changed']['facts'] if fact['kind']=='financial')
        self.assertEqual(fact['values'], [dict(label='指标', before='100', after='80')])

    async def test_cross_source_review_retains_unread_risk_and_rejects_older_report(self):
        self.save('risk', '2026-11-04T09:00:00+08:00', {**report('100'), **announcements(1)})
        self.save_plan('new-plan', '2026-11-04T09:30:00+08:00', report('80'))
        change = (await self.comparison())['changed']
        from thesis_tracking import fact_event_id
        financial = next(fact for fact in change['facts'] if fact['kind']=='financial' and fact['source']['kind']=='plan')
        await self.f.post(self.path, dict(quick=True, revision=0, outcome='wait', review_on='2026-11-11',
            reviewed_events=[fact_event_id(financial)]))
        remaining = (await self.comparison())['changed']
        self.assertEqual([fact['kind'] for fact in remaining['facts']], ['announcement'])
        self.assertEqual(remaining['facts'][0]['source']['id'], 'risk')

    def save_plan(self, identity, stamp, facts, code='000001'):
        k = 'SZ|stock|'+code
        plan = dict(status='completed', created_at=stamp, finished_at=stamp, research_captured_at=stamp,
                    review_facts={k: facts}, stages=[], proposals=[dict(key=k, action='hold', reason='方案研究')])
        with sqlite3.connect(Path(self.f.temp.name)/'app.db', factory=ClosingConnection) as connection:
            connection.execute('INSERT INTO settings VALUES (?,?)', ('action-plan:'+identity, json.dumps(plan)))

    async def test_history_limits_apply_per_security_for_analyses_and_plans(self):
        self.save('target-new', '2026-11-04T09:00:00+08:00', announcements(1))
        self.save_plan('000-target', '2026-11-04T09:00:00+08:00', report('80'))
        original_asset = self.asset
        self.asset = {**self.asset, 'code': '000002'}
        for index in range(55):
            self.save('other'+str(index), f'2026-11-04T10:00:{index:02d}+08:00', {})
            self.save_plan('other'+str(index), f'2026-11-04T10:00:{index:02d}+08:00', {}, code='000002')
        self.asset = original_asset
        with sqlite3.connect(Path(self.f.temp.name)/'app.db', factory=ClosingConnection) as connection:
            sources = recent_sources(connection, {KEY, 'SZ|stock|000002'})
        target = [source for source in sources if source['key']==KEY]
        self.assertEqual({source['id'] for source in target}, {'old', 'target-new', '000-target'})
        self.assertEqual(sum(source['key']=='SZ|stock|000002' and source['kind']=='analysis' for source in sources), 50)
        self.assertEqual(sum(source['key']=='SZ|stock|000002' and source['kind']=='plan' for source in sources), 30)
        self.assertTrue((await self.comparison())['changed']['facts'])

    async def test_initial_review_keeps_each_sources_own_comparison_boundary(self):
        self.save('early-risk', '2026-11-04T08:00:00+08:00', announcements(1))
        self.save_plan('plan-old', '2026-11-04T09:00:00+08:00', report('100'))
        self.save_plan('plan-new', '2026-11-04T09:30:00+08:00', report('80'))
        with sqlite3.connect(Path(self.f.temp.name)/'app.db', factory=ClosingConnection) as connection:
            change = research_changes(recent_sources(connection, {KEY}), {KEY}, '2026-11-03')[0]
        saved = await self.f.post('thesis-reviews', dict(key=KEY, source=change['baseline'],
            comparison_baselines=change['baselines'], trigger='新披露', next_step='核对', review_on='2026-11-11',
            initial_review=dict(outcome='wait', review_on='2026-11-11', reviewed_events=change['review_events'])))
        self.assertEqual(len(saved['reviews'][0]['reviewed_events']), len(change['review_events']))
        data = (await self.f.client.get('/api/thesis-reviews')).json()
        self.assertNotIn(saved['id'], data['comparisons'])


def serve_browser_fixture(port):
    """Explicit, isolated browser fixture. All providers/models are patched offline."""
    import asyncio
    import uvicorn
    fixture = ReviewRecordTests()

    async def setup():
        await fixture.asyncSetUp()
        await fixture.f.post('model', dict(base_url='https://example.invalid/v1', model='offline-mock'))
        app = fixture.f.app
        app.router.on_startup = []
        facts = {**announcements(6), 'financial': dict(period='2026-09-30', published='2026-10-30',
                                                      values={'归母净利润（累计，元）': '100'})}
        fixture.save('browser-initial', '2026-11-04T09:00:00+08:00', facts)

        @app.post('/api/test/review-addition')
        def addition(count: int):
            if count not in (7, 8):
                raise ValueError('合成用例仅支持七或八条公告')
            fixture.save('browser-' + str(count), f'2026-11-04T09:{count:02d}:00+08:00',
                         {**facts, **announcements(count)})
            return dict(ok=True, model_calls=fixture.f.calls)

        # Keep the fixture endpoint ahead of the static frontend mount.
        route = app.router.routes.pop()
        app.router.routes.insert(0, route)

        @app.post('/api/test/review-revision')
        def revision(value: int):
            if value not in (80, 100):
                raise ValueError('合成用例仅支持两次数值修订')
            minute = 10 if value==80 else 12
            current = {**report(str(value)), **announcements(9)}
            fixture.save('browser-revision-'+str(value), f'2026-11-04T09:{minute-1:02d}:00+08:00', current)
            own_announcement = dict(announcements=[dict(id='plan-risk', title='方案独有处罚公告', date='2026-11-04', url=None)])
            fixture.save_plan('browser-plan-'+str(value), f'2026-11-04T09:{minute:02d}:00+08:00',
                              {**report(str(value)), **own_announcement})
            return dict(ok=True, model_calls=fixture.f.calls)

        route = app.router.routes.pop()
        app.router.routes.insert(0, route)
        return app

    try:
        app = asyncio.run(setup())
        uvicorn.run(app, host='127.0.0.1', port=port, log_level='warning')
    finally:
        asyncio.run(fixture.asyncTearDown())
        fixture.f.doCleanups()


if __name__ == '__main__':
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == '--serve':
        serve_browser_fixture(int(sys.argv[2]))
    else:
        unittest.main()
