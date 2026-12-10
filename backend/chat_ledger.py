"""Read-only, Decimal ledger projection; never invent cost or historical trades."""
from datetime import date
from decimal import Decimal
from investment import key


def project(events,args,as_of):
    start=args.get('start_date');end=args.get('end_date')
    for value in (start,end):
        if value and date.fromisoformat(value).isoformat()!=value:raise ValueError('日期须为YYYY-MM-DD')
    if start and end and start>end:raise ValueError('开始日期不能晚于结束日期')
    selected=[e for e in events if (not args.get('key') or key(e)==args['key']) and
              (not start or e['date']>=start) and (not end or e['date']<=end)]
    items=[];fees=Decimal(0);taxes=Decimal(0);net=Decimal(0)
    for e in selected:
        amount=Decimal(e['amount']);fee=Decimal(e.get('fee','0'));tax=Decimal(e.get('tax','0'))
        flow=-(amount+fee+tax) if e['action']=='buy' else amount-fee-tax if e['action'] in ('sell','dividend') else -(fee+tax)
        fees+=fee;taxes+=tax;net+=flow
        items.append({**e,'security_key':key(e),'cash_change':str(flow)})
    offset=args.get('offset',0);limit=args.get('limit',20)
    page=items[offset:offset+limit]
    return dict(as_of=as_of,transactions=page,total_records=len(items),offset=offset,returned=len(page),
                next_offset=offset+len(page) if offset+len(page)<len(items) else None,
                totals=dict(fees=str(fees),taxes=str(taxes),net_cash_change=str(net)),
                scope='single_security' if args.get('key') else 'portfolio',
                note='仅汇总已录入交易，资金变动不等于已确认可用资金或投资收益；场外基金申赎流水未支持，份额与成本见持仓表单。',
                url='#portfolio')
