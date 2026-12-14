"""Dated, deterministic decision inputs; no ranking model or fabricated exposure."""
import re
from datetime import date
from decimal import Decimal, InvalidOperation
from investment import key, money

VERSION='decision-framework-1'


def for_analysis(frame,security_key=None):
    """Match the research pipeline citation namespace and preserve asset isolation."""
    import copy
    result=copy.deepcopy(frame)
    if security_key:
        result={k:result[k] for k in ('version','captured_at','stocks','funds','instruction') if k in result}
        for name in ('stocks','funds'):result[name]=[r for r in result.get(name,[]) if r['key']==security_key]
        for row in result['stocks']:
            row.pop('weight_pct',None);row.pop('excess_value',None)
    def citation(value):
        if not isinstance(value,str) or ':' not in value:return value
        identity,source=value.split(':',1);parts=identity.split('|')
        return parts[0]+':'+parts[2]+':'+source if len(parts)==3 else value
    def convert(value):
        if isinstance(value,list):return [convert(v) for v in value]
        if not isinstance(value,dict):return value
        return {k:citation(v) if k=='evidence_id' else [citation(s) for s in v] if k in ('evidence_ids','supporting_evidence_ids') else convert(v) for k,v in value.items()}
    return convert(result)


def number(value):
    if value is None or isinstance(value,bool):return None
    try:
        value=Decimal(str(value))
        return value if value.is_finite() else None
    except (InvalidOperation,ValueError):return None


def usable(source):
    return isinstance(source,dict) and source.get('status')=='available' and not source.get('stale')


def percent(value):
    match=re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*[%％](?:（每年）|\(每年\))?\s*',str(value))
    return number(match.group(1)) if match else None


def known_date(value,today):
    from datetime import date
    try:return date.fromisoformat(str(value))<=date.fromisoformat(today)
    except (ValueError,TypeError):return False


def financial_reports(source,today):
    """One validity contract for disclosed financial snapshots in every consumer."""
    if not usable(source):return []
    return [r for r in source.get('reports',[]) if known_date(r.get('report_date'),today)
            and known_date(r.get('published_date'),today) and r['report_date']<=r['published_date']]


def profitability(reports, latest, industry, evidence_id, url):
    if not latest:
        return dict(status='unavailable',reason='缺少已披露且带日期的财务数据。')
    if not industry or industry in ('未确认','未知','--','-'):
        return dict(status='unavailable',reason='行业未确认，无法选择盈利质量对照口径。')
    period=latest['report_date']
    prior_period=f'{int(period[:4])-1:04d}{period[4:]}'
    prior=max((r for r in reports if r['report_date']==prior_period),key=lambda r:r['published_date'],default={})
    current=latest.get('values',{})
    previous=prior.get('values',{})
    bank='银行' in industry
    other_finance=not bank and bool(re.search('证券|保险|金融',industry))
    if bank:
        fields=(('净息差百分比','净息差','%'),('不良贷款率百分比','不良贷款率','%'),
                ('资本充足率百分比','资本充足率','%'))
        context='净息差反映息差收益，不良贷款率与资本充足率分别反映资产质量和资本缓冲；按同报告期比较。'
    elif other_finance:
        fields=(('归母净利润元','归母净利润','元'),('扣非净利润元','扣非净利润','元'),
                ('加权ROE百分比','加权ROE','%'))
        context='非银金融按已披露利润及ROE对照，行业经营指标需另核对。累计ROE未年化。'
    else:
        fields=(('归母净利润元','归母净利润','元'),('扣非净利润元','扣非净利润','元'),
                ('经营现金流元','经营现金流','元'),('毛利率百分比','毛利率','%'))
        context='利润和经营现金流按累计值看，单期背离需结合营运资本、季节性和非经常性项目核对。'
    rows=[]
    for field,label,unit in fields:
        before,after=number(previous.get(field)),number(current.get(field))
        change=None
        if before is not None and after is not None:
            if unit=='%':change=after-before
            elif before>0:change=(after/before-1)*100
        rows.append(dict(label=label,unit=unit,current=money(after) if after is not None else None,
                         previous=money(before) if before is not None else None,
                         change=money(change) if change is not None else None,
                         change_unit='个百分点' if unit=='%' else '%'))
    signals=[]
    if not bank and not other_finance:
        profit,core,flow=(number(current.get(field)) for field in ('归母净利润元','扣非净利润元','经营现金流元'))
        old_profit,old_core=(number(previous.get(field)) for field in ('归母净利润元','扣非净利润元'))
        if None not in (profit,core,old_profit,old_core) and profit>old_profit and core<old_core:
            signals.append('归母利润高于上年同期，扣非利润却下降，核对非经常性项目。')
        if profit is not None and profit>0 and flow is not None and flow<0:
            signals.append('累计归母利润为正，经营现金流为负，核对回款、存货和付款节奏。')
        elif None not in (profit,old_profit,flow) and profit>old_profit:
            old_flow=number(previous.get('经营现金流元'))
            if old_flow is not None and flow<old_flow:
                signals.append('归母利润高于上年同期，经营现金流却下降，核对收益能否转成现金。')
    available=any(row['current'] is not None for row in rows)
    return dict(status='available' if available else 'unavailable',
                industry=industry,context=context,report_date=period,published_date=latest['published_date'],
                previous_period=prior.get('report_date'),rows=rows,signals=signals,evidence_id=evidence_id,url=url,
                reason=None if available else '本报告期缺少适用指标。')


def industry_valuation(peer, valuation, today, evidence_id):
    if not peer:
        return None
    session=peer.get('end_date')
    if not usable(peer) or not known_date(session,today) or not peer.get('metrics'):
        return dict(status='unavailable',reason=peer.get('reason') or '未取得有明确日期的同行估值样本。')
    context=dict(status='available',date=session,industry=peer['industry'],peer_count=peer['peer_count'],
                 note=peer.get('notes'),url=peer.get('url'),evidence_id=evidence_id)
    can_show_history=usable(valuation) and valuation.get('end_date')==session
    rows=[]
    for field,label in (('pe_ttm','滚动市盈率 (PE TTM)'),('pb','市净率 (PB MRQ)')):
        metric=peer['metrics'][field]
        history=valuation.get('percentiles',{}).get(field,{})
        matching=can_show_history and number(metric['current'])==number(history.get('current'))
        rows.append(dict(label=label,**metric,history_percentile=history.get('percentile_pct') if matching else None))
    context['rows']=rows
    if any(row['history_percentile'] is not None for row in rows):
        context['supporting_evidence_ids']=[evidence_id, evidence_id.rsplit(':',1)[0]+':valuation_history']
    return context


def build(assets,evidence,cash,preferences,captured_at):
    today=captured_at[:10]; by={key(a):a for a in evidence.get('assets',[])}
    values={key(a):number(a.get('market_value')) if a.get('quote_usable') is not False else None for a in assets};cash=number(cash)
    complete=cash is not None and cash>=0 and all(v is not None and v>=0 for v in values.values())
    total=sum((v for v in values.values() if v is not None),Decimal(0))+(cash or 0)
    denominator=total if complete and total>0 else None
    def ratio(value):return money(value/denominator*100) if denominator is not None else None
    funds=[];stocks=[];direct=Decimal(0);fund_equity=Decimal(0);fund_bonds=Decimal(0);unknown=Decimal(0)
    for a in assets:
        k=key(a);raw=by.get(k,{});research=raw.get('research') or {};value=values[k]
        if a['kind']=='stock':
            direct+=value or 0
            metrics=[]
            def metric(label,value,unit,source,period,published=None,note=None):
                if number(value) is not None:
                    metrics.append(dict(label=label,value=money(number(value)),unit=unit,evidence_id=k+':'+source,date=period,published_date=published,note=note))
            finance=research.get('financial_trends') or {}
            reports=financial_reports(finance,today)
            latest=max(reports,key=lambda r:(r['report_date'],r['published_date'])) if reports else {}
            vals=latest.get('values',{});comparisons=latest.get('same_period_comparison',{})
            valuation=research.get('valuation_history') or {};industry=valuation.get('industry') or a.get('industry') or ''
            peer=industry_valuation(research.get('peer_valuation'),valuation,today,k+':peer_valuation')
            quality=profitability(reports,latest,industry,k+':financial_trends',finance.get('url'))
            financial_sector=bool(re.search('银行|证券|保险|金融',industry))
            for label in ('加权ROE百分比','资产负债率百分比','毛利率百分比'):
                metric(label,vals.get(label),'%','financial_trends',latest.get('report_date'),latest.get('published_date'),
                    '金融业不套制造业阈值；ROE为累计报告期值，未年化' if financial_sector else '报告期累计口径，未年化')
            for label in ('营业收入元','归母净利润元','经营现金流元'):
                metric(label.replace('元','同比'),comparisons.get(label,{}).get('yoy_pct'),'%','financial_trends',latest.get('report_date'),latest.get('published_date'),'仅与上年同报告期比较；非正基数不计算同比')
            profit=number(vals.get('归母净利润元'));flow=number(vals.get('经营现金流元'))
            if not financial_sector and industry and profit is not None and profit>0 and flow is not None:
                metric('经营现金流/归母净利润',flow/profit,'倍','financial_trends',latest.get('report_date'),latest.get('published_date'),'经营现金流为合并口径，归母利润为归母口径，仅作辅助；不作统一质量评分')
            if usable(valuation) and known_date(valuation.get('end_date'),today):
                for field,label in [('pe_ttm','市盈率'),('pb','市净率')]:
                    v=valuation.get('percentiles',{}).get(field,{})
                    metric(label,v.get('current'),'倍','valuation_history',valuation.get('end_date'))
                    if number(v.get('current')) is not None and number(v['current'])>0:
                        metric(label+'历史分位',v.get('percentile_pct'),'%','valuation_history',valuation.get('end_date'),note='仅当前历史样本内分位，不代表绝对便宜或同行排名')
            history=raw.get('daily_history') or {};sector=research.get('industry_history') or {}
            if usable(history) and known_date(history.get('end_date'),today):
                for window in ('20','60'):
                    ret=number(history.get('return_pct',{}).get(window))
                    metric(window+'日动量',ret,'%','daily_history',history.get('end_date'),'','前复权价格变化，不是全收益或实际委托价')
                    sector_ret=number(sector.get('return_pct',{}).get(window))
                    # Relative strength needs the same trading-date window, not merely the same number of observations.
                    hdates=[b.get('date') for b in history.get('bars',[])][-int(window)-1:]
                    sdates=[b.get('date') for b in sector.get('bars',[])][-int(window)-1:]
                    if usable(sector) and len(hdates)==int(window)+1 and hdates==sdates and ret is not None and sector_ret is not None:
                        metric(window+'日相对行业强弱',ret-sector_ret,'百分点','industry_history',history.get('end_date'),note='个股与行业同期价格涨幅之差，非风险调整超额收益')
                        metrics[-1]['supporting_evidence_ids']=[k+':daily_history',k+':industry_history']
                metric('完整日线成交量比',history.get('latest_volume_vs_previous_20'),'倍','daily_history',history.get('end_date'))
                metric('样本最大收盘回撤',history.get('max_close_drawdown_pct'),'%','daily_history',history.get('end_date'),note='仅历史样本，不是个人收益或未来损失上限')
            ceiling=number(preferences.get('single_limit'))
            for source,label in (('capital_flow','个股'),('industry_capital_flow','行业')):
                flow=research.get(source) or {}
                if not usable(flow) or not known_date(flow.get('end_date'),today):continue
                if (date.fromisoformat(today)-date.fromisoformat(flow['end_date'])).days>4:continue
                current=flow.get('current_session') or {}
                if current.get('date')==today:
                    note='供应商成交分类估算；当日累计可能延迟修订，不证明真实机构意图'
                    metric(label+'当日主力净额',current.get('main_net_cny'),'元',source,today,note=note)
                    metric(label+'当日主力净额占成交额',current.get('main_share_pct'),'%',source,today,note=note)
                elif (flow.get('latest') or {}).get('date')==flow.get('end_date'):
                    metric(label+'最近公布主力净额',(flow.get('latest') or {}).get('main_net_cny'),'元',source,flow['end_date'],note='非今日数据，不能解释为当前资金方向')
                for window in ('5','10','20'):
                    sample=flow.get('windows',{}).get(window) or {}
                    if sample.get('status')!='available' or not known_date(sample.get('end_date'),today):continue
                    metric(label+window+'日主力净额',sample.get('main_net_cny'),'元',source,sample['end_date'],note='完整交易日样本合计；不直接比较个股与行业绝对金额')
                    metric(label+window+'日每日主力占比均值',sample.get('mean_daily_main_share_pct'),'%',source,sample['end_date'],note='每日占比算术均值，非区间成交额加权比例；供应商估算')
            own=research.get('capital_flow') or {};sector_flow=research.get('industry_capital_flow') or {}
            for window in ('5','10','20'):
                left=own.get('windows',{}).get(window) or {};right=sector_flow.get('windows',{}).get(window) or {}
                if not (usable(own) and usable(sector_flow) and left.get('status')==right.get('status')=='available'):continue
                if not left.get('dates') or left['dates']!=right.get('dates') or not known_date(left.get('end_date'),today):continue
                if (date.fromisoformat(today)-date.fromisoformat(left['end_date'])).days>4:continue
                l=number(left.get('mean_daily_main_share_pct'));r=number(right.get('mean_daily_main_share_pct'))
                if l is not None and r is not None:
                    metric(window+'日主力占比均值相对行业',l-r,'百分点','capital_flow',left['end_date'],note='相同日期样本的每日占比均值之差，非区间资金流占比差；同供应商估算')
                    metrics[-1]['supporting_evidence_ids']=[k+':capital_flow',k+':industry_capital_flow']
            excess=max(Decimal(0),(value or 0)-total*ceiling/100) if denominator and ceiling is not None else None
            stocks.append(dict(key=k,code=a['code'],name=a.get('name',a['code']),industry=industry or '未确认',
                strategy=a.get('strategy_basis',{}).get('effective_strategy','pending'),metrics=metrics,
                peer_valuation=peer,profitability=quality,weight_pct=ratio(value) if value is not None else None,
                excess_value=money(excess) if excess is not None else None,market_value=money(value) if value is not None else None,
                quote_time=(a.get('quote') or {}).get('source_time'),sellable=a.get('sellable'),
                execution_note='超限金额仅按本次估值计算，不是委托额；退出/减仓方向与执行价格分开，未核实实时行情、可卖数量、交易状态前不生成订单。',
                limitations=['指标只作按策略研究的依据，不合成为自动买卖分数。',
                    '主力资金为成交分类估算，不代表真实机构身份；资料缺失不能当作净卖出。',
                    '金融业现金流和负债口径不套用普通工业企业标准。' if financial_sector else '行业口径未确认时不计算现金流/利润比。' if not industry else '现金流/利润比不能单独证明盈利质量。',
                    '缺失指标保持未知；未接入实时盘口和未复权价格结构，不虚构最优卖价。']))
            continue
        profile=research.get('fund_profile') or {}; fields=profile.get('fields',{}) if usable(profile) else {}
        allocation=research.get('fund_allocation') or {}; latest=allocation.get('latest') or {}
        linked='联接' in (str(fields.get('基金全称',''))+a.get('name','')) or 'FOF' in str(fields.get('基金类型','')).upper()
        weights={}
        dated=usable(allocation) and known_date(latest.get('report_date'),today)
        for field in ('stock_weight_pct','bond_weight_pct'):
            n=number(latest.get(field)) if dated else None
            weights[field]=n if n is not None and n>=0 else None
        # Linked ETF/FOF ratios describe direct holdings only; do not call these full economic exposure.
        exposure_known=not linked and weights['stock_weight_pct'] is not None and value is not None
        if exposure_known:fund_equity+=value*weights['stock_weight_pct']/100
        else:unknown+=value or 0
        if not linked and weights['bond_weight_pct'] is not None and value is not None:fund_bonds+=value*weights['bond_weight_pct']/100
        fees={name:percent(fields.get(name)) for name in ('管理费率','托管费率','销售服务费率')}
        fee_total=sum(fees.values(),Decimal(0)) if all(v is not None for v in fees.values()) else None
        perf=research.get('fund_performance') or {};pf=perf.get('fields',{}) if usable(perf) and known_date(perf.get('end_date'),today) else {}
        rules=research.get('fund_rules') or {};rf=rules.get('fields',{}) if usable(rules) else {}
        funds.append(dict(key=k,code=a['code'],name=a.get('name',a['code']),purpose=a.get('strategy_basis',{}).get('effective_strategy','pending'),
            benchmark=fields.get('业绩比较基准'),tracking=fields.get('跟踪标的'),fund_type=fields.get('基金类型'),
            fee_total_pct=money(fee_total) if fee_total is not None else None,fee_components={n:money(v) if v is not None else None for n,v in fees.items()},
            profile_date=profile.get('retrieved_at'),profile_url=profile.get('url'),
            allocation_date=latest.get('report_date') if dated else None,equity_pct=money(weights['stock_weight_pct']) if exposure_known else None,
            bond_pct=money(weights['bond_weight_pct']) if not linked and weights['bond_weight_pct'] is not None else None,
            unknown_exposure=not exposure_known,market_value=money(value) if value is not None else None,
            exposure_note='联接/FOF实际穿透比例未知，不把母基金直接股票比例当完整权益比例' if linked else '历史披露比例乘以本次估值，仅作情景参考，不能证明当前敞口',
            performance_start=pf.get('样本起点'),performance_end=pf.get('样本终点'),
            volatility_pct=pf.get('年化波动率（%，至少60个间隔）'),drawdown_pct=pf.get('样本最大回撤（%）'),
            return_250_pct=pf.get('250个净值间隔收益率（%）'),subscription_min=rf.get('申购起点'),subscription_limit=rf.get('日累计申购限额'),
            rules_date=rules.get('retrieved_at'),rules_url=rules.get('url'),
            evidence_ids=[k+':'+name for name in ('fund_profile','fund_allocation','fund_performance','fund_rules') if usable(research.get(name))],
            limitations=['费率合计为公布口径，联接基金须核对实际计费基数；净值已反映基金层面费用，不重复扣减。',
                '不同样本区间风险不可直接排名；缺少同期间适当全收益基准时，不认定增强有效或无效。']))
    return dict(version=VERSION,captured_at=captured_at,portfolio=dict(complete_valuation=complete,total=money(total) if complete else None,
        direct_stock_pct=ratio(direct),cash_pct=ratio(cash) if cash is not None else None,
        disclosed_equity_proxy_pct=ratio(direct+fund_equity),disclosed_bond_proxy_pct=ratio(fund_bonds),
        unpenetrated_fund_value=money(unknown),unpenetrated_fund_pct=ratio(unknown),
        note='披露情景=直接股票+各非联接基金历史股票比例×本次估值。日期混合、杠杆和未知穿透可能存在；不是当前总权益仓位、上下界或对冲效果。债券比例可超过100%，不强制归一化。'),
        stocks=stocks,funds=funds,
        comparison_note='先决定资产用途，再在同用途基金中比较目标指数、公布费用及同口径表现；跨用途不按收益高低排名。',
        instruction='股票按长期质量估值、波段量价及相对强弱、短期催化与流动性分别研究。比较同行估值时交代日期、行业与样本，结合盈利质量解释差异并指出可推翻判断的事实。同行溢折价不等于目标涨跌幅，缺项不补造。不自动综合排名。引用须使用原始evidence_ids，派生指标不是新的独立证据。')


def review(frame,weekly):
    if not weekly:return dict(notes=[],allocation_review=None)
    by={f['key']:f for f in frame['funds']};notes=[];known_increment=Decimal(0);unknown_increment=Decimal(0)
    for row in weekly['items']:
        amount=number(row['amount']) or Decimal(0)
        if amount<=0:continue
        f=by.get(row['key'],{});equity=number(f.get('equity_pct'))
        if equity is None:unknown_increment+=amount
        else:known_increment+=amount*equity/100
        if f.get('purpose')=='broad_market':
            fee=number(f.get('fee_total_pct'))
            peers=[p for p in by.values() if p.get('purpose')=='broad_market' and number(p.get('fee_total_pct')) is not None and fee is not None and number(p['fee_total_pct'])<fee]
            if peers:notes.append(f['name']+'的公布费率高于'+ '、'.join(p['name'] for p in peers)+'；须比较指数差异和费后表现，低费用本身不决定优劣。')
    total=number(frame['portfolio'].get('total'))
    return dict(notes=notes,allocation_review=dict(known_equity_increment=money(known_increment),unknown_increment=money(unknown_increment),
        equity_increment_pct=money(known_increment/total*100) if total and total>0 else None,
        note='只表示历史披露情景下新增投入的权益部分，不包括股票卖出和未完成的穿透；从现金投入权益增加风险金额，不自动构成降风险。'))
