"""Evidence-linked holding theses and portfolio sale comparisons."""
from exit_decisions import ExitDecisionError


def holding_instruction():
    return (
        '每只仍保留仓位的股票（hold、reduce、observe，以及buy/add）另给holding_review：'
        '{"status":"supported或insufficient","thesis":"当前价格下继续持有的正面逻辑",'
        '"valuation":"估值是否支持该逻辑及局限","milestone":"可观察的兑现事件或指标",'
        '"review_condition":"具体日期、期限或事件复查条件","failure_condition":"什么事实会推翻持有逻辑",'
        '"insufficiency_kind":"data_gap/evidence_unfavorable/mixed/none之一","missing_data":["实际缺少的具体资料"],'
        '"evidence_ids":[实际支持正面逻辑的本证券证据标识]}。各文字尽量60字，合计尽量300字。'
        'supported必须有非报价正面事实。低PB、尚未违约、没有必须清仓的证据均不能单独证明值得持有。'
        '亏损企业核对资产质量、减值与持续盈利能力，低PB可能反映损失而非安全边际。'
        '长期逻辑包括竞争力、盈利持续性与估值，波段逻辑包括趋势、失效条件与时效，短期逻辑包括催化兑现及期限。'
        '正面证据不足则status=insufficient并明确缺口，区分补核期间暂留与主动看好。'
        'holding_review内部的insufficiency_kind为data_gap（关键资料缺失）、evidence_unfavorable（资料已取得但当前不支持该策略）、mixed或none，missing_data为字符串数组。'
        'missing_data只列实际没有取得且影响本次决策的资料。已取得的财务报表、公告摘录、未复权价格不能重复称缺失，应指出具体未覆盖的期间、条款或指标。'
        '长期投资价值与短期波段机会分别判断，经营承压不自动否定有风险边界的反弹减持计划；等待触发条件可以现在制定有据的条件方案。'
        '若hold仅靠缺少卖出证据，应改为observe；部分纠偏保留余仓时仍可insufficient，说明暂留原因和复查期限。'
        '不得编造合理价、概率、收益率、未来日期或公司未披露的催化。价格执行区间还需说明跳空离区间后的重估条件。'
    )


def parse_holding(raw, proposal):
    if raw is None:
        return None
    if not isinstance(raw, dict) or raw.get('status') not in ('supported', 'insufficient'):
        raise ExitDecisionError('holding_review须区分有正面依据与依据不足')
    result = {'status': raw['status']}
    for field in ('thesis', 'valuation', 'milestone', 'review_condition', 'failure_condition'):
        value = raw.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > 500:
            raise ExitDecisionError('持有逻辑缺少有效的' + field)
        result[field] = value.strip()
    ids = raw.get('evidence_ids')
    if not isinstance(ids, list) or any(not isinstance(i, str) or i not in proposal['evidence_ids'] for i in ids):
        raise ExitDecisionError('持有依据只能引用本次研究已使用的本证券证据')
    if result['status'] == 'supported' and not any(i != proposal['key'] + ':quote' for i in ids):
        raise ExitDecisionError('主动持有须有非报价正面事实证据')
    if result['status'] == 'insufficient' and proposal['action'] in ('hold', 'buy', 'add'):
        raise ExitDecisionError('持有正面依据不足时须观察，不形成主动持有或新增买入')
    result['evidence_ids'] = list(dict.fromkeys(ids))
    kind=raw.get('insufficiency_kind')
    if kind is not None:
        if kind not in ('data_gap','evidence_unfavorable','mixed','none'):
            raise ExitDecisionError('持有依据不足原因类型无效')
        if (result['status']=='supported')!=(kind=='none'):
            raise ExitDecisionError('持有依据状态与不足原因矛盾')
        missing=raw.get('missing_data',[])
        if not isinstance(missing,list) or len(missing)>8 or any(not isinstance(v,str) or not v.strip() or len(v)>300 for v in missing):
            raise ExitDecisionError('缺失资料须为简短具体的列表')
        if kind in ('data_gap','mixed') and not missing:
            raise ExitDecisionError('资料缺失须说明具体影响决策的缺项')
        if kind in ('none','evidence_unfavorable') and missing:
            raise ExitDecisionError('实际存在资料缺口时应标记data_gap或mixed')
        result.update(insufficiency_kind=kind,missing_data=missing)
    return result


def portfolio_instruction():
    return (
        '若有两只以上股票子研究建议reduce/exit，顶层还给sale_comparison：'
        '{"alternatives":[{"key":"每只可减持股票标识","tradeoff":"卖它与保留它的事实取舍",'
        '"costs":"交易费用、流动性与失去修复机会的代价"}],'
        '"selection_reason":"为何优先所选证券，相比其他单卖或组合减持更适合",'
        '"remaining_risk":"选择后仍保留的经营、事件、行业及趋势风险",'
        '"revisit":"若未成交、条件变化或完成纠偏后如何复查"}。每项尽量60字。'
        'alternatives逐只覆盖本次已成功研究且action=reduce/exit的股票，包括组合暂停的。'
        '单只超限可构成优先纠偏理由，但还须比较保留其他弱持仓的风险，不能只说避免重复卖出。'
        '只比较已提供研究，不新增证据或改写目标，费用未知时说明未知，不虚构精确收益和最优组合。'
        '没有足够依据排出优劣时直说选择受约束驱动，说明可行替代与判断局限。'
    )


def quality_issues(proposals, comparison=None, studies=None):
    stocks = [p for p in proposals if '|stock|' in p['key'] and p.get('research_status') != 'failed']
    missing = [p['key'].rsplit('|', 1)[-1] for p in stocks if p['action'] != 'exit' and not p.get('holding_review')]
    issues = []
    if missing:
        issues.append('、'.join(missing) + '尚缺结构化持有逻辑、兑现条件和复查期限，需要补充研究。')
    reductions = [p for p in (studies if studies is not None else stocks)
                  if '|stock|' in p['key'] and p['action'] in ('reduce', 'exit')]
    if len(reductions) >= 2 and not comparison:
        issues.append('多只股票有调整方向，尚缺不同减仓选择的风险、费用与机会成本比较。')
    return issues
