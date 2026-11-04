"""Decimal moving-average ledger after a dated opening snapshot."""
import copy
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

def numeric(value, positive=False):
    n=Decimal(str(value))
    if not n.is_finite() or n<0 or (positive and n==0):
        raise ValueError('金额须非负，数量须大于零')
    return n

def apply_transaction(snapshot, event):
    if not snapshot: raise ValueError('请先建立期初快照；完整历史可从第一笔交易前的空持仓开始')
    s=copy.deepcopy(snapshot)
    day=date.fromisoformat(event['date'])
    if day>date.today() or event['date']<=s.get('opening_date',s['date']):
        raise ValueError('交易必须晚于期初快照日期，且不能在未来；期初当日已视为包含在快照中')
    if event['date']<s['date']: raise ValueError('请按日期顺序录入，暂不支持倒序补录')
    kind=event['action']; cash=Decimal(s.get('cash_flow','0') if s.get('cash_unconfirmed') else s['cash']); fee=numeric(event.get('fee','0'))
    tax=numeric(event.get('tax','0'))
    qty=numeric(event.get('quantity','0')); gross=numeric(event['amount'])
    if kind not in ('buy','sell','dividend','dividend_tax','deposit','withdraw'): raise ValueError('交易类型无效')
    realized=Decimal(s.get('realized_pnl','0')); dividends=Decimal(s.get('dividends','0'))
    if kind in ('deposit','withdraw'):
        if fee or tax or qty: raise ValueError('入出金不填写数量、费用或税款')
        cash+=gross if kind=='deposit' else -gross
    else:
        key=(event['market'],event['kind'],event['code'])
        if event['kind']=='fund': raise ValueError('场外基金申赎请暂通过快照记录，交易流水暂支持股票和 ETF')
        row=next((r for r in s['positions'] if (r['market'],r['kind'],r['code'])==key),None)
        if kind=='dividend_tax':
            cash-=fee+tax;dividends-=fee+tax
        elif kind=='dividend':
            if qty: raise ValueError('分红数量须留零')
            if gross<fee+tax: raise ValueError('分红税费不能超过分红金额')
            cash+=gross-fee-tax;dividends+=gross-fee-tax
        else:
            numeric(qty,True);numeric(gross,True)
            if row is None:
                if kind=='sell': raise ValueError('无可卖持仓')
                row=dict(market=event['market'],kind=event['kind'],code=event['code'],name=event.get('name',''),quantity='0',total_cost='0',unit_cost='0')
                s['positions'].append(row)
            old_qty=Decimal(row['quantity'])
            old_cost=row.get('total_cost')
            if old_cost is None and row.get('unit_cost') is not None: old_cost=Decimal(row['unit_cost'])*old_qty
            if old_cost is None: raise ValueError('该证券期初成本未知，请先补齐成本')
            old_cost=Decimal(old_cost)
            if kind=='buy':
                new_qty=old_qty+qty;cost=old_cost+gross+fee+tax;cash-=gross+fee+tax
            else:
                if qty>old_qty: raise ValueError('卖出数量超过持仓')
                removed=old_cost if qty==old_qty else old_cost*qty/old_qty
                if gross<fee+tax: raise ValueError('卖出税费不能超过成交金额')
                new_qty=old_qty-qty;cost=old_cost-removed;cash+=gross-fee-tax;realized+=gross-fee-tax-removed
            row.update(quantity=str(new_qty),total_cost=str(cost),unit_cost=str(cost/new_qty) if new_qty else '0',cost_mode='total')
            if not new_qty:s['positions'].remove(row)
    if cash<0 and not s.get('cash_unconfirmed'):raise ValueError('可用现金不足')
    s.update(opening_date=s.get('opening_date',s['date']),date=event['date'],cash=str(cash),realized_pnl=str(realized),dividends=str(dividends))
    if s.get('cash_unconfirmed'): s.update(cash=None,cash_flow=str(cash))
    return s

def replay(opening, events):
    state=copy.deepcopy(opening)
    for event in sorted(events,key=lambda e:e['date']):
        state=apply_transaction(state,event)
    net={}
    for row in opening.get('positions',[]):
        key=(row['market'],row['kind'],row['code'])
        cost=row.get('total_cost')
        if cost is None and row.get('unit_cost') is not None:
            cost=Decimal(row['unit_cost'])*Decimal(row['quantity'])
        net[key]=None if cost is None else Decimal(cost)
    for e in events:
        if e['action'] in ('deposit','withdraw'):continue
        key=(e['market'],e['kind'],e['code'])
        if key not in net:net[key]=Decimal(0)
        if net[key] is None:continue
        amount=Decimal(e['amount']);fees=Decimal(e.get('fee','0'))+Decimal(e.get('tax','0'))
        if e['action']=='buy':net[key]+=amount+fees
        elif e['action'] in ('sell','dividend'):net[key]-=amount-fees
        elif e['action']=='dividend_tax':net[key]+=fees
    for row in state['positions']:
        value=net.get((row['market'],row['kind'],row['code']))
        row['net_investment']=None if value is None else str(value)
        row['diluted_unit_cost']=None if value is None else str(value/Decimal(row['quantity']))
    return state
