"""Conditional partial-position recovery, with Decimal fee checks."""
from decimal import Decimal
from exit_decisions import ExitDecisionError

MODE = 'swing_recovery'


def instruction():
    return (
        'exit_plan=swing_recovery表示用户希望利用原持仓做波段降低净投入，保留底仓并逐步修复亏损。'
        '优先评估反弹减持、回落后重新判断接回的条件，不能只重复退出或无期限等待。'
        '另给recovery_review对象：{"status":"eligible/watch/avoid",'
        '"reason":"当前是否适合波段及依据","tradable_pct":占当前持仓的机动比例或null,'
        '"sell_min":反弹减持区间下界或null,"sell_max":上界或null,'
        '"buyback_min":回落接回研究区间下界或null,"buyback_max":上界或null,'
        '"sell_condition":"减持确认条件","buyback_condition":"接回前必须重新确认的条件",'
        '"stop_condition":"停止波段、趋势破位或重大风险处置条件",'
        '"review_condition":"复查期限或事件","opportunity_cost":"卖飞、跌势不回及费用风险",'
        '"evidence_ids":[本证券实际引用证据]}。每项文字尽量60字。'
        'eligible须有已核实未复权价格依据，0<机动比例<100，并保留底仓，接回上界低于卖出下界。'
        'watch表示尚无足够价格或趋势确认，列出具体待观察条件，不强凑价差。avoid须解释流动性或持续重大经营风险为何不适合。'
        '区分条件尚未触发和资料缺失。可用recent_sessions逐日路径、成交量及ranges研究有据的反弹减持条件，无需未来先触发才制定方案；历史高低点本身不足以证明有效支撑或必然往返。'
        '费率未确认时使用preferences的费用假设和缓冲做试算，不把精确个人费率或实时盘口已知作为所有条件研究的前提；执行前再核对。'
        '当前仅形成先减持方案，action=reduce的条件价必须等于sell_min/sell_max；接回是待重新研究的条件，不同时发出买单。'
        '不增加原持仓总量、不使用杠杆、不为降低成本追加投入。卖出后涨走可不接回，跌破逻辑或重大风险时停止接回。'
        'A股T+1、可卖数、交易单位、双边佣金和卖出税款须考虑，价差不足覆盖费用时观察。'
        '降低每股净投入仅是同数量卖高买低且实际成交后的算术情景，不能保证回本，不靠频繁交易追赶亏损。'
        '如建议直接全退，必须risk_exit并说明为何重大风险超过保留底仓及波段修复收益。'
    )


def parse(raw, proposal, asset):
    from investment import dec
    selected = asset.get('strategy_basis', {}).get('confirmed', {}).get('adjustment') == MODE
    selected = selected or asset.get('holding_strategy', {}).get('exit_plan') == MODE
    if not selected:
        return None
    if not isinstance(raw, dict) or raw.get('status') not in ('eligible', 'watch', 'avoid'):
        raise ExitDecisionError('波段修复须提供recovery_review，区分可研究、等待与不适合')
    result = {'status': raw['status']}
    for field in ('reason','sell_condition','buyback_condition','stop_condition','review_condition','opportunity_cost'):
        value = raw.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > 700:
            raise ExitDecisionError('波段修复缺少有效的' + field)
        result[field] = value.strip()
    ids = raw.get('evidence_ids')
    if not isinstance(ids, list) or any(not isinstance(i,str) or i not in proposal['evidence_ids'] for i in ids):
        raise ExitDecisionError('波段修复引用须来自本证券本次研究证据')
    result['evidence_ids'] = list(dict.fromkeys(ids))
    for field in ('tradable_pct','sell_min','sell_max','buyback_min','buyback_max'):
        result[field] = None if raw.get(field) is None else str(dec(raw[field], Decimal(0)))
    if proposal['action'] in ('buy','add'):
        raise ExitDecisionError('波段修复先研究原持仓减持，接回须成交后重新核对，不形成新增买入')
    if proposal['action'] == 'exit' and proposal.get('exit_review',{}).get('mode') != 'risk_exit':
        raise ExitDecisionError('波段修复偏好下全退须说明重大风险与波段修复的比较')
    if result['status'] == 'eligible':
        if any(result[f] is None for f in ('tradable_pct','sell_min','sell_max','buyback_min','buyback_max')):
            raise ExitDecisionError('可研究波段须提供机动比例、减持及接回研究区间')
        if not Decimal(0) < dec(result['tradable_pct']) < 100:
            raise ExitDecisionError('波段机动比例须大于0且小于100，保留底仓')
        if not 0 < dec(result['buyback_min']) <= dec(result['buyback_max']) < dec(result['sell_min']) <= dec(result['sell_max']):
            raise ExitDecisionError('波段接回研究区间须低于减持区间')
        if proposal['key']+':execution_prices' not in ids or (asset.get('execution_prices') or {}).get('status') != 'available':
            raise ExitDecisionError('波段价格须引用核验可用的未复权实际价格结构')
        if proposal['action'] == 'reduce' and (dec(proposal['price_min']) != dec(result['sell_min']) or dec(proposal['price_max']) != dec(result['sell_max'])):
            raise ExitDecisionError('本次减持价格须与波段减持区间一致')
    elif proposal['action'] == 'reduce':
        raise ExitDecisionError('波段未通过研究时先观察，风险调整须另行明确比较')
    return result


def preview(review, asset, settings, batches=1):
    from investment import dec, fees, legal_quantity, money, rules
    result = dict(status='pending', quantity=None)
    if review['status'] != 'eligible':
        return result
    rule = rules(asset)
    if not rule or asset.get('sellable') is None:
        return result
    current = dec(asset['quantity'])
    available = min(current, dec(asset['sellable']))
    desired = min(current * dec(review['tradable_pct']) / 100, available)
    quantity = legal_quantity(desired, rule, True, available)
    if quantity <= 0 or quantity >= current:
        return dict(result, note='当前机动份额不足一笔合法部分交易，先观察。')
    if quantity < rule['minimum'] * batches:
        return dict(result, note='机动份额不足当前分批次数的合法交易数量，先调整分批或重新研究。')
    sell_price = dec(review['sell_min'])
    buy_price = dec(review['buyback_max'])
    if any(dec(review[f]) % dec(rule['tick']) for f in ('sell_min','sell_max','buyback_min','buyback_max')):
        return dict(result, note='研究区间不符合最小报价单位，需重新研究。')
    base = (quantity / batches / rule['step']).to_integral_value(rounding='ROUND_DOWN') * rule['step']
    parts = [base] * (batches - 1) + [quantity - base * (batches - 1)]
    sell_fee = dec(fees(quantity * sell_price, 'sell', settings, [q * sell_price for q in parts])['total'])
    buy_fee = dec(fees(quantity * buy_price, 'buy', settings, [q * buy_price for q in parts])['total'])
    net = quantity * (sell_price - buy_price) - sell_fee - buy_fee
    return dict(status='illustration' if net > 0 else 'fee_blocked', quantity=str(quantity),
        sell_fees=money(sell_fee), buy_fees=money(buy_fee), net_difference=money(net),
        diluted_cost_change=str((net/current).quantize(Decimal('.000001'))),
        note='按同数量在减持下界卖出、接回上界买入计算，含两笔费用假设；未计滑点及未知红利税。接回仍须卖出成交后重新分析和确认资金。')
