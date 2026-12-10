"""Provider-classified order flow; never infer actual investor identities."""
import re
from datetime import datetime
from decimal import Decimal

from research import TZ
from research_sources import collect, numeric, request

URL = 'https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get'
NOTE = ('主力为供应商按成交单大小划分的大单与超大单估算，不识别真实机构身份，'
        '不等于资金实际进出市场；净买入不保证上涨，净卖出不单独构成退出依据。'
        '结合价格、成交量、催化和基本面；缺失或过期资料保持未知。')
INSTRUCTION = ('capital_flow和industry_capital_flow是同供应商成交分类估算，不是独立交叉验证或真实主力身份。'
    '区分current_session盘中累计与windows完整交易日，注明日期和缺项；5/10/20日净额是样本合计，'
    'mean_daily_main_share_pct是每日净额占当日成交额比例的算术均值，不是区间净额/区间成交额。'
    '只在日期完全一致时比较行业同期比例，不比较个股与行业绝对净额大小。'
    '短期和波段结合量价确认、催化和费用，长期主要看经营估值与逻辑失效；'
    '短期和波段操作理由应说明资金与量价是否一致，无法核验时写明，不强凑方向。'
    '资金流向不能单独支持买卖或证明吸筹出货。缺失不当净流出，也不自动要求退出。')


def history(secid, expected_code, expected_name=None, as_of=None):
    now = as_of or datetime.now(TZ)
    data = request(URL, dict(secid=secid, lmt=40, klt=101,
        fields1='f1,f2,f3,f7', fields2=','.join('f'+str(n) for n in range(51, 64)))).json().get('data')
    if not isinstance(data, dict) or data.get('code') != expected_code:
        raise ValueError('资金流证券身份不匹配')
    if expected_name is not None and data.get('name') != expected_name:
        raise ValueError('行业资金流名称不匹配')
    raw = data.get('klines')
    if not isinstance(raw, list) or not raw:
        raise ValueError('资金流记录为空')
    rows = []; seen = set()
    fields = ('main_net_cny', 'small_net_cny', 'medium_net_cny', 'large_net_cny',
              'super_large_net_cny', 'main_share_pct', 'small_share_pct',
              'medium_share_pct', 'large_share_pct', 'super_large_share_pct',
              'close', 'change_pct')
    for line in raw:
        parts = line.split(',')
        if len(parts) != 13:
            raise ValueError('资金流字段结构变化')
        date = datetime.strptime(parts[0], '%Y-%m-%d').date()
        if date > now.date() or date in seen:
            raise ValueError('资金流日期无效')
        seen.add(date)
        row = dict(date=date.isoformat(), **dict(zip(fields, (numeric(v) for v in parts[1:]))))
        if row['close'] is not None and Decimal(row['close']) <= 0:
            raise ValueError('资金流价格无效')
        for field in fields[5:10]:
            if row[field] is not None and abs(Decimal(row[field])) > 100:
                raise ValueError('资金流占比无效')
        rows.append(row)
    rows.sort(key=lambda r:r['date'])
    current = next((r for r in rows if r['date'] == now.date().isoformat()), None)
    if current:
        current = dict(current, session_state='provisional' if now.hour < 16 else 'provider_end_of_day',
                       note='当日供应商累计值，可能延迟或修订；不是逐笔实时成交。')
    completed = [r for r in rows if r['date'] < now.date().isoformat() or now.hour >= 16]
    windows = {}
    for n in (5, 10, 20):
        sample = completed[-n:]
        dates = [r['date'] for r in sample]
        valid = len(sample) == n and all(r['main_net_cny'] is not None for r in sample)
        ratios = len(sample) == n and all(r['main_share_pct'] is not None for r in sample)
        windows[str(n)] = dict(status='available' if valid else 'insufficient_data', count=len(sample),
            dates=dates, start_date=dates[0] if dates else None, end_date=dates[-1] if dates else None,
            main_net_cny=str(sum((Decimal(r['main_net_cny']) for r in sample), Decimal(0))) if valid else None,
            positive_days=sum(Decimal(r['main_net_cny']) > 0 for r in sample) if valid else None,
            mean_daily_main_share_pct=str((sum((Decimal(r['main_share_pct']) for r in sample), Decimal(0))/n).quantize(Decimal('.01'))) if ratios else None,
            aggregate_turnover_share_pct=None,
            note='最近已返回的完整交易日样本，停牌或源缺日不补零；占比均值不等于区间成交额加权比例。')
    if not any(r['main_net_cny'] is not None for r in rows):
        raise ValueError('资金流关键字段全缺失')
    return dict(source='东方财富成交分类资金流', url=URL, code=expected_code, name=data.get('name'),
        missing_main_days=sum(r['main_net_cny'] is None for r in rows),
        end_date=rows[-1]['date'], latest=rows[-1], current_session=current, windows=windows,
        sample_count=len(rows), recent_sessions=rows[-20:], units='净额为元，占比为百分比', notes=NOTE)


def stock_flow(code, market):
    if market not in ('SH', 'SZ') or not re.fullmatch(r'\d{6}', code):
        raise ValueError('该市场资金流暂不支持')
    return history(('1.' if market == 'SH' else '0.')+code, code)


def industry_flow(code, market):
    info = collect('valuation_history', code, market)
    raw = str(info.get('source_industry_code') or '')
    name = info.get('industry')
    if info.get('status') != 'available' or not re.fullmatch(r'\d{3,4}', raw) or not name:
        raise ValueError('行业映射未核实')
    board = 'BK'+raw.zfill(4)
    return dict(history('90.'+board, board, name), industry=name,
                mapping_note='供应商行业分类，已核对板块代码与名称，不代表全部业务暴露。')


LOADERS = {'capital_flow':stock_flow, 'industry_capital_flow':industry_flow}
