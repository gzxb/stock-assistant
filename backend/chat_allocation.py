"""Read-only account constraint checks; limits are never allocation targets."""
from decimal import Decimal
from business_state import current_calculation, calculation_time
from investment import key, money
from decision_framework import number


def check(rows,cash,preferences,recurring,as_of):
    amount=number(cash.get('amount'));reserve=number(preferences.get('cash_reserve'))
    confirmed=preferences.get('confirmed') is True
    ready=confirmed and cash.get('confirmed') is True and amount is not None and reserve is not None
    surplus=max(Decimal(0),amount-reserve) if ready else None
    shortage=max(Decimal(0),reserve-amount) if ready else None
    cap=number(preferences.get('trade_budget'))
    if surplus is not None and cap is not None:surplus=min(surplus,cap)
    values=[number(r.get('market_value')) for r in rows]
    complete=ready and all(v is not None and v>=0 and r.get('quote_usable') is not False for r,v in zip(rows,values))
    total=amount+sum(values,Decimal(0)) if complete else None
    denominator=total if total is not None and total>0 else None
    direct=sum((v for r,v in zip(rows,values) if r.get('kind')=='stock' and v is not None),Decimal(0))
    stock_limit=number(preferences.get('stock_limit')) if confirmed else None
    single_limit=number(preferences.get('single_limit')) if confirmed else None
    def ratio(value):return money(value/denominator*100) if denominator is not None else None
    breaches=[]
    for row,value in zip(rows,values):
        if row.get('kind')!='stock' or value is None or denominator is None or single_limit is None:continue
        if value>denominator*single_limit/100:
            breaches.append(dict(key=key(row),weight_pct=ratio(value),
                excess_value=money(value-denominator*single_limit/100)))
    plan=recurring.get('plan') or {};execution=recurring.get('execution') or {}
    return dict(as_of=as_of,cash_status=cash.get('confirmation_status'),preferences_confirmed=confirmed,
        cash_reserve=money(reserve) if reserve is not None else None,
        reserve_shortfall=money(shortage) if shortage is not None else None,
        deployable_cash_ceiling=money(surplus) if surplus is not None else None,
        cash_check='needs_user_fact' if not ready else 'reserve_shortfall' if shortage>0 else 'no_surplus' if surplus==0 else 'surplus_available',
        complete_valuation=bool(complete),total_assets=money(total) if total is not None else None,
        direct_stock_pct=ratio(direct),stock_limit_pct=str(stock_limit) if stock_limit is not None else None,
        stock_limit_exceeded=direct>denominator*stock_limit/100 if denominator is not None and stock_limit is not None else None,
        single_limit_pct=str(single_limit) if single_limit is not None else None,
        single_stock_breaches=breaches[:12],omitted_breaches=max(0,len(breaches)-12),
        recurring=dict(enabled=plan.get('enabled'),base_amount=plan.get('base_amount'),min_amount=plan.get('min_amount'),
            max_amount=plan.get('max_amount'),allow_pause=plan.get('allow_pause'),
            scheduled_date=(recurring.get('schedule') or {}).get('scheduled_date'),executed_total=execution.get('total')),
        allocation_gap_status='requires_software_research',
        note='现金上限不是建议投入额；仓位上限不是目标，不据此推断应补仓。直接股票比例不含基金底层权益，不冒充总权益比例。'
             '配置取舍、基金比较和具体金额由软件读取有效方案或研究判断，不能要求用户确认“是否有配置缺口”。'
             '资料不足应指出具体资料及软件能否获取；只有未登记余额、实际成交、个人偏好或执行变更需要用户补充或确认。')


def fund_recommendation(plan,offset=0,limit=12):
    """Keep current execution results separate from historical research amounts."""
    calculation=current_calculation(plan)
    weekly=calculation.get('fund_weekly')
    if not isinstance(weekly,dict):return None
    fields=('week','status','status_note','total','executed_total','reason','comparison_reason','risk_reason','execution_status','public_checked_amount','pending_amount','blocked_amount')
    result={k:(v[:500] if isinstance(v,str) else v) for k in fields if (v:=weekly.get(k)) is not None}
    result.update(plan_id=plan.get('id'),plan_status=plan.get('status'),validity=plan.get('validity'),as_of=calculation_time(plan))
    result['items']=[{k:(v[:220] if isinstance(v,str) else v) for k in ('key','amount','decision','note','reason','execution')
                      if (v:=row.get(k)) is not None} for row in weekly.get('items',[])[offset:offset+limit]]
    count=len(weekly.get('items',[]))
    result.update(offset=offset,total_items=count,next_offset=offset+len(result['items']) if offset+len(result['items'])<count else None,
                  omitted_items=max(0,count-len(result['items'])))
    return result
