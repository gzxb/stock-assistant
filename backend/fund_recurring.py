"""Weekly manual fund budget. Recommendations never place orders or change units."""
from datetime import timedelta
from decimal import Decimal, ROUND_DOWN

from investment import dec, key, money

DEFAULTS = dict(enabled=False, weekday=3, base_amount='1000', min_amount='500',
                max_amount='1500', allow_pause=True, fund_keys=[])


def settings(body):
    if not isinstance(body, dict):raise ValueError('基金定投设置格式无效')
    result={**DEFAULTS, **{k:body[k] for k in DEFAULTS if k in body}}
    if type(result['enabled']) is not bool or type(result['allow_pause']) is not bool:
        raise ValueError('定投开关格式无效')
    if type(result['weekday']) is not int or not 0<=result['weekday']<=6:
        raise ValueError('请选择每周执行日')
    for name in ('base_amount','min_amount','max_amount'):
        value=dec(result[name],Decimal('0.01'),Decimal('1000000'))
        if value!=value.quantize(Decimal('.01')):raise ValueError('定投金额最多两位小数')
        result[name]=money(value)
    if not dec(result['min_amount'])<=dec(result['base_amount'])<=dec(result['max_amount']):
        raise ValueError('定投下限须不高于基准，基准须不高于上限')
    keys=result['fund_keys']
    if not isinstance(keys,list) or len(keys)>500 or any(not isinstance(k,str) for k in keys) or len(set(keys))!=len(keys):
        raise ValueError('参与定投的基金列表无效')
    result['fund_keys']=sorted(keys)
    return result


def context(plan, today, executed=None):
    monday=today-timedelta(days=today.weekday())
    return dict(**plan, week=monday.isoformat(), scheduled_date=(monday+timedelta(days=plan['weekday'])).isoformat(),
                scope='selected_funds' if plan['fund_keys'] else 'all_current_funds',execution=executed or dict(total='0.00',items=[]),
                note='每周预算而非每次询问预算；多次生成是替代方案，不叠加。非执行日仅提前研究或回看，节假日自行决定顺延，不自动补投。')


def instruction():
    return ('输入fund_recurring是用户每周手动定投计划。仅当enabled=true时：'
        'fund_keys为空表示全部当前场外基金参与评估，绝不表示没有基金参与；scope=all_current_funds时无需用户逐只勾选。'
        '单标的输入有security_in_scope时，以该字段核对本基金是否参加计划。'
        '每个场外基金建议增加fund_weight字段（0到100的相对分配权重），0表示本周不投；买入方向仍用hold，卖出方向用reduce/exit，与本周投入分开判断。'
        '每只基金同时给fund_decision：invest=证据支持投入，no_add=有具体依据建议本周不追加，insufficient_data=关键资料不足无法判断；资料缺失不能写成已证实不宜投资。'
        '基准金额是正常周投入起点；只有配置偏离、风险变化或有依据的机会差异才建议上下调整。不要把等到最佳估值、完整实时持仓或个人渠道费率全部已知作为所有基金定投的统一前提。'
        '区分影响配置结论的关键缺口与执行前核对事项；若关键缺口确实阻碍判断，明确说明，不能为满足基准强行分配。'
        '缺少全量持仓、精确久期或融资明细，不自动否决所有小额定投；结合已披露结构及回撤，解释该缺口为何会改变本次投入判断。'
        '正权重仅限计划范围内、非减持退出且有非报价事实证据的基金。结合配置用途、股票基金重叠、估值与风险，不单看短期涨跌。'
        'JSON顶层增加fund_weekly:{adjustment_pct:相对基准增减百分比,reason:总额调整理由}，-100表示暂停；金额由程序计算。'
        'fund_weekly另给comparison_reason和risk_reason字符串：汇总阶段前者须逐项说明同用途基金的指数范围、公布费用、费后表现证据与取舍；后者比较本次投入、留现金及债券补充对整个组合风险的影响。'
        '汇总输入若有previous_weekly_plan，是本周上一份建议而非已执行事实；若总额或基金分配变化，fund_weekly另给change_reason说明变化的证据与取舍。采集时间改变不证明事实改变；没有新事实时明确是重新权衡，不编造市场变化。'
        '使用decision_framework中的基金比较，不能先任选一只，再以另一只用途重复为由排除它。选择高费率基金须说明其增量价值及尚未验证之处；不能因资料页可用就推断增强有效。'
        '债券基金有风险不等于比股票基金风险更高；降低新增投入金额不等于降低现有组合权益风险。单基金阶段这两个字段仅说明自身依据，最终由组合统一比较。'
        '调整幅度遵守min_amount/max_amount，暂停须allow_pause。资料不足不编造分配，权重设0并解释；不得将缺证据当成风险已排除。'
        '单基金阶段主要给该基金投入判断、权重及依据，fund_weekly.adjustment_pct用0作为待组合评估的基准，不凭单只资料缺失建议整个组合降至下限。组合汇总独立确定本周总额与相对权重。'
        '汇总必须逐只覆盖全部基金；全部权重为0时明确是有依据不投还是分配未完成，不同时声称已形成500元等正额定投方案。不允许暂停与不追加判断冲突时提示待确认，不编造分配。'
        '存在计划内基金研究失败或关键资料不足时，总体结论为待完成；不得在摘要或总额理由中将其写成已完成的本周暂停判断。'
        '赎回理由独立说明，持有期限和渠道费率未知时提醒核对，不估算实际赎回到账金额或份额；未到账赎回款不用于投入。'
        '未投入额度不滚入下周，多次问询不产生新增预算。')


def parse_budget(data):
    if not isinstance(data,dict) or not isinstance(data.get('reason'),str) or not data['reason'].strip() or len(data['reason'])>3000:
        raise ValueError('基金定投建议缺少总额调整理由')
    result=dict(adjustment_pct=str(dec(data.get('adjustment_pct'),Decimal(-100),Decimal(100000))),reason=data['reason'])
    for field in ('comparison_reason','risk_reason','change_reason'):
        value=data.get(field,'')
        if not isinstance(value,str) or len(value)>4000:raise ValueError('基金比较或风险说明格式无效')
        result[field]=value.strip()
    return result


def calculate(plan, budget, assets, proposals, cash, preferences, today, executed=None):
    """Allocate cents only, leaving every unallocated cent in cash."""
    schedule=context(plan,today,executed)
    spent={r['key']:dec(r['amount']) for r in (executed or {}).get('items',[])}
    spent_total=sum(spent.values(),Decimal(0))
    funds={key(a):a for a in assets if a['kind']=='fund'}
    allowed=set(plan['fund_keys']) if plan['fund_keys'] else set(funds)
    rows=[];eligible=[]
    complete=all(a.get('market_value') is not None and a.get('quote_usable') is not False for a in assets)
    for p in proposals:
        if p['key'] not in funds:continue
        a=funds[p['key']];reason=None
        if p['key'] not in allowed:reason='未加入本周定投范围'
        elif p['action'] in ('reduce','exit'):reason='本次建议减持或退出，不同时追加投入'
        elif p.get('summary_omitted'):reason='组合汇总未完成该基金分配，保留单基金研究供参考'
        elif p.get('fund_decision','insufficient_data')=='insufficient_data' and dec(p.get('fund_weight','0'))<=0:reason='关键资料不足，尚不能判断本周是否追加'
        elif p['action']=='observe':reason='有依据建议本周不追加'
        elif not a.get('quote_usable'):reason='基金净值日期或报价不可用，暂不分配金额'
        elif not complete:reason='组合估值不完整，暂不分配金额'
        elif not any(e!=p['key']+':quote' for e in p['evidence_ids']):reason='缺少可用研究事实，暂不分配金额'
        elif dec(p.get('fund_weight','0'))<=0:reason='本周不追加投入'
        row=dict(key=p['key'],name=a.get('name',a['code']),code=a['code'],amount='0.00',
                 action=p['action'],reason=p['reason'],portfolio_note=p.get('portfolio_note',''),note=reason,weight=p.get('fund_weight','0'),
                 decision=p.get('fund_decision','invest' if dec(p.get('fund_weight','0'))>0 else 'insufficient_data'),
                 included=p['key'] in allowed,summary_omitted=bool(p.get('summary_omitted')))
        rows.append(row)
        if reason is None:eligible.append(row)
    base=dec(plan['base_amount']);requested=base*(1+dec(budget['adjustment_pct'])/100)
    target=Decimal(0) if requested==0 and plan['allow_pause'] else max(dec(plan['min_amount']),min(dec(plan['max_amount']),requested))
    available=max(Decimal(0),dec(cash)-dec(preferences['cash_reserve']))
    if preferences.get('trade_budget') is not None:available=min(available,dec(preferences['trade_budget']))
    remaining=max(Decimal(0),target-spent_total)
    total=min(remaining,available).quantize(Decimal('.01'),rounding=ROUND_DOWN) if eligible else Decimal(0)
    weight=sum((dec(row['weight']) for row in eligible),Decimal(0))
    # Fill gaps against this week's target mix, not a second copy of the original budget.
    gaps={r['key']:max(Decimal(0),target*dec(r['weight'])/weight-spent.get(r['key'],Decimal(0))) for r in eligible} if weight else {}
    gap_total=sum(gaps.values(),Decimal(0));allocated=Decimal(0)
    eligible=[r for r in eligible if gaps[r['key']]>0]
    for index,row in enumerate(eligible):
        value=total-allocated if index==len(eligible)-1 else (total*gaps[row['key']]/gap_total).quantize(Decimal('.01'),rounding=ROUND_DOWN)
        row['amount']=money(value);allocated+=value
        if value==0:row['note']='本周未分配金额，请查看计划状态'
    considered=[r for r in rows if r['included']]
    missing=any(r['summary_omitted'] or r['decision']=='insufficient_data' for r in considered)
    unusable=not complete or any(not funds[r['key']].get('quote_usable') for r in considered)
    for row in rows:row['executed_amount']=money(spent.get(row['key'],Decimal(0)))
    if spent_total>0 and remaining==0:
        state,note='fulfilled','本周已记录投入达到本次建议总额，不再重复分配；已投入金额不会撤回。'
    elif not considered:
        state,note='incomplete','定投分配未完成：当前没有可评估的计划内基金。'
    elif total>0:
        state,note=('partial','定投仅形成部分分配，部分基金资料或汇总仍待补齐。') if missing else ('allocated','已形成基金投入分配，以各基金金额为准。')
    elif missing or unusable:
        state,note='incomplete','定投分配未完成：存在关键资料、净值或汇总缺口；0元是当前可分配金额，不代表已判断本周不宜定投。'
    elif available<=0:
        state,note='cash_blocked','保留资金或买入预算约束下暂无可投入资金，不代表基金不适合定投。'
    elif not plan['allow_pause']:
        state,note='needs_confirmation','本周不追加判断与“不允许暂停”设置冲突，待你确认计划；当前不强行分配，也不表示已获准暂停。'
    else:
        state,note='paused','本周建议不追加，当前计划允许暂停；具体依据见各基金理由和总额说明。'
    reason=note if state=='cash_blocked' else budget['reason']
    return dict(**{k:v for k,v in schedule.items() if k!='note'},reason=reason,requested_amount=money(requested),target_amount=money(target),
                comparison_reason=budget.get('comparison_reason',''),risk_reason=budget.get('risk_reason',''),
                status=state,status_note=note,
                total=money(total),executed_total=money(spent_total),weekly_total=money(spent_total+total),remaining_target=money(remaining),difference=money(spent_total+total-base),items=rows,
                limited=total!=requested,
                note=schedule['note']+' 金额为含申购费用的投入预算，不计算份额。实际扣款、申购限制和赎回费用以渠道为准；执行后更新基金份额、总成本及可用资金。')
