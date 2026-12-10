"""Whitelisted numeric facts; only the program renders values into answers."""
import re
from decimal import Decimal, InvalidOperation
from business_state import current_calculation, calculation_time
from chat_plan_evidence import normalize

MARKER=re.compile(r'\[\[fact:(F[1-9][0-9]*)\]\]')
FIELDS=('conclusion','facts','conditions','risks')


def registry(outputs,limit=48):
    facts=[]
    def add(label,value,unit,output,identity=None,at=None,category=None,sources=None):
        if value is None or isinstance(value,bool):return
        try:
            number=Decimal(str(value))
            if not number.is_finite() or len(str(value))>40:return
        except (InvalidOperation,ValueError):return
        date=str(at or output['result'].get('as_of') or '')[:19]
        if not date:return
        display=str(value)+' '+unit+'（'+label+('；'+identity if identity else '')+'；截至 '+date+'）'
        facts.append(dict(id='F'+str(len(facts)+1),label=label,display=display,
                          value=str(value),unit=unit,category=category,
                          evidence_id=output['evidence_id'],as_of=date,security=identity,
                          sources=sources or [output['evidence_id']]))
    for out in outputs:
        if out.get('status')!='completed' or not out.get('evidence_id'):continue
        name=out.get('tool');r=normalize(name,out.get('result') or {})
        if name=='portfolio':
            cover=r.get('coverage') or {}
            if cover.get('scope')=='all_holdings':
                for field,label in (('total','持仓总数'),('funds','基金含ETF'),('stocks','股票')):add(label,cover.get(field),'只',out)
            funds=r.get('funds') or {}
            add('已登记可用资金，确认状态见资金卡',funds.get('amount'),'元',out,category='cash' if funds.get('confirmed') is True else None)
            assessment=r.get('allocation_check') or {}
            for field,label,unit,category in (
                ('cash_reserve','设置的现金储备','元','reserve'),
                ('reserve_shortfall','现金储备不足额','元','difference'),
                ('deployable_cash_ceiling','扣除储备并按单次预算封顶的可用上限，非建议投入额','元','cash'),
                ('direct_stock_pct','直接股票占总资产比例，不含基金底层权益','%',None),
                ('stock_limit_pct','设置的直接股票仓位上限','%',None)):
                add(label,assessment.get(field),unit,out,category=category)
            for row in assessment.get('single_stock_breaches',[]):
                add('单只股票占总资产比例',row.get('weight_pct'),'%',out,row['key'])
                add('按设置上限核算的超限市值，非委托金额',row.get('excess_value'),'元',out,row['key'],category='excess')
        if name=='transactions':
            for field,label in (('fees','所选交易费用合计'),('taxes','所选交易税合计'),('net_cash_change','所选交易资金净变动，非收益')):
                add(label,(r.get('totals') or {}).get(field),'元',out,category={'fees':'fees','taxes':'taxes','net_cash_change':'cash_flow'}[field])
        if name=='quote':
            q=r.get('quote') or {};identity=r.get('security_key')
            at=q.get('source_time') or q.get('nav_date')
            if at:
                add('来源报价',q.get('price') if q.get('price') is not None else q.get('unit_nav'),'元',out,identity,at)
                add('来源涨跌幅',q.get('change_pct'),'%',out,identity,at)
        # Use only explicit valuation/quantity fields, never arbitrary numbers
        # extracted from model reports, memories or historical prose.
        if name=='portfolio':
            for row in r.get('valuation_rows') or []:
                if not isinstance(row,dict):continue
                identity='|'.join(str(row.get(k,'')) for k in ('market','kind','code'))
                at=(row.get('quote') or {}).get('source_time') or (row.get('quote') or {}).get('nav_date')
                for field,label,unit in (('quantity','持有数量','股' if row.get('kind')=='stock' else '份'),('market_value','持仓市值','元'),('pnl','持仓盈亏','元')):
                    if field!='quantity' and not at:continue
                    add(label,row.get(field),unit,out,identity,at)
        calculation=current_calculation(r.get('plan') or {})
        recommended=r.get('fund_recommendation') or {}
        summary=r.get('plan_calculation') or {}
        prefix='plan:'+str(summary.get('plan_id') or recommended.get('plan_id') or (r.get('plan') or {}).get('id') or out['evidence_id'])
        stock_sources=[prefix+':stock-spending']
        def fund_source(row):return prefix+':fund:'+str(row.get('key') or 'unknown')
        # Totals cover even rows omitted by context pagination.
        fund_sources=[prefix+':fund:*']
        if recommended.get('plan_status')=='completed' and recommended.get('validity')=='valid':
            add('有效方案本周基金建议剩余投入，非已执行',recommended.get('total'),'元',out,at=recommended.get('as_of'),category='spending',sources=fund_sources)
            for row in recommended.get('items',[]):
                add('有效方案基金建议投入，非已执行',row.get('amount'),'元',out,row.get('key'),recommended.get('as_of'),category='spending',sources=[fund_source(row)])
        if r.get('plan') and (r['plan'].get('validity')!='valid' or r['plan'].get('status')!='completed'):calculation=None
        summary=r.get('plan_calculation')
        if summary is not None:
            calculation=summary if summary.get('validity')=='valid' and summary.get('status')=='completed' else None
        if name in ('size','refresh_plan','task','report') and isinstance(calculation,dict):
            dated={**out,'result':{**r,'as_of':(summary or {}).get('as_of') or calculation_time(r.get('plan') or {}) or r.get('report_at') or r.get('as_of')}}
            for field,label,category in (('buy_spend','方案预计买入支出','spending'),('remaining_cash','方案计算剩余资金','cash'),('fees','方案预计费用','fees'),('combined_buy_budget','方案含基金预计支出','spending')):
                sources=stock_sources if field=='buy_spend' else stock_sources+fund_sources if field=='combined_buy_budget' else [prefix+':cash']+stock_sources if field=='remaining_cash' else [prefix+':fees']
                before=len(facts)
                add(label,calculation.get(field),'元',dated,at=dated['result'].get('as_of'),category=category,sources=sources)
                if len(facts)>before:
                    facts[-1]['calculation_scope']=(summary or {}).get('scope','plan')
                    if (summary or {}).get('scope')=='preview':
                        facts[-1]['display']+='（局部试算；仅对应本次选择及预算，不代表整份方案可执行）'
        if name=='calculate':
            for item in r.get('values',[]):
                add(item['label'],item['value'],item['unit'],out,category=item.get('category'),sources=item.get('sources'))
    # Assign IDs before selecting: appending tools must never reuse an old ID
    # for another value. Reserve bounded context for calculations and monetary
    # operands instead of letting early holding quantities fill every slot.
    if len(facts)>limit:
        calculated={o.get('evidence_id') for o in outputs if o.get('tool')=='calculate'}
        def priority(item):
            index,fact=item
            rank=0 if fact['evidence_id'] in calculated else 1 if fact.get('category') else 2 if fact['unit']=='只' else 3
            return rank,-index
        chosen={index for index,_ in sorted(enumerate(facts),key=priority)[:limit]}
        return [fact for index,fact in enumerate(facts) if index in chosen]
    return facts


def resolve(value,facts):
    known={f['id']:f for f in facts};used=[]
    for field in FIELDS:
        text=value[field]
        def substitute(match):
            identity=match[1]
            if identity not in known:raise ValueError('数值引用不属于本轮核验事实')
            fact=known[identity]
            if fact['evidence_id'] not in value['citations']:raise ValueError('数值引用缺少对应证据')
            if identity not in used:used.append(identity)
            return fact['display']
        value[field]=MARKER.sub(substitute,text)
    if used:value['verified_facts']=[known[i] for i in used]
    return value
