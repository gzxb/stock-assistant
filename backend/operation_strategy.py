"""Resolve per-security strategy context without changing confirmed holdings."""
import json
from datetime import datetime
from assessments import parse
from investment import dec, key

POLICY_VERSION = 'per-security-strategy-v3-swing-recovery'


def resolve(asset, saved, recommendation, now):
    fund = asset['kind'] in ('fund', 'etf')
    allowed = {'pending', 'defensive', 'broad_market', 'overseas', 'sector'} if fund else {'pending', 'long_term', 'short_term', 'swing', 'exit'}
    strategy = saved.get('strategy', 'pending')
    if strategy not in allowed:
        strategy = 'pending'
    confirmed = dict(strategy=strategy, adjustment=saved.get('exit_plan', 'none'), note=saved.get('note', ''))
    suggested = None
    if recommendation:
        try:
            stamp = datetime.fromisoformat(recommendation['captured_at'])
            age = (now-stamp).total_seconds()
            previous = recommendation['asset']
            same_holding = key(previous) == key(asset) and dec(previous['quantity']) == dec(asset['quantity'])
            if previous.get('total_cost') is not None:
                same_holding = same_holding and dec(previous['total_cost']) == dec(asset.get('total_cost'))
            if 0 <= age <= 7*86400 and same_holding:
                assessment = parse(json.dumps(recommendation['assessment']), asset)
                suggested = {k: assessment[k] for k in ('strategy', 'adjustment', 'reason', 'support', 'risks', 'invalidations', 'missing')}
                suggested.update(record_id=recommendation['record_id'], captured_at=recommendation['captured_at'])
        except (ValueError, TypeError, KeyError):
            pass
    effective, source = strategy, 'confirmed' if strategy != 'pending' else 'pending'
    if source == 'pending' and suggested and suggested['strategy'] != 'pending':
        effective, source = suggested['strategy'], 'ai_reference'
    if source == 'pending' and asset.get('candidate') and asset.get('template') in ('quality', 'swing'):
        effective, source = ('long_term' if asset['template'] == 'quality' else 'swing'), 'screen_template'
    preference_notes = {
        'break_even':'优先比较回本或反弹等待；重大风险时可建议提前退出，但须说明偏离原因。',
        'swing_recovery':'优先研究保留底仓、部分反弹减持与回落接回，核对双边费用、停止条件及复查期限；不扩大原持仓，不保证回本。',
        'compare_recovery':'仍须比较等待、部分减持和退出，不自动改写已保存意向。'
    }
    mode=confirmed['adjustment'] if confirmed['adjustment'] in preference_notes else 'compare_recovery'
    return dict(confirmed=confirmed, recommendation=suggested, effective_strategy=effective, source=source,
        exit_preference=None if fund else dict(mode=mode,note=preference_notes[mode]),
        conflict=bool(strategy != 'pending' and suggested and suggested['strategy'] not in ('pending', strategy)),
        note='已确认策略为主要依据；AI建议仅供本次研究参考，需结合当前事实复核，不自动修改持仓策略。')
