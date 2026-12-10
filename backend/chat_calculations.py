"""Bounded Decimal operations on identified current-run facts, never raw model numbers."""
from decimal import Decimal, localcontext


def overlaps(left,right):
    return any(a==b or (a.endswith(':*') and b.startswith(a[:-1])) or
               (b.endswith(':*') and a.startswith(b[:-1])) for a in left for b in right)


def calculate(args,facts,as_of,security_key=None):
    operation=args['operation'];ids=args['operands']
    if operation not in ('sum','difference','budget'):raise ValueError('计算仅支持sum、difference和budget')
    if not 2<=len(ids)<=12 or len(set(ids))!=len(ids):raise ValueError('计算需要2至12个不同事实引用')
    if operation!='sum' and len(ids)!=2:raise ValueError('差额和预算核对需要恰好两个事实，按左减右计算')
    known={f['id']:f for f in facts}
    if any(i not in known for i in ids):raise ValueError('计算引用不存在或未装入本轮事实，请先查询所需资料')
    inputs=[known[i] for i in ids]
    if any(f.get('unit')!='元' or not f.get('category') for f in inputs):raise ValueError('本工具仅计算同口径金额；不能混算价格、数量、比例或未知口径')
    if security_key and any(f.get('security')!=security_key for f in inputs):raise ValueError('证券会话不能计算组合或其他证券的金额')
    categories=[f['category'] for f in inputs]
    if operation=='budget':
        if categories!=['cash','spending']:raise ValueError('预算核对须先引用可用资金或方案剩余资金，再引用预计支出')
    elif len(set(categories))!=1:raise ValueError('计算对象口径不一致，费用、资金变动和预计支出不可直接相加或比较')
    if any(c not in ('cash','spending','fees','taxes','cash_flow','difference') for c in categories):raise ValueError('此类金额不支持计算')
    # Duplicate source fields and overlapping transactions must not be counted twice.
    if operation=='sum' and categories[0] in ('cash','cash_flow','taxes','fees'):
        raise ValueError('此类合计可能重复或范围重叠，请直接查询交易合计或比较两个方案差额')
    if operation=='sum' and len({f['evidence_id'] for f in inputs})!=len(inputs) and any(not f.get('sources') for f in inputs):
        raise ValueError('同一证据的支出缺少明细来源，不能重复合计')
    lineages=[set(f.get('sources') or [f['evidence_id']]) for f in inputs]
    if operation in ('sum','budget') and any(overlaps(left,right) for i,left in enumerate(lineages) for right in lineages[i+1:]):
        raise ValueError('计算来源存在重叠，不能重复合计或再次扣减同一支出')
    sources=sorted(set().union(*lineages))
    with localcontext() as ctx:
        ctx.prec=80
        numbers=[Decimal(f['value']) for f in inputs]
        if any(not n.is_finite() or abs(n)>Decimal('1e18') or n.as_tuple().exponent < -12 for n in numbers):raise ValueError('金额超出受控计算范围或精度，请核对来源')
        result=sum(numbers,Decimal(0)) if operation=='sum' else numbers[0]-numbers[1]
        def value(label,number,category):return dict(label=label,value=str(number),unit='元',category=category,sources=sources)
        values=[value('所选预计支出合计' if operation=='sum' else '左项减右项差额，非投资收益',result,categories[0] if operation=='sum' else 'difference')]
        if operation=='budget':values=[value('预算剩余，未计未列出的支出',max(result,Decimal(0)),'cash'),value('预算缺口',max(-result,Decimal(0)),'difference')]
    return dict(operation=operation,as_of=as_of,values=values,operands=inputs,
                source_dates=list(dict.fromkeys(f['as_of'] for f in inputs)),
                note='仅按所列来源和口径计算，不是实时资金确认、投资收益或交易指令；差额方向为第一项减第二项。不同来源日期请分别核对。')
