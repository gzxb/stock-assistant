"""Compact portfolio decisions inherit facts from validated security studies."""
import copy
import json
import re
from decimal import Decimal
from investment import dec, key
from fund_recurring import parse_budget
from investment_reasoning import portfolio_instruction as sale_instruction


class PortfolioDecisionError(ValueError):
    """Safe field-level feedback without persisting the provider's raw response."""
    def __init__(self, field, expected, security_key=None):
        self.field=field;self.expected=expected;self.security_key=security_key
        super().__init__((security_key.rsplit('|',1)[-1]+'：' if security_key else '')+expected)

    def details(self):
        return dict(field=self.field,security_key=self.security_key,expected=self.expected)


def instruction(with_funds, count=9):
    limit=max(9,count)
    return ('仅输出紧凑JSON：{"summary":"组合结论，最多300字",'
        '"portfolio_decisions":[{"key":"证券标识","decision":"keep或observe",'
        '"priority":1,"portfolio_note":"组合取舍，最多80字；无补充可空","fund_weight":0}]'
        + (',"fund_weekly":{"adjustment_pct":0,"reason":"总额理由","comparison_reason":"同用途取舍",'
           '"risk_reason":"相对留现金的风险影响","change_reason":"本周变更原因"}' if with_funds else '') + '}。'
        '每只输入证券恰好一项。keep沿用单证券研究；observe暂停执行，保留已研究的减持或退出方向。'
        'priority为1到'+str(limit)+'的整数，数字越小越优先，允许并列；并列由程序按证券标识稳定排序，不要求每只不同。'
        '只做组合取舍和排序，不重写子报告的理由、风险、价格、目标和证据，不输出这些字段。'
        '不得把资料不足改成可以买入，不得新增证券或提升子研究的买卖权限。'
        '股票exit_review由程序从单证券研究原样继承，不要在汇总中输出；不因exit策略直接清仓，不把已确认策略或历史AI建议当独立事实。'
        '仅当原股票exit_review.mode=replacement时，可在该行另给replacement_review：'
        '{"target_key":"本次通过筛选的候选标识","versus_hold":"相比继续持原股票的依据",'
        '"versus_cash":"相比留现金的依据","funding_reason":"为何需要替换原仓位，已有现金是否足够",'
        '"risks":"换仓费用、判断错误与卖后上涨风险"}。只比较两只已完成的单证券研究，'
        '目标必须为keep且已支持buy/add的候选，缺少研究或比较则不填，原换仓卖出等待，不编造更好机会。'
        '基金fund_weight为0到100的相对分配权重；正权重只能保留单基金已支持投入的hold建议。'
        '将原投入基金权重降到0时须在portfolio_note说明组合取舍。'
        'unavailable_security_keys只可observe、权重0。已执行金额是事实，本周预算包含已经投入部分；'
        '未执行的旧建议不是事实。不要重复输出长篇分析。'+sale_instruction())


def fund_instruction():
    return ('fund_recurring为空列表基金范围代表全部当前基金，不代表没有基金。只在单基金支持的投入中比较同用途基金，'
        '按配置用途、目标指数、公布费用与同口径费后表现取舍；资料可用不证明增强有效。'
        '直接股票比例不是完整权益风险，未知穿透不当作0。债券存在风险不等于比股票风险更高。'
        '每周基准是正常起点，仅有配置偏离、风险或机会差异才上下调整；不要为了等待最佳买点一律下调。'
        'fund_weekly.adjustment_pct相对基准，-100为暂停，须allow_pause；min_amount/max_amount为总额边界。'
        '本周总额包含execution已投入，程序计算剩余，不在模型中扣减预算。'
        '全部权重0须明确是资料不足未完成分配还是有依据不追加，不编造正额分配。'
        '参与定投的基金存在研究失败或insufficient_data时，不得将总体零投入称为已完成的本周暂停，摘要和总额理由须写分配未完成。'
        '这里的研究失败仅指参与定投的基金，unavailable_fund_keys单列失败基金；股票研究失败不能作为基金分配缺失的理由。'
        'reason最多100字，comparison_reason最多200字，risk_reason最多150字，change_reason最多100字；'
        '比较相对留现金、债券补充和权益投入的风险。降低新增金额不等于降低现有权益风险。'
        '若本周分配变化须说明取舍；采集时间变动不证明事实变化，没有新事实应直说重新权衡。'
        '赎回份额、渠道费率或到账未知属于执行前核对，未到账款不用于投入。只输出原紧凑结构，不增加基金判断或研究字段。')


def parse(text, assets, studies, with_funds):
    raw=re.sub(r'^```(?:json)?\s*|\s*```$', '', text.strip())
    try:data=json.loads(raw)
    except (ValueError,TypeError):raise PortfolioDecisionError('response','组合汇总须返回完整JSON，请仅重试组合汇总')
    if not isinstance(data,dict) or not isinstance(data.get('summary'),str) or not data['summary'].strip() or len(data['summary'])>1600:
        raise PortfolioDecisionError('summary','组合结论须为非空文字，最多1600字')
    if set(data)-({'summary','portfolio_decisions','sale_comparison','fund_weekly'} if with_funds else {'summary','portfolio_decisions','sale_comparison'}):
        raise PortfolioDecisionError('response','组合汇总只允许summary、portfolio_decisions、sale_comparison及启用时的fund_weekly')
    rows=data.get('portfolio_decisions');allowed={key(a):a for a in assets};by={s['key']:s for s in studies}
    if not isinstance(rows,list) or len(rows)>len(allowed):raise PortfolioDecisionError('portfolio_decisions','组合取舍须为列表，每只输入证券最多一项')
    seen={};adjustments=[];limit=max(9,len(allowed))
    inherited={'action','direction','reason','risks','invalidations','evidence_ids','target_min','target_max','price_min','price_max','exit_review','holding_review','recovery_review','fund_decision','review_plan'}
    for original in rows:
        if not isinstance(original,dict):raise PortfolioDecisionError('portfolio_decisions.item','每项组合取舍须为对象')
        r=copy.deepcopy(original);identity=r.get('key')
        if not isinstance(identity,str) or identity not in allowed:
            raise PortfolioDecisionError('key','组合取舍只能引用本次输入中的证券标识')
        if identity in seen:raise PortfolioDecisionError('key','同一证券只能有一项组合取舍',identity)
        old=by.get(identity)
        extras=set(r)-{'key','decision','priority','portfolio_note','fund_weight','replacement_review'}
        for field in sorted(extras):
            if field not in inherited:
                raise PortfolioDecisionError('portfolio_decisions.item','组合汇总只能输出取舍字段，不得增加研究内容',identity)
            if not old or field not in old or r[field]!=old[field]:
                raise PortfolioDecisionError(field,'不得改写单证券研究的'+field+'；只输出组合取舍',identity)
            del r[field];adjustments.append(dict(key=identity,field=field,kind='inherited'))
        decision=r.get('decision')
        if isinstance(decision,str):decision=decision.strip().lower()
        if decision not in ('keep','observe'):
            raise PortfolioDecisionError('decision','组合取舍decision只能为keep（沿用）或observe（暂停）',identity)
        if decision!=r['decision']:adjustments.append(dict(key=identity,field='decision',kind='format'))
        r['decision']=decision
        try:priority=dec(r.get('priority'),Decimal(1),Decimal(limit))
        except ValueError:raise PortfolioDecisionError('priority','优先级priority须为1到'+str(limit)+'的整数，允许并列',identity)
        if priority!=priority.to_integral_value():
            raise PortfolioDecisionError('priority','优先级priority须为整数，不能包含小数',identity)
        if type(r.get('priority')) is not int:adjustments.append(dict(key=identity,field='priority',kind='format'))
        r['priority']=int(priority)
        note=r.get('portfolio_note','')
        if not isinstance(note,str) or len(note)>500:raise PortfolioDecisionError('portfolio_note','组合取舍说明须为文字，最多500字',identity)
        try:weight=dec(r.get('fund_weight',0),Decimal(0),Decimal(100))
        except ValueError:raise PortfolioDecisionError('fund_weight','基金相对权重fund_weight须为0到100的有限数值',identity)
        if not old and (r['decision']!='observe' or weight):raise PortfolioDecisionError('decision','研究失败的证券只能observe且权重为0',identity)
        if allowed[r['key']]['kind']=='fund' and weight:
            if not old or r['decision']!='keep' or old['action']!='hold' or old.get('fund_decision')!='invest':
                raise PortfolioDecisionError('fund_weight','组合不能为未获单基金研究支持的基金追加投入',identity)
        if old and dec(old.get('fund_weight',0))>0 and not weight and not note.strip():
            raise PortfolioDecisionError('portfolio_note','取消基金投入须说明组合取舍',identity)
        seen[r['key']]=r
    replacements={}
    for k,r in seen.items():
        review=r.get('replacement_review')
        if review is None:continue
        old=by.get(k) or {};exit_review=old.get('exit_review') or {}
        if allowed[k]['kind']!='stock' or exit_review.get('mode')!='replacement' or r['decision']!='keep' or not isinstance(review,dict):
            raise PortfolioDecisionError('replacement_review','换仓比较只能补充已研究的换仓退出，不得新设卖出方向',k)
        target=review.get('target_key');candidate=allowed.get(target,{}) if isinstance(target,str) else {}
        target_proposal=by.get(target,{}) if isinstance(target,str) else {}
        if not candidate.get('candidate') or not candidate.get('screen_eligible') or candidate.get('kind')!='stock' or target==k:
            raise PortfolioDecisionError('replacement_review.target_key','替代标的须为本次通过筛选的股票候选',k)
        if exit_review.get('replacement_key')!=target or target_proposal.get('action') not in ('buy','add') or seen.get(target,{}).get('decision')!='keep':
            raise PortfolioDecisionError('replacement_review.target_key','替代标的未通过独立买入研究或组合取舍',k)
        normalized=dict(target_key=target,target_name=candidate.get('name',candidate['code']),validated=True,
            evidence_ids=target_proposal['evidence_ids'])
        for field in ('versus_hold','versus_cash','funding_reason','risks'):
            value=review.get(field)
            if not isinstance(value,str) or not value.strip() or len(value)>700:raise PortfolioDecisionError('replacement_review.'+field,'换仓比较缺少有效的'+field,k)
            normalized[field]=value.strip()
        replacements[k]=normalized
    proposals=[]
    for k,a in allowed.items():
        old=copy.deepcopy(by.get(k) or dict(key=k,action='observe',direction='observe',priority=9,reason='单证券研究未完成',research_status='failed',risks=[],invalidations=[],evidence_ids=[],target_min=None,target_max=None,price_min=None,price_max=None))
        row=seen.get(k)
        if not row or row['decision']=='observe':
            old['direction']=old.get('direction',old['action']) if old.get('direction',old['action']) in ('reduce','exit') else 'observe'
            old.update(action='observe',fund_weight='0')
            if a['kind']=='fund':
                # An existing citation does not establish that allocation data is sufficient.
                prior=by.get(k,{}).get('fund_decision')
                old['fund_decision']='no_add' if row and prior in ('invest','no_add') else 'insufficient_data'
        if row:
            old.update(priority=row['priority'],portfolio_note=row.get('portfolio_note',''))
            if k in replacements:old['replacement_review']=replacements[k]
            if a['kind']=='fund' and with_funds and row['decision']=='keep':
                old['fund_weight']=str(dec(row.get('fund_weight',0)))
                if not dec(old['fund_weight']) and old.get('fund_decision')=='invest':old['fund_decision']='no_add'
        else:old['summary_omitted']=True
        proposals.append(old)
    result=dict(summary=data['summary'],suggestions=proposals)
    comparison = data.get('sale_comparison')
    if comparison is not None:
        candidates = {
            s['key'] for s in studies
            if allowed[s['key']]['kind'] == 'stock' and s['action'] in ('reduce', 'exit')
        }
        if not isinstance(comparison, dict):
            raise PortfolioDecisionError('sale_comparison', '减仓选择比较须为对象')
        normalized = {}
        for field in ('selection_reason', 'remaining_risk', 'revisit'):
            value = comparison.get(field)
            if not isinstance(value, str) or not value.strip() or len(value) > 1000:
                raise PortfolioDecisionError('sale_comparison.' + field, '减仓选择比较缺少有效的' + field)
            normalized[field] = value.strip()
        alternatives = comparison.get('alternatives')
        if not isinstance(alternatives, list) or len(alternatives) != len(candidates):
            raise PortfolioDecisionError('sale_comparison.alternatives', '须逐只比较本次已研究的全部可减持股票')
        normalized['alternatives'] = []
        seen_alternatives = set()
        for alternative in alternatives:
            identity = alternative.get('key') if isinstance(alternative, dict) else None
            if not isinstance(identity, str) or identity not in candidates or identity in seen_alternatives:
                raise PortfolioDecisionError('sale_comparison.alternatives.key', '比较对象须为不重复的已研究可减持股票')
            row = {'key': identity}
            for field in ('tradeoff', 'costs'):
                value = alternative.get(field)
                if not isinstance(value, str) or not value.strip() or len(value) > 700:
                    raise PortfolioDecisionError('sale_comparison.alternatives.' + field, '缺少卖出取舍或费用与机会成本说明', identity)
                row[field] = value.strip()
            normalized['alternatives'].append(row)
            seen_alternatives.add(identity)
        result['sale_comparison'] = normalized
    if with_funds:
        try:result['fund_weekly']=parse_budget(data.get('fund_weekly'))
        except ValueError:raise PortfolioDecisionError('fund_weekly','本周基金总额须提供有效的adjustment_pct和reason，金额调整须在允许范围内')
    if adjustments:result['summary_adjustments']=adjustments
    return result
