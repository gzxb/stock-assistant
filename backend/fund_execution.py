"""One editable amount per fund/week, deliberately separate from the ledger."""
from datetime import timedelta
from decimal import Decimal
from investment import dec, money


def week_of(today):return (today-timedelta(days=today.weekday())).isoformat()


def summary(record, today):
    record=record or {}
    items=record.get('items',[])
    return dict(week=week_of(today),revision=record.get('revision',0),updated_at=record.get('updated_at'),
        items=items,total=money(sum((dec(r['amount']) for r in items),Decimal(0))),
        note='本周累计投入金额，可改为实际值或清零撤销；不记录申购流水，不自动改变基金份额、成本或可用资金。')


def normalize(body, funds, today):
    if body.get('week')!=week_of(today):raise ValueError('仅可修改本周执行金额，请刷新页面')
    if type(body.get('expected_revision')) is not int:raise ValueError('缺少执行记录版本，请刷新页面')
    rows=body.get('items')
    if not isinstance(rows,list) or len(rows)>500:raise ValueError('基金执行金额格式无效')
    result=[];seen=set()
    for r in rows:
        if not isinstance(r,dict) or r.get('key') not in funds or r['key'] in seen:raise ValueError('基金不存在或重复')
        seen.add(r['key']);amount=dec(r.get('amount'),Decimal(0),Decimal('10000000'))
        if amount!=amount.quantize(Decimal('.01')):raise ValueError('投入金额最多两位小数')
        if amount:result.append(dict(key=r['key'],name=funds[r['key']]['name'],code=funds[r['key']]['code'],amount=money(amount)))
    return sorted(result,key=lambda r:r['key'])


def cash_guard(cash, change):
    current=(change or {}).get('version')
    cash={**cash,'current_fund_execution_version':current}
    if current and cash.get('fund_execution_version')!=current:
        return {**cash,'confirmed':False,'confirmation_status':'changed','confirmation_note':'基金执行金额已更新，请核对账户当前可用资金并保存；执行记录不会自动扣减资金。'}
    return cash
