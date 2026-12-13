"""Turn confirmed account limits and dated disclosures into a review order."""
import json
from decimal import Decimal
from decision_framework import known_date, number
from investment import key, money, preferences

ZERO = Decimal(0)


def read_preferences(connection):
    row = connection.execute("SELECT body FROM settings WHERE id='investment-preferences'").fetchone()
    return preferences(json.loads(row[0]) if row else {})


def saved_risk_facts(connection):
    """Use the last saved disclosures and classifications, without fetching research."""
    sources = connection.execute("""
        SELECT finished_at, json_extract(input_json, '$.decision_framework.funds'),
            (SELECT json_group_object(json_extract(value,'$.key'),json_extract(value,'$.industry'))
                FROM json_each(input_json,'$.decision_framework.stocks'))
        FROM analyses WHERE status='completed'
            AND json_type(input_json, '$.decision_framework.funds')='array'
        ORDER BY finished_at DESC LIMIT 12
    """).fetchall()
    sources += connection.execute("""
        SELECT json_extract(body, '$.finished_at'),
            json_extract(body, '$.calculation.decision_framework.funds'),
            (SELECT json_group_object(json_extract(value,'$.key'),json_extract(value,'$.industry'))
                FROM json_each(body,'$.calculation.decision_framework.stocks'))
        FROM settings WHERE id LIKE 'action-plan:%'
            AND json_extract(body, '$.status')='completed'
            AND json_type(body, '$.calculation.decision_framework.funds')='array'
        ORDER BY id DESC LIMIT 12
    """).fetchall()
    result, industries = {}, {}
    for _, funds, sectors in sorted(sources, key=lambda row: row[0] or '', reverse=True):
        for fund in json.loads(funds):
            result.setdefault(fund['key'], fund)
        for k, industry in json.loads(sectors).items():
            if industry and industry!='未确认':
                industries.setdefault(k,industry)
    return list(result.values()),industries


def build(assets, cash, settings, disclosures, captured_at):
    held = [asset for asset in assets if (number(asset.get('quantity')) or ZERO) > 0]
    values = {key(asset): number(asset.get('market_value')) if asset.get('quote_usable') is True else None
              for asset in held}
    confirmed_cash = number(cash.get('amount')) if cash.get('confirmed') is True else None
    confirmed = settings.get('confirmed') is True
    reserve = number(settings.get('cash_reserve')) if confirmed else None
    stock_limit = number(settings.get('stock_limit')) if confirmed else None
    single_limit = number(settings.get('single_limit')) if confirmed else None
    industry_limit = number(settings.get('industry_limit')) if confirmed else None
    valuation_complete = all(value is not None for value in values.values())
    total = sum(values.values(), confirmed_cash) if valuation_complete and confirmed_cash is not None else None
    stocks = [asset for asset in held if asset['kind'] == 'stock']
    funds = {fund['key']: fund for fund in disclosures}

    def weight(value):
        return value / total * 100 if total and value is not None else None

    def fmt(value):
        return money(value) if value is not None else None

    def crossed(value, limit):
        return value is not None and limit is not None and value > limit

    stock_value = sum((values[key(asset)] or ZERO for asset in stocks), ZERO)
    stock_weight = weight(stock_value)
    industries = {}
    unknown_industry = []
    for asset in stocks:
        k = key(asset)
        industry = asset.get('industry')
        if not industry or industry in ('未确认', '未知', '--', '-'):
            unknown_industry.append(k)
            continue
        industries[industry] = industries.get(industry, ZERO) + (values[k] or ZERO)
    industry_breaches = {name: weight(value) for name, value in industries.items()
                         if crossed(weight(value), industry_limit)}

    issues = []
    if confirmed_cash is None:
        issues.append(dict(code='cash_unconfirmed', text=cash.get('confirmation_note') or '请核对当前可用资金。'))
    if not confirmed:
        issues.append(dict(code='settings_unconfirmed', text='请先确认组合仓位上限和资金储备。'))
    if reserve is not None and confirmed_cash is not None and confirmed_cash < reserve:
        issues.append(dict(code='cash_below_reserve', text=f'可用资金低于预留额 ¥{money(reserve - confirmed_cash)}，先核对资金安排。'))
    if not valuation_complete:
        issues.append(dict(code='valuation_incomplete', text='部分持仓缺可用报价，补齐后再核对组合仓位。'))
    if crossed(stock_weight, stock_limit):
        issues.append(dict(code='stock_over_limit', text=f'直接股票仓位 {money(stock_weight)}% 超过 {stock_limit}% 上限，复查现有持仓。'))
    if unknown_industry and industry_limit is not None:
        issues.append(dict(code='industry_incomplete', text='部分股票行业未核实，行业集中度核对尚未完成。'))
    for name, value in industry_breaches.items():
        issues.append(dict(code='industry_over_limit', text=f'已归类的{name}股票占比 {money(value)}%，超过 {industry_limit}% 行业上限。'))

    equity, bonds, unknown_value = stock_value, ZERO, ZERO
    unknown_funds = []
    rows = []
    for asset in assets:
        k = key(asset)
        is_held = k in values
        value = values.get(k)
        share = weight(value)
        single_over_limit = is_held and asset['kind'] == 'stock' and crossed(share, single_limit)
        breaches, gaps = [], []
        if is_held and value is None:
            gaps.append('估值待核对')
        if is_held and asset['kind'] == 'stock':
            if single_over_limit:
                breaches.append(f'单只仓位 {money(share)}% 超过 {single_limit}% 上限')
            if asset.get('industry') in industry_breaches:
                breaches.append('所属行业的已知持仓超过集中度上限')
            elif k in unknown_industry and industry_limit is not None:
                gaps.append('行业待确认')
            if crossed(stock_weight, stock_limit):
                breaches.append('直接股票总仓位超限')
        if is_held and asset['kind'] != 'stock':
            fund = funds.get(k, {})
            dated = known_date(fund.get('allocation_date'), captured_at[:10])
            equity_pct = number(fund.get('equity_pct')) if dated and not fund.get('unknown_exposure') else None
            bond_pct = number(fund.get('bond_pct')) if dated else None
            if equity_pct is None:
                unknown_funds.append(dict(key=k, name=asset.get('name') or asset['code'], value=fmt(value)))
                unknown_value += value or ZERO
                gaps.append('基金权益穿透待核对')
            elif value is not None:
                equity += value * equity_pct / 100
            if bond_pct is not None and value is not None:
                bonds += value * bond_pct / 100
        reasons = breaches + gaps
        level = 'limit' if breaches else 'coverage' if gaps else 'holding' if is_held else 'candidate'
        rows.append(dict(key=k, name=asset.get('name') or asset['code'], level=level,
                         reasons=reasons, weight_pct=fmt(share), single_over_limit=single_over_limit))

    # Review confirmed breaches before gaps, then existing holdings before candidates.
    priorities = {'limit': 0, 'coverage': 1, 'holding': 2, 'candidate': 3}
    rows.sort(key=lambda row: (
        priorities[row['level']],
        -(values.get(row['key']) or ZERO)))
    return dict(captured_at=captured_at, issues=issues, priorities=rows,
                complete_valuation=valuation_complete, cash=fmt(confirmed_cash), cash_reserve=fmt(reserve),
                cash_headroom=fmt(max(ZERO, confirmed_cash - reserve)) if confirmed_cash is not None and reserve is not None else None,
                stock_weight_pct=fmt(stock_weight), stock_limit_pct=fmt(stock_limit), single_limit_pct=fmt(single_limit),
                industry_limit_pct=fmt(industry_limit), disclosed_equity_pct=fmt(weight(equity)),
                disclosed_bond_pct=fmt(weight(bonds)), unknown_funds=unknown_funds,
                known_unpenetrated_fund_value=fmt(unknown_value),
                note='仓位上限用于风险核对。配置目标须有独立依据。基金敞口按已披露历史比例估算，权益穿透未知项单列。')


def for_security(review, security_key):
    # Keep the portfolio boundary and the task for this security, without naming other holdings.
    return {**{k: review[k] for k in ('cash_headroom', 'stock_weight_pct', 'stock_limit_pct',
                                      'single_limit_pct', 'industry_limit_pct', 'note') if k in review},
            'priority': next((row for row in review.get('priorities', []) if row['key'] == security_key), None),
            'portfolio_flags': sorted({issue['code'] for issue in review.get('issues', [])})}
