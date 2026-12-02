"""Bounded, date-checked screening. Missing data is never a passing zero."""
import math
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
import httpx
from investment import dec, key, rules
from research import TZ

URL = 'https://push2.eastmoney.com/api/qt/clist/get'
TEMPLATE_VERSION = 'quality-trend-v1'
TEMPLATES = {
    'quality': '长期候选：上市满365天、成交额≥3000万元、0<动态市盈率≤30、0<市净率≤5；按市盈率升序，前10名再核验公开财务ROE和利润。不是内在价值或收益预测。',
    'swing': '波段候选：上市满365天、成交额≥3000万元、换手率1%～15%；按成交额降序，前10名再核验完整日线20日趋势与量比。不追逐仅有单次涨幅的标的。',
}


def fetch_universe():
    params = dict(pz=100, po=0, np=1, fltt=2, invt=2, fid='f12',
        fs='m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23', fields='f12,f13,f14,f2,f3,f6,f8,f9,f23,f26,f100,f124')
    def page(p):
        r = httpx.get(URL, params=dict(params, pn=p), timeout=15, headers={'User-Agent':'Mozilla/5.0'})
        r.raise_for_status(); data = r.json().get('data')
        if not isinstance(data, dict) or not isinstance(data.get('diff'), list):
            raise ValueError('批量行情响应无效')
        return data
    first = page(1); total = first.get('total')
    if type(total) is not int or not 1000 <= total <= 9000:
        raise ValueError('证券池规模无效')
    rows = first['diff'][:]
    with ThreadPoolExecutor(max_workers=2) as pool:
        for data in pool.map(page, range(2, math.ceil(total/100)+1)):
            if data.get('total') != total:
                raise ValueError('证券池在采集期间变化，请稍后重试')
            rows.extend(data['diff'])
    if len(rows) != total or len({(r.get('f13'), r.get('f12')) for r in rows}) != total:
        raise ValueError('分页行情不完整或存在重复，本次不产生筛选结果')
    return dict(rows=rows, count=total, source=URL, retrieved_at=datetime.now(TZ).isoformat())


def filter_universe(universe, prefs, held, expected_day, template='quality'):
    if template not in TEMPLATES:
        raise ValueError('请选择长期或波段筛选')
    result = []; excluded = {}; missing = 0
    for raw in universe['rows']:
        reason = None
        try:
            a = dict(market='SH' if raw.get('f13') == 1 else 'SZ' if raw.get('f13') == 0 else '',
                kind='stock', code=str(raw.get('f12', '')), name=str(raw.get('f14', '')),
                industry=None if raw.get('f100') in (None, '-', '') else str(raw['f100']),
                candidate=True, screen_eligible=False, quantity='0', market_value='0')
            r = rules(a)
            if not r or r['board'] not in prefs['boards']: reason = '市场或板块权限'
            elif key(a) in held: reason = '已在持仓'
            elif re.search(r'ST|退|PT', a['name'], re.I): reason = '风险状态'
            else:
                price = dec(raw['f2'], Decimal('.000001'))
                amount = dec(raw['f6'], Decimal(0))
                stamp = datetime.fromtimestamp(int(raw['f124']), TZ)
                listing = datetime.strptime(str(raw['f26']), '%Y%m%d').date()
                expected = datetime.strptime(expected_day, '%Y-%m-%d').date()
                if stamp.date() != expected or stamp.hour < 15: reason = '行情日期或收盘时点未满足'
                elif (expected-listing).days < 365: reason = '上市不足一年'
                elif amount < 30000000: reason = '流动性不足'
                elif not a['industry']: reason = '行业缺失'
                else:
                    if template == 'quality':
                        pe = dec(raw['f9']); pb = dec(raw['f23'])
                        if not (0 < pe <= 30 and 0 < pb <= 5): reason = '估值初筛不符'
                        score = pe
                    else:
                        turnover = dec(raw['f8'])
                        if not 1 <= turnover <= 15: reason = '换手率初筛不符'
                        score = -amount
                    a.update(price=str(price), source_time=stamp.isoformat(), listed_date=listing.isoformat(),
                        turnover_amount=str(amount), pe=str(raw.get('f9')), pb=str(raw.get('f23')), rank_value=str(score),
                        template=template, source=URL, screen_date=expected_day)
        except (ValueError, TypeError, KeyError, OverflowError):
            reason = '关键字段缺失或无效'; missing += 1
        if reason:
            excluded[reason] = excluded.get(reason, 0)+1
        else:
            result.append(a)
    result.sort(key=lambda a: (dec(a['rank_value']), key(a)))
    return dict(template=template, template_version=TEMPLATE_VERSION, explanation=TEMPLATES[template],
        date=expected_day, universe_count=universe['count'], passed_initial=len(result), missing_count=missing,
        excluded=excluded, shortlist=result[:10], source=URL, retrieved_at=universe['retrieved_at'])


def verify_candidate(a, research, history):
    reasons = []
    report_date = None
    if a['template'] == 'quality':
        reports = research.get('reports', [])
        eligible = [r for r in reports if r.get('published_date') and r['published_date'] <= a['screen_date']]
        if research.get('status') != 'available' or not eligible:
            reasons.append('缺少已公布的财务证据')
        else:
            r = sorted(eligible, key=lambda r:r['report_date'])[-1]
            report_date = r['report_date']
            age = (datetime.fromisoformat(a['screen_date']) - datetime.fromisoformat(r['report_date'])).days
            v = r.get('values', {})
            try:
                if age > 400 or dec(v.get('加权ROE百分比')) < 8 or dec(v.get('归母净利润元')) <= 0:
                    reasons.append('财务质量或时效不满足模板')
            except ValueError:
                reasons.append('ROE或利润缺失；金融行业等不适用标的需人工研究')
    else:
        try:
            if history.get('status') != 'available' or history.get('end_date') != a['screen_date'] or history.get('bar_count',0) < 60:
                reasons.append('日线不完整或日期不匹配')
            elif not (dec(history['return_pct']['20']) > 0 and dec(history['moving_average']['20']) > dec(history['moving_average']['60'])
                and Decimal('.8') <= dec(history['latest_volume_vs_previous_20']) <= 3):
                reasons.append('趋势或量比不满足模板')
        except (ValueError, KeyError):
            reasons.append('关键日线指标缺失')
    return {**a, 'screen_eligible':not reasons, 'verification_issues':reasons,
        'financial_report_date':report_date, 'history_end':history.get('end_date')}
