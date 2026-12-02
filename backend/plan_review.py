"""Deterministic calculation review; does not grade investment returns."""
from investment import dec, money


def review(calc, preferences):
    weekly=calc.get('fund_weekly') or {};issues=[]
    remaining=dec(calc.get('remaining_after_funds',calc['remaining_cash']))
    reserve=dec(preferences['cash_reserve'])
    if remaining<reserve:issues.append('现有资金低于保留金额，当前不能新增投入。')
    before=calc.get('stock_weight_before');after=calc.get('stock_weight_after')
    if after is not None and dec(after)>dec(preferences['stock_limit']):
        issues.append('直接股票仓位情景仍高于设置上限；本次减仓未使组合完全达标。' if before is not None and dec(after)<dec(before) else '直接股票仓位仍高于设置上限。')
    waiting=[r['name'] for r in calc['items'] if r.get('status')=='awaiting_execution']
    if waiting:issues.append('、'.join(waiting)+'已有减持或退出方向，执行条件尚未齐备，不等于建议继续持有。')
    reviewing=[r['name'] for r in calc['items'] if r.get('status')=='waiting_review']
    if reviewing:issues.append('、'.join(reviewing)+'先等待所列复查条件或补齐换仓比较，本次未形成买卖数量。')
    blocked=[r['name'] for r in calc['items'] if r.get('status')=='blocked']
    if blocked:issues.append('、'.join(blocked)+'未通过数量计算条件，不计入可执行股数。')
    residual=[r['name'] for r in calc['items'] if r.get('target_check',{}).get('met') is False]
    if residual:issues.append('、'.join(residual)+'减持后的情景仓位仍高于目标上限，本次只完成部分调整。')
    failed=[r['name'] for r in calc['items'] if r.get('research_status')=='failed']
    if failed:issues.append('、'.join(failed)+'本次研究失败，需重新研究，尚无有效操作方案。')
    unexplained=[r['name'] for r in calc['items'] if r.get('kind')=='stock' and r['action']=='reduce'
        and not r.get('exit_review',{}).get('reduction_basis')]
    if unexplained:issues.append('、'.join(unexplained)+'尚缺减仓幅度、较小调整与分批节奏的比较；股数计算正确不代表调整幅度已有充分依据。')
    return dict(issues=issues,stock_weight_before=before,stock_weight_after=after,
        stock_change_pct=money(dec(after)-dec(before)) if before is not None and after is not None else None,
        cash_reserve=money(reserve),remaining_cash=money(remaining),
        note='按当前计算结果核对资金、直接股票比例和执行缺口；不验证模型事实真伪，不预测收益。')


def presentation(plan):
    """Prefer computed allocation state over an incomplete model's free-text summary."""
    calc=plan.get('execution_calculation',plan.get('calculation')) or {}
    weekly=calc.get('fund_weekly') or {}
    if weekly.get('status') not in ('incomplete','partial','cash_blocked','needs_confirmation'):
        return dict(display_summary=plan.get('summary',''),summary_source='model')
    stocks=[]
    for row in calc.get('items',[]):
        if row.get('kind')!='stock':continue
        qty=dec(row.get('quantity','0'))
        if row.get('research_status')=='failed':text='研究失败，待重新评估'
        elif qty>0 and row['action'] in ('reduce','exit'):
            text=('本次拟退出' if row['action']=='exit' else '本次拟减持')+format(qty,'f')+'股'
        elif qty>0 and row['action'] in ('buy','add'):text='本次拟买入'+format(qty,'f')+'股'
        elif row['action']=='hold':text='持有观察'
        else:text='本次等待核对，未形成交易'
        stocks.append(row['name']+'：'+text)
    note=weekly.get('status_note') or '基金分配尚未完成，不能将0元解释为已建议本周暂停。'
    return dict(display_summary='；'.join(stocks)+('。' if stocks else '')+note,
        summary_source='calculation',summary_note='摘要按本次计算状态整理；未完成的研究不作为本周暂停结论。')
