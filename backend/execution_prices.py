"""Unadjusted historical price facts, kept separate from adjusted return statistics."""
import re
from datetime import datetime
from decimal import Decimal
import httpx
from research import TZ, summarize

URL='https://web.ifzq.gtimg.cn/appstock/app/fqkline/get'


def load(code,market):
    if market not in ('SH','SZ') or not re.fullmatch(r'\d{6}',code):
        raise ValueError('暂不支持该证券实际价格日线')
    symbol=market.lower()+code
    response=httpx.get(URL,params={'param':symbol+',day,,,40,'},timeout=12,
        headers={'User-Agent':'Mozilla/5.0'})
    response.raise_for_status()
    rows=response.json().get('data',{}).get(symbol,{}).get('day')
    if not rows:raise ValueError('未取得未复权日线，不能用前复权价格替代')
    now=datetime.now(TZ);data=summarize(rows,now);bars=data['bars']
    ranges={str(n):dict(low=str(min(Decimal(b['low']) for b in bars[-n:])),
        high=str(max(Decimal(b['high']) for b in bars[-n:])),count=len(bars[-n:])) for n in (5,20)}
    return dict(status='available',source='腾讯未复权历史行情',url=URL,
        adjustment='未复权',retrieved_at=now.isoformat(),end_date=data['end_date'],
        latest=bars[-1],ranges=ranges,
        recent_sessions=bars[-20:],
        sessions_note='最近20个完整交易日未复权逐日开高低收及成交量，用于判断路径与波动；除权前后价格不自动拼接为交易机会。',
        note='已完成交易日的实际成交价格范围，仅作条件价格依据；不是合理估值、支撑阻力或成交承诺。除权及公司行为须与最新报价核对。')


def checked(source,asset,expected,calendar):
    """Reject stale bars and ex-right discontinuities before granting a citation."""
    if source.get('status')!='available':return source
    if source.get('adjustment')!='未复权' or source.get('end_date')!=expected:
        return dict(status='unavailable',reason='实际价格日线未覆盖最近完整交易日')
    q=asset.get('quote') or {};stamp=q.get('source_time','');reference=None
    try:
        at=datetime.fromisoformat(stamp)
        if at.date().isoformat()==expected and (at.hour,at.minute)>=(15,0):reference=q.get('price')
        elif calendar.previous(at.date())==expected:reference=q.get('previous_close')
        close=Decimal(str(source['latest']['close']))
        if reference is None or not close.is_finite() or abs(close-Decimal(str(reference)))>Decimal('.02'):
            raise ValueError('price continuity')
    except (ValueError,TypeError,KeyError,ArithmeticError):
        return dict(status='unavailable',reason='未复权收盘与当前报价基准未能核对，可能涉及除权或数据差异；不据此生成执行价格')
    return source
