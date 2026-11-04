"""Public daily-bar evidence and deterministic, close-based statistics."""
from datetime import datetime, timezone, timedelta
from decimal import Decimal
import re
import httpx

TZ = timezone(timedelta(hours=8))


def summarize(rows, now=None):
    now = now or datetime.now(TZ)
    now = now.astimezone(TZ)
    bars = []
    previous_date = None
    for row in rows:
        day = datetime.strptime(row[0], '%Y-%m-%d').date()
        if previous_date is not None and day <= previous_date:
            raise ValueError('日线日期重复或乱序')
        previous_date = day
        if day > now.date():
            raise ValueError('日线日期晚于采集日期')
        # Exclude today's unfinished/just-closed bar until the source has settled.
        if day == now.date() and now.hour < 16:
            continue
        opening, close, high, low, volume = [Decimal(str(x)) for x in row[1:6]]
        if not all(x.is_finite() for x in (opening, close, high, low, volume)):
            raise ValueError('日线存在非有限数值')
        if low <= 0 or volume < 0 or not low <= min(opening, close) <= max(opening, close) <= high:
            raise ValueError('日线价格或成交量无效')
        bars.append(dict(date=day.isoformat(),open=str(opening),close=str(close),high=str(high),low=str(low),volume=str(volume)))
    if not bars:
        raise ValueError('没有完整日线')
    bars = bars[-120:]
    closes = [Decimal(b['close']) for b in bars]
    volumes = [Decimal(b['volume']) for b in bars]
    def rounded(value):return str(value.quantize(Decimal('.01')))
    returns = {str(n): rounded((closes[-1]/closes[-n-1]-1)*100) if len(closes)>n else None for n in (5,20,60)}
    means = {str(n): rounded(sum(closes[-n:])/n) if len(closes)>=n else None for n in (5,20,60)}
    peak = closes[0]; drawdown = Decimal(0)
    for close in closes:
        peak = max(peak,close)
        drawdown = min(drawdown,(close/peak-1)*100)
    volume_ratio = None
    if len(volumes)>=21:
        base = sum(volumes[-21:-1])/20
        if base>0:volume_ratio=rounded(volumes[-1]/base)
    return dict(start_date=bars[0]['date'],end_date=bars[-1]['date'],bar_count=len(bars),bars=bars,
                return_pct=returns,moving_average=means,max_close_drawdown_pct=rounded(drawdown),
                latest_volume_vs_previous_20=volume_ratio,
                metric_notes='涨跌幅为5/20/60个日线间隔；均线为5/20/60条收盘价均值；回撤仅为所示区间收盘价回撤，不是持仓收益或盘中回撤。成交量比为最新完整日线与此前20条日线均量之比。')


def daily_history(code, market):
    if market not in ('SH','SZ') or not re.fullmatch(r'\d{6}',code):
        raise ValueError('暂不支持该证券日线')
    symbol=market.lower()+code
    response=httpx.get('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get',
                       params={'param':symbol+',day,,,140,qfq'},timeout=12,
                       headers={'User-Agent':'Mozilla/5.0'})
    response.raise_for_status()
    data=response.json()['data'][symbol]
    # Never silently substitute unadjusted bars for requested adjusted bars.
    rows=data.get('qfqday')
    if not rows:raise ValueError('未取得前复权日线')
    now=datetime.now(TZ)
    return dict(status='available',source='腾讯历史行情',adjustment='前复权',
                retrieved_at=now.isoformat(),**summarize(rows,now))
