"""Separate an exit intention from timing, partial sales and replacement evidence."""
from decimal import Decimal

VERSION = 'exit-decisions-3'
MODES = {'risk_exit', 'rebound_exit', 'rebalance', 'replacement', 'observe'}
FIELDS = ('why_now', 'why_wait', 'why_partial', 'cash_use', 'preference_response',
          'review_condition', 'exit_trigger', 'uncertainty')
REDUCTION_FIELDS = ('target_reason', 'smaller_change', 'pace')


class ExitDecisionError(ValueError):
    pass


def instruction():
    return ('股票有减仓/退出方向，或已确认策略为exit时，另输出exit_review对象：'
        '{"mode":"risk_exit/rebound_exit/rebalance/replacement/observe之一",'
        '"why_now":"为何现在动或暂不动","why_wait":"与继续持有、等反弹或回本的比较",'
        '"why_partial":"与先减一部分的比较；全退必须说明为何不分批",'
        '"cash_use":"卖出后留现金或其他用途，与不卖比较",'
        '"preference_response":"如何响应回本偏好及是否建议偏离",'
        '"review_condition":"何时或什么事实出现时复查",'
        '"exit_trigger":"等待期间什么条件触发提前减持或退出",'
        '"uncertainty":"可能判断错的反证，不保证未来跌或卖后低接",'
        '"replacement_key":替代证券标识或null}。各说明最多100字，exit_review合计尽量600字以内；'
        '有exit_review时reason最多160字，risks、invalidations每条最多80字，避免重复长篇。必须具体，不得用空泛口号代替比较。'
        'action=reduce时exit_review还必须有reduction_basis对象：'
        '{"target_reason":"结合当前仓位、风险事实和保留余仓理由，解释为何选择该目标区间",'
        '"smaller_change":"与少减一些比较，为何本次幅度更适合；不虚构收益概率",'
        '"pace":"首批调整与余仓复查的时间或事件条件，说明为何现在调整这些而非一次完成"}。每项尽量80字。'
        '超配纠偏须说明对应哪个设置上限；主动降低目标须明确是研究判断，不冒称用户要求。'
        '不得只重复8%—12%等目标数字或笼统说降低风险，必须解释保留多少风险及更小调整的取舍；'
        '无法支持具体幅度时保持observe并说明缺口，不编造看似精确的目标。'
        'exit仅表示考虑退出，不是已授权立即清仓；历史AI建议和已确认策略都不能代替当前卖出证据。'
        '单季亏损、短期走弱或不适合长期持有，不自动等于必须立即清仓；核对风险持续性、当前定价与改善反证，'
        '全退须解释为何等待和部分减持都不足以应对，不能只复述负面指标。'
        '未设置break_even仍须比较回本/反弹等待方案，不默认立即卖；已设break_even时若建议提前退出须明确解释风险为何超过等待收益。'
        'risk_exit为有当前重大风险依据而优先退出；rebound_exit为择价或分批退出，可action=reduce、direction=exit并保留正目标，'
        '也可action=observe等待；若给全额退出价格须高于当前价，不能贴当前价假称等反弹。'
        'rebalance仅用于本次部分减仓恢复约束，允许direction=exit表示后续退出意向，action只能reduce或observe，保留正目标；不能因超配直接全退。observe表示退出时机尚不足，action=observe。'
        'replacement须由组合层比较输入内已研究候选与原持仓、留现金，不能声称有未研究的更优机会；'
        '可从replacement_options选择标识，不得编造目标事实，缺少具体目标则null并保持observe。'
        '成本只用于盈亏及回本距离，不是合理价值；不能承诺回本或通过补仓摊薄、频繁做T实现回本。')


def required(proposal, asset):
    return asset.get('kind') == 'stock' and (
        proposal.get('direction', proposal['action']) in ('reduce', 'exit') or
        asset.get('strategy_basis', {}).get('confirmed', {}).get('strategy') == 'exit')


def parse(proposal, raw, asset):
    if not required(proposal, asset):
        return None
    if not isinstance(raw, dict) or raw.get('mode') not in MODES:
        raise ExitDecisionError('减仓或退出须比较立即调整、等待和部分减仓，并提供exit_review')
    result = {'mode': raw['mode']}
    for field in FIELDS:
        value = raw.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > 700:
            raise ExitDecisionError('退出比较缺少有效的' + field)
        result[field] = value.strip()
    target = raw.get('replacement_key')
    identity = '|'.join(asset[k] for k in ('market', 'kind', 'code'))
    if target is not None and (not isinstance(target, str) or len(target) > 60 or target == identity):
        raise ExitDecisionError('替代标的标识无效')
    result['replacement_key'] = target
    action = proposal['action'];mode = result['mode']
    if mode == 'observe' and action != 'observe':
        raise ExitDecisionError('尚待评估的退出时机不能直接形成买卖')
    if mode == 'rebalance' and (proposal.get('direction', action) not in ('reduce','exit') or
            action not in ('reduce', 'observe') or (action == 'reduce' and Decimal(proposal['target_max']) <= 0)):
        raise ExitDecisionError('超配调整只能部分减仓，不能直接全部退出')
    if mode in ('risk_exit', 'rebound_exit', 'replacement') and proposal.get('direction', action) not in ('reduce', 'exit'):
        raise ExitDecisionError('退出比较与持仓方向矛盾')
    if mode=='risk_exit' and action=='exit' and not any(i.rsplit(':',1)[-1] in (
            'financial_trends','announcement_pdfs','announcement_texts','income','cashflow','balance') for i in proposal['evidence_ids']):
        raise ExitDecisionError('风险优先全退须有经营、财务或公告证据，不能只凭历史价格弱势')
    if mode == 'rebound_exit' and action == 'exit' and (
            asset.get('price') is None or Decimal(proposal['price_min']) <= Decimal(asset['price'])):
        raise ExitDecisionError('等待反弹的全额退出价须高于研究时现价；当前卖出应说明风险或先部分减仓')
    if mode == 'replacement' and target is None and action != 'observe':
        raise ExitDecisionError('没有具体替代标的时只能等待比较，不能以换仓名义卖出')
    if action == 'reduce':
        basis = raw.get('reduction_basis')
        if not isinstance(basis, dict):
            raise ExitDecisionError('部分减仓须提供目标幅度、较小调整和分批节奏的reduction_basis')
        normalized = {}
        for field in REDUCTION_FIELDS:
            value = basis.get(field)
            if not isinstance(value, str) or not value.strip() or len(value) > 500:
                raise ExitDecisionError('减仓幅度依据缺少有效的' + field)
            normalized[field] = value.strip()
        result['reduction_basis'] = normalized
    return result


def recovery_context(asset):
    """Ledger arithmetic only; neither a fair value nor a price forecast."""
    raw = asset.get('diluted_unit_cost')
    price = asset.get('price')
    result = dict(cost_price=raw, current_price=price, required_rise_pct=None,
        note='账本摊薄成本用于衡量回本距离，未含未来卖出费用及可能补缴税款，不是目标价或回本概率。')
    if raw is not None and price is not None and Decimal(str(price)) > 0:
        cost = Decimal(str(raw));current = Decimal(str(price))
        if cost > current:
            result['required_rise_pct'] = format(((cost/current-1)*100).quantize(Decimal('.01')), 'f')
        else:
            result['required_rise_pct'] = '0.00'
    return result
