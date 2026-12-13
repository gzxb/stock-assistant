"""User-reviewed investment theses with references to existing local records."""
import json
from datetime import date
from fastapi import Request
from investment import digest, key
from decision_framework import number
from review_evidence import compare as compare_evidence, from_assets as evidence_facts

PREFIX = 'thesis-review:'
OUTCOMES = ('hold', 'wait', 'skip', 'adjust')
QUICK_CONCLUSIONS = dict(hold='继续持有', wait='继续等待', skip='本次不买或不追加')


def read_tracks(connection, active_only=False):
    sql = "SELECT body FROM settings WHERE id LIKE 'thesis-review:%'"
    if active_only:
        sql += " AND json_extract(body, '$.closed')=0"
    return [json.loads(row[0]) for row in connection.execute(sql)]


def analysis_sources(identity, body):
    if body.get('account_changed'):
        return
    for stage in body.get('analysis_pipeline', {}).get('stages', []):
        asset, assessment = stage.get('asset'), stage.get('assessment')
        if stage.get('status') != 'completed' or not asset or not assessment or stage.get('research_reused'):
            continue
        k = key(asset)
        yield dict(kind='analysis', id=identity, key=k, name=asset.get('name') or asset['code'],
                   at=stage.get('finished_at') or body.get('captured_at'), quantity=asset.get('quantity'),
                   evidence_at=body.get('captured_at'), facts=(body.get('review_facts') or {}).get(k,{}),
                   direction=assessment['strategy'], adjustment=assessment.get('adjustment'),
                   thesis=assessment['reason'], risks=assessment.get('risks', []),
                   conditions=assessment.get('watch', []), invalidations=assessment.get('invalidations', []),
                   missing=assessment.get('missing', []), review_hint=None)


def plan_sources(identity, plan):
    assets = {key(asset): asset for asset in (plan.get('snapshot') or {}).get('assets', [])}
    stages = {stage['key']: stage for stage in plan.get('stages') or []}
    for proposal in plan.get('proposals') or []:
        k = proposal['key']
        stage = stages.get(k, {})
        if proposal.get('summary_omitted') or proposal.get('research_status') == 'failed':
            continue
        # A reused study is still trackable. Its original timestamp stays attached.
        asset = assets.get(k, {})
        holding = proposal.get('holding_review') or {}
        exiting = proposal.get('exit_review') or {}
        revisit = proposal.get('review_plan') or {}
        thesis = proposal.get('reason') or holding.get('thesis')
        if not thesis:
            continue
        yield dict(kind='plan', id=identity, key=k, name=asset.get('name') or k.rsplit('|', 1)[-1],
                   at=plan.get('finished_at') or plan.get('created_at'),
                   evidence_at=plan.get('research_captured_at') or stage.get('research_at'),
                   facts=(plan.get('review_facts') or {}).get(k,{}),
                   quantity=asset.get('quantity'), direction=proposal['action'], thesis=thesis,
                   risks=proposal.get('risks', []),
                   missing=list(dict.fromkeys(holding.get('missing_data', []) + revisit.get('missing_data', []))),
                   conditions=list(filter(None, [holding.get('milestone'), exiting.get('exit_trigger'), revisit.get('check')])),
                   invalidations=list(dict.fromkeys([*proposal.get('invalidations', []),
                       *filter(None, [holding.get('failure_condition')])])),
                   review_hint=revisit.get('when') or holding.get('review_condition') or exiting.get('review_condition'))


def compact_source(source):
    return {field: source[field] for field in ('kind', 'id', 'key', 'at', 'evidence_at', 'direction', 'adjustment', 'thesis') if field in source}


def reviewed_source(source):
    if not source:
        return None
    return {**compact_source(source),'facts':source.get('facts',{}),
            'invalidations':source.get('invalidations',[]),'conditions':source.get('conditions',[])}


def direction(source):
    return source.get('direction'),source.get('adjustment')


def source_change(previous, current):
    old_capture=previous.get('evidence_at') or previous.get('at') or ''
    new_capture=current.get('evidence_at') or current.get('at') or ''
    facts=compare_evidence(previous.get('facts',{}),current.get('facts',{}),old_capture) if new_capture>=old_capture else []
    direction_changed = previous['kind']==current['kind'] and direction(previous) != direction(current)
    if not facts and not direction_changed:
        return None
    conditions=previous.get('invalidations',[])+previous.get('conditions',[])
    terms={'financial':('利润','盈利','现金流','营收','收入','财报','业绩','经营'),
           'allocation':('配置','仓位','净值','债券','权益','持仓')}
    matching=[condition for condition in conditions if any(
        any(term in condition for term in terms.get(fact['kind'],())) for fact in facts)]
    return dict(previous=previous['direction'], previous_adjustment=previous.get('adjustment'),
                baseline=compact_source(previous), current=compact_source(current), facts=facts,
                direction_changed=direction_changed,
                conditions=list(dict.fromkeys(matching or conditions))[:3])


def historical_facts(connection, kind, identity, captured_at):
    if kind=='analysis':
        table, column, path = 'analyses','input_json','$.assets'
    else:
        table, column, path = 'settings','body','$.evidence.assets'
        identity='action-checkpoint:'+identity
    assets=connection.execute(f"""
        SELECT json_object('market',json_extract(a.value,'$.market'),'kind',json_extract(a.value,'$.kind'),
                'code',json_extract(a.value,'$.code'),'research',json_object(
                    'financial_trends',json_extract(a.value,'$.research.financial_trends'),
                    'fund_allocation',json_extract(a.value,'$.research.fund_allocation'),
                    'official_announcements',json_extract(a.value,'$.research.official_announcements')))
        FROM {table},json_each({column},?) AS a WHERE {table}.id=?
    """,(path,identity))
    return evidence_facts((json.loads(row[0]) for row in assets),captured_at)


def hydrate_sources(connection, sources, review_facts, captured_at):
    if not sources:
        return sources
    if review_facts is None:
        missing = sources
    else:
        missing = [source for source in sources if 'financial' in source['facts']
                   and 'same_period' not in source['facts']['financial']]
    if not missing:
        return sources
    record = sources[0]
    original = historical_facts(connection, record['kind'], record['id'], captured_at)
    for source in missing:
        facts = original.get(source['key'], {})
        if review_facts is None:
            source['facts'] = facts
            continue
        saved = source['facts']['financial']
        financial = facts.get('financial') or {}
        if financial.get('period') == saved['period'] and financial.get('values') == saved['values']:
            source['facts'] = {**source['facts'], 'financial': {**saved, 'same_period': financial.get('same_period')}}
    return sources


def recent_sources(connection, keys):
    if not keys:
        return []
    by = []
    for identity, body in connection.execute("""
        SELECT id, json_object('captured_at',json_extract(input_json,'$.captured_at'),
            'review_facts',json_extract(input_json,'$.review_facts'),
            'analysis_pipeline',json_object('stages',json_extract(input_json,'$.analysis_pipeline.stages')))
        FROM analyses WHERE status='completed' AND json_extract(input_json,'$.analysis_pipeline.stages') IS NOT NULL
            AND COALESCE(json_extract(input_json,'$.account_changed'),0)=0
        ORDER BY requested_at DESC LIMIT 50
    """):
        data=json.loads(body)
        matching=[source for source in analysis_sources(identity,data) if source['key'] in keys]
        by.extend(hydrate_sources(connection,matching,data['review_facts'],data['captured_at']))
    for identity, body in connection.execute("""
        SELECT substr(id,13), json_object('finished_at',json_extract(body,'$.finished_at'),
            'review_facts',json_extract(body,'$.review_facts'),'research_captured_at',json_extract(body,'$.research_captured_at'),
            'proposals',json_extract(body,'$.proposals'),'stages',json_extract(body,'$.stages'))
        FROM settings WHERE id LIKE 'action-plan:%' AND json_extract(body,'$.status')='completed'
            AND json_extract(body,'$.proposals') IS NOT NULL ORDER BY id DESC LIMIT 30
    """):
        data=json.loads(body)
        matching=[source for source in plan_sources(identity,data) if source['key'] in keys]
        by.extend(hydrate_sources(connection,matching,data['review_facts'],data['research_captured_at']))
    return sorted((source for source in by if source['at']), key=lambda source: source['at'], reverse=True)


def research_changes(sources, held_keys, since):
    latest, compared, candidates = {}, set(), {}
    for source in sources:
        k=source['key']
        group=k,source['kind']
        if k not in held_keys or group in compared:
            continue
        newer=latest.setdefault(group,source)
        if newer['at'][:10]<since:
            compared.add(group)
        elif source['at']<newer['at']:
            change=source_change(source,newer)
            if change:
                candidates[group]=change
            # Compare with the last snapshot before this day's research, so a
            # later routine disclosure can't hide earlier news from the day.
            if source['at'][:10]<newer['at'][:10]:
                compared.add(group)
    changed = {}
    for group, change in candidates.items():
        k, _ = group
        if k not in changed or (bool(change['facts']),change['current']['at'])>(
            bool(changed[k]['facts']),changed[k]['current']['at']):
            changed[k]=dict(name=latest[group]['name'],**change)
    return sorted(changed.values(),key=lambda change:change['current']['at'],reverse=True)


def review_queue(tracks, sources, holdings, today, *, check_quantity=True):
    quantities = {key(asset): number(asset.get('quantity')) for asset in holdings}
    latest, by_ref = {}, {}
    for source in sources:
        latest.setdefault((source['key'], source['kind']), source)
        by_ref[(source['key'],source['kind'],source['id'])]=source
    queue = []
    for track in tracks:
        if track['closed']:
            continue
        origin = track['origin']
        prior = next((event['source'] for event in reversed(track['reviews'])
                      if event.get('source') and event['source']['kind'] != 'transaction'), origin)
        prior = by_ref.get((origin['key'],prior['kind'],prior['id']),prior)
        compared = [(source,source_change(prior,source)) for kind in ('analysis','plan')
                    if (source:=latest.get((origin['key'],kind))) and source['at']>(prior.get('at') or '')]
        changes = [change for _,change in compared if change]
        change = max(changes,key=lambda item:(bool(item['facts']),item['current']['at']),default=None)
        source = change['current'] if change else next((compact_source(source) for source,_ in compared
                                                       if source['kind']==prior['kind']),None)
        quantity = number(track.get('last_quantity', origin.get('quantity')))
        current_quantity = quantities.get(origin['key']) or number('0')
        held_changed = check_quantity and quantity is not None and current_quantity != quantity
        due = track['review_on'] <= today
        if due or change or held_changed:
            queue.append(dict(id=track['id'], key=origin['key'], name=origin['name'], due=due,
                              changed=change, holding_changed=held_changed,
                              current_quantity=format(current_quantity.normalize(), 'f') if held_changed else None,
                              review_on=track['review_on'],
                              trigger=track['trigger'], next_step=track['next_step'], revision=track['revision'],
                              origin=compact_source(origin), conditions=(origin.get('invalidations') or origin.get('conditions') or [])[:3],
                              suggested_source=source))
    return sorted(queue, key=lambda row: (not row['due'], row['review_on'], row['name']))


def recap_context(connection, today):
    result=[]
    for track in sorted(read_tracks(connection, active_only=True), key=lambda row: row['review_on'])[:20]:
        origin=track['origin']; last=track['reviews'][-1] if track['reviews'] else None
        last_review=None
        if last:
            reference=last.get('source') or {}
            last_review=dict(outcome=last['outcome'],conclusion=last['conclusion'][:400],at=last['at'],
                             evidence=last['evidence'][:250],source_id=reference.get('id'),source_kind=reference.get('kind'))
        result.append(dict(key=origin['key'], thesis=origin['thesis'][:400], trigger=track['trigger'][:250],
            invalidations=[condition[:180] for condition in origin['invalidations'][:4]],
            source_id=origin['id'], source_kind=origin['kind'], review_on=track['review_on'],
            due=track['review_on']<=today, next_step=track['next_step'][:250],
            last_review=last_review))
    return result


def require_text(body, field, label, limit=1000, optional=False):
    value = body.get(field, '')
    if not isinstance(value, str) or len(value.strip()) > limit or (not value.strip() and not optional):
        raise ValueError(label + '须填写有效文字，最多' + str(limit) + '字')
    return value.strip()


def review_date(value, today):
    if not isinstance(value, str):
        raise ValueError('请选择复查日期')
    try:
        day = date.fromisoformat(value)
    except ValueError:
        raise ValueError('请选择有效的复查日期') from None
    if day.isoformat() != value or value < today:
        raise ValueError('复查日期须为今天或之后')
    return value


def resolve_source(connection, ref, asset_key):
    if not isinstance(ref, dict) or not isinstance(ref.get('id'), str):
        raise ValueError('请选择有效的原始记录')
    identity = ref['id']
    if ref.get('kind') == 'analysis':
        row = connection.execute("SELECT input_json FROM analyses WHERE id=? AND status='completed'", (identity,)).fetchone()
        data = json.loads(row[0] or '{}') if row else {}
        sources = analysis_sources(identity,data)
        captured_at=data.get('captured_at')
    elif ref.get('kind') == 'plan':
        row = connection.execute("SELECT body FROM settings WHERE id=?", ('action-plan:' + identity,)).fetchone()
        data = json.loads(row[0]) if row else {}
        sources = plan_sources(identity, data) if data.get('status') == 'completed' else []
        captured_at=data.get('research_captured_at')
    else:
        if ref.get('kind') == 'transaction':
            row = connection.execute("SELECT body FROM transactions WHERE id=?", (identity,)).fetchone()
            trade = json.loads(row[0]) if row else {}
            if trade and key(trade) == asset_key:
                return dict(kind='transaction', id=identity, key=asset_key, at=trade.get('date'),
                            direction=trade.get('action'), thesis='账本交易记录')
        raise ValueError('这条记录没有可引用的本证券判断')
    source = next((source for source in sources if source['key'] == asset_key), None)
    if not source:
        raise ValueError('这条记录没有可引用的本证券判断')
    return hydrate_sources(connection,[source],data.get('review_facts'),captured_at)[0]


def quick_event(connection, track, body, stamp):
    outcome = body.get('outcome')
    if not isinstance(outcome,str) or outcome not in QUICK_CONCLUSIONS:
        raise ValueError('请选择可快捷记录的复查结论')
    date = review_date(body.get('review_on'), stamp[:10])
    if date == stamp[:10]:
        raise ValueError('下次复查日期须晚于今天')
    ref = body.get('source')
    source = resolve_source(connection, ref, track['origin']['key']) if ref else None
    if source and source['kind']=='transaction':
        raise ValueError('快捷复查可引用证券研究或方案')
    evidence = require_text(body,'evidence','补充说明',optional=True)
    return dict(at=stamp,outcome=outcome,previous_trigger=track['trigger'],previous_review_on=track['review_on'],
                trigger=track['trigger'],next_step=track['next_step'],review_on=date,
                evidence=evidence,conclusion=QUICK_CONCLUSIONS[outcome],
                source=reviewed_source(source),closed=False)


def apply_event(track, event, holdings):
    current=next((asset for asset in holdings if key(asset)==track['origin']['key']),None)
    track['reviews'].append(event)
    track.update(revision=track['revision']+1,closed=event['closed'],trigger=event['trigger'],
                 review_on=event['review_on'],next_step=event['next_step'],
                 last_quantity=current['quantity'] if current else '0')


def install(app, db, clock, read_assets):
    @app.get('/api/thesis-reviews')
    def list_reviews():
        with db() as connection:
            connection.execute('BEGIN')
            tracks = read_tracks(connection)
            keys = {track['origin']['key'] for track in tracks if not track['closed']}
            sources = recent_sources(connection, keys)
            for identity, body in connection.execute("SELECT id,body FROM transactions ORDER BY rowid DESC"):
                trade = json.loads(body)
                if key(trade) in keys:
                    sources.append(dict(kind='transaction', id=identity, key=key(trade), at=trade.get('date'),
                                        direction=trade.get('action'), thesis='账本交易记录'))
        comparisons={row['id']:row for row in review_queue(tracks,sources,[],clock().date().isoformat(),check_quantity=False)}
        options = {k: {} for k in keys}
        for source in sources:
            options[source['key']].setdefault(source['kind'], []).append(compact_source(source))
        return dict(tracks=sorted(tracks, key=lambda track: (track['closed'], track['review_on'] or '', track['created_at'])),
                    comparisons=comparisons,sources={k: [source for group in by_kind.values() for source in group[:8]]
                             for k, by_kind in options.items()}, today=clock().date().isoformat())

    @app.post('/api/thesis-reviews')
    async def start(request: Request):
        body = await request.json()
        k = require_text(body, 'key', '证券', 80)
        stamp = clock().isoformat()
        quick=body.get('initial_review')
        if quick is not None and not isinstance(quick,dict):
            raise ValueError('复查内容格式无效')
        with db() as connection:
            connection.execute('BEGIN IMMEDIATE')
            source = resolve_source(connection, body.get('source'), k)
            if source['kind'] == 'transaction':
                raise ValueError('原判断须引用证券分析或方案')
            identity = digest([source['kind'], source['id'], k])
            found = connection.execute('SELECT body FROM settings WHERE id=?', (PREFIX + identity,)).fetchone()
            if found:
                existing=json.loads(found[0])
                if quick is not None:
                    first=existing['reviews'][0] if existing['reviews'] else {}
                    ref=first.get('source') or {}
                    requested=quick.get('source') or {}
                    if not isinstance(requested,dict) or (
                        first.get('outcome'),first.get('review_on'),ref.get('kind'),ref.get('id'),first.get('evidence')
                    )!=(quick.get('outcome'),quick.get('review_on'),requested.get('kind'),requested.get('id'),
                        require_text(quick,'evidence','补充说明',optional=True)):
                        raise ValueError('这条判断已在跟踪中，请刷新后打开现有记录')
                return existing
            track = dict(id=identity, origin=source, created_at=stamp, closed=False, revision=0, reviews=[],
                         trigger=require_text(body, 'trigger', '复查触发条件'),
                         next_step=require_text(body, 'next_step', '下一步'),
                         review_on=review_date(body.get('review_on'), stamp[:10]))
            if quick is not None:
                apply_event(track,quick_event(connection,track,quick,stamp),read_assets(connection)[1])
            connection.execute('INSERT INTO settings VALUES (?,?)', (PREFIX + identity, json.dumps(track, ensure_ascii=False)))
            return track

    @app.post('/api/thesis-reviews/{identity}/record')
    async def record(identity: str, request: Request):
        body = await request.json()
        stamp = clock().isoformat()
        outcome, close = body.get('outcome'), body.get('close', False)
        quick=body.get('quick',False)
        if outcome not in OUTCOMES or type(close) is not bool or type(quick) is not bool or (quick and close):
            raise ValueError('请选择有效的复查结论')
        with db() as connection:
            connection.execute('BEGIN IMMEDIATE')
            found = connection.execute('SELECT body FROM settings WHERE id=?', (PREFIX + identity,)).fetchone()
            if not found:
                raise ValueError('找不到这条判断跟踪')
            track = json.loads(found[0])
            if track['closed'] or type(body.get('revision')) is not int or track['revision'] != body['revision']:
                raise ValueError('跟踪记录已更新，请刷新后再保存')
            if quick:
                event=quick_event(connection,track,body,stamp)
            else:
                ref = body.get('source')
                source = resolve_source(connection, ref, track['origin']['key']) if ref else None
                event = dict(at=stamp, outcome=outcome, previous_trigger=track['trigger'], previous_review_on=track['review_on'],
                             trigger=require_text(body, 'trigger', '下次复查条件', optional=close),
                             evidence=require_text(body, 'evidence', '本次核对的事实或证据缺口', optional=bool(source)),
                             conclusion=require_text(body, 'conclusion', '复查理由'),
                             next_step=require_text(body, 'next_step', '下一步'),
                             review_on=None if close else review_date(body.get('review_on'), stamp[:10]),
                             source=reviewed_source(source), closed=close)
            apply_event(track,event,read_assets(connection)[1])
            connection.execute('UPDATE settings SET body=? WHERE id=?', (json.dumps(track, ensure_ascii=False), PREFIX + identity))
            return track
