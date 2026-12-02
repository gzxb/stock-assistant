"""Validate model suggestions before presenting any actionable draft."""
import json
import re
from decimal import Decimal

LABELS={'pending':'证据不足','long_term':'长期持有','short_term':'短期持有','swing':'波段持有','exit':'考虑退出',
        'defensive':'稳健配置','broad_market':'宽基配置','overseas':'海外分散','sector':'行业补充'}

def instruction(asset):
    fund=asset.get('kind') in ('fund','etf')
    choices='pending/defensive/broad_market/overseas/sector' if fund else 'pending/long_term/short_term/swing/exit'
    return ('请仅输出一个JSON对象，不用代码块。字段：strategy（'+choices+'之一），'
        'adjustment（'+('maintain/observe/redeem/none' if fund else 'none/break_even/swing_recovery')+'之一），'
        'reason（核心理由字符串），support（支持证据字符串数组），risks（反对证据字符串数组），'
        'watch（观察条件字符串数组），invalidations（失效条件字符串数组），missing（缺项字符串数组），'
        'report（简体中文完整分析字符串，含证据日期与链接，最多1200字）。'
        '必须区分证据不足与考虑退出，不因用户当前待评估就重复待评估。'
        '可选price_alert为null或{direction:above/below,threshold:正数,evidence:价格依据字符串}；'
        '只对沪深股票/ETF且有当前未复权报价时提出价格提醒，禁止直接用前复权均线当实际价格阈值。'
        '以上都是草案，不更改用户策略或自动交易。')

def parse(text,asset):
    raw=text.strip()
    if raw.startswith('```'):raw=re.sub(r'^```(?:json)?\s*|\s*```$','',raw)
    data=json.loads(raw)
    fund=asset.get('kind') in ('fund','etf')
    allowed={'pending','defensive','broad_market','overseas','sector'} if fund else {'pending','long_term','short_term','swing','exit'}
    if not isinstance(data,dict) or data.get('strategy') not in allowed:raise ValueError('策略字段无效')
    if data.get('adjustment') not in ({'maintain','observe','redeem','none'} if fund else {'none','break_even','swing_recovery'}):raise ValueError('调整字段无效')
    for key in ('reason','report'):
        if not isinstance(data.get(key),str) or not data[key].strip() or len(data[key])>12000:raise ValueError('评估正文无效')
    for key in ('support','risks','watch','invalidations','missing'):
        if not isinstance(data.get(key),list) or len(data[key])>12 or any(not isinstance(x,str) or len(x)>1000 for x in data[key]):raise ValueError('评估条件无效')
    if data['strategy']=='pending' and not data['missing']:raise ValueError('证据不足必须说明缺项')
    price=data.get('price_alert')
    if price is not None:
        if asset.get('market') not in ('SH','SZ') or asset.get('kind') not in ('stock','etf'):raise ValueError('不支持该标的价格提醒')
        if not isinstance(price,dict) or price.get('direction') not in ('above','below'):raise ValueError('价格方向无效')
        amount=Decimal(str(price.get('threshold')))
        if not amount.is_finite() or amount<=0 or amount>1000000:raise ValueError('价格阈值无效')
        if not isinstance(price.get('evidence'),str) or not price['evidence'].strip() or len(price['evidence'])>1000:raise ValueError('提醒缺少依据')
        data['price_alert']=dict(direction=price['direction'],threshold=str(amount),evidence=price['evidence'])
    return {k:data.get(k) for k in ('strategy','adjustment','reason','support','risks','watch','invalidations','missing','report','price_alert')}

def render(data):
    return 'AI建议：'+LABELS[data['strategy']]+'\n\n'+data['report']
