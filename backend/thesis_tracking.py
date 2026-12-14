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


def direction_events(sources):
    """Keep one occurrence id across consecutive studies with the same direction."""
    previous, occurrences, result, aliases = {}, {}, [], {}
    for source in sorted(sources, key=lambda row: (row.get('at') or '', row['id'])):
        group = source['key'], source['kind']
        prior = previous.get(group)
        if prior and direction(prior) != direction(source):
            occurrences[group] = digest(['direction-v2', *group, prior['id'], source['id']])
        if 'direction_event' in source:
            aliases[(*group,occurrences.get(group))]=source['direction_event']
        result.append({**source, 'direction_event': occurrences.get(group)})
        previous[group] = source
    initial_runs={}
    for source in result:
        if source['direction_event'] is None:
            initial_runs.setdefault((source['key'],source['kind']),[]).append(source)
    for run in initial_runs.values():
        # Preserve legacy fallback ids on first allocation, then retain their anchor.
        anchor=next((s['direction_anchor'] for s in run if s.get('direction_anchor')),run[-1]['id'])
        for source in run:source['direction_anchor']=anchor
    for source in result:
        group=source['key'],source['kind'],source['direction_event']
        source['direction_event']=aliases.get(group,source['direction_event'])
    return sorted(result, key=lambda row: row.get('at') or '', reverse=True)


def report_events(sources):
    """Share report occurrence ids across providers and repeated identical studies."""
    previous, occurrences, result, aliases = {}, {}, [], {}
    for source in sorted(sources, key=lambda row: (row.get('evidence_at') or row.get('at') or '', row['id'])):
        events = {}
        for field in ('financial', 'allocation'):
            fact = source.get('facts', {}).get(field)
            if not fact:
                continue
            group = source['key'], field
            old = previous.get(group)
            if old and fact['period'] < old['period']:
                continue
            signature = fact['period'], fact['values']
            if not old or signature != (old['period'], old['values']):
                occurrences[group] = digest(['report-v2', *group, signature, source['kind'], source['id']])
            previous[group] = fact
            events[field] = occurrences[group]
            if field in source.get('report_events',{}):
                aliases[(*group,events[field])]=source['report_events'][field]
        result.append({**source, 'report_events': events})
    for source in result:
        source['report_events']={field:aliases.get((source['key'],field,event),event)
                                 for field,event in source['report_events'].items()}
    return direction_events(result)


def persist_source_events(connection,sources):
    """Keep allocated identities independent of the bounded display/query window."""
    prefix='review-source-events:'
    def identity(source):return prefix+digest([source['key'],source['kind'],source['id']])
    ids=[identity(source) for source in sources]
    saved={i:json.loads(body) for i,body in connection.execute(
        'SELECT id,body FROM settings WHERE id IN (SELECT value FROM json_each(?))',(json.dumps(ids),))}
    def signatures(source):
        return {field:digest([fact['period'],fact['values']]) for field in ('financial','allocation')
                if (fact:=source.get('facts',{}).get(field))}
    for source in sources:
        cached=saved.get(identity(source),{})
        reports=cached.get('reports',{})
        source['report_events']={field:reports[field]['event'] for field,signature in signatures(source).items()
                                 if reports.get(field,{}).get('signature')==signature}
        prior=cached.get('direction',{})
        if prior.get('signature')==digest(direction(source)):
            source['direction_event']=prior['event']
            source['direction_anchor']=prior.get('anchor')
    result=report_events(sources)
    for source in result:
        record=dict(reports={field:dict(signature=signature,event=source['report_events'][field])
                             for field,signature in signatures(source).items() if field in source['report_events']},
                    direction=dict(signature=digest(direction(source)),event=source['direction_event'],anchor=source.get('direction_anchor')))
        ident=identity(source)
        if saved.get(ident)!=record:
            connection.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(ident,json.dumps(record)))
    return result


def direction_changes(change):
    if 'direction_changes' in change:
        return change['direction_changes']
    return [dict(event=change['direction_event'], baseline=change['baseline'], current=change['current'])] if change['direction_changed'] else []


def fact_event_id(fact):
    return digest(['disclosure', fact['fingerprint']])


def change_event_ids(change):
    if not change:
        return []
    return [fact_event_id(fact) for fact in change['facts']] + [row['event'] for row in direction_changes(change)]


def merge_changes(changes):
    if not changes:
        return None
    ordered = sorted(changes, key=lambda row: row['current']['at'], reverse=True)
    primary = max(ordered, key=lambda row: (bool(row['facts']), row['current']['at']))
    facts, directions = {}, {}
    for change in ordered:
        for fact in change['facts']:
            facts.setdefault(fact['fingerprint'], fact)
        for row in direction_changes(change):
            directions.setdefault(row['event'], row)
    merged = {**primary, 'facts': sorted(facts.values(), key=lambda row: (
        row['kind'] == 'financial' or bool(row.get('risk_keywords')), row['date']), reverse=True),
        'baselines': list({change['baseline']['kind']: change['baseline'] for change in ordered}.values()),
        'direction_changes': list(directions.values()), 'direction_changed': bool(directions),
        'conditions': list(dict.fromkeys(condition for change in ordered for condition in change['conditions']))[:3]}
    merged['review_events'] = change_event_ids(merged)
    return merged


def unreviewed_change(change, reviewed):
    if not change:
        return None
    facts = [fact for fact in change['facts'] if fact_event_id(fact) not in reviewed]
    changed = change['direction_changed'] and change['direction_event'] not in reviewed
    if not facts and not changed:
        return None
    remaining = {**change, 'facts': facts, 'direction_changed': changed}
    remaining['review_events'] = change_event_ids(remaining)
    return remaining


def source_change(previous, current, direction_previous=None, evidence_baselines=None):
    old_capture=previous.get('evidence_at') or previous.get('at') or ''
    new_capture=current.get('evidence_at') or current.get('at') or ''
    facts = []
    if new_capture >= old_capture:
        for field in ('financial', 'allocation', 'announcements'):
            baseline = (evidence_baselines or {}).get(field)
            old = baseline['snapshot'] if baseline else previous.get('facts', {}).get(field)
            if baseline and new_capture < (baseline['source'].get('evidence_at') or baseline['source'].get('at') or ''):
                continue
            new = current.get('facts', {}).get(field)
            additions = compare_evidence({field: old} if old is not None else {},
                                         {field: new} if new is not None else {}, old_capture)
            for fact in additions:
                if field != 'announcements':
                    fact['fingerprint'] = (current.get('report_events') or {}).get(field) or digest([
                        'report-v2', current['key'], field, new['period'], new['values'], current['kind'], current['id']])
                    fact['snapshot'] = new
                fact['source'] = compact_source(current)
            facts.extend(additions)
    direction_previous = direction_previous or previous
    direction_changed = (direction_previous['kind']==current['kind']
                         and direction(direction_previous) != direction(current)
                         and (direction_previous.get('at') or '') < (current.get('at') or ''))
    if not facts and not direction_changed:
        return None
    conditions=previous.get('invalidations',[])+previous.get('conditions',[])
    terms={'financial':('利润','盈利','现金流','营收','收入','财报','业绩','经营'),
           'allocation':('配置','仓位','净值','债券','权益','持仓')}
    matching=[condition for condition in conditions if any(
        any(term in condition for term in terms.get(fact['kind'],())) for fact in facts)]
    baseline = direction_previous if direction_changed else previous
    change = dict(previous=baseline['direction'], previous_adjustment=baseline.get('adjustment'),
                baseline=compact_source(baseline), current=compact_source(current), facts=facts,
                direction_changed=direction_changed,
                direction_event=(current.get('direction_event') or digest([
                    'direction-v2', current['key'], current['kind'], direction_previous['id'], current.get('direction_anchor') or current['id']])) if direction_changed else None,
                conditions=list(dict.fromkeys(matching or conditions))[:3])
    change['review_events'] = change_event_ids(change)
    return change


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
    for identity, asset_key, body in connection.execute("""
        WITH matched AS (
            SELECT analyses.id,input_json,requested_at,
                json_extract(stage.value,'$.asset.market')||'|'||json_extract(stage.value,'$.asset.kind')||'|'||
                json_extract(stage.value,'$.asset.code') AS asset_key
            FROM analyses,json_each(input_json,'$.analysis_pipeline.stages') AS stage
            WHERE status='completed' AND COALESCE(json_extract(input_json,'$.account_changed'),0)=0
                AND json_extract(stage.value,'$.status')='completed'
                AND json_type(stage.value,'$.assessment')='object'
                AND COALESCE(json_extract(stage.value,'$.research_reused'),0)=0
        ), ranked AS (
            SELECT *,row_number() OVER (PARTITION BY asset_key ORDER BY requested_at DESC,id DESC) AS position
            FROM matched WHERE asset_key IN (SELECT value FROM json_each(?))
        )
        SELECT id,asset_key, json_object('captured_at',json_extract(input_json,'$.captured_at'),
            'review_facts',json_extract(input_json,'$.review_facts'),
            'analysis_pipeline',json_object('stages',json_extract(input_json,'$.analysis_pipeline.stages')))
        FROM ranked WHERE position<=50
    """, (json.dumps(sorted(keys)),)):
        data=json.loads(body)
        matching=[source for source in analysis_sources(identity,data) if source['key'] == asset_key]
        by.extend(hydrate_sources(connection,matching,data['review_facts'],data['captured_at']))
    for identity, asset_key, body in connection.execute("""
        WITH matched AS (
            SELECT settings.id,body,json_extract(proposal.value,'$.key') AS asset_key
            FROM settings,json_each(body,'$.proposals') AS proposal
            WHERE settings.id LIKE 'action-plan:%' AND json_extract(body,'$.status')='completed'
                AND COALESCE(json_extract(proposal.value,'$.summary_omitted'),0)=0
                AND COALESCE(json_extract(proposal.value,'$.research_status'),'')<>'failed'
        ), ranked AS (
            SELECT *,row_number() OVER (PARTITION BY asset_key ORDER BY id DESC) AS position
            FROM matched WHERE asset_key IN (SELECT value FROM json_each(?))
        )
        SELECT substr(id,13),asset_key, json_object('finished_at',json_extract(body,'$.finished_at'),
            'review_facts',json_extract(body,'$.review_facts'),'research_captured_at',json_extract(body,'$.research_captured_at'),
            'proposals',json_extract(body,'$.proposals'),'stages',json_extract(body,'$.stages'))
        FROM ranked WHERE position<=30
    """, (json.dumps(sorted(keys)),)):
        data=json.loads(body)
        matching=[source for source in plan_sources(identity,data) if source['key'] == asset_key]
        by.extend(hydrate_sources(connection,matching,data['review_facts'],data['research_captured_at']))
    return persist_source_events(connection,[source for source in by if source['at']])


def research_changes(sources, held_keys, since):
    sources = report_events(sources)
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
        changed.setdefault(k, []).append(change)
    names = {source['key']: source['name'] for source in sources}
    return sorted((dict(name=names[k], **merge_changes(changes)) for k, changes in changed.items()),
                  key=lambda change:change['current']['at'],reverse=True)


def review_queue(tracks, sources, holdings, today, *, check_quantity=True):
    sources = report_events(sources)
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
        # Old reviews used their reference as a baseline. New reviews acknowledge
        # exact events, independently of the optional user-selected reference.
        prior = next((event['source'] for event in reversed(track['reviews'])
                      if 'reviewed_events' not in event and event.get('source')
                      and event['source']['kind'] != 'transaction'), origin)
        prior = by_ref.get((origin['key'],prior['kind'],prior['id']),prior)
        reviewed = {identity for event in track['reviews'] for identity in event.get('reviewed_events', [])}
        evidence_baselines = {}
        for event in track['reviews']:
            updates = event.get('evidence_updates', [])
            for update in updates:
                evidence_baselines[update['kind']] = update
        compared = []
        baselines = {source['kind']: source for source in track.get('comparison_baselines', [])}
        for kind in ('analysis', 'plan'):
            source = latest.get((origin['key'], kind))
            evidence_prior = next((event['source'] for event in reversed(track['reviews'])
                if 'reviewed_events' not in event and event.get('source') and event['source']['kind']==kind),
                baselines.get(kind, prior))
            if not source or source['at'] <= (evidence_prior.get('at') or ''):
                continue
            direction_prior = next((reference for event in reversed(track['reviews'])
                if (reference := next((row for row in event.get('direction_sources', []) if row['kind']==kind), None)
                    or (
                    event.get('source') if 'reviewed_events' not in event else None))
                and reference['kind'] == kind), evidence_prior)
            compared.append((source, source_change(evidence_prior, source, direction_prior, evidence_baselines)))
        changes = [remaining for _,change in compared if (remaining := unreviewed_change(change, reviewed))]
        change = merge_changes(changes)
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
                              holding_quantity=format(current_quantity.normalize(), 'f') if check_quantity else None,
                              review_on=track['review_on'],
                              trigger=track['trigger'], next_step=track['next_step'], revision=track['revision'],
                              origin=compact_source(origin), conditions=(origin.get('invalidations') or origin.get('conditions') or [])[:3],
                              review_events=change_event_ids(change),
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


def apply_event(track, event, holdings, body):
    current=next((asset for asset in holdings if key(asset)==track['origin']['key']),None)
    quantity=current['quantity'] if current else '0'
    if 'expected_quantity' in body:
        expected=number(body['expected_quantity'])
        if expected is None or expected!=number(quantity):
            raise ValueError('复查期间持仓数量已变化，请刷新后重新核对')
        event['reviewed_quantity']=quantity
        track['last_quantity']=quantity
    track['reviews'].append(event)
    track.update(revision=track['revision']+1,closed=event['closed'],trigger=event['trigger'],
                 review_on=event['review_on'],next_step=event['next_step'])


def acknowledge_events(connection, track, body, event, today):
    if 'reviewed_events' not in body:
        return  # Keep references in legacy clients/records backward compatible.
    identities = body['reviewed_events']
    if (not isinstance(identities, list) or len(identities) > 64 or
        any(not isinstance(identity, str) or len(identity) != 64 or
            any(char not in '0123456789abcdef' for char in identity) for identity in identities)):
        raise ValueError('本次复查事项无效，请刷新后重试')
    sources = recent_sources(connection, {track['origin']['key']})
    queue = review_queue([track], sources, [], today, check_quantity=False)
    available = set(queue[0]['review_events']) if queue else set()
    if not set(identities).issubset(available):
        raise ValueError('待复查证据已变化，请刷新后重新核对')
    event['reviewed_events'] = list(dict.fromkeys(identities))
    change = queue[0]['changed'] if queue else None
    if change:
        updates, directions = {}, {}
        for fact in change['facts']:
            if fact_event_id(fact) not in identities:
                continue
            reference = fact['source']
            source_kind = reference['kind']
            # Only advance a direction reference when its visible transition
            # was also acknowledged. Unread transitions remain independent.
            if not any(row['current']['kind']==source_kind and row['event'] not in identities
                       for row in direction_changes(change)):
                directions[source_kind] = reference
            if fact['kind'] in ('financial', 'allocation'):
                update = dict(kind=fact['kind'], snapshot=fact['snapshot'], source=reference)
                prior_update = updates.get(fact['kind'])
                if not prior_update or (update['snapshot']['period'], reference.get('evidence_at') or reference['at']) > (
                        prior_update['snapshot']['period'], prior_update['source'].get('evidence_at') or prior_update['source']['at']):
                    updates[fact['kind']] = update
        for row in direction_changes(change):
            if row['event'] in identities:
                directions[row['current']['kind']] = row['current']
        event['evidence_updates'] = list(updates.values())
        event['direction_sources'] = list(directions.values())


def install(app, db, clock, read_assets):
    @app.get('/api/thesis-reviews')
    def list_reviews():
        with db() as connection:
            connection.execute('BEGIN IMMEDIATE')
            tracks = read_tracks(connection)
            quantities={key(asset):asset['quantity'] for asset in read_assets(connection)[1]}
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
                    holding_quantities=quantities,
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
                        first.get('outcome'),first.get('review_on'),ref.get('kind'),ref.get('id'),first.get('evidence'),first.get('reviewed_events')
                    )!=(quick.get('outcome'),quick.get('review_on'),requested.get('kind'),requested.get('id'),
                        require_text(quick,'evidence','补充说明',optional=True),quick.get('reviewed_events')):
                        raise ValueError('这条判断已在跟踪中，请刷新后打开现有记录')
                return existing
            track = dict(id=identity, origin=source, created_at=stamp, closed=False, revision=0, reviews=[],
                         trigger=require_text(body, 'trigger', '复查触发条件'),
                         next_step=require_text(body, 'next_step', '下一步'),
                         review_on=review_date(body.get('review_on'), stamp[:10]))
            if 'comparison_baselines' in body:
                refs = body['comparison_baselines']
                if not isinstance(refs, list) or len(refs)>2:
                    raise ValueError('复查参照无效，请刷新后重试')
                baselines = [reviewed_source(resolve_source(connection, ref, k)) for ref in refs]
                if any(row['kind']=='transaction' for row in baselines) or len({row['kind'] for row in baselines}) != len(baselines):
                    raise ValueError('复查参照须为不同类型的研究记录')
                track['comparison_baselines'] = baselines
            if quick is not None:
                event = quick_event(connection,track,quick,stamp)
                acknowledge_events(connection,track,quick,event,stamp[:10])
                apply_event(track,event,read_assets(connection)[1],quick)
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
            acknowledge_events(connection,track,body,event,stamp[:10])
            apply_event(track,event,read_assets(connection)[1],body)
            connection.execute('UPDATE settings SET body=? WHERE id=?', (json.dumps(track, ensure_ascii=False), PREFIX + identity))
            return track
