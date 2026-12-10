"""Normalize plan evidence before compression or numeric registration."""
from business_state import calculation_summary
from chat_allocation import fund_recommendation
from investment import digest


def normalize(name,value):
    if not isinstance(value,dict) or name not in ('report','task','refresh_plan','size'):return value
    if value.get('plan_calculation') is not None:return value
    plan=value.get('plan')
    if name=='refresh_plan' and isinstance(value.get('result'),dict):plan=value['result']
    if name=='size' and isinstance(value.get('result'),dict):
        preview=value['result'];scope=value.get('calculation_scope') or {}
        selected=scope.get('selected') or []
        selection=dict(selected=selected[:12],selected_count=len(selected),selection_hash=digest(scope),
                       omitted_selected=max(0,len(selected)-12),**{k:scope[k] for k in ('budget','batches') if k in scope})
        plan=dict(id=str(value.get('task_id','')).removeprefix('plan:'),status='completed',
                  validity=value.get('validity','review'),created_at=value.get('as_of'),
                  calculation=preview.get('calculation') or {})
        summary=calculation_summary(plan)
        summary.update(scope='preview',selection=selection,selectable=preview.get('selectable'),note=preview.get('note'))
        return {**value,'plan_calculation':summary,'fund_recommendation':fund_recommendation(plan)}
    if not isinstance(plan,dict) or not plan:return value
    # A security-scoped report intentionally carries no portfolio totals.
    if name=='report' and value.get('plan_calculation') is None and value.get('note') and not any(k in (plan.get('calculation') or {}) for k in ('buy_spend','remaining_cash')):
        return value
    return {**value,'plan_calculation':calculation_summary(plan),'fund_recommendation':fund_recommendation(plan)}
