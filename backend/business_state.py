"""Shared validity boundaries for account facts, quotes and plan calculations."""
import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from investment import cash_confirmation, digest
from fund_execution import cash_guard


def cash_state(db):
    with db() as c:
        if not c.in_transaction:c.execute('BEGIN')
        return read_cash(c)


def read_cash(c):
    row=c.execute("SELECT body FROM settings WHERE id='funds_estimate'").fetchone()
    version=digest(c.execute('SELECT id,body FROM transactions ORDER BY id').fetchall())
    change=c.execute("SELECT body FROM settings WHERE id='fund-execution-change'").fetchone()
    saved=json.loads(row[0]) if row else None
    return dict(cash_guard(cash_confirmation(saved or dict(amount=None,updated_at=None),version),
                          json.loads(change[0]) if change else None),current_cash_version=digest(saved))


def account_version(db):
    with db() as c:
        if not c.in_transaction:c.execute('BEGIN')
        rows={t:c.execute('SELECT * FROM '+t+' ORDER BY rowid').fetchall()
              for t in ('transactions','snapshots','fund_positions','holding_strategies')}
        rows['settings']=c.execute("SELECT id,body FROM settings WHERE id IN ('funds_estimate','investment-preferences','ledger_opening','fund-recurring','fund-execution-change','selected-action-plan','sellable-overrides') OR id LIKE 'fund-execution:%' ORDER BY id").fetchall()
    return digest(rows)


def quote_price(asset,quote):
    try:
        price=Decimal(str(quote.get('unit_nav') if asset['kind']=='fund' else quote.get('price')))
        if price.is_finite() and price>0:return price
    except (InvalidOperation,ValueError,TypeError):pass
    raise ValueError('报价或净值须为有限正数')


def quote_valid(asset,quote,now,calendar):
    off=not calendar.market_open(now)
    try:quote_price(asset,quote)
    except ValueError as exc:return False,str(exc),off
    try:
        if asset['kind']=='fund':
            nav=datetime.fromisoformat(quote.get('nav_date','')).date()
            valid=0<=(now.date()-nav).days<=10
            return valid,None if valid else '基金净值日期异常或超过10天，需核对',True
        source=quote.get('source_time')
        if not source:return False,'报价缺少来源时间',off
        stamp=datetime.fromisoformat(source)
        age=(now-stamp).total_seconds() if stamp.tzinfo is not None else -float('inf')
        if age < -30:return False,'报价时间无效',True
        if calendar.market_open(now):return age<=180,'盘中报价超过3分钟' if age>180 else None,False
        if calendar.is_trading_day(now.date()) is True and (11,30)<=(now.hour,now.minute)<(13,0):
            valid=stamp.date()==now.date() and (stamp.hour,stamp.minute)>=(11,30)
            return valid,None if valid else '午休未取得上午收盘报价',True
        expected=now.date().isoformat() if calendar.is_trading_day(now.date()) is True and (now.hour,now.minute)>=(15,0) else calendar.previous(now.date())
        valid=stamp.date().isoformat()==expected and (stamp.hour,stamp.minute)>=(15,0)
        return valid,None if valid else '未取得最近有效交易日收盘报价',True
    except (TypeError,ValueError,OverflowError):return False,'报价或净值时间无效',off


def current_calculation(plan):
    return plan.get('execution_calculation') if isinstance(plan.get('execution_calculation'),dict) else plan.get('calculation') or {}


def calculation_time(plan):
    return (plan.get('execution_snapshot') or {}).get('captured_at') or plan.get('execution_calculated_at') or plan.get('created_at')


def calculation_summary(plan):
    calc=current_calculation(plan)
    return dict(plan_id=plan.get('id'),status=plan.get('status'),validity=plan.get('validity'),
                as_of=calculation_time(plan),scope='plan',**{k:calc.get(k) for k in ('buy_spend','remaining_cash','fees','combined_buy_budget')})


def result_status(evidence):
    if evidence.get('account_changed'):return 'stale'
    return 'partial' if evidence.get('analysis_pipeline',{}).get('status')=='partial' else 'completed'
