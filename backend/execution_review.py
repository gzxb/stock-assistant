"""Execution readiness and bounded plan comparisons, without placing orders."""
import copy
import re
from datetime import datetime
from decimal import Decimal, ROUND_CEILING
from investment import dec, key, legal_quantity, money, rules

VERSION='execution-review-3'


def amount(value):
    match=re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*(亿元|万元|元)\s*',str(value))
    return dec(match[1])*{'元':1,'万元':10000,'亿元':100000000}[match[2]] if match else None


def subscription(source,planned,now):
    planned=dec(planned);source=source or {};fields=source.get('fields') or {}
    result=dict(status='pending',note='申购条件待确认：缺少当日可用的公开规则；请核对个人渠道。',
        checked_at=now.isoformat(),source_time=source.get('retrieved_at'),url=source.get('url'),
        minimum=fields.get('申购起点'),daily_limit=fields.get('日累计申购限额'),planned_amount=money(planned))
    try:
        stamp=datetime.fromisoformat(source.get('retrieved_at',''))
        current=stamp.tzinfo is not None and stamp.date()==now.date() and (now-stamp).total_seconds()>=-30
    except (ValueError,TypeError):current=False
    if source.get('status')!='available' or source.get('stale') or source.get('requires_current_confirmation') or not current:return result
    state=fields.get('申购状态','')
    if state in ('暂停申购','封闭期','停止申购','禁止申购','不开放申购'):
        return {**result,'status':'blocked','note':'公开规则显示'+state+'；计划金额保留，不自动转投其他基金。'}
    minimum=amount(fields.get('申购起点'));limit=amount(fields.get('日累计申购限额'))
    if minimum is not None and planned<minimum:
        return {**result,'status':'blocked','note':'计划金额低于公开申购起点；不自动放大预算或转投。'}
    if limit is not None and planned>limit:
        return {**result,'status':'blocked','note':'计划金额超过公开日累计限额；须扣除今天已申购金额，不拆单绕限额。'}
    if state not in ('开放申购','限大额') or minimum is None or (limit is None and fields.get('日累计申购限额')!='无限额'):
        return result
    return {**result,'status':'public_checked','note':'公开条件已核对；执行前仍须核对个人渠道当日状态及今日已申购金额。'}


def fund_execution(weekly,assets,now,portfolio_review=False):
    if not weekly:return
    by={key(a):a for a in assets};pending=Decimal(0);checked=Decimal(0);blocked=Decimal(0)
    for row in weekly['items']:
        planned=dec(row['amount'])
        if planned<=0:continue
        check=subscription(by[row['key']].get('subscription_rules'),planned,now)
        if portfolio_review:check.update(status='pending',note='组合风险已跨越设置边界，需重新汇总配置；暂不按该计划执行申购。')
        row['execution']=check
        if check['status']=='public_checked':checked+=planned
        elif check['status']=='blocked':blocked+=planned
        else:pending+=planned
    weekly.update(public_checked_amount=money(checked),pending_amount=money(pending),blocked_amount=money(blocked),
        execution_status='blocked' if blocked else 'pending' if pending else 'public_checked' if checked else 'not_allocated')


def price_changes(original,current):
    old={key(a):a for a in original['assets']};items=[]
    for a in current['assets']:
        before=old.get(key(a),{});change=None
        if before.get('price') and a.get('price'):
            change=(dec(a['price'])/dec(before['price'])-1)*100
        items.append(dict(key=key(a),code=a['code'],research_at=before.get('research_quote_at',original['captured_at']),before=before.get('price'),after=a.get('price'),change_pct=money(change) if change is not None else None,
            material=a['kind']!='fund' and change is not None and abs(change)>=3,usable=bool(a.get('quote_usable')),source_time=(a.get('quote') or {}).get('source_time')))
    return dict(research_snapshot_at=original['captured_at'],checked_at=current['captured_at'],items=items,
        material=any(r['material'] for r in items),
        review_keys=[r['key'] for r in items if r['material']],
        note='金额按结束时快照重新计算；3%是要求重评的保护阈值，不是预测或止损线。刷新不重新调用模型，研究理由仍对应研究时证据。')


def portfolio_crossings(original,current,settings):
    def breaches(snap):
        if any(a.get('market_value') is None for a in snap['assets']):return {'组合估值不完整'}
        total=sum((dec(a['market_value']) for a in snap['assets']),Decimal(0))+dec(snap['cash'].get('amount') or 0)
        if total<=0:return {'组合估值不完整'}
        stocks=[a for a in snap['assets'] if a['kind']=='stock'];result=set()
        if sum((dec(a['market_value']) for a in stocks),Decimal(0))*100>total*dec(settings['stock_limit']):result.add('直接股票仓位上限')
        for a in stocks:
            if dec(a['market_value'])*100>total*dec(settings['single_limit']):result.add(a['code']+'单只仓位上限')
        if settings.get('industry_limit') is not None:
            for sector in {a.get('industry') for a in stocks}:
                if not sector:result.add('行业资料不完整');continue
                value=sum((dec(a['market_value']) for a in stocks if a.get('industry')==sector),Decimal(0))
                if value*100>total*dec(settings['industry_limit']):result.add(sector+'行业上限')
        return result
    return sorted(breaches(current)-breaches(original))


def guarded(proposals,review_keys,portfolio_review=False):
    result=copy.deepcopy(proposals)
    for p in result:
        if (p['key'] in review_keys or (portfolio_review and p['action'] in ('buy','add'))) and p['action'] in ('buy','add','reduce','exit'):
            p.update(action='observe',direction=p.get('direction',p['action']) if p.get('direction',p['action']) in ('reduce','exit') else 'observe')
    return result


def stock_preparation(calc,snap,settings,review_keys=(),planned_only=False):
    """Describe this action, not the eventual exit intention; reads use saved facts."""
    total=dec(calc['reference_total']) if calc.get('reference_total') is not None else None
    by={key(a):a for a in snap['assets']}
    for row in calc['items']:
        a=by[row['key']]
        if a['kind']!='stock':continue
        if row.get('research_status')=='failed':
            row.update(status='research_failed',note='本次单证券研究失败，需重新研究后才能形成操作方案。')
            row.pop('execution_preparation',None)
            continue
        direction=row.get('direction',row['action'])
        if direction not in ('reduce','exit'):continue
        planned=row['action'] in ('reduce','exit') and dec(row.get('quantity','0'))>0
        if planned_only and not planned:continue
        operation=row['action'] if planned else ('reduce' if row.get('target_max') is not None and dec(row['target_max'])>0 else direction)
        checks=[];qty=None;target=None;rule=rules(a)
        if not a.get('quote_usable'):checks.append(a.get('quote_issue') or '报价不可用')
        if a.get('suspended'):checks.append('交易状态或流动性需核实')
        if a.get('sellable') is None:checks.append('可卖数量需核对')
        if not rule:checks.append('交易规则未核实')
        if total is None and operation=='reduce':checks.append('组合估值不完整，无法计算减至目标仓位的数量')
        if not planned and row.get('exit_review') and row['action']=='observe':
            checks.append('本次先等待或补齐比较，未形成卖出数量；最终退出方向不代表本次清仓。')
        material=row['key'] in review_keys
        if material:checks.append('相对研究时行情变化达到重评阈值，请重新研究')
        if not checks:
            current=dec(a['quantity']);available=dec(a['sellable']);price=dec(a['price'])
            if planned:
                target=dec(row['target_max']) if row.get('target_max') is not None else (Decimal(0) if operation=='exit' else None)
                needed=dec(row['quantity'])
            elif operation=='exit':target=Decimal(0);needed=current
            else:
                target=dec(settings['single_limit'])
                if row.get('target_max') is not None:target=min(target,dec(row['target_max']))
                excess=max(Decimal(0),dec(a['market_value'])-total*target/100)
                # Round up the target reduction, then constrain by what can actually be sold.
                needed=(excess/price/Decimal(rule['step'])).to_integral_value(rounding=ROUND_CEILING)*rule['step']
            qty=legal_quantity(min(needed,available,current),rule,True,min(available,current))
            if operation=='reduce' and needed==0:
                checks.append('当前未超过该仓位上限；若因基本面或策略减仓，仍须明确更低目标，不能据此撤销减仓方向')
                qty=None
            if qty==0 and needed>0:checks.append('当前可卖数量不足一笔合法交易')
            if available<needed:checks.append('可卖数量不足以一次完成，余量待可卖后处理')
            if needed>rule['maximum']:checks.append('处理范围超过单笔数量上限，须分批核对')
        row['execution_preparation']=dict(direction=operation,final_direction=direction,quantity_basis='plan' if planned else 'target',reference_quantity=str(qty) if qty is not None else None,
            reference_value=money(qty*dec(a['price'])) if qty is not None else None,target_max_pct=str(target) if target is not None else None,
            quote_time=(a.get('quote') or {}).get('source_time'),checked_at=snap['captured_at'],checks=checks,
            price_basis=a.get('execution_prices'),
            note=('范围对应本次方案股数和目标，后续退出须另行复查，不把剩余仓位算作本次卖出。' if planned else
                '数量仅是按本次估值、目标和可卖数计算的处理范围；执行条件未齐备时不产生可下单股数。')+
                '此处不是委托单，不代表已成交；未成交卖出款不可用于新增投入。')
        if material and row['action']=='observe':row.update(status='awaiting_execution',note='行情变化明显，保留调整方向，执行方案须重新研究。')


def previous_context(plans,current_id,week):
    for p in plans:
        w=p.get('calculation',{}).get('fund_weekly') or {}
        if p.get('id')==current_id or p.get('status')!='completed' or w.get('week')!=week:continue
        incomplete=w.get('status') in ('incomplete','partial','cash_blocked','needs_confirmation')
        reason=(w.get('status_note') or '分配尚未完成，不能将零投入视为已建议暂停。') if incomplete else w.get('reason','')
        return dict(id=p['id'],created_at=p['created_at'],versions=p.get('versions',{}),status=w.get('status'),
            research_captured_at=p.get('research_captured_at'),total=w['total'],reason=reason[:1600],
            items=[dict(key=r['key'],name=r['name'],amount=r['amount'],decision=r.get('decision')) for r in w['items']],
            note='上次建议仅用于变化比较，不是事实或已执行记录；本周多次方案不叠加。')
    return None


def weekly_changes(previous,weekly,versions,reason,research_at):
    if not weekly or not previous:return None
    old={r['key']:r for r in previous['items']};new={r['key']:r for r in weekly['items']};items=[]
    for k in sorted(set(old)|set(new)):
        before=dec(old.get(k,{}).get('amount','0'));after=dec(new.get(k,{}).get('amount','0'))
        if before!=after:items.append(dict(key=k,name=(new.get(k) or old[k])['name'],before=money(before),after=money(after),difference=money(after-before)))
    changed=bool(items) or dec(previous['total'])!=dec(weekly['total'])
    names={'ledger':'持仓或交易','cash':'资金','preferences':'组合设置','fund_recurring':'定投计划','evidence_policy':'分析规则','framework':'计算框架','execution':'执行检查规则','strategies':'持仓策略','sellable':'可卖数量'}
    inputs=[label for k,label in names.items() if previous['versions'].get(k)!=versions.get(k)]
    if previous.get('research_captured_at')!=research_at:inputs.append('研究资料采集时间（不代表事实一定变化）')
    return dict(previous_id=previous['id'],previous_time=previous['created_at'],previous_total=previous['total'],current_total=weekly['total'],
        changed=changed,items=items,input_changes=inputs,reason=reason if changed else '本次投入金额与分配未变化。',
        reason_missing=changed and not reason,
        note='输入变化由程序对比，具体取舍变化由模型解释；没有新事实时，重新判断不等于市场已发生变化。该方案替代此前方案，已执行金额仍需自行核对。')
